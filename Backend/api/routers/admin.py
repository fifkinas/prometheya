import io
import pandas as pd
from zoneinfo import ZoneInfo
from datetime import datetime, date

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, or_
from pydantic import BaseModel

from core import crud
from database.config import get_db
from database.models import Worker, PrintLog, Shift, Attendance, WorkLog, ProductionOrder
from core.security import RequirePermission, Permission
from services.excel_service import KYIV_TZ, create_excel_response

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

class SpecUpdate(BaseModel):
    specialization: str

# ==========================================
# 1. ЛИДЕРБОРД ТА УПРАВЛІННЯ ПРАЦІВНИКАМИ
# ==========================================
@router.get("/leaderboard")
def get_leaderboard(db: Session = Depends(get_db)):
    try:
        # 🔥 ФІКС 1: Пастка SQL NULL. Беремо всіх не-адмінів ТА тих, кого додали через DBeaver (NULL)
        workers = db.query(Worker).filter(
            or_(
                Worker.system_role.notin_(["sub_admin", "super_admin"]),
                Worker.system_role.is_(None)
            )
        ).all()

        today_start = datetime.combine(datetime.now().date(), datetime.min.time())

        # 🔥 ФІКС 2: Рахуємо тільки сьогоднішні наклейки (і захищаємо від падіння, якщо колонки нема)
        if hasattr(PrintLog, 'timestamp'):
            today_logs = db.query(
                PrintLog.worker_id,
                func.sum(PrintLog.amount).label('total')
            ).filter(
                PrintLog.timestamp >= today_start
            ).group_by(PrintLog.worker_id).all()
        else:
            today_logs = [] # Якщо забув додати timestamp в models.py, покаже 0, але НЕ ВПАДЕ

        logs_dict = {log.worker_id: log.total for log in today_logs}

        leaderboard = []
        for w in workers:
            leaderboard.append({
                "id": w.id,
                "unique_code": w.unique_code,
                "full_name": w.full_name,
                "specialization": w.specialization or "",
                "today_total": logs_dict.get(w.id, 0)
            })

        # Сортуємо за алфавітом
        leaderboard.sort(key=lambda x: x["full_name"])

        return {"status": "success", "data": leaderboard}

    except Exception as e:
        import traceback
        traceback.print_exc() # Виведе точну помилку в консоль докера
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


@router.get("/export/daily_shift")
async def export_daily_shift(
        target_date: date,
        db: Session = Depends(get_db),
        # Пускает только тех, у кого есть право скачивать Excel (Владельцы/Админы)
        current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))
):
    # 1. Шукаємо ТІЛЬКИ ЗАКРИТІ зміни за обраний день
    shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == 'closed').all()
    if not shifts:
        raise HTTPException(status_code=404, detail="Закритих змін за цю дату не знайдено")

    shift_ids = [s.id for s in shifts]

    # 2. Формуємо консолідовані дані по явці (щоб не було дублів, якщо людину відмітили 2 бригадири)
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
            # Злиття (беремо максимум годин і пріоритет присутності)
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

    # 3. Формуємо дані по виробітку (фінанси поки що вимкнуті для простоти, тільки кількість)
    work_logs = db.query(WorkLog, Worker, ProductionOrder).join(Worker, WorkLog.worker_id == Worker.id).join(ProductionOrder, WorkLog.order_id == ProductionOrder.id).filter(WorkLog.shift_id.in_(shift_ids)).all()

    log_data = []
    for log, worker, order in work_logs:
        task_name = log.task_type.value if hasattr(log.task_type, "value") else log.task_type
        log_data.append({
            "Працівник": worker.full_name,
            "Замовлення": order.order_number,
            "Тип роботи": task_name,
            "Кількість (шт)": log.amount
        })

    # 4. Збираємо красивий Excel у стилі Senior-розробки[cite: 1]
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        df_att = pd.DataFrame(att_data if att_data else [{"Info": "Немає даних"}])
        df_log = pd.DataFrame(log_data if log_data else [{"Info": "Немає даних"}])

        df_att.to_excel(writer, sheet_name="Явка", index=False)
        df_log.to_excel(writer, sheet_name="Виробіток", index=False)

        workbook = writer.book
        worksheet_att = writer.sheets['Явка']
        worksheet_log = writer.sheets['Виробіток']

        # Створюємо стилі
        header_format = workbook.add_format({'bold': True, 'align': 'center', 'valign': 'vcenter', 'fg_color': '#FFC000', 'border': 1})
        cell_center = workbook.add_format({'align': 'center', 'valign': 'vcenter', 'border': 1})
        cell_left = workbook.add_format({'align': 'left', 'valign': 'vcenter', 'border': 1})
        format_yes = workbook.add_format({'bg_color': '#D4EDDA', 'border': 1, 'align': 'center', 'valign': 'vcenter'})
        format_no = workbook.add_format({'bg_color': '#F8D7DA', 'border': 1, 'align': 'center', 'valign': 'vcenter'})

        # Застосування до аркуша "Явка"
        for col_num, value in enumerate(df_att.columns.values):
            worksheet_att.write(0, col_num, value, header_format)

        worksheet_att.set_column('A:A', 35, cell_left)
        worksheet_att.set_column('B:D', 20, cell_center)

        if att_data:
            worksheet_att.conditional_format(f'C2:C{len(att_data)+1}', {'type': 'cell', 'criteria': '==', 'value': '"Так"', 'format': format_yes})
            worksheet_att.conditional_format(f'C2:C{len(att_data)+1}', {'type': 'cell', 'criteria': '==', 'value': '"Ні"', 'format': format_no})

        # Застосування до аркуша "Виробіток"
        for col_num, value in enumerate(df_log.columns.values):
            worksheet_log.write(0, col_num, value, header_format)

        worksheet_log.set_column('A:B', 30, cell_left)
        worksheet_log.set_column('C:D', 18, cell_center)

    output.seek(0)
    headers = {'Content-Disposition': f'attachment; filename="Shift_Report_{target_date}.xlsx"'}

    return StreamingResponse(
        output,
        headers=headers,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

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
        # 🔥 БРОНЕБІЙНЕ ВИДАЛЕННЯ: Вручну зачищаємо всі сліди людини в Базі Даних,
        # щоб обійти блокування від Foreign Key (захист бази даних).
        db.query(Attendance).filter(Attendance.worker_id == worker.id).delete()
        db.query(WorkLog).filter(WorkLog.worker_id == worker.id).delete()
        db.query(PrintLog).filter(PrintLog.worker_id == worker.id).delete()

        # Якщо ця людина була бригадиром, видаляємо і її зміни (чернетки)
        db.query(Shift).filter(Shift.foreman_id == worker.id).delete()

        # Тепер безпечно видаляємо саму людину
        db.delete(worker)
        db.commit()
        return {"status": "success"}

    except Exception as e:
        db.rollback()
        import traceback
        traceback.print_exc() # Виведе точну причину в лог докера, якщо щось піде не так
        raise HTTPException(status_code=500, detail="Помилка БД при видаленні")