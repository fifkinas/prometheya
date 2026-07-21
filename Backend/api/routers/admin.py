import io
import traceback
import pandas as pd
from datetime import datetime, date
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, or_
from pydantic import BaseModel

from core import crud
from database.config import get_db
from database.models import Worker, PrintLog, Shift, Attendance, WorkLog, ProductionOrder
from core.security import RequirePermission, Permission
from services.excel_service import KYIV_TZ, create_excel_response, generate_shift_report_buffer

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

class SpecUpdate(BaseModel):
    specialization: str

# ==========================================
# 1. ЛІДЕРБОРД ТА УПРАВЛІННЯ ПРАЦІВНИКАМИ
# ==========================================

@router.get("/leaderboard")
def get_leaderboard(db: Session = Depends(get_db)):
    try:
        # Беремо всіх не-адмінів ТА тих, кого додали через БД (де роль = NULL)
        workers = db.query(Worker).filter(
            or_(
                Worker.system_role.notin_(["sub_admin", "super_admin"]),
                Worker.system_role.is_(None)
            )
        ).all()

        today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

        # Рахуємо тільки сьогоднішні наклейки з безпечною перевіркою колонки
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
                "specialization": w.specialization or "",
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

    worker.specialization = data.specialization if data.specialization else None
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

    try:
        # Бронебійне видалення: вручну зачищаємо всі сліди людини в БД
        db.query(Attendance).filter(Attendance.worker_id == worker.id).delete()
        db.query(WorkLog).filter(WorkLog.worker_id == worker.id).delete()
        db.query(PrintLog).filter(PrintLog.worker_id == worker.id).delete()

        # Якщо ця людина була бригадиром, видаляємо її зміни
        db.query(Shift).filter(Shift.foreman_id == worker.id).delete()

        # Безпечне видалення самого співробітника
        db.delete(worker)
        db.commit()
        return {"status": "success"}

    except Exception as e:
        db.rollback()
        traceback.print_exc()
        raise HTTPException(status_code=500, detail="Помилка при видаленні співробітника. Деталі в логах сервера.")

# ==========================================
# 2. ЕКСПОРТ В EXCEL (ДЛЯ ЗАВАНТАЖЕННЯ ЗВІТІВ)
# ==========================================

@router.get("/export/logs")
async def export_logs(
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))
):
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
            "Роль": log.role,
            "Кількість етикеток": log.amount
        })

    df = pd.DataFrame(data)
    return await create_excel_response(df, "factory_logs")


@router.get("/export/workers")
async def export_workers(
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))
):
    workers = crud.get_workers_for_export(db)
    data = [
        {
            "Унікальний код": w.unique_code,
            "ПІБ": w.full_name,
            "Email": w.email,
            "Телефон": w.phone,
            "Роль в системі": w.system_role
        }
        for w in workers
    ]

    df = pd.DataFrame(data)
    return await create_excel_response(df, "all_staff")


@router.get("/export/stats")
async def export_stats(
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))
):
    logs = crud.get_logs_for_export(db)
    raw_data = [
        {
            "worker": worker.full_name if worker else "Невідомий",
            "role": log.role,
            "amount": log.amount
        }
        for log, worker in logs
    ]

    df = pd.DataFrame(raw_data)

    if df.empty:
        stats = pd.DataFrame(columns=['Співробітник', 'Роль', 'Всього надруковано (шт)'])
    else:
        stats = df.groupby(['worker', 'role'])['amount'].sum().reset_index()
        stats.columns = ['Співробітник', 'Роль', 'Всього надруковано (шт)']

    return await create_excel_response(stats, "factory_stats")


@router.get("/export/daily_shift")
async def export_daily_shift(
        target_date: date,
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))
):
    # 1. Шукаємо тільки закриті зміни за обраний день
    shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == 'closed').all()
    if not shifts:
        raise HTTPException(status_code=404, detail="Закритих змін за цю дату не знайдено")

    shift_ids = [s.id for s in shifts]

    # 2. Формуємо консолідовані дані по явці
    attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()
    consolidated_att = {}

    for att, worker in attendances:
        if worker.id not in consolidated_att:
            consolidated_att[worker.id] = {
                "Працівник": worker.full_name,
                "Спеціалізація": worker.specialization or worker.system_role,
                "is_present": att.is_present,
                "hours": att.hours
            }
        else:
            consolidated_att[worker.id]["is_present"] = consolidated_att[worker.id]["is_present"] or att.is_present
            consolidated_att[worker.id]["hours"] = max(consolidated_att[worker.id]["hours"], att.hours)

    att_data = [
        {
            "Працівник": data["Працівник"],
            "Спеціалізація": data["Спеціалізація"],
            "Присутність": "Так" if data["is_present"] else "Ні",
            "Години": data["hours"] if data["is_present"] else "-"
        }
        for data in consolidated_att.values()
    ]

    # 3. Формуємо дані по виробітку
    work_logs = db.query(WorkLog, Worker, ProductionOrder).join(
        Worker, WorkLog.worker_id == Worker.id
    ).join(
        ProductionOrder, WorkLog.order_id == ProductionOrder.id
    ).filter(WorkLog.shift_id.in_(shift_ids)).all()

    log_data = [
        {
            "Працівник": worker.full_name,
            "Замовлення": order.order_number,
            "Тип роботи": log.task_type.value if hasattr(log.task_type, "value") else log.task_type,
            "Кількість (шт)": log.amount
        }
        for log, worker, order in work_logs
    ]

    # 4. Формуємо Excel файл використовуючи єдиний сервіс
    output = generate_shift_report_buffer(att_data, log_data)
    headers = {'Content-Disposition': f'attachment; filename="Shift_Report_{target_date}.xlsx"'}

    return StreamingResponse(
        output,
        headers=headers,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )