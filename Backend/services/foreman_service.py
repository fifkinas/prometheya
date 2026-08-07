import os
import json
import secrets
import traceback
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from fastapi import HTTPException
from typing import List, Optional
from sqlalchemy import or_

from services.telegram_service import send_tg_alert, send_tg_confirmation, notify_admins_about_shift, send_complaint_to_tg
from core.logger import logger
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder, TaskType
from core.schemas import SyncShiftRequest
from core.timeutils import today_kyiv
from core.passwords import verify_and_upgrade_secret
from core.security import MANAGEMENT_ROLES
from database.models import Material, MaterialTransaction, BatterySpec
from core.redis_client import redis_client

KYIV_TZ = ZoneInfo("Europe/Kyiv")

# Хто має право правити чужі зміни, а не лише власну.
SHIFT_SUPERVISOR_ROLES = ("super_admin", "director", "shift_supervisor")

# Скільки живе запит на вхід. Було 3600 секунд — година на те, щоб натиснути
# кнопку в Telegram, це надто широке вікно для незавершеної автентифікації.
AUTH_SESSION_TTL = int(os.getenv("AUTH_SESSION_TTL", 300))


async def assert_can_edit_shift(db: AsyncSession, shift_id: int, user: Worker) -> Shift:
    """
    Перевіряє, що користувач має право змінювати саме цю зміну.

    Без цієї перевірки будь-який бригадир міг переписати табель чужої зміни:
    id зміни — звичайне ціле число, а результат злиття табелів прямо впливає
    на нарахування зарплати.
    """
    res = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res.scalar_one_or_none()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    if user.system_role in SHIFT_SUPERVISOR_ROLES:
        return shift

    if shift.foreman_id != user.id:
        raise HTTPException(status_code=403, detail="Це зміна іншого бригадира")

    if shift.status in ("closed", "exported"):
        raise HTTPException(status_code=409, detail="Зміну вже здано — зміни неможливі")

    return shift


async def get_allowed_workers(db: AsyncSession, foreman: Worker) -> List[Worker]:
    # isnot(True), а не == False: NULL у is_hidden інакше ховає працівника геть.
    stmt = select(Worker).where(Worker.is_hidden.isnot(True))
    management_roles = ["super_admin", "director", "shift_supervisor", "hr"]

    if foreman.system_role not in ["super_admin", "director"]:
        stmt = stmt.where(
            Worker.system_role.notin_(management_roles),
            or_(Worker.specialization.notin_(management_roles), Worker.specialization.is_(None))
        )

    spec = foreman.specialization
    if spec == "senior_welder":
        stmt = stmt.where(Worker.specialization == "welder")
    elif spec == "senior_solderer":
        stmt = stmt.where(Worker.specialization == "solderer")

    result = await db.execute(stmt)
    return list(result.scalars().all())

async def process_auth_request(foreman_code: str, pin_code: str, db: AsyncSession, background_tasks) -> str:
    """
    Перший крок входу керівництва: номер + пароль, далі підтвердження в Telegram.

    Повертає poll_token — ідентифікатор, за яким планшет опитує статус.
    Токен підтвердження (той, що йде в Telegram) — ІНШЕ значення й клієнту
    не віддається. Раніше обидві ролі виконував один session_id з тіла
    відповіді, тому зловмисник просто викликав /confirm-auth сам собі,
    і другий фактор не існував як захист.
    """
    res = await db.execute(select(Worker).where(Worker.unique_code == foreman_code))
    foreman = res.scalar_one_or_none()

    if not foreman:
        raise HTTPException(status_code=404, detail="Невірний номер")
    # Раніше сюди пускало лише sub_admin і super_admin, тому директор, HR
    # і керівник зміни не могли увійти взагалі — при тому, що права для них
    # у системі описані.
    if foreman.system_role not in MANAGEMENT_ROLES:
        raise HTTPException(status_code=403, detail="Доступ заборонено. Тільки для керівництва.")
    if not foreman.tg_chat_id:
        raise HTTPException(status_code=403, detail="Telegram не прив'язано!")

    # 1. Перевірка блокування у Redis
    is_locked = await redis_client.get(f"lockout:{foreman.id}")
    if is_locked:
        raise HTTPException(status_code=403, detail="Акаунт заблоковано на 15 хвилин через підбір пароля!")

    # 2. Rate Limits (Анти-спам)
    rate_key = f"rate:{foreman.id}"
    attempts = await redis_client.incr(rate_key)
    if attempts == 1:
        await redis_client.expire(rate_key, 1800)
    elif attempts > 5:
        raise HTTPException(status_code=429, detail="Забагато спроб! Зачекайте.")

    # 3. Перевірка пароля.
    # bcrypt із сіллю; застаріле значення pin_code (несолений SHA-256 або
    # взагалі відкритий текст) приймається один раз і тут же переїжджає
    # у password_hash — див. core/passwords.py.
    if not await verify_and_upgrade_secret(db, foreman, pin_code):
        fails_key = f"fails:{foreman.id}"
        fails = await redis_client.incr(fails_key)
        if fails == 1:
            await redis_client.expire(fails_key, 900)

        if fails >= 3:
            await redis_client.setex(f"lockout:{foreman.id}", 900, "1")
            await redis_client.delete(fails_key)
            background_tasks.add_task(send_tg_alert, foreman.tg_chat_id)
            raise HTTPException(status_code=403, detail="Акаунт заблоковано на 15 хвилин!")

        raise HTTPException(status_code=403, detail=f"Невірний PIN-код! Залишилось спроб: {3 - fails}")

    await redis_client.delete(f"fails:{foreman.id}")

    # Два незалежні секрети замість одного:
    #   poll_token    — у відповіді клієнту, тільки для опитування статусу;
    #   confirm_token — тільки в особистому повідомленні Telegram.
    # Володіння poll_token не дозволяє підтвердити вхід, а це і є суть 2FA.
    poll_token = secrets.token_urlsafe(32)
    confirm_token = secrets.token_urlsafe(32)

    session_data = {"foreman_id": foreman.id, "status": "pending"}
    await redis_client.setex(f"auth_session:{poll_token}", AUTH_SESSION_TTL, json.dumps(session_data))
    await redis_client.setex(f"auth_confirm:{confirm_token}", AUTH_SESSION_TTL, poll_token)

    background_tasks.add_task(send_tg_confirmation, foreman.tg_chat_id, confirm_token)
    return poll_token

async def check_auth_session_status(poll_token: str, db: AsyncSession) -> tuple[str, Optional[Worker]]:
    data = await redis_client.get(f"auth_session:{poll_token}")
    if not data:
        raise HTTPException(status_code=404, detail="Сесія закінчилась")

    session = json.loads(data)
    if session["status"] != "approved":
        return session["status"], None

    # Сесія одноразова: cookie видається рівно один раз, після чого запит
    # на вхід згоряє. Інакше той самий токен лишався б дійсним увесь TTL
    # і давав повторний вхід без нового підтвердження в Telegram.
    await redis_client.delete(f"auth_session:{poll_token}")

    res = await db.execute(select(Worker).where(Worker.id == session["foreman_id"]))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Обліковий запис не знайдено")

    return "approved", worker

async def confirm_session(confirm_token: str):
    """Підтвердження з Telegram. Приймає токен, який існує лише в тому чаті."""
    poll_token = await redis_client.get(f"auth_confirm:{confirm_token}")
    if not poll_token:
        raise HTTPException(status_code=404, detail="Запит не знайдено або час підтвердження минув")

    # Посилання одноразове: повторний перехід за ним нічого не підтвердить.
    await redis_client.delete(f"auth_confirm:{confirm_token}")

    data = await redis_client.get(f"auth_session:{poll_token}")
    if not data:
        raise HTTPException(status_code=404, detail="Сесія закінчилась")

    session = json.loads(data)
    session["status"] = "approved"

    # Строк життя не подовжуємо: підтвердження має вкластися у вихідне вікно.
    ttl = await redis_client.ttl(f"auth_session:{poll_token}")
    await redis_client.setex(f"auth_session:{poll_token}", max(int(ttl or 0), 30), json.dumps(session))
    return True

async def get_or_create_shift(worker_code: str, db: AsyncSession) -> dict:
    res = await db.execute(select(Worker).where(Worker.unique_code == worker_code))
    foreman = res.scalar_one_or_none()
    if not foreman: raise HTTPException(status_code=403, detail="Не авторизовано")

    today = today_kyiv()
    allowed_workers = await get_allowed_workers(db, foreman)

    try:
        res_shift = await db.execute(select(Shift).where(Shift.date == today, Shift.foreman_id == foreman.id))
        shift = res_shift.scalar_one_or_none()

        if not shift:
            shift = Shift(date=today, foreman_id=foreman.id, status="draft")
            db.add(shift)
            await db.flush()

        res_atts = await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == shift.id))
        existing_ids = {row for row in res_atts.scalars().all()}

        new_attendances = []
        for w in allowed_workers:
            if w.id not in existing_ids:
                new_attendances.append(Attendance(
                    shift_id=shift.id, worker_id=w.id, is_present=True, hours=9, minutes=0
                ))

        if new_attendances:
            db.add_all(new_attendances)
        await db.commit()

    except Exception as e:
        await db.rollback()
        logger.error(f"[БД] Помилка створення зміни: {e}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail="КРИТИЧНА ПОМИЛКА БАЗИ ДАНИХ")

    res_all_atts = await db.execute(select(Attendance).where(Attendance.shift_id == shift.id))
    attendances = res_all_atts.scalars().all()

    res_logs = await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))
    work_logs = res_logs.scalars().all()

    return {
        "status": "success",
        "shift_id": shift.id,
        "shift_status": shift.status,
        "attendances": [
            {
                "id": a.id, "worker_id": a.worker_id, "is_present": a.is_present,
                "hours": a.hours, "minutes": getattr(a, "minutes", 0), "absence_reason": getattr(a, "absence_reason", None)
            } for a in attendances
        ],
        "work_logs": [
            {
                "id": l.id, "worker_id": l.worker_id, "order_id": l.order_id,
                "battery_name": getattr(l, "battery_name", "Невідомо"),
                "task_type": l.task_type.value if hasattr(l.task_type, "value") else l.task_type,
                "amount": l.amount, "time_period": getattr(l, "time_period", "MORNING"), "is_defect": getattr(l, "is_defect", False)
            } for l in work_logs
        ]
    }

async def close_shift_and_notify(shift_id: int, db: AsyncSession, background_tasks):
    res = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res.scalar_one_or_none()
    if not shift: raise HTTPException(status_code=404, detail="Зміну не знайдено")

    now = datetime.now(KYIV_TZ)
    if shift.status in ["closed", "exported"] and shift.submitted_at:
        local_sub = shift.submitted_at.astimezone(KYIV_TZ) if shift.submitted_at.tzinfo else shift.submitted_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)
        if (now - local_sub).total_seconds() < 30:
            shift.submitted_at = now
            await db.commit()
            return

    shift.status = "closed"
    shift.submitted_at = now
    await db.commit()

    res_f = await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
    foreman = res_f.scalar_one_or_none()

    # Раніше foreman.id читався до перевірки на None (нижче у гілці if) —
    # якщо бригадира видалили, закриття зміни падало з AttributeError.
    if not foreman:
        logger.warning(f"[ЗМІНА] Зміну {shift.id} закрито, але бригадира {shift.foreman_id} не знайдено — сповіщення пропущено")
        return

    res_a = await db.execute(select(Worker).where(
        Worker.system_role.in_(["sub_admin", "super_admin"]),
        Worker.id != foreman.id,
        Worker.tg_chat_id.isnot(None)
    ))
    other_admins = res_a.scalars().all()

    if other_admins:
        background_tasks.add_task(notify_admins_about_shift, foreman.full_name, shift.id, shift.submitted_at, list(other_admins))

async def get_readonly_shift_data(shift_id: int, db: AsyncSession) -> dict:
    res = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res.scalar_one_or_none()
    if not shift: raise HTTPException(status_code=404, detail="Зміна не знайдена")

    res_f = await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
    foreman = res_f.scalar_one_or_none()

    res_atts = await db.execute(select(Attendance).where(Attendance.shift_id == shift.id))
    attendances = res_atts.scalars().all()

    res_logs = await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))
    work_logs = res_logs.scalars().all()

    worker_ids = {a.worker_id for a in attendances} | {wl.worker_id for wl in work_logs}
    res_w = await db.execute(select(Worker).where(Worker.id.in_(worker_ids)))
    workers = res_w.scalars().all()
    worker_map = {w.id: {"name": w.full_name, "role": w.specialization or w.system_role} for w in workers}

    return {
        "status": "success",
        "foreman_name": foreman.full_name if foreman else "Невідомо",
        "submitted_at": shift.submitted_at.isoformat() if shift.submitted_at else None,
        # Row ids travel with the payload so the frontend can key its lists on
        # something stable. Keyed by array index, React reused the wrong card
        # whenever a row was inserted above an existing one.
        "attendances": [
            {
                "id": a.id,
                "worker_name": worker_map.get(a.worker_id, {}).get("name", "Невідомо"),
                "role": worker_map.get(a.worker_id, {}).get("role", ""), "is_present": a.is_present,
                "hours": a.hours, "minutes": getattr(a, "minutes", 0), "absence_reason": getattr(a, "absence_reason", None)
            } for a in attendances
        ],
        "work_logs": [
            {
                "id": wl.id,
                "worker_name": worker_map.get(wl.worker_id, {}).get("name", "Невідомо"),
                "battery_name": getattr(wl, "battery_name", "Невідомо"),
                "task_type": wl.task_type.value if hasattr(wl.task_type, "value") else wl.task_type,
                "amount": wl.amount, "time_period": getattr(wl, "time_period", "MORNING"), "is_defect": getattr(wl, "is_defect", False)
            } for wl in work_logs
        ]
    }

async def process_complaint(shift_id: int, worker_code: str, text: str, db: AsyncSession, background_tasks):
    res_c = await db.execute(select(Worker).where(Worker.unique_code == worker_code))
    complainer = res_c.scalar_one_or_none()
    if not complainer: raise HTTPException(status_code=403, detail="Ініціатора не знайдено")

    res_s = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res_s.scalar_one_or_none()
    if not shift: raise HTTPException(status_code=404, detail="Зміну не знайдено")

    res_a = await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
    author = res_a.scalar_one_or_none()
    if not author or not author.tg_chat_id: raise HTTPException(status_code=400, detail="Автор звіту не має прив'язки до Telegram")

    background_tasks.add_task(send_complaint_to_tg, author.tg_chat_id, complainer.full_name, shift.id, text)

async def process_offline_sync(payload: SyncShiftRequest, db: AsyncSession, background_tasks, current_user: Worker):
    # Бригадир — це той, хто авторизований, а не той, кого вказали в тілі запиту.
    # payload.foreman_code лишається у схемі заради сумісності зі старими
    # чернетками в IndexedDB на планшетах, але більше ні на що не впливає.
    foreman = current_user

    res_s = await db.execute(select(Shift).where(Shift.date == payload.shift_date, Shift.foreman_id == foreman.id))
    shift = res_s.scalar_one_or_none()
    if not shift:
        shift = Shift(date=payload.shift_date, foreman_id=foreman.id, status="draft")
        db.add(shift)
        await db.flush()

    res_atts = await db.execute(select(Attendance).where(Attendance.shift_id == shift.id))
    att_map = {a.worker_id: a for a in res_atts.scalars().all()}

    for a in payload.attendances:
        if a.worker_id in att_map:
            att = att_map[a.worker_id]
            att.is_present = a.is_present
            att.hours = a.hours if a.is_present else 0
            att.minutes = getattr(a, "minutes", 0) if a.is_present else 0
            att.absence_reason = None if a.is_present else getattr(a, "absence_reason", None)
        else:
            db.add(Attendance(
                shift_id=shift.id, worker_id=a.worker_id, is_present=a.is_present,
                hours=a.hours if a.is_present else 0, minutes=getattr(a, "minutes", 0) if a.is_present else 0,
                absence_reason=None if a.is_present else getattr(a, "absence_reason", None)
            ))

    res_wl = await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))
    for old_log in res_wl.scalars().all():
        await db.delete(old_log)

    # task_type приходить енумом (WorkLogItem успадковує WorkLogCreate) —
    # зберігаємо .value, щоб у колонці був той самий формат, що й у роутері.
    new_logs = [WorkLog(shift_id=shift.id, worker_id=w.worker_id, battery_name=getattr(w, "battery_name", "Невідомо"),
                        order_id=getattr(w, "order_id", None),
                        task_type=w.task_type.value if hasattr(w.task_type, "value") else w.task_type,
                        amount=w.amount, time_period=getattr(w, "time_period", "MORNING"),
                        is_defect=getattr(w, "is_defect", False)) for w in payload.work_logs]
    if new_logs: db.add_all(new_logs)

    if new_logs:
        for log in payload.work_logs:
            bat_name = getattr(log, "battery_name", None)
            if bat_name and bat_name != "Невідомо":
                res_spec = await db.execute(select(BatterySpec).where(BatterySpec.battery_name == bat_name))
                for spec in res_spec.scalars().all():
                    res_m = await db.execute(select(Material).where(Material.id == spec.material_id))
                    material = res_m.scalar_one_or_none()
                    if material:
                        spent_amount = spec.quantity_per_unit * log.amount
                        material.current_stock -= spent_amount
                        db.add(MaterialTransaction(material_id=material.id, amount=-spent_amount, tx_type="AUTO_SPEND", comment=f"Авто-списання ({log.task_type}). Бригадир: {foreman.full_name}, Батарея: {bat_name}, {log.amount} шт."))

    shift.status = "closed"
    shift.submitted_at = datetime.now(KYIV_TZ)
    await db.commit()

    res_a = await db.execute(select(Worker).where(Worker.system_role.in_(["sub_admin", "super_admin"]), Worker.id != foreman.id, Worker.tg_chat_id.isnot(None)))
    other_admins = res_a.scalars().all()
    if other_admins: background_tasks.add_task(notify_admins_about_shift, foreman.full_name, shift.id, shift.submitted_at, list(other_admins))

    return {"status": "success", "message": "Звіт та склад успішно синхронізовано"}