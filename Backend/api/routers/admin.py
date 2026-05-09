import pandas as pd
from zoneinfo import ZoneInfo
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func, cast, Date

from core import crud
from database.config import get_db
from database.models import Worker, PrintLog
from core.security import RequirePermission, Permission
from services.excel_service import KYIV_TZ, create_excel_response

# Убираем глобальную зависимость, чтобы вешать права на каждый эндпоинт точечно
router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


# ==========================================
# 1. ЛИДЕРБОРД (ДЛЯ КАБИНЕТА АДМИНА НА ТЕЛЕФОНЕ)
# ==========================================
@router.get("/leaderboard")
def get_leaderboard(
        db: Session = Depends(get_db),
        # ОХРАННИК: Пускает только тех, у кого есть право смотреть все логи
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    try:
        today_date = datetime.now().date()

        # 1. Берем всех обычных рабочих (админов в рейтинге не показываем)
        workers = db.query(Worker).filter(Worker.system_role == 'worker').all()

        # 2. Считаем, кто сколько напечатал ИМЕННО СЕГОДНЯ
        today_logs = db.query(
            PrintLog.worker_id,
            func.sum(PrintLog.amount).label('total')
        ).filter(
            cast(PrintLog.timestamp, Date) == today_date
            # Убрана фильтрация по status, так как колонки нет в БД
        ).group_by(
            PrintLog.worker_id
        ).all()

        # Превращаем в удобный словарь: {worker_id: 150_наклеек}
        logs_dict = {log.worker_id: log.total for log in today_logs}

        leaderboard = []
        for w in workers:
            leaderboard.append({
                "unique_code": w.unique_code,
                "full_name": w.full_name,
                "today_total": logs_dict.get(w.id, 0) # Если не печатал, будет 0
            })

        # 3. Сортируем от лучших к худшим (кто больше напечатал, тот выше)
        leaderboard.sort(key=lambda x: x["today_total"], reverse=True)

        return {"status": "success", "data": leaderboard}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================
# 2. ЭКСПОРТ В EXCEL (ДЛЯ СКАЧИВАНИЯ ОТЧЕТОВ)
# ==========================================

# --- ТАБЛИЦА ЛОГОВ ---
@router.get("/export/logs")
async def export_logs(
        db: Session = Depends(get_db),
        # ОХРАННИК: Пускает только тех, у кого есть право скачивать Excel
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
async def export_workers(
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))
):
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
async def export_stats(
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))
):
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