import io
import pandas as pd
from zoneinfo import ZoneInfo
from datetime import datetime, date

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, cast, Date

from core import crud
from database.config import get_db
from database.models import Worker, PrintLog, Shift, Attendance, WorkLog, ProductionOrder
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
):
    try:
        today_date = datetime.now().date()

        # 1. Берем всех обычных рабочих (админов в рейтинге не показываем)
        workers = db.query(Worker).filter(Worker.system_role == 'worker').all()

        # 2. Считаем, кто сколько напечатал ИМЕННО СЕГОДНЯ
        today_start = datetime.combine(datetime.now().date(), datetime.min.time())

        # Считаем логи строго от начала сегодняшнего дня
        today_logs = db.query(
            PrintLog.worker_id,
            func.sum(PrintLog.amount).label('total')
        ).filter(
            PrintLog.timestamp >= today_start
        ).group_by(PrintLog.worker_id).all()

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


# --- НОВОЕ: ОТЧЕТ ПО СМЕНЕ БРИГАДИРА (ЯВКА + ВЫРАБОТКА И ФИНАНСЫ) ---
@router.get("/export/daily_shift")
async def export_daily_shift(
        target_date: date,
        db: Session = Depends(get_db),
        # Пускает только тех, у кого есть право скачивать Excel (Владельцы/Админы)
        current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))
):
    # 1. Ищем смены за выбранный день
    shifts = db.query(Shift).filter(Shift.date == target_date).all()
    if not shifts:
        raise HTTPException(status_code=404, detail="Змін за цю дату не знайдено")

    shift_ids = [s.id for s in shifts]

    # 2. Формируем данные по явке
    attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id) \
        .filter(Attendance.shift_id.in_(shift_ids)).all()

    att_data = []
    for att, worker in attendances:
        att_data.append({
            "Працівник": worker.full_name,
            "Роль": worker.system_role,
            "Присутність": "Так" if att.is_present else "Ні"
        })

    # 3. Формируем данные по выработке с разделением финансов
    work_logs = db.query(WorkLog, Worker, ProductionOrder) \
        .join(Worker, WorkLog.worker_id == Worker.id) \
        .join(ProductionOrder, WorkLog.order_id == ProductionOrder.id) \
        .filter(WorkLog.shift_id.in_(shift_ids)).all()

    log_data = []
    for log, worker, order in work_logs:
        # В будущем эти константы можно будет вынести в таблицу ProductionOrder или Settings
        base_unit_price = 150  # Общая стоимость закрытия единицы (₴)
        worker_compensation = 100 # Зарплата за единицу (₴)
        owner_margin = base_unit_price - worker_compensation # Прибыль/Маржа (₴)

        log_data.append({
            "Працівник": worker.full_name,
            "Замовлення": order.order_number,
            "Тип роботи": log.task_type,
            "Кількість (шт)": log.amount,
            "Компенсація робітнику (₴)": log.amount * worker_compensation,
            "Прибуток / Маржа (₴)": log.amount * owner_margin
        })

    # 4. Собираем многостраничный Excel-файл прямо в памяти
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        # Лист 1: Явка
        pd.DataFrame(att_data if att_data else [{"Info": "Немає даних"}]).to_excel(writer, sheet_name="Явка", index=False)
        # Лист 2: Выработка и финансы
        pd.DataFrame(log_data if log_data else [{"Info": "Немає даних"}]).to_excel(writer, sheet_name="Виробіток", index=False)

        # Авто-расширение колонок для красоты
        for sheet in writer.sheets.values():
            sheet.set_column('A:F', 22)

    output.seek(0)

    # 5. Отдаем файл клиенту
    headers = {'Content-Disposition': f'attachment; filename="Shift_Report_{target_date}.xlsx"'}
    return StreamingResponse(
        output,
        headers=headers,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )