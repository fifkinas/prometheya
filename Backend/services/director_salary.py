"""The payroll workbook: hours per person per day, and what they add up to.

The one report in the panel that the bookkeeper takes away as a file, so the
sheet's shape is part of the contract. Hours are merged by the rule in
`core/timesheet.py` before anything is multiplied — the lowest figure wins
across shifts, rows add up inside one — and never re-derived here.
"""

import asyncio
import io
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

import pandas as pd
import xlsxwriter.utility
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import ROLE_TRANSLATIONS
from core.timesheet import (
    consolidate_attendance,
    manual_records,
)
from database.models import (
    Attendance,
    Shift,
    Specialization,
    Worker,
)
from services.spec_order import UNKNOWN_ORDER, name_sort_key, spec_priority_map

# Sort floor for shifts not yet submitted: an aware value, so a naive
# datetime.min is never mixed with a timestamptz from the database (otherwise
# sorted() crashes with a TypeError the moment one shift has no submitted_at).
_EPOCH = datetime.min.replace(tzinfo=ZoneInfo("UTC"))


def _generate_salary_excel(
    df: pd.DataFrame,
    start_date: date,
    end_date: date,
    total_hours_sum: float,
    total_salary_sum: float,
) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False, startrow=1, sheet_name="Зарплата")
        workbook = writer.book
        worksheet = writer.sheets["Зарплата"]

        title_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "font_size": 14,
                "bg_color": "#D9E1F2",
                "border": 1,
            }
        )
        header_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "fg_color": "#4CAF50",
                "font_color": "white",
                "border": 1,
            }
        )
        money_format = workbook.add_format(
            {"num_format": "#,##0.00 ₴", "align": "center", "valign": "vcenter", "border": 1}
        )
        cell_format = workbook.add_format({"align": "center", "valign": "vcenter", "border": 1})
        name_format = workbook.add_format({"align": "left", "valign": "vcenter", "border": 1})
        total_row_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "bg_color": "#FFD966",
                "border": 1,
            }
        )
        total_money_format = workbook.add_format(
            {
                "bold": True,
                "num_format": "#,##0.00 ₴",
                "align": "center",
                "valign": "vcenter",
                "bg_color": "#FFD966",
                "border": 1,
            }
        )

        max_col = len(df.columns) - 1
        last_col_letter = xlsxwriter.utility.xl_col_to_name(max_col)
        worksheet.merge_range(
            f"A1:{last_col_letter}1", f"ЗАРПЛАТА З {start_date} ПО {end_date}", title_format
        )

        worksheet.set_column("A:A", 35, name_format)
        worksheet.set_column("B:B", 25, cell_format)
        worksheet.set_column("C:D", 15, cell_format)
        worksheet.set_column("E:E", 20, money_format)

        for col_num, value in enumerate(df.columns.values):
            worksheet.write(1, col_num, value, header_format)

        # startrow=1 puts the header on row 1 and data on rows 2..len(df)+1,
        # so the totals belong on len(df)+2. At len(df)+1 they overwrote the
        # last data row — invisible with one worker (totals equal the row),
        # but every multi-worker report silently lost its last-sorted person
        # while «ВСЬОГО» still counted them.
        last_row_index = len(df) + 2
        worksheet.write(last_row_index, 0, "ВСЬОГО:", total_row_format)
        worksheet.write(last_row_index, 1, "-", total_row_format)
        worksheet.write(last_row_index, 2, round(total_hours_sum, 2), total_row_format)
        worksheet.write(last_row_index, 3, "-", total_row_format)
        worksheet.write(last_row_index, 4, round(total_salary_sum, 2), total_money_format)

        worksheet.fit_to_pages(1, 0)

    output.seek(0)
    return output


def _daily_attendance_records(shifts, attendances) -> dict:
    """Group attendance by (worker, day), each entry carrying its report time."""
    # Look a shift up by id through a dict rather than scanning linearly in a loop.
    shift_by_id = {s.id: s for s in shifts}
    shift_time_map = {s.id: s.submitted_at or _EPOCH for s in shifts}
    daily_records: dict = {}

    for att, w in attendances:
        shift = shift_by_id.get(att.shift_id)
        if not shift:
            continue

        # Deleted workers pool per day under one id (D-3): SET NULL erases
        # which worker it was. «Різноробочий» prices them at the LOW rate —
        # under-guessing pay is recoverable, over-guessing is not.
        wid = w.id if w else "deleted"
        key = f"{wid}_{shift.date}"
        if key not in daily_records:
            daily_records[key] = []

        daily_records[key].append(
            {
                "worker_id": wid,
                "hours": att.hours,
                "minutes": getattr(att, "minutes", 0),
                "is_present": att.is_present,
                # The submitting foreman's own auto row: discarded by
                # manual_records() the moment anyone marked him by hand.
                "is_auto": att.is_auto_self,
                # The director's override stamp. Payroll runs the same merge as
                # the exports now, so a settled day is paid as settled here too.
                "locked_at": att.locked_at,
                "absence_reason": getattr(att, "absence_reason", None),
                "submitted_at": shift_time_map.get(att.shift_id, _EPOCH),
                "spec": ROLE_TRANSLATIONS.get(w.specialization, w.specialization)
                if w and w.specialization
                else "Різноробочий",
                # The RAW dictionary code, kept alongside the translated label:
                # the pay rate is decided against specializations.is_high_rate,
                # which stores codes, not labels. Deleted workers price LOW.
                "spec_code": w.specialization if w and w.specialization else "",
                "name": w.full_name if w else "Видалений працівник",
            }
        )

    return daily_records


def _sum_worker_hours(daily_records: dict) -> tuple[dict, dict, dict, dict]:
    """Resolve each day to one paid figure, by the one merge rule."""
    worker_hours: dict = {}
    worker_specs: dict = {}
    worker_spec_codes: dict = {}
    worker_names: dict = {}

    # Money math in Decimal end-to-end: float accumulation drifted at the
    # kopiyka level (round(2.675, 2) is 2.67 in binary float), and payroll is
    # the one report where that difference is a person's pay.
    #
    # core.timesheet.consolidate_attendance, not a local variant. This used to
    # be deliberately different — it paid the minimum over the present marks and
    # let an absent mark be ignored — on the grounds that changing it would move
    # historic payslips. The owner decided otherwise on 18.08.2026: the smallest
    # figure wins everywhere, whoever entered it, and an absence is zero hours.
    # Payroll and the two exports now answer the same question the same way.
    for records in daily_records.values():
        pool = manual_records(records)
        if not pool:
            continue
        paid = consolidate_attendance(records)
        if not paid or not paid["is_present"]:
            continue
        hours_today = Decimal(paid["hours"]) + Decimal(paid["minutes"]) / 60

        # Identity from the most recent record, which is a different question
        # from how much is paid: a person's name and post are not minimised.
        latest = max(pool, key=lambda x: x["submitted_at"])
        wid = latest["worker_id"]
        worker_hours[wid] = worker_hours.get(wid, Decimal(0)) + hours_today
        worker_specs[wid] = latest["spec"]
        worker_spec_codes[wid] = latest["spec_code"]
        worker_names[wid] = latest["name"]

    return worker_hours, worker_specs, worker_spec_codes, worker_names


def _salary_rows(
    worker_hours: dict,
    worker_specs: dict,
    worker_spec_codes: dict,
    worker_names: dict,
    rate_high: Decimal,
    rate_low: Decimal,
    high_rate_codes: set[str],
) -> tuple[list, Decimal, Decimal]:
    """Price the totals into sheet rows; returns (rows, hours sum, salary sum)."""
    data = []
    kop = Decimal("0.01")
    total_hours_sum = Decimal(0)
    total_salary_sum = Decimal(0)

    for w_id, total_hours in worker_hours.items():
        spec = worker_specs[w_id]
        # Membership on the RAW dictionary code, never a substring on the
        # translated label — «Стажер паяльщик» contains «паяльщик» and still
        # must be paid LOW. Unknown/legacy codes price low: under-guessing pay
        # is recoverable, over-guessing is not.
        rate = rate_high if worker_spec_codes[w_id] in high_rate_codes else rate_low
        salary = (total_hours * rate).quantize(kop, rounding=ROUND_HALF_UP)

        total_hours_sum += total_hours
        total_salary_sum += salary

        # float() only at the very edge, AFTER Decimal rounding: xlsxwriter
        # writes numbers, and a float of an already-quantized value is exact.
        data.append(
            {
                "Працівник": worker_names[w_id],
                "Спеціалізація": spec,
                "Всього год": float(total_hours.quantize(kop, rounding=ROUND_HALF_UP)),
                "Ставка (грн)": float(rate),
                "Зароблено (грн)": float(salary),
            }
        )

    return data, total_hours_sum, total_salary_sum


async def generate_salary_report(
    db: AsyncSession, start_date: date, end_date: date, rate_high: Decimal, rate_low: Decimal
) -> io.BytesIO:
    # The dates arrive already parsed: FastAPI validates the format at the boundary.
    s_date, e_date = start_date, end_date

    res_shifts = await db.execute(
        select(Shift).where(
            Shift.date >= s_date, Shift.date <= e_date, Shift.status.in_(["closed", "exported"])
        )
    )
    shifts = res_shifts.scalars().all()
    if not shifts:
        raise ValueError("Немає закритих змін за цей період")

    shift_ids = [s.id for s in shifts]
    res_att = await db.execute(
        select(Attendance, Worker)
        # Outer join (invariant 3): worker_id goes SET NULL on deletion (D-3).
        # Payroll is the one report where a dropped row is somebody's pay.
        # All marks, not only present ones: an absent mark must be able to
        # outrank a foreman's auto-self presence in _sum_worker_hours -- with
        # the SQL pre-filter it never even reached the pool, and a foreman
        # everyone marked absent was still paid his submit-generated 9 hours.
        .outerjoin(Worker, Attendance.worker_id == Worker.id)
        .where(Attendance.shift_id.in_(shift_ids))
    )
    attendances = res_att.all()

    # The high-rate set comes from the dictionary the director manages, not
    # from a hardcoded marker list — flipping «Висока ставка» in the panel is
    # all it takes to change how a post is priced.
    res_rates = await db.execute(
        select(Specialization.code).where(Specialization.is_high_rate.is_(True))
    )
    high_rate_codes = set(res_rates.scalars().all())

    daily_records = _daily_attendance_records(shifts, attendances)
    worker_hours, worker_specs, worker_spec_codes, worker_names = _sum_worker_hours(daily_records)
    data, total_hours_sum, total_salary_sum = _salary_rows(
        worker_hours,
        worker_specs,
        worker_spec_codes,
        worker_names,
        rate_high,
        rate_low,
        high_rate_codes,
    )
    kop = Decimal("0.01")

    df = pd.DataFrame(data)
    spec_priority = await spec_priority_map(db)
    df["Пріоритет"] = df["Спеціалізація"].map(lambda x: spec_priority.get(x, UNKNOWN_ORDER))
    # The sheet is read next to the screen, so it has to agree with it: same
    # rank, same Ukrainian collation. Sorting by the raw name put every «І» and
    # «Ї» surname below «Я».
    df["_Прізвище"] = df["Працівник"].map(name_sort_key)
    df = df.sort_values(by=["Пріоритет", "_Прізвище"]).drop(columns=["Пріоритет", "_Прізвище"])

    output = await asyncio.to_thread(
        _generate_salary_excel,
        df,
        start_date,
        end_date,
        # Quantized Decimals converted at the edge — the Excel layer writes
        # plain numbers, the arithmetic above never touched float.
        float(total_hours_sum.quantize(kop, rounding=ROUND_HALF_UP)),
        float(total_salary_sum),
    )
    return output
