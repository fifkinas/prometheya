"""«Явка і виробіток» for a period: the one-day merge, looped over the days («Ж-6»).

The attendance and output downloads on «Вивантаження й табель» are one day
each, and a week or a month was glued together by hand in the office. This
book is those days in one file — two sheets, «Явка» and «Виробіток», a «Дата»
column in front — and nothing else: each day goes through
`admin_reports.get_daily_shift_data`, the very function behind the admin's
one-day workbook, which settles attendance by `core/timesheet.py` and output
by `core/output.py`. No second merge rule exists here, and none may
(`tests/test_timesheet_merge.py` holds both export services to that).

Only handed-in statements count (`closed`, `exported`), as in the one-day
download's `final` mode; a day with none is not an error but a line under the
attendance sheet, so a Sunday and a day nobody submitted read differently from
a day that is simply missing. The period is bounded by its caller (92 days,
invariant 20), the days are read by `ix_shifts_date_status`, and the workbook
is built off the event loop (invariant 21). It writes no `salary_report_runs`
row: it is not money.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import date

import xlsxwriter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.stealth import NO_MASK, StealthMask
from database.models import Shift
from services import merge_settings
from services.admin_reports import get_daily_shift_data
from services.excel_service import SAFE_STRINGS, attendance_order
from services.spec_order import spec_priority_map

# The statuses a day's merge reads in `final` mode: a draft is a foreman still typing.
HANDED_IN = ("closed", "exported")

ATTENDANCE_SHEET = "Явка"
OUTPUT_SHEET = "Виробіток"
ATTENDANCE_HEADERS = [
    "Дата",
    "Працівник",
    "Спеціалізація",
    "Явка",
    "Відпрацьовані години",
    "Коментарі",
]
# The one-day sheets' own column names (`get_daily_shift_data`'s keys), «Дата» in
# front: the period book is those days concatenated, and reads as such.
OUTPUT_HEADERS = [
    "Дата",
    "Працівник",
    "Виріб (Батарея)",
    "Тип роботи",
    "Придатних (шт)",
    "Брак (шт)",
    "% браку",
    "Причина браку",
    "Етап виявлення",
]


@dataclass
class DayBook:
    start: date
    end: date
    # (date, the one-day row) in date order, each day in its one-day order.
    attendance: list[tuple[date, dict]] = field(default_factory=list)
    output: list[tuple[date, dict]] = field(default_factory=list)
    # The days of the period with no handed-in statement.
    empty_days: list[date] = field(default_factory=list)


def file_name(start: date, end: date) -> str:
    return f"Явка_і_виробіток_{start.isoformat()}_{end.isoformat()}.xlsx"


async def collect(db: AsyncSession, start: date, end: date, mask: StealthMask = NO_MASK) -> DayBook:
    """Every day of [start, end] with a handed-in statement, merged as one day is.

    `mask` hides who wrote a comment, as in the one-day files («Ж-15c»).
    """
    worked = set(
        (
            await db.execute(
                select(Shift.date)
                .where(Shift.date >= start, Shift.date <= end, Shift.status.in_(HANDED_IN))
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    ranks = await spec_priority_map(db)
    # The director's merge rule, read once for the whole period: it is one row
    # and nobody edits it mid-download.
    rule = await merge_settings.load_rule(db)
    book = DayBook(start=start, end=end)
    day = start
    while day <= end:
        if day not in worked:
            book.empty_days.append(day)
        else:
            attendance, output = await get_daily_shift_data(db, day, rule, mask)
            book.attendance.extend((day, row) for row in attendance_order(attendance, ranks))
            book.output.extend((day, row) for row in output)
        day = date.fromordinal(day.toordinal() + 1)
    return book


def build(book: DayBook) -> io.BytesIO:
    """The two sheets. Synchronous — the caller runs it through `asyncio.to_thread`."""
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True, **SAFE_STRINGS})

    base = {"valign": "vcenter", "border": 1}
    title_format = workbook.add_format(
        {**base, "bold": True, "align": "left", "font_size": 14, "bg_color": "#D9E1F2"}
    )
    header_format = workbook.add_format(
        {**base, "bold": True, "align": "center", "fg_color": "#FFC000"}
    )
    cell = workbook.add_format({**base, "align": "center"})
    left = workbook.add_format({**base, "align": "left"})
    date_format = workbook.add_format({**base, "align": "center", "num_format": "dd.mm.yyyy"})
    rate_format = workbook.add_format({**base, "align": "center", "num_format": "0.0"})
    note_format = workbook.add_format({"italic": True, "font_size": 9, "align": "left"})
    period = f"З {book.start:%d.%m.%Y} ПО {book.end:%d.%m.%Y}"

    ws = workbook.add_worksheet(ATTENDANCE_SHEET)
    ws.merge_range(0, 0, 0, len(ATTENDANCE_HEADERS) - 1, f"ЯВКА {period}", title_format)
    for col, name in enumerate(ATTENDANCE_HEADERS):
        ws.write(1, col, name, header_format)
    row = 2
    for day, line in book.attendance:
        ws.write_datetime(row, 0, day, date_format)
        ws.write_string(row, 1, str(line["Працівник"]), left)
        ws.write_string(row, 2, str(line["Спеціалізація"]), cell)
        ws.write_string(row, 3, str(line["Явка"]), cell)
        ws.write_string(row, 4, str(line["Відпрацьовані години"]), cell)
        ws.write_string(row, 5, str(line["Коментарі"]), left)
        row += 1
    if book.empty_days:
        days = ", ".join(f"{day:%d.%m}" for day in book.empty_days)
        ws.write_string(
            row + 1, 0, f"Днів без зданих змін: {len(book.empty_days)} ({days})", note_format
        )
    for col, width in enumerate((12, 35, 22, 14, 20, 50)):
        ws.set_column(col, col, width)
    ws.freeze_panes(2, 0)

    ws = workbook.add_worksheet(OUTPUT_SHEET)
    ws.merge_range(0, 0, 0, len(OUTPUT_HEADERS) - 1, f"ВИРОБІТОК {period}", title_format)
    for col, name in enumerate(OUTPUT_HEADERS):
        ws.write(1, col, name, header_format)
    row = 2
    for day, line in book.output:
        ws.write_datetime(row, 0, day, date_format)
        ws.write_string(row, 1, str(line["Працівник"]), left)
        ws.write_string(row, 2, str(line["Виріб (Батарея)"]), left)
        ws.write_string(row, 3, str(line["Тип роботи"]), cell)
        ws.write_number(row, 4, int(line["Придатних (шт)"] or 0), cell)
        ws.write_number(row, 5, int(line["Брак (шт)"] or 0), cell)
        ws.write_number(row, 6, float(line["% браку"] or 0), rate_format)
        ws.write_string(row, 7, str(line["Причина браку"] or ""), left)
        ws.write_string(row, 8, str(line["Етап виявлення"] or ""), cell)
        row += 1
    for col, width in enumerate((12, 35, 30, 15, 14, 10, 10, 34, 18)):
        ws.set_column(col, col, width)
    ws.freeze_panes(2, 0)

    workbook.close()
    output.seek(0)
    return output
