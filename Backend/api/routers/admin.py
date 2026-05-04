import pandas as pd
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from core import crud
from database.config import get_db
from core.security import RequirePermission, Permission
from services.excel_service import KYIV_TZ, create_excel_response

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))]
)

# --- ТАБЛИЦА ЛОГОВ ---
@router.get("/export/logs")
async def export_logs(db: Session = Depends(get_db)):

    logs_query = crud.get_logs_for_export(db)

    data = []
    for log, worker in logs_query:
        local_time = ""

        if log.timestamp:
            dt = log.timestamp.replace(tzinfo=ZoneInfo("UTC")) if not log.timestamp.tzinfo else log.timestamp
            local_time = dt.astimezone(KYIV_TZ).strftime("%Y-%m-%d %H:%M:%S")

        data.append({
            "ID Операции": log.id,
            "Код сотрудника": worker.unique_code if worker else "???",
            "Сотрудник": worker.full_name if worker else "Удален/Неизвестен",
            "Email": worker.email if worker else "-",
            "Телефон": worker.phone if worker else "-",
            "Время": local_time,
            "Роль": log.role,
            "Количество этикеток": log.amount
        })

    df = pd.DataFrame(data)
    return await create_excel_response(df, "factory_logs")


# --- ТАБЛИЦА ВСЕХ ЗАРЕГИСТРИРОВАННЫХ СОТРУДНИКОВ ---
@router.get("/export/workers")
async def export_workers(db: Session = Depends(get_db)):

    workers = crud.get_workers_for_export(db)

    data = []
    for w in workers:
        data.append({
            "Уникальный код": w.unique_code,
            "ФИО": w.full_name,
            "Email": w.email,
            "Телефон": w.phone,
            "Роль в системе": w.system_role
        })

    df = pd.DataFrame(data)
    return await create_excel_response(df, "all_staff")


# --- ТАБЛИЦА СТАТИСТИКИ ---
@router.get("/export/stats")
async def export_stats(db: Session = Depends(get_db)):

    logs = crud.get_logs_for_export(db)

    raw_data = []
    for log, worker in logs:
        raw_data.append({
            "worker": worker.full_name if worker else "Неизвестен",
            "role": log.role,
            "amount": log.amount
        })

    df = pd.DataFrame(raw_data)

    if df.empty:
        stats = pd.DataFrame(columns=['Сотрудник', 'Роль', 'Всего напечатано (шт)'])
    else:
        stats = df.groupby(['worker', 'role'])['amount'].sum().reset_index()
        stats.columns = ['Сотрудник', 'Роль', 'Всего напечатано (шт)']

    return await create_excel_response(stats, "factory_stats")