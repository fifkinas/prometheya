from fastapi import APIRouter, Depends, Query, HTTPException, BackgroundTasks
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
import io
import xlsxwriter.utility
import asyncio

from database.config import get_db
from core.security import RequirePermission, Permission
from core.schemas import ROLE_TRANSLATIONS
from database.models import Worker, Shift, PrintLog, Attendance, AttendanceAudit, WorkLog, ProductionOrder
from services.broadcast_service import play_factory_announcement, send_telegram_broadcast
from pydantic import BaseModel
from database.models import AdminActionLog

class BroadcastRequest(BaseModel):
    text: str
    target: str

class DirectorAttendanceUpdate(BaseModel):
    is_present: bool
    hours: int
    minutes: int
    absence_reason: str = None

router = APIRouter(prefix="/api/v1/director", tags=["director"])
KYIV_TZ = ZoneInfo("Europe/Kyiv")

ROLE_PRIORITY = {
    'Директор': 1, 'Керівник': 2, 'Керівник зміни': 3, 'Бригадир': 4,
    'Груп лідер': 5, 'Продукт інженер': 6, 'Індастріал інженер': 7,
    'Старший пайщик': 8, 'Старший сварщик': 9, 'Пайщик': 10,
    'Сварщик': 11, 'Оператор позиції комплектування': 12, 'Препаратор': 13,
    'Фідер': 14, 'Упаковщик': 15, 'Різноробочий': 16, 'Стажер': 17, 'Студент': 18
}

def _to_kyiv_time(dt: datetime) -> datetime:
    if not dt: return None
    return dt.astimezone(KYIV_TZ) if dt.tzinfo else dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)

@router.get("/shifts/live")
def get_live_shifts_status(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    target_date = datetime.now(KYIV_TZ).date()

    admins = db.query(Worker).filter(
        Worker.system_role.in_(["sub_admin", "super_admin", "shift_supervisor"]),
        Worker.is_hidden == False
    ).all()

    shifts = db.query(Shift).filter(Shift.date == target_date).all()
    shift_map = {s.foreman_id: s for s in shifts}

    result = []
    for admin in admins:
        s = shift_map.get(admin.id)
        status = s.status if s else "not_started"
        time_str = "-"
        submitted_time = getattr(s, 'submitted_at', None) if s else None
        if submitted_time:
            local_time = _to_kyiv_time(submitted_time)
            time_str = local_time.strftime("%H:%M")

        result.append({"foreman_id": admin.id, "foreman_name": admin.full_name, "shift_id": s.id if s else None, "status": status, "submitted_at": time_str})
    result.sort(key=lambda x: x["foreman_name"])
    return {"status": "success", "data": result}

@router.get("/analytics/prints")
def get_print_analytics(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    now = datetime.now(KYIV_TZ)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days_3_start = today_start - timedelta(days=3)
    days_7_start = today_start - timedelta(days=7)

    logs = db.query(PrintLog).filter(PrintLog.timestamp >= days_7_start).all()
    workers = {w.id: w.full_name for w in db.query(Worker.id, Worker.full_name).all()}
    stats_global = {"today": 0, "last_3_days": 0, "last_7_days": 0}
    matrix = {}
    worker_totals = {}

    for log in logs:
        if not getattr(log, 'timestamp', None): continue
        log_time = _to_kyiv_time(log.timestamp)
        target_name = workers.get(log.worker_id, "Невідомо")
        author_name = workers.get(log.printed_by_id, target_name)

        stats_global["last_7_days"] += log.amount
        if log_time >= days_3_start: stats_global["last_3_days"] += log.amount
        if log_time >= today_start:
            stats_global["today"] += log.amount
            if target_name not in worker_totals: worker_totals[target_name] = {"total": 0, "roles": {}}
            worker_totals[target_name]["total"] += log.amount
            worker_totals[target_name]["roles"][log.role] = worker_totals[target_name]["roles"].get(log.role, 0) + log.amount

            if author_name not in matrix: matrix[author_name] = {}
            matrix[author_name][target_name] = matrix[author_name].get(target_name, 0) + log.amount

    matrix_list = []
    for author, targets in matrix.items():
        targets_list = [{"target": t, "amount": a} for t, a in targets.items()]
        targets_list.sort(key=lambda x: x["amount"], reverse=True)
        matrix_list.append({"author": author, "printed_for": targets_list, "total_by_author": sum(targets.values())})

    matrix_list.sort(key=lambda x: x["total_by_author"], reverse=True)
    return {"status": "success", "global_trends": stats_global, "worker_totals": worker_totals, "print_matrix": matrix_list}

@router.get("/shifts/live-attendance")
def get_live_attendance_board(
        target_date_str: str = Query(None, alias="date"),
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    if target_date_str: target_date = datetime.strptime(target_date_str, "%Y-%m-%d").date()
    else: target_date = datetime.now(KYIV_TZ).date()

    closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status.in_(['closed', 'exported'])).all()
    if not closed_shifts: return {"status": "success", "is_empty": True, "data": []}

    shift_ids = [s.id for s in closed_shifts]
    shift_map = {s.id: s for s in closed_shifts}
    foremen_dict = {f.id: f.full_name for f in db.query(Worker).filter(Worker.system_role == "sub_admin").all()}
    attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()

    worker_data = {}
    now = datetime.now(KYIV_TZ)
    is_today = (target_date == now.date())
    shift_start = now.replace(hour=8, minute=45, second=0, microsecond=0)

    for att, worker in attendances:
        shift = shift_map.get(att.shift_id)
        if not shift: continue

        if worker.id not in worker_data:
            spec_ua = ROLE_TRANSLATIONS.get(worker.specialization, worker.specialization) if worker.specialization else "Різноробочий"
            worker_data[worker.id] = {
                "worker_name": worker.full_name,
                "specialization": spec_ua,
                "marks": [],
                "has_conflict": False,
                "_priority": ROLE_PRIORITY.get(spec_ua, 99)
            }

        foreman_name = foremen_dict.get(shift.foreman_id, "Невідомий бригадир")
        submitted_timestamp = shift.submitted_at.timestamp() if shift.submitted_at else 0

        live_hours = att.hours
        live_minutes = getattr(att, "minutes", 0)

        if is_today and att.is_present:
            if now < shift_start:
                live_hours, live_minutes = 0, 0
            else:
                elapsed_seconds = (now - shift_start).total_seconds()
                elapsed_h = int(elapsed_seconds // 3600)
                if att.hours > elapsed_h or (att.hours == elapsed_h and live_minutes > 0):
                    live_hours = elapsed_h
                    live_minutes = 0

        worker_data[worker.id]["marks"].append({
            "att_id": att.id,
            "foreman": foreman_name,
            "is_present": att.is_present,
            "hours": att.hours,
            "minutes": getattr(att, "minutes", 0),
            "live_hours": live_hours,
            "live_minutes": live_minutes,
            "absence_reason": getattr(att, "absence_reason", None),
            "submitted_at": submitted_timestamp
        })

    for w_info in worker_data.values():
        w_info["marks"].sort(key=lambda x: x["submitted_at"], reverse=True)
        unique_marks = set()
        for m in w_info["marks"]:
            if m["is_present"]: unique_marks.add((True, m["hours"], m["minutes"]))
            else: unique_marks.add((False, 0, 0))
        if len(unique_marks) > 1: w_info["has_conflict"] = True

    sorted_data = sorted(list(worker_data.values()), key=lambda x: (x["_priority"], x["worker_name"]))
    for item in sorted_data: del item["_priority"]

    return {"status": "success", "is_empty": False, "data": sorted_data}


# 🔥 BIGTECH: Синхронна генерація Excel винесена в окрему функцію!
def _generate_salary_excel(df: pd.DataFrame, start_date: str, end_date: str, total_hours_sum: float, total_salary_sum: float) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        df.to_excel(writer, index=False, startrow=1, sheet_name='Зарплата')
        workbook = writer.book
        worksheet = writer.sheets['Зарплата']

        title_format = workbook.add_format({'bold': True, 'align': 'center', 'valign': 'vcenter', 'font_size': 14, 'bg_color': '#D9E1F2', 'border': 1})
        header_format = workbook.add_format({'bold': True, 'align': 'center', 'valign': 'vcenter', 'fg_color': '#4CAF50', 'font_color': 'white', 'border': 1})
        money_format = workbook.add_format({'num_format': '#,##0.00 ₴', 'align': 'center', 'valign': 'vcenter', 'border': 1})
        cell_format = workbook.add_format({'align': 'center', 'valign': 'vcenter', 'border': 1})
        name_format = workbook.add_format({'align': 'left', 'valign': 'vcenter', 'border': 1})
        total_row_format = workbook.add_format({'bold': True, 'align': 'center', 'valign': 'vcenter', 'bg_color': '#FFD966', 'border': 1})
        total_money_format = workbook.add_format({'bold': True, 'num_format': '#,##0.00 ₴', 'align': 'center', 'valign': 'vcenter', 'bg_color': '#FFD966', 'border': 1})

        max_col = len(df.columns) - 1
        last_col_letter = xlsxwriter.utility.xl_col_to_name(max_col)
        worksheet.merge_range(f'A1:{last_col_letter}1', f"ЗАРПЛАТА З {start_date} ПО {end_date}", title_format)

        worksheet.set_column('A:A', 35, name_format)
        worksheet.set_column('B:B', 25, cell_format)
        worksheet.set_column('C:D', 15, cell_format)
        worksheet.set_column('E:E', 20, money_format)

        for col_num, value in enumerate(df.columns.values):
            worksheet.write(1, col_num, value, header_format)

        last_row_index = len(df) + 1
        worksheet.write(last_row_index, 0, "ВСЬОГО:", total_row_format)
        worksheet.write(last_row_index, 1, "-", total_row_format)
        worksheet.write(last_row_index, 2, round(total_hours_sum, 2), total_row_format)
        worksheet.write(last_row_index, 3, "-", total_row_format)
        worksheet.write(last_row_index, 4, round(total_salary_sum, 2), total_money_format)

        worksheet.fit_to_pages(1, 0)

    output.seek(0)
    return output


@router.get("/export/salary")
async def export_salary_report(
        start_date: str, end_date: str, rate_high: float = Query(180), rate_low: float = Query(150),
        db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    s_date = datetime.strptime(start_date, "%Y-%m-%d").date()
    e_date = datetime.strptime(end_date, "%Y-%m-%d").date()

    shifts = db.query(Shift).filter(Shift.date >= s_date, Shift.date <= e_date, Shift.status.in_(['closed', 'exported'])).all()
    if not shifts: raise HTTPException(status_code=404, detail="Немає закритих змін за цей період")

    shift_ids = [s.id for s in shifts]
    attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids), Attendance.is_present == True).all()

    worker_hours = {}
    worker_specs = {}
    worker_names = {}
    shift_time_map = {s.id: s.submitted_at or datetime.min for s in shifts}
    daily_records = {}

    for att, w in attendances:
        shift = next((s for s in shifts if s.id == att.shift_id), None)
        if not shift: continue

        key = f"{w.id}_{shift.date}"
        if key not in daily_records: daily_records[key] = []

        daily_records[key].append({
            "worker_id": w.id, "hours": att.hours, "minutes": getattr(att, "minutes", 0), "submitted_at": shift_time_map.get(att.shift_id, datetime.min),
            "spec": ROLE_TRANSLATIONS.get(w.specialization, w.specialization) if w.specialization else "Різноробочий",
            "name": w.full_name
        })

    for key, records in daily_records.items():
        records.sort(key=lambda x: x["submitted_at"], reverse=True)
        wid = records[0]["worker_id"]
        min_record = min(records, key=lambda x: (x["hours"], x["minutes"]))
        hours_today = min_record["hours"] + (min_record["minutes"] / 60.0)

        worker_hours[wid] = worker_hours.get(wid, 0.0) + hours_today
        worker_specs[wid] = records[0]["spec"]
        worker_names[wid] = records[0]["name"]

    data = []
    total_hours_sum = 0
    total_salary_sum = 0

    for w_id, total_hours in worker_hours.items():
        spec = worker_specs[w_id]
        rate = rate_high if "пайщик" in spec.lower() or "сварщик" in spec.lower() else rate_low
        salary = round(total_hours * rate, 2)

        total_hours_sum += total_hours
        total_salary_sum += salary

        data.append({
            "Працівник": worker_names[w_id],
            "Спеціалізація": spec,
            "Всього год": round(total_hours, 2),
            "Ставка (грн)": rate,
            "Зароблено (грн)": salary
        })

    df = pd.DataFrame(data)
    df['Пріоритет'] = df['Спеціалізація'].map(lambda x: ROLE_PRIORITY.get(x, 99))
    df = df.sort_values(by=['Пріоритет', 'Працівник']).drop(columns=['Пріоритет'])

    # 🔥 БЕЗПЕЧНА АСИНХРОННА ГЕНЕРАЦІЯ (Event Loop більше не блокується!)
    output = await asyncio.to_thread(_generate_salary_excel, df, start_date, end_date, total_hours_sum, total_salary_sum)

    safe_filename = f"Salary_{start_date}_to_{end_date}.xlsx"
    headers = {'Content-Disposition': f'attachment; filename="{safe_filename}"'}
    return StreamingResponse(output, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers=headers)

class DirectorAttendanceUpdate(BaseModel):
    is_present: bool
    hours: int
    minutes: int
    absence_reason: str = None

@router.put("/attendance/{att_id}/override")
def override_attendance(
        att_id: int,
        data: DirectorAttendanceUpdate,
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    if current_user.system_role != "super_admin":
        raise HTTPException(status_code=403, detail="Тільки Головний Керівник може змінювати табель!")

    att = db.query(Attendance).filter(Attendance.id == att_id).first()
    if not att:
        raise HTTPException(status_code=404, detail="Запис не знайдено")

    shift = db.query(Shift).filter(Shift.id == att.shift_id).first()
    cutoff_date = datetime.now(KYIV_TZ).date() - timedelta(days=30)
    if shift and shift.date < cutoff_date:
        raise HTTPException(status_code=400, detail="Неможливо редагувати табелі, яким більше 30 днів!")

    # 🔥 ФІКС ВІЧНОГО КОНФЛІКТУ: Знаходимо ВСІ записи цього працівника за цей день у всіх бригадирів
    shifts_today = db.query(Shift).filter(Shift.date == shift.date).all()
    shift_ids = [s.id for s in shifts_today]
    all_atts = db.query(Attendance).filter(Attendance.worker_id == att.worker_id, Attendance.shift_id.in_(shift_ids)).all()

    # Оновлюємо їх усі оптом, щоб конфлікт гарантовано зник!
    for a in all_atts:
        a.is_present = data.is_present
        a.hours = data.hours if data.is_present else 0
        a.minutes = data.minutes if data.is_present else 0
        a.absence_reason = data.absence_reason if not data.is_present else None
        a.edited_by_id = current_user.id

    # Записуємо дію в Аудит
    audit_log = AttendanceAudit(
        attendance_id=att.id,
        director_id=current_user.id,
        old_is_present=att.is_present,
        new_is_present=data.is_present,
        old_hours=att.hours,
        new_hours=data.hours,
        old_reason=att.absence_reason,
        new_reason=data.absence_reason if not data.is_present else None
    )
    db.add(audit_log)

    # Записуємо в глобальний журнал
    worker = db.query(Worker).filter(Worker.id == att.worker_id).first()
    status_text = f"Присутній ({data.hours}г {data.minutes}хв)" if data.is_present else f"Відсутній ({data.absence_reason})"
    db.add(AdminActionLog(admin_name=current_user.full_name, action_type="Табель", description=f"Примусово змінив явку для '{worker.full_name}' на: {status_text}"))

    db.commit()
    return {"status": "success", "message": "Дані успішно перезаписано по всьому заводу!"}

@router.post("/broadcast")
async def send_broadcast(
        payload: BroadcastRequest,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="Текст повідомлення не може бути порожнім")

    if payload.target == "telegram":
        background_tasks.add_task(send_telegram_broadcast, current_user.full_name, payload.text, db)
        return {"status": "success", "message": "Розсилку відправлено бригадирам!"}

    elif payload.target == "audio":
        try:
            await asyncio.to_thread(play_factory_announcement, payload.text)
            return {"status": "success", "message": "Оголошення успішно озвучено в цеху!"}
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Апаратна помилка аудіо: {str(e)}")

    raise HTTPException(status_code=400, detail="Невідома ціль розсилки")

@router.get("/analytics/phases")
def get_phases_analytics(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    now = datetime.now(KYIV_TZ)
    today_date = now.date()

    logs = db.query(
        WorkLog.time_period,
        func.sum(WorkLog.amount).label('total')
    ).join(
        Shift, WorkLog.shift_id == Shift.id
    ).filter(
        Shift.date == today_date,
        WorkLog.is_defect == False
    ).group_by(WorkLog.time_period).all()

    phases_map = {"MORNING": "Ранок", "AFTERNOON": "День", "EVENING": "Вечір"}
    result = {"Ранок": 0, "День": 0, "Вечір": 0}

    for period, total in logs:
        key = phases_map.get(period, "Ранок")
        result[key] = total or 0

    chart_data = [
        {"name": "Ранок (до обіду)", "Кількість": result["Ранок"]},
        {"name": "День (після обіду)", "Кількість": result["День"]},
        {"name": "Вечір (додатково)", "Кількість": result["Вечір"]}
    ]

    return {"status": "success", "data": chart_data}

from database.models import BatteryConfig
import httpx
import os

class BatteryConfigPayload(BaseModel):
    name: str
    norm: int
    weight: str = None
    is_active: bool = True

@router.get("/batteries")
def get_all_batteries(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    bats = db.query(BatteryConfig).order_by(BatteryConfig.name).all()
    return {"status": "success", "data": bats}

@router.post("/batteries")
def add_battery(data: BatteryConfigPayload, db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM))):
    new_bat = BatteryConfig(**data.dict())
    db.add(new_bat)
    db.commit()
    return {"status": "success"}

async def notify_foreman_conflict(chat_id: str, bat_name: str, old_norm: int, new_norm: int):
    BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
    if not BOT_TOKEN or not chat_id: return
    msg = f"⚠️ <b>КОНФЛІКТ НОРМИ!</b>\n\nДиректор щойно змінив норму для батареї <b>{bat_name}</b> з {old_norm} на {new_norm} шт.\n\n🚨 <b>Ваш поточний (незакритий) звіт містить цю батарею!</b> Перевірте дані перед здачею."
    async with httpx.AsyncClient() as client:
        try:
            await client.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage", json={"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        except: pass

@router.put("/batteries/{bat_id}")
def update_battery(bat_id: int, data: BatteryConfigPayload, background_tasks: BackgroundTasks, db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM))):
    bat = db.query(BatteryConfig).filter(BatteryConfig.id == bat_id).first()
    if not bat: raise HTTPException(status_code=404)

    old_norm = bat.norm
    bat.name = data.name
    bat.norm = data.norm
    bat.weight = data.weight
    bat.is_active = data.is_active
    db.commit()

    # 🔥 РОЗУМНИЙ КОНФЛІКТ: Якщо норма змінилася, шукаємо активні зміни з цією батареєю
    if old_norm != data.norm:
        draft_shifts = db.query(Shift).join(WorkLog).filter(Shift.status == 'draft', WorkLog.battery_name == bat.name).all()
        for shift in draft_shifts:
            foreman = db.query(Worker).filter(Worker.id == shift.foreman_id).first()
            if foreman and foreman.tg_chat_id:
                background_tasks.add_task(notify_foreman_conflict, foreman.tg_chat_id, bat.name, old_norm, data.norm)

    return {"status": "success"}

@router.get("/action-logs")
def get_action_logs(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    logs = db.query(AdminActionLog).order_by(AdminActionLog.timestamp.desc()).limit(50).all()
    result = []
    for log in logs:
        local_time = _to_kyiv_time(log.timestamp).strftime("%d.%m %H:%M") if log.timestamp else "-"
        result.append({"time": local_time, "admin": log.admin_name, "action": log.action_type, "desc": log.description})
    return {"status": "success", "data": result}