import io
import traceback
import pandas as pd
from datetime import datetime, date
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func
from pydantic import BaseModel

from core import crud
from database.config import get_db
from database.models import Worker, PrintLog, Shift, Attendance, WorkLog, ProductionOrder, AdminActionLog
from core.security import RequirePermission, Permission
from core.schemas import ROLE_TRANSLATIONS
from services.excel_service import KYIV_TZ, create_excel_response, generate_shift_report_buffer
import asyncio

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

class SpecUpdate(BaseModel):
    unique_code: str | None = None
    specialization: str | None = None
    hourly_rate: float = 0.0
    rate_solder: float = 0.0
    rate_weld: float = 0.0
    rate_assemble: float = 0.0
    is_hidden: bool = False

@router.get("/leaderboard")
def get_leaderboard(db: Session = Depends(get_db)):
    try:
        workers = db.query(Worker).all()
        today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

        if hasattr(PrintLog, 'timestamp'):
            today_logs = db.query(
                PrintLog.worker_id,
                func.sum(PrintLog.amount).label('total')
            ).filter(
                PrintLog.timestamp >= today_start
            ).group_by(PrintLog.worker_id).all()
        else:
            today_logs = []

        logs_dict = {log.worker_id: log.total for log in today_logs}

        leaderboard = [
            {
                "id": w.id,
                "unique_code": w.unique_code,
                "full_name": w.full_name,
                "specialization": w.specialization if w.specialization else "",
                "system_role": w.system_role,
                "is_hidden": getattr(w, "is_hidden", False),
                "hourly_rate": getattr(w, "hourly_rate", 0),
                "rate_solder": getattr(w, "rate_solder", 0),
                "rate_weld": getattr(w, "rate_weld", 0),
                "rate_assemble": getattr(w, "rate_assemble", 0),
                "today_total": logs_dict.get(w.id, 0)
            }
            for w in workers
        ]

        leaderboard.sort(key=lambda x: x["full_name"])
        return {"status": "success", "data": leaderboard}

    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@router.put("/worker/{worker_id}/specialization")
def update_worker_specialization(
        worker_id: int,
        data: SpecUpdate,
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS))
):
    worker = db.query(Worker).filter(Worker.id == worker_id).first()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    old_spec = worker.specialization
    new_spec = data.specialization if data.specialization else None

    changes = []

    # Трекаємо зміну посади
    if old_spec != new_spec:
        changes.append(f"посаду з '{old_spec or 'Без посади'}' на '{new_spec or 'Без посади'}'")

    worker.specialization = new_spec

    # Трекаємо дії Директора (ID, гроші, стелс)
    if current_user.system_role == "super_admin":
        if data.unique_code and data.unique_code != worker.unique_code:
            conflict = db.query(Worker).filter(Worker.unique_code == data.unique_code).first()
            if conflict:
                raise HTTPException(status_code=400, detail=f"ID {data.unique_code} вже зайнятий!")
            changes.append(f"ID-код з '{worker.unique_code}' на '{data.unique_code}'")
            worker.unique_code = data.unique_code

        if worker.hourly_rate != data.hourly_rate or worker.rate_solder != data.rate_solder:
            changes.append("фінансові ставки")

        worker.hourly_rate = data.hourly_rate
        worker.rate_solder = data.rate_solder
        worker.rate_weld = data.rate_weld
        worker.rate_assemble = data.rate_assemble

        if worker.is_hidden != data.is_hidden:
            status_hidden = "Увімкнено" if data.is_hidden else "Вимкнено"
            changes.append(f"стелс-режим ({status_hidden})")

        worker.is_hidden = data.is_hidden

    # 🔥 ЗАПИСУЄМО В ЖУРНАЛ АУДИТУ
    if changes:
        desc = f"Змінено профіль '{worker.full_name}': " + ", ".join(changes)
        db.add(AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Профіль",
            description=desc
        ))

    db.commit()
    return {"status": "success"}

@router.delete("/worker/{worker_id}")
def delete_worker(
        worker_id: int,
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.DELETE_WORKERS))
):
    worker = db.query(Worker).filter(Worker.id == worker_id).first()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    if worker.id == current_user.id:
        raise HTTPException(status_code=400, detail="Не можна видалити самого себе")

    # 🔥 ЗАЛІЗОБЕТОННИЙ ЗАХИСТ: Бригадир не може видаляти КЕРІВНИЦТВО
    management_roles = ["super_admin", "director", "shift_supervisor", "sub_admin", "hr"]
    if worker.system_role in management_roles and current_user.system_role != "super_admin":
        raise HTTPException(
            status_code=403,
            detail="Відмова: Бригадирам заборонено видаляти керівництво! Це можна зробити лише з панелі Директора."
        )

    # 🔥 Захист найпершого творця системи
    if worker.system_role == "super_admin" and worker.id == 1:
        raise HTTPException(status_code=403, detail="Неможливо видалити найпершого Головного Адміністратора (творця)!")

    try:
        # Видаляємо всі зв'язки працівника перед його видаленням
        db.query(Attendance).filter(Attendance.worker_id == worker.id).delete()
        db.query(WorkLog).filter(WorkLog.worker_id == worker.id).delete()
        db.query(PrintLog).filter(PrintLog.worker_id == worker.id).delete()
        db.query(Shift).filter(Shift.foreman_id == worker.id).delete()

        db.delete(worker)
        db.commit()
        return {"status": "success"}

    except Exception as e:
        db.rollback()
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail="Помилка при видаленні співробітника.")

@router.get("/export/logs")
async def export_logs(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))):
    logs_query = crud.get_logs_for_export(db)
    data = []

    for log, worker in logs_query:
        local_time = ""
        if log.timestamp:
            dt = log.timestamp.replace(tzinfo=ZoneInfo("UTC")) if not log.timestamp.tzinfo else log.timestamp
            local_time = dt.astimezone(KYIV_TZ).strftime("%Y-%m-%d %H:%M:%S")

        data.append({
            "ID Операції": log.id,
            "Код співробітника": worker.unique_code if worker else "???",
            "Співробітник": worker.full_name if worker else "Видалений/Невідомий",
            "Email": worker.email if worker else "-",
            "Телефон": worker.phone if worker else "-",
            "Час": local_time,
            "Роль": ROLE_TRANSLATIONS.get(log.role, log.role),
            "Кількість етикеток": log.amount
        })

    df = pd.DataFrame(data)
    return await create_excel_response(df, "factory_logs")

@router.get("/export/workers")
async def export_workers(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))):
    workers = crud.get_workers_for_export(db)
    data = [
        {
            "Унікальний код": w.unique_code,
            "ПІБ": w.full_name,
            "Email": w.email,
            "Телефон": w.phone,
            "Роль в системі": ROLE_TRANSLATIONS.get(w.system_role, w.system_role),
            "Спеціалізація": ROLE_TRANSLATIONS.get(w.specialization, w.specialization) if w.specialization else "-"
        }
        for w in workers
    ]

    df = pd.DataFrame(data)
    return await create_excel_response(df, "all_staff")

@router.get("/export/stats")
async def export_stats(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))):
    logs = crud.get_logs_for_export(db)
    raw_data = [{"worker": worker.full_name if worker else "Невідомий", "role": ROLE_TRANSLATIONS.get(log.role, log.role), "amount": log.amount} for log, worker in logs]

    df = pd.DataFrame(raw_data)
    if df.empty:
        stats = pd.DataFrame(columns=['Співробітник', 'Роль', 'Всього надруковано (шт)'])
    else:
        stats = df.groupby(['worker', 'role'])['amount'].sum().reset_index()
        stats.columns = ['Співробітник', 'Роль', 'Всього надруковано (шт)']

    return await create_excel_response(stats, "factory_stats")

@router.get("/export/daily_shift")
async def export_daily_shift(target_date: date, db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))):
    shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status.in_(['closed', 'exported'])).all()
    if not shifts: raise HTTPException(status_code=404, detail="Закритих змін за цю дату не знайдено")

    shift_ids = [s.id for s in shifts]
    attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()
    shift_time_map = {s.id: s.submitted_at or datetime.min for s in shifts}

    worker_attendances = {}
    for att, worker in attendances:
        if worker.id not in worker_attendances:
            worker_attendances[worker.id] = {
                "Працівник": worker.full_name,
                "Спеціалізація": worker.specialization or worker.system_role,
                "worker_obj": worker,
                "records": []
            }
        worker_attendances[worker.id]["records"].append({
            "is_present": att.is_present,
            "hours": att.hours,
            "minutes": getattr(att, "minutes", 0),
            "absence_reason": getattr(att, "absence_reason", None), # 🔥 ЗАХОПЛЮЄМО ПРИЧИНУ ВІДСУТНОСТІ
            "submitted_at": shift_time_map.get(att.shift_id, datetime.min)
        })

    consolidated_att = {}
    for wid, w_data in worker_attendances.items():
        records = w_data["records"]
        records.sort(key=lambda x: x["submitted_at"], reverse=True)
        latest_record = records[0]
        final_is_present = latest_record["is_present"]
        final_absence_reason = latest_record.get("absence_reason") # 🔥 Отримуємо фінальну причину

        if final_is_present:
            present_records = [r for r in records if r["is_present"]]
            if present_records:
                min_record = min(present_records, key=lambda x: (x["hours"], x["minutes"]))
                final_hours = min_record["hours"]
                final_minutes = min_record["minutes"]
            else:
                final_hours = 0; final_minutes = 0
        else:
            final_hours = 0; final_minutes = 0

        consolidated_att[wid] = {
            "Працівник": w_data["Працівник"],
            "Спеціалізація": w_data["Спеціалізація"],
            "worker_obj": w_data["worker_obj"],
            "is_present": final_is_present,
            "hours": final_hours,
            "minutes": final_minutes,
            "absence_reason": final_absence_reason # 🔥 Записуємо її
        }

    work_logs = db.query(WorkLog, Worker, ProductionOrder).join(Worker, WorkLog.worker_id == Worker.id).join(ProductionOrder, WorkLog.order_id == ProductionOrder.id).filter(WorkLog.shift_id.in_(shift_ids)).all()

    consolidated_logs = {}
    for log, worker, order in work_logs:
        task_name = log.task_type.value if hasattr(log.task_type, "value") else log.task_type
        key = (worker.id, order.id, task_name)
        if key not in consolidated_logs:
            consolidated_logs[key] = {"Працівник": worker.full_name, "Замовлення": order.order_number, "Тип роботи": task_name, "Кількість (шт)": log.amount}
        else:
            consolidated_logs[key]["Кількість (шт)"] += log.amount

    log_data = list(consolidated_logs.values())

    att_data = []
    reason_map = {'sick': 'Лікарняний', 'vacation': 'Відпустка', 'personal': 'Відгул / За свій рахунок', 'truancy': 'Прогул'}

    for wid, data in consolidated_att.items():
        if data["is_present"]:
            presence_status = "Так"
        else:
            db_reason = data.get("absence_reason")
            presence_status = reason_map.get(db_reason, "Прогул")

        att_data.append({
            "Працівник": data["Працівник"],
            "Спеціалізація": ROLE_TRANSLATIONS.get(data["Спеціалізація"], data["Спеціалізація"]),
            "Явка": presence_status, # 🔥 ТУТ ТЕПЕР ТЕКСТ (Лікарняний, Відпустка і тд)
            "Відпрацьовані години": (f"{data['hours']} год" + (f" {data['minutes']} хв" if data['minutes'] > 0 else "")) if data["is_present"] else "-",
        })

    output_buffer = await asyncio.to_thread(generate_shift_report_buffer, att_data, log_data, target_date)
    output_buffer.seek(0)

    headers = {'Content-Disposition': f'attachment; filename="Звіт_виробництва_{target_date}.xlsx"'}
    return StreamingResponse(
        output_buffer,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers=headers
    )