"""«Явка» by «Оформлення» for a day or a period, one kind or several («Ж-9»).

P-138 D4 as amended by P-148 «P-138a». The day's own merge
(`admin_reports.get_attendance_rows`) and the period's (`period_daybook.collect`)
are read exactly as the plain downloads read them, and each (person, day) row
is filed by the kind that held on ITS day — `employment_history.kinds_on`,
never today's card. Nothing here merges a mark: the rule stays in
`core/timesheet.py` (`tests/test_timesheet_merge.py`).

- **The lists.** `official`, `unofficial`, `trainee` and `none` — a row with no
  kind that day, or a deleted person's pooled row (`_worker_id` 0) — so the
  four always add up to the plain «Явка». Any one to four of them, in the
  card's order whatever order they were asked in.
- **One sheet «Явка», in the house order** («посада → прізвище → id»,
  invariant 28): the kind never enters the sort key, and a combined list is
  not cut into blocks. With more than one kind the sheet gains «Оформлення»
  (the day's kind in the card's words) before «Примітка».
- **«Примітка» — the owner's rule:** the next change after the row's day,
  «з 14.11.2026 — Офіційно», on the hours warning's soft yellow; present only
  when at least one row has a note.
- **Nothing about other kinds** reaches a file of one kind: no column, no
  count. Nobody of the chosen kinds → a 404 sentence, never an empty workbook.

The office column rides on `EXPORT_SALARY` (the routes' gate); the 17:40
file, Drive and the plain downloads never carry it.
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Iterable
from datetime import date

import xlsxwriter
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import EMPLOYMENT_KIND_LABELS
from core.stealth import NO_MASK, StealthMask
from services import employment_history, period_daybook
from services.admin_reports import get_attendance_rows
from services.employment_history import Entry, KindOnDay
from services.excel_service import (
    ROW_WORKER_ID,
    SAFE_STRINGS,
    generate_shift_report_buffer,
)
from services.spec_order import spec_priority_map

NONE = "none"
# The card's order: the files are named, titled and journaled in it.
ORDER = ("official", "unofficial", "trainee", NONE)

KIND_COLUMN = "Оформлення"
NOTE_COLUMN = "Примітка"

# (file word, title word, journal word, the list's own label) per list.
_WORDS: dict[str, tuple[str, str, str, str]] = {
    "official": ("офіційні", "ОФІЦІЙНІ", "офіційні", "Офіційні"),
    "unofficial": ("неофіційні", "НЕОФІЦІЙНІ", "неофіційні", "Неофіційні"),
    "trainee": ("стажери", "СТАЖЕРИ", "стажери", "Стажери"),
    NONE: ("без_оформлення", "БЕЗ ОФОРМЛЕННЯ", "без оформлення", "Не вказано"),
}

UNKNOWN_EMPLOYMENT = "Невідоме оформлення - оберіть зі списку"
NO_EMPLOYMENT = "Оберіть оформлення - хоча б одне"


def chosen(values: Iterable[str]) -> tuple[str, ...]:
    """The asked lists, repeats collapsed, in the card's order; 422 otherwise."""
    asked = set(values)
    if not asked:
        raise HTTPException(status_code=422, detail=NO_EMPLOYMENT)
    if asked - set(ORDER):
        raise HTTPException(status_code=422, detail=UNKNOWN_EMPLOYMENT)
    return tuple(kind for kind in ORDER if kind in asked)


def kind_words(kind: str | None) -> str:
    """The card's words for a kind; «Не вказано» for none."""
    return EMPLOYMENT_KIND_LABELS.get(kind or "", "Не вказано")


def file_part(kinds: tuple[str, ...]) -> str:
    if len(kinds) == len(ORDER):
        return "за_оформленням"
    return "_".join(_WORDS[kind][0] for kind in kinds)


def _joined(words: list[str], last: str) -> str:
    if len(words) == 1:
        return words[0]
    return f"{', '.join(words[:-1])} {last} {words[-1]}"


def title_part(kinds: tuple[str, ...]) -> str:
    """«ОФІЦІЙНІ», «ОФІЦІЙНІ І СТАЖЕРИ», «…, … І …», «ЗА ОФОРМЛЕННЯМ»."""
    if len(kinds) == len(ORDER):
        return "ЗА ОФОРМЛЕННЯМ"
    return _joined([_WORDS[kind][1] for kind in kinds], "І")


def journal_part(kinds: tuple[str, ...]) -> str:
    return ", ".join(_WORDS[kind][2] for kind in kinds)


def day_file_name(target_date: date, mode: str, kinds: tuple[str, ...]) -> str:
    prefix = "Явка_проміжна" if mode == "preview" else "Явка"
    return f"{prefix}_{target_date.isoformat()}_{file_part(kinds)}.xlsx"


def period_file_name(start: date, end: date, kinds: tuple[str, ...]) -> str:
    return f"Явка_{start.isoformat()}_{end.isoformat()}_{file_part(kinds)}.xlsx"


def _empty(when: str, kinds: tuple[str, ...]) -> HTTPException:
    quoted = _joined([f"«{kind_words(None if k == NONE else k)}»" for k in kinds], "чи")
    return HTTPException(
        status_code=404,
        detail=(
            f"{when} у явці немає людей з оформленням {quoted} - оберіть інше оформлення або дату"
        ),
    )


def note(next_change: Entry | None) -> str:
    """«з 14.11.2026 — Офіційно», or nothing when the kind still holds."""
    if next_change is None:
        return ""
    return f"з {next_change.valid_from:%d.%m.%Y} - {kind_words(next_change.kind)}"


def _list_of(held: KindOnDay | None) -> str:
    kind = held.kind if held is not None else None
    return kind or NONE


def _filed(
    rows: list[tuple[date, dict]],
    held: dict[tuple[int, date], KindOnDay],
    kinds: tuple[str, ...],
) -> list[tuple[date, dict, str]]:
    """(day, a copy of the row with the two columns, its list) for the chosen lists."""
    combined = len(kinds) > 1
    filed = []
    for day, row in rows:
        worker_id = int(row.get(ROW_WORKER_ID) or 0)
        on_day = held.get((worker_id, day)) if worker_id else None
        listed = _list_of(on_day)
        if listed not in kinds:
            continue
        line = dict(row)
        if combined:
            line[KIND_COLUMN] = kind_words(on_day.kind if on_day is not None else None)
        line[NOTE_COLUMN] = note(on_day.next_change if on_day is not None else None)
        filed.append((day, line, listed))
    # «Примітка» exists only when at least one row has a note.
    if not any(line[NOTE_COLUMN] for _, line, _ in filed):
        for _, line, _ in filed:
            del line[NOTE_COLUMN]
    return filed


def _totals(filed: list[tuple[date, dict, str]], kinds: tuple[str, ...]) -> list[tuple[str, str]]:
    present = sum(1 for _, line, _ in filed if line.get("Явка") == "Так")
    totals = [
        ("Разом присутні", f"{present} чол."),
        ("Відсутні", f"{len(filed) - present} чол."),
        ("Усього у списку", f"{len(filed)} чол."),
    ]
    if len(kinds) > 1:
        totals += [
            (_WORDS[kind][3], f"{sum(1 for *_, listed in filed if listed == kind)} чол.")
            for kind in kinds
        ]
    return totals


async def day_file(
    db: AsyncSession,
    target_date: date,
    mode: str,
    kinds: tuple[str, ...],
    mask: StealthMask = NO_MASK,
) -> io.BytesIO:
    """The day's «Явка» of the chosen lists — the plain file's builder, two keywords on."""
    rows = await get_attendance_rows(db, target_date, include_drafts=(mode == "preview"), mask=mask)
    held = await employment_history.kinds_on(
        db, (int(row.get(ROW_WORKER_ID) or 0) for row in rows), [target_date]
    )
    filed = _filed([(target_date, row) for row in rows], held, kinds)
    if not filed:
        raise _empty(f"За {target_date:%d.%m.%Y}", kinds)
    spec_priority = await spec_priority_map(db)
    # The builder is untyped (it predates the annotations); the return is its BytesIO.
    buffer: io.BytesIO = await asyncio.to_thread(
        generate_shift_report_buffer,
        [line for _, line, _ in filed],
        [],
        target_date,
        spec_priority,
        title_suffix=title_part(kinds),
        list_totals=_totals(filed, kinds),
    )
    buffer.seek(0)
    return buffer


async def period_file(
    db: AsyncSession,
    start: date,
    end: date,
    kinds: tuple[str, ...],
    mask: StealthMask = NO_MASK,
) -> io.BytesIO:
    """The period's «Явка» of the chosen lists, each row filed by its own day."""
    book = await period_daybook.collect(db, start, end, mask)
    if len(book.empty_days) == (end - start).days + 1:
        raise HTTPException(
            status_code=404,
            detail="Закритих змін за цей період не знайдено - оберіть інші дати",
        )
    held = await employment_history.kinds_on(
        db,
        (int(row.get(ROW_WORKER_ID) or 0) for _, row in book.attendance),
        {day for day, _ in book.attendance},
    )
    filed = _filed(book.attendance, held, kinds)
    if not filed:
        raise _empty(f"З {start:%d.%m.%Y} по {end:%d.%m.%Y}", kinds)
    return await asyncio.to_thread(build_period, book, filed, title_part(kinds))


def build_period(
    book: period_daybook.DayBook, filed: list[tuple[date, dict, str]], suffix: str
) -> io.BytesIO:
    """One sheet «Явка». Synchronous — the caller runs it through `asyncio.to_thread`."""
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
    # The soft yellow of the one-day sheet's hours warning.
    note_cell = workbook.add_format(
        {**base, "align": "left", "bold": True, "font_color": "#9C6500", "bg_color": "#FFF2CC"}
    )
    date_format = workbook.add_format({**base, "align": "center", "num_format": "dd.mm.yyyy"})
    small = workbook.add_format({"italic": True, "font_size": 9, "align": "left"})

    extra = [name for name in (KIND_COLUMN, NOTE_COLUMN) if name in filed[0][1]]
    headers = [*period_daybook.ATTENDANCE_HEADERS, *extra]
    ws = workbook.add_worksheet(period_daybook.ATTENDANCE_SHEET)
    ws.merge_range(
        0,
        0,
        0,
        len(headers) - 1,
        f"ЯВКА З {book.start:%d.%m.%Y} ПО {book.end:%d.%m.%Y} · {suffix}",
        title_format,
    )
    for col, name in enumerate(headers):
        ws.write(1, col, name, header_format)
    row = 2
    for day, line, _ in filed:
        ws.write_datetime(row, 0, day, date_format)
        ws.write_string(row, 1, str(line["Працівник"]), left)
        ws.write_string(row, 2, str(line["Спеціалізація"]), cell)
        ws.write_string(row, 3, str(line["Явка"]), cell)
        ws.write_string(row, 4, str(line["Відпрацьовані години"]), cell)
        ws.write_string(row, 5, str(line["Коментарі"]), left)
        for offset, name in enumerate(extra, start=6):
            value = str(line[name])
            if name == NOTE_COLUMN and value:
                ws.write_string(row, offset, value, note_cell)
            else:
                ws.write_string(row, offset, value, cell)
        row += 1
    if book.empty_days:
        days = ", ".join(f"{day:%d.%m}" for day in book.empty_days)
        ws.write_string(row + 1, 0, f"Днів без зданих змін: {len(book.empty_days)} ({days})", small)
    widths = [12, 35, 22, 14, 20, 50] + [16 if name == KIND_COLUMN else 26 for name in extra]
    for col, width in enumerate(widths):
        ws.set_column(col, col, width)
    ws.freeze_panes(2, 0)
    workbook.close()
    output.seek(0)
    return output
