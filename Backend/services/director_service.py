import io
import asyncio
import pandas as pd
import xlsxwriter.utility
from datetime import datetime, date
from zoneinfo import ZoneInfo
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Worker, Shift, Attendance
from core.schemas import ROLE_TRANSLATIONS

KYIV_TZ = ZoneInfo("Europe/Kyiv")

# Межа сортування для змін, які ще не здані: aware-значення, щоб не змішувати
# наївний datetime.min з timestamptz із бази (інакше sorted() падає з TypeError,
# щойно хоча б в однієї зміни submitted_at порожній).
_EPOCH = datetime.min.replace(tzinfo=ZoneInfo("UTC"))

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

async def get_live_shifts_status(db: AsyncSession):
    target_date = datetime.now(KYIV_TZ).date()

    # shift_supervisor трапляється і як system_role, і як specialization —
    # перевіряємо обидва поля, інакше керівник зміни зникає зі зведення.
    # is_hidden.isnot(True) замість == False: у SQL `NULL = false` дає NULL,
    # тому рядки з незаповненим is_hidden (колонки немає в жодній міграції,
    # у старих записів вона порожня) мовчки випадали зі списку бригадирів.
    res_admins = await db.execute(
        select(Worker).where(
            or_(
                Worker.system_role.in_(["sub_admin", "super_admin", "director", "shift_supervisor"]),
                Worker.specialization.in_(["shift_supervisor", "director"])
            ),
            Worker.is_hidden.isnot(True)
        )
    )
    admins = res_admins.scalars().all()

    res_shifts = await db.execute(select(Shift).where(Shift.date == target_date))
    shifts = res_shifts.scalars().all()
    shift_map = {s.foreman_id: s for s in shifts}

    result = []
    for admin in admins:
        s = shift_map.get(admin.id)
        status = s.status if s else "not_started"
        time_str = "-"

        if s and s.submitted_at:
            local_time = _to_kyiv_time(s.submitted_at)
            time_str = local_time.strftime("%H:%M")

        result.append({
            "foreman_id": admin.id,
            "foreman_name": admin.full_name,
            "shift_id": s.id if s else None,
            "status": status,
            "submitted_at": time_str
        })

    result.sort(key=lambda x: x["foreman_name"])
    return result

async def get_live_attendance_board(db: AsyncSession, target_date: date):
    res_shifts = await db.execute(
        select(Shift).where(Shift.date == target_date, Shift.status.in_(['closed', 'exported']))
    )
    closed_shifts = res_shifts.scalars().all()
    if not closed_shifts:
        return True, []

    shift_ids = [s.id for s in closed_shifts]
    shift_map = {s.id: s for s in closed_shifts}

    res_foremen = await db.execute(select(Worker.id, Worker.full_name))
    foremen_dict = {f.id: f.full_name for f in res_foremen.all()}

    res_att = await db.execute(
        select(Attendance, Worker)
        .join(Worker, Attendance.worker_id == Worker.id)
        .where(Attendance.shift_id.in_(shift_ids))
    )
    attendances = res_att.all()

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

        foreman_name = foremen_dict.get(shift.foreman_id, "Невідомий адміністратор")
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
            if m["is_present"]:
                unique_marks.add((True, m["hours"], m["minutes"], None))
            else:
                unique_marks.add((False, 0, 0, m.get("absence_reason")))
        if len(unique_marks) > 1: w_info["has_conflict"] = True

    sorted_data = sorted(list(worker_data.values()), key=lambda x: (x["_priority"], x["worker_name"]))
    for item in sorted_data: del item["_priority"]

    return False, sorted_data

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

async def generate_salary_report(db: AsyncSession, start_date: str, end_date: str, rate_high: float, rate_low: float) -> io.BytesIO:
    s_date = datetime.strptime(start_date, "%Y-%m-%d").date()
    e_date = datetime.strptime(end_date, "%Y-%m-%d").date()

    res_shifts = await db.execute(
        select(Shift).where(
            Shift.date >= s_date, Shift.date <= e_date,
            Shift.status.in_(['closed', 'exported'])
        )
    )
    shifts = res_shifts.scalars().all()
    if not shifts:
        raise ValueError("Немає закритих змін за цей період")

    shift_ids = [s.id for s in shifts]
    res_att = await db.execute(
        select(Attendance, Worker)
        .join(Worker, Attendance.worker_id == Worker.id)
        .where(Attendance.shift_id.in_(shift_ids), Attendance.is_present == True)
    )
    attendances = res_att.all()

    worker_hours = {}
    worker_specs = {}
    worker_names = {}
    # Пошук зміни за id через словник, а не лінійним перебором у циклі.
    shift_by_id = {s.id: s for s in shifts}
    shift_time_map = {s.id: s.submitted_at or _EPOCH for s in shifts}
    daily_records = {}

    for att, w in attendances:
        shift = shift_by_id.get(att.shift_id)
        if not shift: continue

        key = f"{w.id}_{shift.date}"
        if key not in daily_records: daily_records[key] = []

        daily_records[key].append({
            "worker_id": w.id, "hours": att.hours, "minutes": getattr(att, "minutes", 0), "submitted_at": shift_time_map.get(att.shift_id, _EPOCH),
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

    output = await asyncio.to_thread(_generate_salary_excel, df, start_date, end_date, total_hours_sum, total_salary_sum)
    return output