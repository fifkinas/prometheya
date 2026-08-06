import traceback
import pandas as pd
from datetime import datetime, date
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import func, delete

from database.models import Worker, PrintLog, Shift, Attendance, WorkLog, ProductionOrder, AdminActionLog
from core.schemas import ROLE_TRANSLATIONS
from core.timeutils import start_of_day_kyiv, as_aware, EPOCH

KYIV_TZ = ZoneInfo("Europe/Kyiv")

async def get_leaderboard_data(db: AsyncSession):
    try:
        w_res = await db.execute(select(Worker))
        workers = w_res.scalars().all()
        # Aware-опівніч за Києвом: наївне значення порівнювалося з timestamptz
        # як UTC, і вікно рейтингу зсувалося на 2-3 години.
        today_start = start_of_day_kyiv()

        logs_res = await db.execute(
            select(PrintLog.worker_id, func.sum(PrintLog.amount).label('total'))
            .where(PrintLog.timestamp >= today_start)
            .group_by(PrintLog.worker_id)
        )
        today_logs = logs_res.all()
        logs_dict = {row.worker_id: row.total for row in today_logs}

        leaderboard = [
            {
                "id": w.id, "unique_code": w.unique_code, "full_name": w.full_name,
                "specialization": w.specialization if w.specialization else "", "system_role": w.system_role,
                "is_hidden": getattr(w, "is_hidden", False), "hourly_rate": getattr(w, "hourly_rate", 0),
                "rate_solder": getattr(w, "rate_solder", 0), "rate_weld": getattr(w, "rate_weld", 0),
                "rate_assemble": getattr(w, "rate_assemble", 0), "today_total": logs_dict.get(w.id, 0)
            } for w in workers
        ]
        leaderboard.sort(key=lambda x: x["full_name"])
        return leaderboard
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

async def update_worker_profile(db: AsyncSession, worker_id: int, data, current_user: Worker):
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker: raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    old_spec = worker.specialization
    new_spec = data.specialization if data.specialization else None
    changes = []

    if old_spec != new_spec:
        changes.append(f"посаду з '{old_spec or 'Без посади'}' на '{new_spec or 'Без посади'}'")
    worker.specialization = new_spec

    if current_user.system_role == "super_admin":
        if data.unique_code and data.unique_code != worker.unique_code:
            c_res = await db.execute(select(Worker).where(Worker.unique_code == data.unique_code))
            if c_res.scalar_one_or_none(): raise HTTPException(status_code=400, detail=f"ID {data.unique_code} вже зайнятий!")
            changes.append(f"ID-код з '{worker.unique_code}' на '{data.unique_code}'")
            worker.unique_code = data.unique_code

        if worker.hourly_rate != data.hourly_rate or worker.rate_solder != data.rate_solder:
            changes.append("фінансові ставки")
        worker.hourly_rate = data.hourly_rate
        worker.rate_solder = data.rate_solder
        worker.rate_weld = data.rate_weld
        worker.rate_assemble = data.rate_assemble

        if worker.is_hidden != data.is_hidden:
            changes.append(f"стелс-режим ({'Увімкнено' if data.is_hidden else 'Вимкнено'})")
        worker.is_hidden = data.is_hidden

    if changes:
        db.add(AdminActionLog(admin_name=current_user.full_name, action_type="Профіль", description=f"Змінено профіль '{worker.full_name}': " + ", ".join(changes)))
    await db.commit()

async def remove_worker(db: AsyncSession, worker_id: int, current_user: Worker):
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker: raise HTTPException(status_code=404, detail="Співробітника не знайдено")
    if worker.id == current_user.id: raise HTTPException(status_code=400, detail="Не можна видалити самого себе")

    if worker.system_role in ["super_admin", "director", "shift_supervisor", "sub_admin", "hr"] and current_user.system_role != "super_admin":
        raise HTTPException(status_code=403, detail="Відмова: Бригадирам заборонено видаляти керівництво!")
    if worker.system_role == "super_admin" and worker.id == 1:
        raise HTTPException(status_code=403, detail="Неможливо видалити найпершого Творця!")

    try:
        await db.execute(delete(Attendance).where(Attendance.worker_id == worker.id))
        await db.execute(delete(WorkLog).where(WorkLog.worker_id == worker.id))
        await db.execute(delete(PrintLog).where(PrintLog.worker_id == worker.id))
        await db.execute(delete(Shift).where(Shift.foreman_id == worker.id))
        await db.delete(worker)
        await db.commit()
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=500, detail="Помилка при видаленні співробітника.")

async def get_logs_dataframe(db: AsyncSession) -> pd.DataFrame:
    res = await db.execute(select(PrintLog, Worker).outerjoin(Worker, PrintLog.worker_id == Worker.id))
    data = []
    for log, worker in res.all():
        local_time = ""
        if log.timestamp:
            dt = log.timestamp.replace(tzinfo=ZoneInfo("UTC")) if not log.timestamp.tzinfo else log.timestamp
            local_time = dt.astimezone(KYIV_TZ).strftime("%Y-%m-%d %H:%M:%S")
        data.append({
            "ID Операції": log.id, "Код співробітника": worker.unique_code if worker else "???",
            "Співробітник": worker.full_name if worker else "Видалений/Невідомий",
            "Час": local_time, "Роль": ROLE_TRANSLATIONS.get(log.role, log.role), "Кількість етикеток": log.amount
        })
    return pd.DataFrame(data)

async def get_workers_dataframe(db: AsyncSession) -> pd.DataFrame:
    res = await db.execute(select(Worker))
    data = [{
        "Унікальний код": w.unique_code, "ПІБ": w.full_name, "Email": w.email, "Телефон": w.phone,
        "Роль в системі": ROLE_TRANSLATIONS.get(w.system_role, w.system_role),
        "Спеціалізація": ROLE_TRANSLATIONS.get(w.specialization, w.specialization) if w.specialization else "-"
    } for w in res.scalars().all()]
    return pd.DataFrame(data)

async def get_stats_dataframe(db: AsyncSession) -> pd.DataFrame:
    res = await db.execute(select(PrintLog, Worker).outerjoin(Worker, PrintLog.worker_id == Worker.id))
    raw_data = [{"worker": worker.full_name if worker else "Невідомий", "role": ROLE_TRANSLATIONS.get(log.role, log.role), "amount": log.amount} for log, worker in res.all()]
    df = pd.DataFrame(raw_data)
    if df.empty: return pd.DataFrame(columns=['Співробітник', 'Роль', 'Всього надруковано (шт)'])
    stats = df.groupby(['worker', 'role'])['amount'].sum().reset_index()
    stats.columns = ['Співробітник', 'Роль', 'Всього надруковано (шт)']
    return stats

async def get_daily_shift_data(db: AsyncSession, target_date: date) -> tuple[list, list]:
    s_res = await db.execute(select(Shift).where(Shift.date == target_date, Shift.status.in_(['closed', 'exported'])))
    shifts = s_res.scalars().all()
    if not shifts: raise HTTPException(status_code=404, detail="Закритих змін за цю дату не знайдено")

    shift_ids = [s.id for s in shifts]
    a_res = await db.execute(select(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).where(Attendance.shift_id.in_(shift_ids)))
    attendances = a_res.all()
    # as_aware/EPOCH замість datetime.min: наївна межа поруч з timestamptz
    # валила sorted() з TypeError, щойно в однієї зі змін не було submitted_at.
    shift_time_map = {s.id: as_aware(s.submitted_at) for s in shifts}

    worker_attendances = {}
    for att, worker in attendances:
        if worker.id not in worker_attendances:
            worker_attendances[worker.id] = {"Працівник": worker.full_name, "Спеціалізація": worker.specialization or worker.system_role, "records": []}
        worker_attendances[worker.id]["records"].append({
            "is_present": att.is_present, "hours": att.hours, "minutes": getattr(att, "minutes", 0),
            "absence_reason": getattr(att, "absence_reason", None), "submitted_at": shift_time_map.get(att.shift_id, EPOCH)
        })

    consolidated_att = {}
    for wid, w_data in worker_attendances.items():
        records = sorted(w_data["records"], key=lambda x: x["submitted_at"], reverse=True)
        latest = records[0]
        if latest["is_present"]:
            present_records = [r for r in records if r["is_present"]]
            min_r = min(present_records, key=lambda x: (x["hours"], x["minutes"])) if present_records else latest
            consolidated_att[wid] = {**w_data, "is_present": True, "hours": min_r["hours"], "minutes": min_r["minutes"], "absence_reason": latest["absence_reason"]}
        else:
            consolidated_att[wid] = {**w_data, "is_present": False, "hours": 0, "minutes": 0, "absence_reason": latest["absence_reason"]}

    # outerjoin, а не join: order_id у WorkLog завжди порожній (бригадирська панель
    # його не заповнює), тому внутрішнє з'єднання відкидало ВЕСЬ виробіток —
    # лист «Виробіток» у звітах виходив порожнім. За відсутності замовлення
    # підписуємо рядок назвою батареї, яку бригадир фактично обрав.
    w_res = await db.execute(
        select(WorkLog, Worker, ProductionOrder)
        .join(Worker, WorkLog.worker_id == Worker.id)
        .outerjoin(ProductionOrder, WorkLog.order_id == ProductionOrder.id)
        .where(WorkLog.shift_id.in_(shift_ids))
    )
    consolidated_logs = {}
    for log, worker, order in w_res.all():
        label = order.order_number if order else (getattr(log, "battery_name", None) or "Без замовлення")
        task_name = log.task_type.value if hasattr(log.task_type, "value") else log.task_type
        key = (worker.id, label, task_name)
        if key not in consolidated_logs:
            consolidated_logs[key] = {"Працівник": worker.full_name, "Замовлення": label, "Тип роботи": task_name, "Кількість (шт)": log.amount}
        else:
            consolidated_logs[key]["Кількість (шт)"] += log.amount

    att_data = []
    reason_map = {'sick': 'Лікарняний', 'vacation': 'Відпустка', 'personal': 'Відгул', 'truancy': 'Прогул'}
    for wid, data in consolidated_att.items():
        att_data.append({
            "Працівник": data["Працівник"], "Спеціалізація": ROLE_TRANSLATIONS.get(data["Спеціалізація"], data["Спеціалізація"]),
            "Явка": "Так" if data["is_present"] else reason_map.get(data["absence_reason"], "Прогул"),
            "Відпрацьовані години": (f"{data['hours']} год" + (f" {data['minutes']} хв" if data['minutes'] > 0 else "")) if data["is_present"] else "-",
        })

    return att_data, list(consolidated_logs.values())