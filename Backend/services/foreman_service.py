import uuid
import hashlib
import traceback
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from sqlalchemy.orm import Session
from fastapi import HTTPException
from typing import List, Dict, Optional
from sqlalchemy import or_

from services.telegram_service import send_tg_alert, send_tg_confirmation, notify_admins_about_shift, send_complaint_to_tg
from core.logger import logger
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder, TaskType
from core.schemas import SyncShiftRequest
from database.models import Material, MaterialTransaction, BatterySpec

KYIV_TZ = ZoneInfo("Europe/Kyiv")

# ==========================================
# IN-MEMORY СХОВИЩА (Сесії та Анти-спам)
# ==========================================
auth_sessions: Dict[str, dict] = {}
rate_limits: Dict[int, List[datetime]] = {}
failed_attempts: Dict[int, int] = {}
lockouts: Dict[int, datetime] = {}


# ==========================================
# ДОПОМІЖНІ ФУНКЦІЇ
# ==========================================
def get_allowed_workers(db: Session, foreman: Worker) -> List[Worker]:
    # Базовий запит: показуємо тільки активних (не видалених) працівників
    base_query = db.query(Worker).filter(Worker.is_hidden == False)

    # 🔥 ПРАВИЛА ІЄРАРХІЇ:
    # Якщо бригадир НЕ є Керівником Зміни і НЕ є Директором,
    # ми ховаємо від нього вище керівництво, щоб він не міг їх відмічати.
    if foreman.specialization != "shift_supervisor" and foreman.system_role not in ["super_admin", "director"]:
        base_query = base_query.filter(
            Worker.specialization != "shift_supervisor",
            Worker.system_role != "super_admin"
        )

    # Правила для старших майстрів (бачать тільки своїх)
    spec = foreman.specialization
    if spec == "senior_welder":
        return base_query.filter(Worker.specialization == "welder").all()
    if spec == "senior_solderer":
        return base_query.filter(Worker.specialization == "solderer").all()

    # Всі інші (Керівник зміни, Директор, Груп-лідер) бачать усіх доступних
    return base_query.all()

def get_worker_default_attendance(db: Session, worker_id: int) -> bool:
    try:
        recent_atts = db.query(Attendance.is_present).join(
            Shift, Attendance.shift_id == Shift.id
        ).filter(
            Attendance.worker_id == worker_id,
            Shift.date < date.today()
        ).order_by(Shift.date.desc()).limit(2).all()

        if len(recent_atts) == 2 and not recent_atts[0][0] and not recent_atts[1][0]:
            return False
        return True
    except Exception as e:
        logger.error(f"Помилка визначення дефолтної явки для {worker_id}: {e}")
        return True


# ==========================================
# АВТОРИЗАЦІЯ БРИГАДИРА
# ==========================================
def process_auth_request(foreman_code: str, pin_code: str, db: Session, background_tasks) -> str:
    foreman = db.query(Worker).filter(Worker.unique_code == foreman_code).first()
    if not foreman:
        raise HTTPException(status_code=404, detail="Невірний номер")

    if foreman.system_role not in ["sub_admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Доступ заборонено. Тільки для керівництва.")

    if not foreman.tg_chat_id:
        raise HTTPException(status_code=403, detail="Telegram не прив'язано!")

    if foreman.id in lockouts:
        if datetime.now() < lockouts[foreman.id]:
            raise HTTPException(status_code=403, detail="Акаунт заблоковано на 15 хвилин через підбір пароля!")
        del lockouts[foreman.id]
        failed_attempts[foreman.id] = 0

    now = datetime.now()
    rate_limits.setdefault(foreman.id, [])
    rate_limits[foreman.id] = [t for t in rate_limits[foreman.id] if now - t < timedelta(minutes=30)]

    if len(rate_limits[foreman.id]) >= 5:
        raise HTTPException(status_code=429, detail="Забагато спроб! Зачекайте.")
    rate_limits[foreman.id].append(now)

    hashed_input_pin = hashlib.sha256(pin_code.encode()).hexdigest()
    if foreman.pin_code not in (hashed_input_pin, pin_code):
        failed_attempts[foreman.id] = failed_attempts.get(foreman.id, 0) + 1

        if failed_attempts[foreman.id] >= 3:
            lockouts[foreman.id] = datetime.now() + timedelta(minutes=15)
            background_tasks.add_task(send_tg_alert, foreman.tg_chat_id)
            raise HTTPException(status_code=403, detail="Акаунт заблоковано на 15 хвилин!")

        raise HTTPException(status_code=403, detail=f"Невірний PIN-код! Залишилось спроб: {3 - failed_attempts[foreman.id]}")

    failed_attempts[foreman.id] = 0
    session_id = str(uuid.uuid4())
    auth_sessions[session_id] = {"foreman_id": foreman.id, "status": "pending"}

    background_tasks.add_task(send_tg_confirmation, foreman.tg_chat_id, session_id)
    return session_id


def check_auth_session_status(session_id: str, db: Session) -> tuple[str, Optional[Worker]]:
    session = auth_sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Сесія закінчилась")

    worker = None
    if session["status"] == "approved":
        worker = db.query(Worker).filter(Worker.id == session["foreman_id"]).first()

    return session["status"], worker


def confirm_session(session_id: str):
    if session_id not in auth_sessions:
        raise HTTPException(status_code=404, detail="Сесія не знайдена")
    auth_sessions[session_id]["status"] = "approved"
    return True


# ==========================================
# УПРАВЛІННЯ ЗМІНОЮ
# ==========================================
def get_or_create_shift(worker_code: str, db: Session) -> dict:
    foreman = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not foreman:
        raise HTTPException(status_code=403, detail="Не авторизовано")

    today = date.today()
    allowed_workers = get_allowed_workers(db, foreman)

    try:
        shift = db.query(Shift).filter(Shift.date == today, Shift.foreman_id == foreman.id).first()
        if not shift:
            shift = Shift(date=today, foreman_id=foreman.id, status="draft")
            db.add(shift)
            db.flush()

        existing_atts = db.query(Attendance.worker_id).filter(Attendance.shift_id == shift.id).all()
        existing_ids = {a[0] for a in existing_atts}

        new_attendances = []
        for w in allowed_workers:
            if w.id not in existing_ids:
                is_pres = get_worker_default_attendance(db, w.id)
                new_attendances.append(Attendance(
                    shift_id=shift.id,
                    worker_id=w.id,
                    is_present=is_pres,
                    hours=9 if is_pres else 0,
                    minutes=0
                ))

        if new_attendances:
            db.add_all(new_attendances)
            db.commit()

    except Exception as e:
        db.rollback()
        logger.error(f"[БД] Помилка створення зміни: {e}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail="КРИТИЧНА ПОМИЛКА БАЗИ ДАНИХ")

    attendances = db.query(Attendance).filter(Attendance.shift_id == shift.id).all()
    work_logs = db.query(WorkLog).filter(WorkLog.shift_id == shift.id).all()

    return {
        "status": "success",
        "shift_id": shift.id,
        "shift_status": shift.status,
        "attendances": [
            {
                "id": a.id,
                "worker_id": a.worker_id,
                "is_present": a.is_present,
                "hours": a.hours,
                "minutes": getattr(a, "minutes", 0),
                "absence_reason": getattr(a, "absence_reason", None) # 🔥 ФІКС: Тепер бекенд віддає причину!
            } for a in attendances
        ],
        "work_logs": [
            {
                "id": l.id,
                "worker_id": l.worker_id,
                "order_id": l.order_id, # Опціонально, для старих версій
                "battery_name": getattr(l, "battery_name", "Невідомо"), # 🔥 Оновлено на battery_name
                "task_type": l.task_type.value if hasattr(l.task_type, "value") else l.task_type,
                "amount": l.amount,
                "time_period": getattr(l, "time_period", "MORNING"),
                "is_defect": getattr(l, "is_defect", False)
            } for l in work_logs
        ]
    }


def close_shift_and_notify(shift_id: int, db: Session, background_tasks):
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    now = datetime.now(KYIV_TZ)

    if shift.status in ["closed", "exported"] and shift.submitted_at:
        local_sub = shift.submitted_at.astimezone(KYIV_TZ) if shift.submitted_at.tzinfo else shift.submitted_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)
        if (now - local_sub).total_seconds() < 30:
            shift.submitted_at = now
            db.commit()
            return

    shift.status = "closed"
    shift.submitted_at = now
    db.commit()

    foreman = db.query(Worker).filter(Worker.id == shift.foreman_id).first()
    other_admins = db.query(Worker).filter(
        Worker.system_role.in_(["sub_admin", "super_admin"]),
        Worker.id != foreman.id,
        Worker.tg_chat_id.isnot(None)
    ).all()

    if other_admins and foreman:
        background_tasks.add_task(notify_admins_about_shift, foreman.full_name, shift.id, shift.submitted_at, other_admins)


def get_readonly_shift_data(shift_id: int, db: Session) -> dict:
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміна не знайдена")

    foreman = db.query(Worker).filter(Worker.id == shift.foreman_id).first()
    attendances = db.query(Attendance).filter(Attendance.shift_id == shift.id).all()
    work_logs = db.query(WorkLog).filter(WorkLog.shift_id == shift.id).all()

    worker_ids = {a.worker_id for a in attendances} | {wl.worker_id for wl in work_logs}
    workers = db.query(Worker).filter(Worker.id.in_(worker_ids)).all()
    worker_map = {w.id: {"name": w.full_name, "role": w.specialization or w.system_role} for w in workers}

    return {
        "status": "success",
        "foreman_name": foreman.full_name if foreman else "Невідомо",
        "submitted_at": shift.submitted_at.isoformat() if shift.submitted_at else None,
        "attendances": [
            {
                "worker_name": worker_map.get(a.worker_id, {}).get("name", "Невідомо"),
                "role": worker_map.get(a.worker_id, {}).get("role", ""),
                "is_present": a.is_present,
                "hours": a.hours,
                "minutes": getattr(a, "minutes", 0),
                "absence_reason": getattr(a, "absence_reason", None) # 🔥 ФІКС: І тут теж!
            } for a in attendances
        ],
        "work_logs": [
            {
                "worker_name": worker_map.get(wl.worker_id, {}).get("name", "Невідомо"),
                "battery_name": getattr(wl, "battery_name", "Невідомо"), # 🔥 Оновлено (замість order_id)
                "task_type": wl.task_type.value if hasattr(wl.task_type, "value") else wl.task_type,
                "amount": wl.amount,
                "time_period": getattr(wl, "time_period", "MORNING"),
                "is_defect": getattr(wl, "is_defect", False)
            } for wl in work_logs
        ]
    }


def process_complaint(shift_id: int, worker_code: str, text: str, db: Session, background_tasks):
    complainer = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not complainer:
        raise HTTPException(status_code=403, detail="Ініціатора не знайдено")

    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    author = db.query(Worker).filter(Worker.id == shift.foreman_id).first()
    if not author or not author.tg_chat_id:
        raise HTTPException(status_code=400, detail="Автор звіту не має прив'язки до Telegram")

    background_tasks.add_task(send_complaint_to_tg, author.tg_chat_id, complainer.full_name, shift.id, text)


def process_offline_sync(payload: SyncShiftRequest, db: Session, background_tasks):
    foreman = db.query(Worker).filter(Worker.unique_code == payload.foreman_code).first()
    if not foreman:
        raise HTTPException(status_code=403, detail="Бригадира не знайдено")

    # 1. Знаходимо або створюємо зміну
    shift = db.query(Shift).filter(Shift.date == payload.shift_date, Shift.foreman_id == foreman.id).first()
    if not shift:
        shift = Shift(date=payload.shift_date, foreman_id=foreman.id, status="draft")
        db.add(shift)
        db.flush()

    # 🔥 2. РОЗУМНЕ ОНОВЛЕННЯ ЯВКИ (БЕЗ ВИДАЛЕННЯ, ЩОБ НЕ ЗАТЕРТИ ПРИЧИНУ!)
    existing_atts = db.query(Attendance).filter(Attendance.shift_id == shift.id).all()
    att_map = {a.worker_id: a for a in existing_atts}

    for a in payload.attendances:
        if a.worker_id in att_map:
            # Оновлюємо існуючий запис
            att = att_map[a.worker_id]
            att.is_present = a.is_present
            att.hours = a.hours if a.is_present else 0
            att.minutes = getattr(a, "minutes", 0) if a.is_present else 0
            # Якщо людина раптом стала присутньою, скидаємо причину відсутності
            if a.is_present:
                att.absence_reason = None
        else:
            # Створюємо новий запис
            new_att = Attendance(
                shift_id=shift.id,
                worker_id=a.worker_id,
                is_present=a.is_present,
                hours=a.hours if a.is_present else 0,
                minutes=getattr(a, "minutes", 0) if a.is_present else 0
            )
            db.add(new_att)

    # 3. Логи виробітку видаляємо безпечно, бо вони завжди додаються новим списком
    db.query(WorkLog).filter(WorkLog.shift_id == shift.id).delete()

    new_logs = [
        WorkLog(
            shift_id=shift.id,
            worker_id=w.worker_id,
            battery_name=getattr(w, "battery_name", "Невідомо"),
            order_id=getattr(w, "order_id", None),
            task_type=w.task_type,
            amount=w.amount,
            time_period=getattr(w, "time_period", "MORNING"),
            is_defect=getattr(w, "is_defect", False)
        )
        for w in payload.work_logs
    ]
    if new_logs:
        db.add_all(new_logs)

    # 4. МАГІЯ СКЛАДУ: Авто-списання матеріалів по специфікаціях (BOM)
    if new_logs:
        for log in payload.work_logs:
            bat_name = getattr(log, "battery_name", None)
            if bat_name and bat_name != "Невідомо":
                specs = db.query(BatterySpec).filter(BatterySpec.battery_name == bat_name).all()
                for spec in specs:
                    material = db.query(Material).filter(Material.id == spec.material_id).first()
                    if material:
                        spent_amount = spec.quantity_per_unit * log.amount
                        material.current_stock -= spent_amount
                        tx = MaterialTransaction(
                            material_id=material.id,
                            amount=-spent_amount,
                            tx_type="AUTO_SPEND",
                            comment=f"Авто-списання ({log.task_type}). Бригадир: {foreman.full_name}, Батарея: {bat_name}, {log.amount} шт."
                        )
                        db.add(tx)

    # 5. Закриваємо зміну і фіксуємо
    shift.status = "closed"
    shift.submitted_at = datetime.now(KYIV_TZ)
    db.commit()

    # 6. Сповіщаємо керівництво
    other_admins = db.query(Worker).filter(
        Worker.system_role.in_(["sub_admin", "super_admin"]),
        Worker.id != foreman.id,
        Worker.tg_chat_id.isnot(None)
    ).all()

    if other_admins:
        background_tasks.add_task(notify_admins_about_shift, foreman.full_name, shift.id, shift.submitted_at, other_admins)

    return {"status": "success", "message": "Звіт та склад успішно синхронізовано"}