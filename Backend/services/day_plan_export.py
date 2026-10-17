"""The day plan as a workbook («И-6f»): who sits where, who has no table, which tables are free.

`GET /api/v1/personnel/board/export.xlsx?day=` hands the managers the plan
they used to keep in their own Excel sheet. Three sheets:

* the plan -- one row per (table card, person); a card that names posts only
  is one row whose «ПІБ» says «лише: …», a card that names nobody but carries
  a note keeps its note on a «будь-хто» row so the note is not lost;
* «Без стола» -- every person of the roster no table card names;
* «Вільні столи» -- every table that is on and has no card, or a card that
  names nobody and no post.

The document is the one the board shows for that day: the day's own, else
«Типовий план» (`canvas_service.load_document`). The zone is the label of the
frame the card's centre lies in -- `day_plan.rules_of` computes it the way the
board draws it (`insideFrame`). The roster is the board's picker: on the books,
not an outside partner, not hidden from every roster.

xlsxwriter with `SAFE_STRINGS`, as every workbook this server writes: a note or
a frame label typed as `=…` must open as text, never as a formula.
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

from core.schemas import post_label
from core.timeutils import now_kyiv
from database.models import Worker, Workplace
from services import canvas_service, day_plan
from services.employment_dates import on_the_books, on_the_staff
from services.excel_service import SAFE_STRINGS

PLAN_HEADERS = ["№", "Зона", "Стіл", "Код", "ПІБ", "Табельний", "Посада сьогодні", "Примітка"]
UNPLACED_HEADERS = ["№", "ПІБ", "Табельний", "Посада"]
FREE_HEADERS = ["№", "Стіл", "Код", "Зона"]
UNPLACED_SHEET = "Без стола"
FREE_SHEET = "Вільні столи"
DEFAULT_TITLE = "Типовий план"
ANYONE = "будь-хто"


@dataclass(frozen=True)
class Export:
    """The three sheets' rows and the words above them."""

    sheet: str
    title: str
    stamp: str
    plan: list[list[Any]]
    unplaced: list[list[Any]]
    free: list[list[Any]]


def _day_words(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def file_name(day: date | None) -> str:
    return f"План_{day.isoformat()}.xlsx" if day is not None else "План_типовий.xlsx"


async def collect(db: AsyncSession, day: date | None, author: Worker) -> Export:
    key = canvas_service.PERSONNEL if day is None else day_plan.day_key(day)
    document = await canvas_service.load_document(db, key)
    items = [item for item in document.get("items") or [] if isinstance(item, dict)]
    rules = day_plan.rules_of(items)

    tables = (
        (await db.execute(select(Workplace).order_by(Workplace.display_order, Workplace.id)))
        .scalars()
        .all()
    )
    roster = (
        (
            await db.execute(
                select(Worker).where(on_the_books(), on_the_staff(), Worker.is_hidden.is_(False))
            )
        )
        .scalars()
        .all()
    )
    named = {pid for rule in rules.values() for pid in rule.people}
    known = {worker.id: worker for worker in roster}
    missing = named - known.keys()
    if missing:
        # Named on a card but off the roster since (archived, hidden): the
        # plan still names him, so the sheet does too.
        for worker in (await db.execute(select(Worker).where(Worker.id.in_(missing)))).scalars():
            known[worker.id] = worker

    plan: list[list[Any]] = []
    free: list[list[Any]] = []
    for table in tables:
        rule = rules.get(table.id)
        zone = (rule.frame_label if rule else None) or ""
        if (rule is None or not rule.reserved) and table.is_active:
            free.append([len(free) + 1, table.label_uk, table.code, zone])
        if rule is None or not (rule.reserved or rule.note):
            continue
        note = rule.note or ""
        if rule.people:
            for pid in rule.people:
                person = known.get(pid)
                plan.append(
                    [
                        len(plan) + 1,
                        zone,
                        table.label_uk,
                        table.code,
                        person.full_name if person else f"№{pid}",
                        person.unique_code if person else "",
                        post_label(person.specialization) if person else "",
                        note,
                    ]
                )
        else:
            who = f"лише: {', '.join(post_label(code) for code in rule.posts)}"
            plan.append(
                [
                    len(plan) + 1,
                    zone,
                    table.label_uk,
                    table.code,
                    who if rule.posts else ANYONE,
                    "",
                    "",
                    note,
                ]
            )

    unplaced_people = sorted(
        (worker for worker in roster if worker.id not in named),
        key=lambda w: (post_label(w.specialization), w.full_name),
    )
    unplaced = [
        [n, w.full_name, w.unique_code, post_label(w.specialization)]
        for n, w in enumerate(unplaced_people, start=1)
    ]

    if day is None:
        sheet = title = DEFAULT_TITLE
    else:
        sheet = f"План {_day_words(day)}"
        title = f"План на {_day_words(day)}"
        if document.get("from_default"):
            title += " (за типовим планом)"
    stamp = f"Сформовано {now_kyiv():%d.%m.%Y %H:%M} — {author.full_name}"
    return Export(sheet, title, stamp, plan, unplaced, free)


def _width(headers: list[str], rows: list[list[Any]], col: int) -> int:
    longest = max([len(headers[col])] + [len(str(row[col])) for row in rows])
    return min(max(longest + 2, 5), 60)


def _sheet(
    workbook: xlsxwriter.Workbook,
    formats: dict[str, Any],
    name: str,
    export: Export,
    headers: list[str],
    rows: list[list[Any]],
) -> None:
    sheet = workbook.add_worksheet(name)
    last = len(headers) - 1
    sheet.merge_range(0, 0, 0, last, f"{export.title}. {export.stamp}", formats["title"])
    sheet.set_row(0, 24)
    for col, header in enumerate(headers):
        sheet.write(1, col, header, formats["header"])
        sheet.set_column(col, col, _width(headers, rows, col))
    for r, row in enumerate(rows, start=2):
        for col, value in enumerate(row):
            sheet.write(r, col, value, formats["number" if col == 0 else "cell"])
    sheet.freeze_panes(2, 0)
    sheet.set_landscape()
    sheet.set_paper(9)  # A4
    sheet.fit_to_pages(1, 0)
    sheet.repeat_rows(1)


def build(export: Export) -> io.BytesIO:
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True, **SAFE_STRINGS})
    formats = {
        "title": workbook.add_format(
            {"bold": True, "font_size": 12, "valign": "vcenter", "bg_color": "#D9E1F2"}
        ),
        "header": workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "fg_color": "#4CAF50",
                "font_color": "white",
                "border": 1,
            }
        ),
        "cell": workbook.add_format({"valign": "vcenter", "border": 1}),
        "number": workbook.add_format({"align": "center", "valign": "vcenter", "border": 1}),
    }
    _sheet(workbook, formats, export.sheet, export, PLAN_HEADERS, export.plan)
    _sheet(workbook, formats, UNPLACED_SHEET, export, UNPLACED_HEADERS, export.unplaced)
    _sheet(workbook, formats, FREE_SHEET, export, FREE_HEADERS, export.free)
    workbook.close()
    output.seek(0)
    return output


async def workbook(db: AsyncSession, day: date | None, author: Worker) -> io.BytesIO:
    export = await collect(db, day, author)
    return await asyncio.to_thread(build, export)
