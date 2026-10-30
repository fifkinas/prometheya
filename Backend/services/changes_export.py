"""«Нововведення» as a workbook for a period («Ю-5»).

`GET /api/v1/director/changes/export.xlsx?from=&to=&kind=&section=` -- the
director's «Завантажити Excel» on the tab, with the tab's own filter. One
sheet, the title, a line with the version and the counts, then the table with
a frozen header and an autofilter, so the director filters in Excel rather
than asking for another export. Dates are real dates, the weekday is spelled
in Ukrainian, the sentence and its «Докладніше» lines («Ю-8», one line per
row of the cell) wrap in wide columns.

xlsxwriter in memory with `SAFE_STRINGS`, as every workbook this server writes:
a sentence that begins with `=` opens as text, never as a formula.
"""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass
from datetime import date

import xlsxwriter

from core.timeutils import to_kyiv, today_kyiv
from services import changes
from services.excel_service import SAFE_STRINGS

SHEET = "Нововведення"
HEADERS = ["Дата", "День", "Час", "Тип", "Розділ", "Що зроблено", "Докладніше", "Хто"]
WIDTHS = [12, 12, 7, 12, 22, 60, 80, 20]
WEEKDAYS = ["Понеділок", "Вівторок", "Середа", "Четвер", "П'ятниця", "Субота", "Неділя"]
TITLE = "Нововведення сайту за {start} – {end}"
SUMMARY = (
    "Версія на момент вивантаження: {version} · записів: {total} "
    "(нових {new}, виправлень {fixed}, змін {changed}, прибрано {removed})"
)


@dataclass(frozen=True)
class Export:
    start: date
    end: date
    title: str
    summary: str
    rows: list[changes.Entry]


def _words(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def collect(start: date | None, end: date | None, kind: str | None, section: str | None) -> Export:
    """The rows of the filter, and the period the title names.

    No `from` is «весь час»: the title starts at the first entry's day. No
    `to` is today.
    """
    rows = changes.select_entries(start, end, kind, section)
    every = changes.entries()
    first = to_kyiv(every[0].at).date() if every else today_kyiv()
    period_start = start or first
    period_end = end or today_kyiv()
    counts = {key: sum(1 for row in rows if row.kind == key) for key in changes.KINDS}
    summary = SUMMARY.format(version=changes.app_version(), total=len(rows), **counts)
    title = TITLE.format(start=_words(period_start), end=_words(period_end))
    return Export(period_start, period_end, title, summary, rows)


def file_name(export: Export) -> str:
    return f"Нововведення_{export.start.isoformat()}_{export.end.isoformat()}.xlsx"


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
    day = workbook.add_format({"valign": "top", "border": 1, "num_format": "dd.mm.yyyy"})
    wrapped = workbook.add_format({"valign": "top", "border": 1, "text_wrap": True})

    sheet = workbook.add_worksheet(SHEET)
    sheet.write(0, 0, export.title, title)
    sheet.set_row(0, 22)
    sheet.write(1, 0, export.summary, summary)
    for col, (name, width) in enumerate(zip(HEADERS, WIDTHS, strict=True)):
        sheet.write(2, col, name, header)
        sheet.set_column(col, col, width)
    for r, entry in enumerate(export.rows, start=3):
        at = to_kyiv(entry.at)
        sheet.write_datetime(r, 0, at.replace(tzinfo=None, hour=0, minute=0, second=0), day)
        sheet.write(r, 1, WEEKDAYS[at.weekday()], cell)
        sheet.write(r, 2, at.strftime("%H:%M"), cell)
        sheet.write(r, 3, changes.KINDS[entry.kind], cell)
        sheet.write(r, 4, changes.SECTIONS[entry.section], cell)
        sheet.write(r, 5, entry.text, wrapped)
        sheet.write(r, 6, entry.details or "", wrapped)
        sheet.write(r, 7, entry.by, cell)
    sheet.freeze_panes(3, 0)
    sheet.autofilter(2, 0, 2 + len(export.rows), len(HEADERS) - 1)
    sheet.set_landscape()
    sheet.set_paper(9)  # A4
    sheet.fit_to_pages(1, 0)
    sheet.repeat_rows(2)
    workbook.close()
    output.seek(0)
    return output


async def workbook(
    start: date | None, end: date | None, kind: str | None, section: str | None
) -> tuple[io.BytesIO, str]:
    export = collect(start, end, kind, section)
    return await asyncio.to_thread(build, export), file_name(export)
