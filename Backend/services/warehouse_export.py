"""«Склад» as a workbook for a period («Ж-4a», decision 7).

`GET /api/v1/director/export/warehouse.xlsx?date_from=&date_to=[&warehouse_id=]`
-- the «Excel за період» button on «Рухи». Two sheets:

- «Залишки» — every material with a column per warehouse and the total, as
  they stand at the moment of the download (the shelves have no history of
  their own; the ledger on the next sheet is how a past balance is read).
- «Рухи» — every ledger row of the period, oldest first, each transfer leg
  naming both warehouses.

A warehouse filter narrows both: its own column beside the total, its own
rows. Both dates are required, 92 days at most (the history's own cap), and
the rows are counted against `MAX_EXPORT_ROWS` before any is loaded
(invariant 20) — 413 past either.

xlsxwriter in memory with `SAFE_STRINGS`, as every workbook this server
writes, built in a worker thread (invariant 21); a frozen header and an
autofilter on each sheet.
"""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import xlsxwriter
from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import NotFoundError, ValidationError
from core.serials import SERIAL_RE
from core.timeutils import now_kyiv, to_kyiv
from database.models import Material, MaterialStock, Warehouse, Worker
from services import warehouse_service
from services.admin_reports import MAX_EXPORT_ROWS
from services.excel_service import SAFE_STRINGS

STOCK_SHEET = "Залишки"
MOVES_SHEET = "Рухи"
STOCK_FIXED = ["Матеріал", "Вид", "Од."]
TOTAL = "Разом"
MOVES_HEADERS = [
    "Дата",
    "Час",
    "Тип",
    "Матеріал",
    "Од.",
    "Кількість",
    "Склад",
    "Звідки → куди",
    "Хто записав",
    "Кому / від кого",
    "Коментар",
    "Замовлення №",
    "Виріб",
]
MOVES_WIDTHS = [12, 7, 13, 34, 7, 11, 18, 30, 24, 24, 50, 13, 12]
STOCK_TITLE = "Залишки на {at}"
MOVES_TITLE = "Рухи складу за {start} - {end}"
ALL_WAREHOUSES = "усі склади"
ONE_WAREHOUSE = "склад «{name}»"

NEED_BOTH_DAYS = "Оберіть період: дату початку і дату кінця"
NO_WAREHOUSE = "Склад не знайдено - оновіть сторінку"


def _count(n: int) -> str:
    """«200 000» rather than «200000» or «200,000»."""
    return f"{n:,}".replace(",", " ")


TOO_MANY = (
    "За цей період {total} рухів - забагато для одного файлу. "
    f"Звузьте період (ліміт - {_count(MAX_EXPORT_ROWS)} рядків)."
)


@dataclass(frozen=True)
class Export:
    start: date
    end: date
    at: datetime
    scope: str
    warehouses: list[tuple[int, str]]
    stock: list[dict[str, Any]]
    # The period's rows as read, shaped by `build` in the worker thread: up to
    # MAX_EXPORT_ROWS dicts are no work for the event loop (invariant 21).
    moves: warehouse_service.LedgerRead
    sees_hidden: bool


def _words(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def file_name(export: Export) -> str:
    return f"Склад_{export.start.isoformat()}_{export.end.isoformat()}.xlsx"


async def collect(
    db: AsyncSession,
    date_from: str | None,
    date_to: str | None,
    warehouse_id: int | None,
    *,
    viewer: Worker,
) -> Export:
    """Refuse first (422 / 413), then read the shelves and the period's rows.

    «Рухи» masks hidden people for a viewer below the stealth gate exactly as
    the screen does — the file is the same read in another shape.
    """
    start, end = warehouse_service.parse_day(date_from), warehouse_service.parse_day(date_to)
    if start is None or end is None:
        raise ValidationError(NEED_BOTH_DAYS)
    start, end = warehouse_service.period(start, end)

    scope = ALL_WAREHOUSES
    if warehouse_id is not None:
        chosen = await db.get(Warehouse, warehouse_id)
        if chosen is None:
            raise NotFoundError(NO_WAREHOUSE)
        scope = ONE_WAREHOUSE.format(name=chosen.name)

    where = warehouse_service.ledger_filters(start, end, warehouse_id)
    total = await warehouse_service.count_ledger(db, where)
    if total > MAX_EXPORT_ROWS:
        raise HTTPException(status_code=413, detail=TOO_MANY.format(total=_count(total)))

    # The columns: the chosen warehouse, or every active one plus any switched
    # off that still holds something (it cannot today; the file would rather
    # show a stray shelf than hide it).
    stocked = select(MaterialStock.warehouse_id).where(MaterialStock.quantity != 0)
    columns_q = select(Warehouse.id, Warehouse.name).order_by(Warehouse.id)
    if warehouse_id is not None:
        columns_q = columns_q.where(Warehouse.id == warehouse_id)
    else:
        columns_q = columns_q.where(or_(Warehouse.is_active.is_(True), Warehouse.id.in_(stocked)))
    warehouses = [(int(i), str(n)) for i, n in (await db.execute(columns_q)).all()]

    shelves: dict[tuple[int, int], Decimal] = {
        (m, w): Decimal(q)
        for m, w, q in (
            await db.execute(
                select(
                    MaterialStock.material_id, MaterialStock.warehouse_id, MaterialStock.quantity
                )
            )
        ).all()
    }
    kinds = await warehouse_service.kind_labels(db)
    stock = [
        {
            "name": material.name,
            "kind": kinds.get(material.kind, "") if material.kind else "",
            "unit": material.unit,
            "shelves": [float(shelves.get((material.id, w), Decimal(0))) for w, _ in warehouses],
            # The material's whole stock, whichever column the file shows.
            "total": float(material.current_stock),
        }
        for material in (await db.execute(select(Material).order_by(Material.name))).scalars()
    ]
    moves = await warehouse_service.ledger_read(
        db, where, MAX_EXPORT_ROWS, newest_first=False, with_media=False
    )
    return Export(
        start,
        end,
        now_kyiv(),
        scope,
        warehouses,
        stock,
        moves,
        warehouse_service.sees_hidden(viewer),
    )


def _transfer_words(row: dict[str, Any]) -> str:
    transfer = row.get("transfer")
    if not transfer:
        return ""
    source = (transfer.get("from") or {}).get("name") or "?"
    target = (transfer.get("to") or {}).get("name") or "?"
    return f"{source} → {target}"


def build(export: Export) -> io.BytesIO:
    rows = warehouse_service.shape_ledger(export.moves, sees_hidden=export.sees_hidden)
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True, **SAFE_STRINGS})
    title = workbook.add_format({"bold": True, "font_size": 13, "valign": "vcenter"})
    header = workbook.add_format(
        {
            "bold": True,
            "align": "center",
            "valign": "vcenter",
            "fg_color": "#4CAF50",
            "font_color": "white",
            "border": 1,
            "text_wrap": True,
        }
    )
    cell = workbook.add_format({"valign": "top", "border": 1})
    wrapped = workbook.add_format({"valign": "top", "border": 1, "text_wrap": True})
    number = workbook.add_format({"valign": "top", "border": 1, "num_format": "#,##0.####"})
    bold_number = workbook.add_format(
        {"valign": "top", "border": 1, "num_format": "#,##0.####", "bold": True}
    )
    day = workbook.add_format({"valign": "top", "border": 1, "num_format": "dd.mm.yyyy"})

    # «Залишки»
    sheet = workbook.add_worksheet(STOCK_SHEET)
    sheet.write(0, 0, STOCK_TITLE.format(at=export.at.strftime("%d.%m.%Y %H:%M")), title)
    sheet.write(1, 0, export.scope)
    headers = [*STOCK_FIXED, *(name for _, name in export.warehouses), TOTAL]
    widths = [34, 16, 7, *(14 for _ in export.warehouses), 14]
    for col, (name, width) in enumerate(zip(headers, widths, strict=True)):
        sheet.write(2, col, name, header)
        sheet.set_column(col, col, width)
    for r, item in enumerate(export.stock, start=3):
        sheet.write(r, 0, item["name"], cell)
        sheet.write(r, 1, item["kind"], cell)
        sheet.write(r, 2, item["unit"], cell)
        for c, quantity in enumerate(item["shelves"], start=3):
            sheet.write_number(r, c, quantity, number)
        sheet.write_number(r, 3 + len(item["shelves"]), item["total"], bold_number)
    sheet.freeze_panes(3, 1)
    sheet.autofilter(2, 0, 2 + len(export.stock), len(headers) - 1)

    # «Рухи»
    moves = workbook.add_worksheet(MOVES_SHEET)
    moves.write(
        0,
        0,
        MOVES_TITLE.format(start=_words(export.start), end=_words(export.end)),
        title,
    )
    moves.write(1, 0, export.scope)
    for col, (name, width) in enumerate(zip(MOVES_HEADERS, MOVES_WIDTHS, strict=True)):
        moves.write(2, col, name, header)
        moves.set_column(col, col, width)
    for r, row in enumerate(rows, start=3):
        at = to_kyiv(datetime.fromisoformat(row["at"])) if row["at"] else None
        if at is not None:
            moves.write_datetime(r, 0, at.replace(tzinfo=None, hour=0, minute=0, second=0), day)
            moves.write(r, 1, at.strftime("%H:%M"), cell)
        else:
            moves.write(r, 0, "", cell)
            moves.write(r, 1, "", cell)
        moves.write(r, 2, row["type_label"], cell)
        moves.write(r, 3, row["material"]["name"], cell)
        moves.write(r, 4, row["material"]["unit"], cell)
        moves.write_number(r, 5, row["amount"], number)
        moves.write(r, 6, row["warehouse"]["name"], cell)
        moves.write(r, 7, _transfer_words(row), cell)
        moves.write(r, 8, row["actor"]["name"] or "", cell)
        moves.write(r, 9, (row["counterparty"] or {}).get("name") or "", cell)
        moves.write(r, 10, row["comment"] or "", wrapped)
        if row["order_id"] is not None:
            moves.write_number(r, 11, row["order_id"], cell)
        else:
            moves.write(r, 11, "", cell)
        # «З-12»: the pack's short number, as a number — what a person reads
        # off the label, and a cell Excel cannot strip leading zeros from.
        if row["unit_serial"] and SERIAL_RE.fullmatch(row["unit_serial"]):
            moves.write_number(r, 12, int(row["unit_serial"]), cell)
        else:
            moves.write(r, 12, row["unit_serial"] or "", cell)
    moves.freeze_panes(3, 0)
    moves.autofilter(2, 0, 2 + len(rows), len(MOVES_HEADERS) - 1)
    moves.set_landscape()
    moves.set_paper(9)  # A4
    moves.fit_to_pages(1, 0)
    moves.repeat_rows(2)

    workbook.close()
    output.seek(0)
    return output


async def workbook(
    db: AsyncSession,
    date_from: str | None,
    date_to: str | None,
    warehouse_id: int | None,
    *,
    viewer: Worker,
) -> tuple[io.BytesIO, str]:
    export = await collect(db, date_from, date_to, warehouse_id, viewer=viewer)
    return await asyncio.to_thread(build, export), file_name(export)
