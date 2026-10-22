"""«Журнал дій» as a workbook for a period («Ж-7», 23.10.2026).

`GET /api/v1/director/action-logs/export.xlsx?date_from=&date_to=` -- the
button «Excel за період» on «Журнал». One sheet, the title and a summary line,
then the table newest first, exactly the rows the screen lists for the same
period (`director_journal.rows_in_period`), with a frozen header and an
autofilter so the office filters by «Дія» in Excel rather than asking for
another file.

Bounded by rows, not by days: the owner's rule since «Ш-1» is that the whole
journal stays reachable, so the period may be «весь час», and the count is
taken first against `MAX_EXPORT_ROWS` (the print-log export's cap) before a
single row is loaded (invariant 20). Built off the event loop (invariant 21),
xlsxwriter in memory with `SAFE_STRINGS`: a description that begins with `=`
opens as text, never as a formula.

What the file does NOT carry is the text of a password line. A screen stays in
the building; a file is mailed, copied to a stick and forgotten on a desktop.
Every successful download is itself a line in the journal, under the real
actor -- which is why the route refuses under view-as.
"""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass
from datetime import date, datetime

import xlsxwriter
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from core.plural import plural
from core.timeutils import to_kyiv
from database.models import AdminActionLog, Worker
from services.admin_reports import MAX_EXPORT_ROWS
from services.director_journal import count_in_period, rows_in_period
from services.excel_service import SAFE_STRINGS

SHEET = "Журнал дій"
HEADERS = ["Дата і час", "Хто", "Дія", "Опис"]
WIDTHS = [17, 28, 20, 100]
TITLE = "Журнал дій за {start} – {end}"
SUMMARY = "Записів: {total}. Тексти записів про паролі приховано — їх видно на сайті."

# The password family: every line written under «Паролі» -- a password set,
# changed or reset, the first-password window opened, the tablet opened for a
# plant account, a password refused in Telegram. Named by
# `core/journal_policy.py` (`KEEP_FOREVER_SQL` excludes it as cosmetic) and by
# its writers in `services/admin_roles.py`, `services/auth_service.py`,
# `services/foreman_service.py` and `api/routers/auth.py`. Until 28.08.2026 the
# same type carried «Видано тимчасовий пароль для …» (`9c1261d9`), and the
# plant's database still holds those lines. «Планшет» is not in it: its lines
# say a tablet password was changed or refused and never hold one, and the
# type also carries «Екран QR розблоковано», which the office does need.
MASKED_ACTIONS: frozenset[str] = frozenset({"Паролі"})
MASKED_TEXT = "(текст приховано — дивіться на сайті)"

JOURNAL_ACTION = "Вивантаження журналу"


def _count(n: int) -> str:
    """«200 000» rather than «200000» or «200,000»."""
    return f"{n:,}".replace(",", " ")


TOO_MANY = (
    "За цей період {total} записів — забагато для одного файлу. "
    f"Звузьте період (ліміт — {_count(MAX_EXPORT_ROWS)} рядків)."
)


@dataclass(frozen=True)
class Line:
    # Naive Kyiv wall time for the cell: Excel has no timezone.
    at: datetime | None
    admin: str
    action: str
    text: str


@dataclass(frozen=True)
class Export:
    start: date
    end: date
    lines: list[Line]


def _words(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def masked(log: AdminActionLog) -> str:
    """The description the file carries for this line."""
    return MASKED_TEXT if log.action_type in MASKED_ACTIONS else log.description


async def collect(db: AsyncSession, start: date, end: date) -> Export:
    """Count, refuse past the cap (413), then load the period newest first."""
    total = await count_in_period(db, start, end)
    if total > MAX_EXPORT_ROWS:
        raise HTTPException(status_code=413, detail=TOO_MANY.format(total=_count(total)))
    rows = await rows_in_period(db, start, end)
    lines = [
        Line(
            at=to_kyiv(log.timestamp).replace(tzinfo=None) if log.timestamp else None,
            admin=log.admin_name,
            action=log.action_type,
            text=masked(log),
        )
        for log in rows
    ]
    return Export(start, end, lines)


def file_name(export: Export) -> str:
    return f"Журнал_дій_{export.start.isoformat()}_{export.end.isoformat()}.xlsx"


def build(export: Export) -> io.BytesIO:
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True, **SAFE_STRINGS})
    title = workbook.add_format({"bold": True, "font_size": 13, "valign": "vcenter"})
    summary = workbook.add_format({"italic": True, "font_color": "#555555"})
    header = workbook.add_format(
        {
            "bold": True,
            "align": "center",
            "valign": "vcenter",
            "fg_color": "#4CAF50",
            "font_color": "white",
            "border": 1,
        }
    )
    cell = workbook.add_format({"valign": "top", "border": 1})
    stamp = workbook.add_format({"valign": "top", "border": 1, "num_format": "dd.mm.yyyy hh:mm"})
    wrapped = workbook.add_format({"valign": "top", "border": 1, "text_wrap": True})

    sheet = workbook.add_worksheet(SHEET)
    sheet.write(0, 0, TITLE.format(start=_words(export.start), end=_words(export.end)), title)
    sheet.set_row(0, 22)
    sheet.write(1, 0, SUMMARY.format(total=_count(len(export.lines))), summary)
    for col, (name, width) in enumerate(zip(HEADERS, WIDTHS, strict=True)):
        sheet.write(2, col, name, header)
        sheet.set_column(col, col, width)
    for r, line in enumerate(export.lines, start=3):
        if line.at is not None:
            sheet.write_datetime(r, 0, line.at, stamp)
        else:
            sheet.write_blank(r, 0, None, cell)
        sheet.write_string(r, 1, line.admin, cell)
        sheet.write_string(r, 2, line.action, cell)
        sheet.write_string(r, 3, line.text, wrapped)
    sheet.freeze_panes(3, 0)
    sheet.autofilter(2, 0, 2 + len(export.lines), len(HEADERS) - 1)
    sheet.set_landscape()
    sheet.set_paper(9)  # A4
    sheet.fit_to_pages(1, 0)
    sheet.repeat_rows(2)
    workbook.close()
    output.seek(0)
    return output


async def record(db: AsyncSession, export: Export, actor: Worker) -> None:
    """The download's own journal line, after the file is built."""
    n = len(export.lines)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=(
                f"{actor.full_name} вивантажив журнал дій за "
                f"{_words(export.start)}–{_words(export.end)}: "
                f"{_count(n)} {plural(n, 'рядок', 'рядки', 'рядків')}"
            ),
        )
    )
    await db.commit()


async def workbook(
    db: AsyncSession, start: date, end: date, actor: Worker
) -> tuple[io.BytesIO, str]:
    export = await collect(db, start, end)
    output = await asyncio.to_thread(build, export)
    await record(db, export, actor)
    return output, file_name(export)
