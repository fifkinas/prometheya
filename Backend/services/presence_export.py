"""The «Прохідна» workbook for a period («ХК-6», design §6).

`GET /api/v1/hik/events/export.xlsx?date_from=&date_to=`: one sheet, one row
per person per day -- a day at the door, or a mark on a handed-in statement
without one (the gap the tab exists to show) -- in date order, and within a
date in «посада → прізвище → id» order (invariant 28). The period is at most
92 days (invariant 20); the rows come from `presence_days`, never from the raw
events, so the read stays bounded by people × days.

xlsxwriter with `SAFE_STRINGS` and the house style of `day_plan_export`, built
through `asyncio.to_thread` (invariant 21).
"""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass
from datetime import date
from typing import Any

import xlsxwriter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.schemas import post_label
from core.timesheet import ABSENCE_LABELS
from core.timeutils import KYIV_TZ, as_aware, now_kyiv
from database.models import PresenceDay, Worker
from services import presence
from services.excel_service import SAFE_STRINGS
from services.spec_order import spec_priority_map, worker_sort_key

MAX_DAYS = 92
SHEET = "Прохідна"
HEADERS = [
    "Дата",
    "День",
    "ПІБ",
    "Посада",
    "Прийшов",
    # `last_out`: the last pass of the day. The plant's one terminal reads
    # entries only, so it is the last entry -- «Пішов» was a departure no door saw.
    "Останній прохід",
    "На заводі",
    "Перерви",
    "Чисто",
    "Відмічено",
    "Подій",
]
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "нд")
DASH = "—"


def file_name(date_from: date, date_to: date) -> str:
    return f"Прохідна_{date_from.isoformat()}_{date_to.isoformat()}.xlsx"


def check_period(date_from: date, date_to: date) -> None:
    if date_to < date_from:
        raise ValidationError("Кінець періоду раніше за початок")
    if (date_to - date_from).days + 1 > MAX_DAYS:
        raise ValidationError(f"Період вивантаження — до {MAX_DAYS} днів; оберіть коротший")


def duration(minutes: int | None) -> str:
    """«9 г 56 хв», «45 хв», «8 г»; a dash when there is nothing to say."""
    if minutes is None:
        return DASH
    hours, rest = divmod(int(minutes), 60)
    if hours and rest:
        return f"{hours} г {rest} хв"
    if hours:
        return f"{hours} г"
    return f"{rest} хв"


def mark_words(mark: dict[str, Any] | None) -> str:
    if mark is None:
        return DASH
    if not mark["is_present"]:
        reason = mark.get("absence_reason")
        return ABSENCE_LABELS.get(str(reason), str(reason)) if reason else "відсутній"
    return duration(int(mark["hours"] or 0) * 60 + int(mark["minutes"] or 0))


@dataclass(frozen=True)
class Export:
    title: str
    stamp: str
    rows: list[list[Any]]


async def collect(db: AsyncSession, date_from: date, date_to: date, author_name: str) -> Export:
    check_period(date_from, date_to)
    days = {
        (row.worker_id, row.day): row
        for row in (
            await db.execute(
                select(PresenceDay).where(PresenceDay.day >= date_from, PresenceDay.day <= date_to)
            )
        ).scalars()
    }
    marks = await presence.marks_of(db, date_from, date_to)
    keys = set(days) | set(marks)
    ids = {w for w, _ in keys}
    workers = (
        {w.id: w for w in (await db.execute(select(Worker).where(Worker.id.in_(ids)))).scalars()}
        if ids
        else {}
    )
    ranks = await spec_priority_map(db)

    def order(key: tuple[int, date]) -> tuple[Any, ...]:
        worker = workers.get(key[0])
        person = worker_sort_key(ranks, worker) if worker is not None else (10**6, "", key[0])
        return (key[1], *person)

    rows: list[list[Any]] = []
    for key in sorted(keys, key=order):
        worker_id, day = key
        worker = workers.get(worker_id)
        found = days.get(key)
        rows.append(
            [
                day.strftime("%d.%m.%Y"),
                WEEKDAYS[day.weekday()],
                worker.full_name if worker else f"#{worker_id}",
                post_label(worker.specialization) if worker else "",
                _clock(found.first_in) if found else DASH,
                _left(found) if found else DASH,
                duration(found.span_minutes) if found else DASH,
                duration(found.break_minutes) if found else DASH,
                duration(found.net_minutes) if found else DASH,
                mark_words(marks.get(key)),
                found.events_count if found else 0,
            ]
        )
    title = (
        f"Прохідна за {date_from.strftime('%d.%m.%Y')} — {date_to.strftime('%d.%m.%Y')}"
        if date_from != date_to
        else f"Прохідна за {date_from.strftime('%d.%m.%Y')}"
    )
    stamp = f"Сформовано {now_kyiv():%d.%m.%Y %H:%M} — {author_name}"
    return Export(title, stamp, rows)


def _clock(moment: Any) -> str:
    return as_aware(moment).astimezone(KYIV_TZ).strftime("%H:%M") if moment else DASH


def _left(row: PresenceDay) -> str:
    """«Останній прохід» as the tab says it: a time only for a closed day, else a dash."""
    if row.last_out is not None and row.status == presence.CLOSED:
        return _clock(row.last_out)
    return DASH


def _width(rows: list[list[Any]], col: int) -> int:
    longest = max([len(HEADERS[col])] + [len(str(row[col])) for row in rows])
    return min(max(longest + 2, 6), 40)


def build(export: Export) -> io.BytesIO:
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True, **SAFE_STRINGS})
    title_format = workbook.add_format(
        {"bold": True, "font_size": 12, "valign": "vcenter", "bg_color": "#D9E1F2"}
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
    cell = workbook.add_format({"valign": "vcenter", "border": 1})
    number = workbook.add_format({"align": "center", "valign": "vcenter", "border": 1})
    sheet = workbook.add_worksheet(SHEET)
    last = len(HEADERS) - 1
    sheet.merge_range(0, 0, 0, last, f"{export.title}. {export.stamp}", title_format)
    sheet.set_row(0, 24)
    for col, header in enumerate(HEADERS):
        sheet.write(1, col, header, header_format)
        sheet.set_column(col, col, _width(export.rows, col))
    for r, row in enumerate(export.rows, start=2):
        for col, value in enumerate(row):
            sheet.write(r, col, value, number if col == last else cell)
    if not export.rows:
        sheet.merge_range(2, 0, 2, last, "За цей період подій з прохідної немає", cell)
    sheet.freeze_panes(2, 0)
    sheet.set_landscape()
    sheet.set_paper(9)  # A4
    sheet.fit_to_pages(1, 0)
    sheet.repeat_rows(1)
    workbook.close()
    output.seek(0)
    return output


async def workbook(
    db: AsyncSession, date_from: date, date_to: date, author_name: str
) -> io.BytesIO:
    export = await collect(db, date_from, date_to, author_name)
    return await asyncio.to_thread(build, export)


def default_period(today: date) -> tuple[date, date]:
    """The month so far: the 1st to today."""
    return today.replace(day=1), today
