"""«Відвантаження»: every truck that left the plant, found by anything on it («ЗВ-10», P-211).

Until now a truck could be read only inside its own order, so finding which
order a waybill number belongs to meant opening orders one by one. This is the
list over all of them: one row per truck, newest first, with one search box.

**The read is bounded whatever is asked** (invariant 20). A page is at most
`PAGE_MAX` trucks by keyset on `(sent_at, id)`, the order the index of that
shape serves; the rows and the scans are read for the page's trucks only. With
nothing typed and no dates it covers the last `DEFAULT_DAYS` days and says so
(`period_default`), so the screen never presents a part as the whole.

**The search.** The text is split on spaces and every word must match something
on the truck: the waybill number, the order's id or stored number, the
customer or the customer's number, an article, who sent it, the note. A word
shaped like a date is a day or a month of the sending in Kyiv time:
`14.12` (that day of any year), `14.12.2026`, `12.2026`.

**The line above the list** (`summary`) is counted over the same WHERE as the
list, not over the page. It counts live rows only: a voided truck is listed,
because the paper exists, and adds nothing to the totals. «Without a waybill»
is the order page's own rule (`order_reads.without_waybill`): a live truck
with neither a number nor a scan of the paper.

Read only.
"""

import base64
import binascii
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import (
    ColumnElement,
    String,
    and_,
    cast,
    exists,
    func,
    literal,
    not_,
    or_,
    select,
    tuple_,
)
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.stealth import NO_MASK, StealthMask, copied_name, mask_authors
from core.timeutils import start_of_day_kyiv, to_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    ProductionOrder,
    ProductionOrderFile,
    ProductionOrderItem,
    ProductionOrderShipment,
    ProductionOrderTruck,
)

PAGE_DEFAULT = 50
PAGE_MAX = 200
DEFAULT_DAYS = 90
# Each word is one more set of conditions; a search is a handful of them.
WORDS_MAX = 10

WaybillFilter = Literal["any", "with", "without"]

TOO_MANY_WORDS = f"У пошуку до {WORDS_MAX} слів"
PERIOD_REVERSED = "Початок періоду пізніше за його кінець"
BAD_CURSOR = "Не вдалося продовжити список. Оновіть сторінку"

_DAY = re.compile(r"(\d{2})\.(\d{2})")
_FULL_DAY = re.compile(r"(\d{2})\.(\d{2})\.(20\d{2})")
_MONTH = re.compile(r"(\d{2})\.(20\d{2})")
# How an order is written by hand: «№12», «#12».
_NUMBER_SIGNS = "№#"


def _days(first: date, after: date) -> ColumnElement[bool]:
    """The trucks sent in `[first, after)`, whole Kyiv days."""
    return and_(
        ProductionOrderTruck.sent_at >= start_of_day_kyiv(first),
        ProductionOrderTruck.sent_at < start_of_day_kyiv(after),
    )


def date_word(word: str) -> ColumnElement[bool] | None:
    """The condition for a word shaped like a date; None for a word that is text.

    A shape that names no real day («45.13») is text: somebody may well have
    typed it on a waybill.
    """
    try:
        if found := _FULL_DAY.fullmatch(word):
            day = date(int(found[3]), int(found[2]), int(found[1]))
            return _days(day, day + timedelta(days=1))
        if found := _MONTH.fullmatch(word):
            first = date(int(found[2]), int(found[1]), 1)
            return _days(first, (first + timedelta(days=31)).replace(day=1))
        if found := _DAY.fullmatch(word):
            # 2000 was a leap year, so «29.02» is a day.
            date(2000, int(found[2]), int(found[1]))
            local = func.timezone("Europe/Kyiv", ProductionOrderTruck.sent_at)
            return func.to_char(local, "DD.MM") == word
    except ValueError:
        return None
    return None


def _on_truck(condition: ColumnElement[bool]) -> ColumnElement[bool]:
    """A row of the truck, voided or not, meets `condition`."""
    return exists(
        select(ProductionOrderShipment.id).where(
            ProductionOrderShipment.truck_id == ProductionOrderTruck.id, condition
        )
    )


def text_word(word: str, mask: StealthMask = NO_MASK) -> ColumnElement[bool]:
    """Any of the truck's texts holds the word; `%` and `_` are the characters themselves.

    Who shipped is not searched where the reader reads «приховано» instead, by
    the id or by the name (`StealthMask.author`): the count under the search
    would answer the name the row leaves out («Ж-15c»).
    """
    shipper = ProductionOrderShipment.shipped_by_id

    def holds(column: Any) -> ColumnElement[bool]:
        found: ColumnElement[bool] = column.icontains(word, autoescape=True)
        return found

    number = word.strip(_NUMBER_SIGNS)
    article = exists(
        select(ProductionOrderShipment.id)
        .join(ProductionOrderItem, ProductionOrderItem.id == ProductionOrderShipment.item_id)
        .join(BatteryConfig, BatteryConfig.id == ProductionOrderItem.battery_id)
        .where(
            ProductionOrderShipment.truck_id == ProductionOrderTruck.id,
            holds(BatteryConfig.name),
        )
    )
    return or_(
        holds(ProductionOrderTruck.waybill_number),
        # The id whole, as text: «12» is the order № 12, and a twenty-digit
        # waybill typed here must not overflow an integer comparison.
        cast(ProductionOrder.id, String) == number,
        holds(ProductionOrder.order_number),
        holds(ProductionOrder.customer),
        holds(ProductionOrder.external_number),
        article,
        _on_truck(
            or_(
                and_(
                    holds(ProductionOrderShipment.shipped_by_name),
                    func.btrim(ProductionOrderShipment.shipped_by_name).not_in(mask.names),
                    or_(shipper.is_(None), shipper.not_in(mask.ids)),
                ),
                holds(ProductionOrderShipment.note),
            )
        ),
    )


def _live() -> ColumnElement[bool]:
    """At least one row of the truck is not voided."""
    return _on_truck(ProductionOrderShipment.voided_at.is_(None))


def _has_paper() -> ColumnElement[bool]:
    """A waybill number or a scan of it hangs on the truck."""
    return or_(
        ProductionOrderTruck.waybill_number.is_not(None),
        exists(
            select(ProductionOrderFile.id).where(
                ProductionOrderFile.truck_id == ProductionOrderTruck.id,
                # «ЗВ-16»: a scan taken off is no paper.
                ProductionOrderFile.voided_at.is_(None),
            )
        ),
    )


def _owes_paper() -> ColumnElement[bool]:
    return and_(_live(), not_(_has_paper()))


def _where(
    words: list[str],
    date_from: date | None,
    date_to: date | None,
    waybill: WaybillFilter,
    mask: StealthMask = NO_MASK,
) -> list[ColumnElement[bool]]:
    """The one WHERE the page and the summary both read."""
    found: list[ColumnElement[bool]] = []
    if date_from is not None:
        found.append(ProductionOrderTruck.sent_at >= start_of_day_kyiv(date_from))
    if date_to is not None:
        found.append(ProductionOrderTruck.sent_at < start_of_day_kyiv(date_to + timedelta(days=1)))
    for word in words:
        day = date_word(word)
        found.append(day if day is not None else text_word(word, mask))
    if waybill == "with":
        found.append(_has_paper())
    elif waybill == "without":
        found.append(_owes_paper())
    return found


def encode_cursor(sent_at: datetime, truck_id: int) -> str:
    """The last row of a page, opaque: the next page starts right after it."""
    return base64.urlsafe_b64encode(f"{sent_at.isoformat()}|{truck_id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii")
        at, _, truck_id = raw.partition("|")
        moment = datetime.fromisoformat(at)
        number = int(truck_id)
    except (ValueError, binascii.Error):
        raise ValidationError(BAD_CURSOR) from None
    if moment.tzinfo is None or not 2000 <= moment.year < 2100 or not 0 < number < 2**31:
        raise ValidationError(BAD_CURSOR)
    return moment, number


async def _summary(db: AsyncSession, where: list[ColumnElement[bool]]) -> dict[str, int]:
    """«Відправок N · виробів M · без ТТН K» over everything the filter matches."""
    matched = (
        select(ProductionOrderTruck.id)
        .join(ProductionOrder, ProductionOrder.id == ProductionOrderTruck.order_id)
        .where(*where)
        .subquery()
    )
    trucks, pieces = (
        (
            await db.execute(
                select(
                    func.count(func.distinct(ProductionOrderShipment.truck_id)),
                    func.coalesce(func.sum(ProductionOrderShipment.quantity), 0),
                )
                .join(matched, matched.c.id == ProductionOrderShipment.truck_id)
                .where(ProductionOrderShipment.voided_at.is_(None))
            )
        )
        .tuples()
        .one()
    )
    without = await db.scalar(
        select(func.count())
        .select_from(ProductionOrderTruck)
        .join(ProductionOrder, ProductionOrder.id == ProductionOrderTruck.order_id)
        .where(*where, _owes_paper())
    )
    return {"trucks": int(trucks), "pieces": int(pieces), "without_waybill": int(without or 0)}


async def _rows_of(db: AsyncSession, truck_ids: list[int]) -> dict[int, list[Any]]:
    """truck id → its article rows as written, the oldest first."""
    out: dict[int, list[Any]] = defaultdict(list)
    if not truck_ids:
        return out
    rows = await db.execute(
        select(
            ProductionOrderShipment,
            ProductionOrderItem.battery_id,
            BatteryConfig.name,
        )
        .join(ProductionOrderItem, ProductionOrderItem.id == ProductionOrderShipment.item_id)
        .join(BatteryConfig, BatteryConfig.id == ProductionOrderItem.battery_id)
        .where(ProductionOrderShipment.truck_id.in_(truck_ids))
        .order_by(ProductionOrderShipment.id)
    )
    for row in rows.all():
        out[row[0].truck_id].append(row)
    return out


async def _scans_of(db: AsyncSession, truck_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """truck id → the live scans of the waybill hanging on it, oldest first.

    «ЗВ-16»: the register's clip names how many and opens each, so the row
    carries the file's id, name and size (never the bytes: `data` is deferred).
    A scan taken off is not listed here; the order page keeps it, struck through.
    """
    if not truck_ids:
        return {}
    rows = await db.execute(
        select(
            ProductionOrderFile.truck_id,
            ProductionOrderFile.id,
            ProductionOrderFile.filename,
            ProductionOrderFile.size_bytes,
        )
        .where(
            ProductionOrderFile.truck_id.in_(truck_ids),
            ProductionOrderFile.voided_at.is_(None),
        )
        .order_by(ProductionOrderFile.uploaded_at, ProductionOrderFile.id)
    )
    out: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for truck_id, file_id, filename, size in rows.all():
        if truck_id is not None:
            out[int(truck_id)].append({"id": file_id, "filename": filename, "size_bytes": size})
    return out


def _iso(value: datetime | None) -> str | None:
    return None if value is None else to_kyiv(value).isoformat()


def _truck_row(
    truck: ProductionOrderTruck,
    order: ProductionOrder,
    rows: list[Any],
    scans: list[dict[str, Any]],
) -> dict[str, Any]:
    """One line of the register; the sender and the note are the truck's first row's."""
    live = []
    voided = []
    for shipment, battery_id, name in rows:
        line = {
            "shipment_id": shipment.id,
            "item_id": shipment.item_id,
            "battery_id": battery_id,
            "article": name,
            "quantity": shipment.quantity,
        }
        if shipment.voided_at is None:
            live.append(line)
        else:
            voided.append(
                {
                    **line,
                    "voided_at": _iso(shipment.voided_at),
                    "voided_by_name": copied_name(shipment.voided_by_name, shipment.voided_by_id),
                    "void_reason": shipment.void_reason,
                }
            )
    first = rows[0][0] if rows else None
    return {
        "id": truck.id,
        "number": truck.number,
        "sent_at": _iso(truck.sent_at),
        "sent_by_name": (
            copied_name(first.shipped_by_name, first.shipped_by_id) if first is not None else ""
        ),
        "note": first.note if first is not None else None,
        "waybill_number": truck.waybill_number,
        "scans": len(scans),
        "scan_files": scans,
        "rows": live,
        "voided_rows": voided,
        "total": sum(line["quantity"] for line in live),
        "voided": bool(rows) and not live,
        "order": {
            "id": order.id,
            "order_number": order.order_number,
            "customer": order.customer,
            "external_number": order.external_number,
            "status": order.status,
        },
    }


async def register(
    db: AsyncSession,
    *,
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    waybill: WaybillFilter = "any",
    limit: int = PAGE_DEFAULT,
    cursor: str | None = None,
    mask: StealthMask = NO_MASK,
) -> dict[str, Any]:
    """One page of trucks, the totals of everything the filter matches, the next cursor."""
    words = (q or "").split()
    if len(words) > WORDS_MAX:
        raise ValidationError(TOO_MANY_WORDS)
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValidationError(PERIOD_REVERSED)
    period_default = not words and date_from is None and date_to is None
    if period_default:
        # Today and the days before it, `DEFAULT_DAYS` in all.
        date_from = today_kyiv() - timedelta(days=DEFAULT_DAYS - 1)
    where = _where(words, date_from, date_to, waybill, mask)

    page = (
        select(ProductionOrderTruck, ProductionOrder)
        .join(ProductionOrder, ProductionOrder.id == ProductionOrderTruck.order_id)
        .where(*where)
        .order_by(ProductionOrderTruck.sent_at.desc(), ProductionOrderTruck.id.desc())
    )
    if cursor:
        last_at, last_id = decode_cursor(cursor)
        page = page.where(
            tuple_(ProductionOrderTruck.sent_at, ProductionOrderTruck.id)
            < tuple_(literal(last_at), literal(last_id))
        )
    size = min(max(1, limit), PAGE_MAX)
    # One more than the page: its presence is the next page.
    found = list((await db.execute(page.limit(size + 1))).tuples().all())
    shown = found[:size]
    ids = [truck.id for truck, _ in shown]
    rows = await _rows_of(db, ids)
    scans = await _scans_of(db, ids)
    last = shown[-1][0] if len(found) > size else None
    return {
        "trucks": mask_authors(
            [
                _truck_row(truck, order, rows.get(truck.id, []), scans.get(truck.id, []))
                for truck, order in shown
            ],
            mask,
        ),
        "summary": await _summary(db, where),
        "next_cursor": encode_cursor(last.sent_at, last.id) if last is not None else None,
        "period_default": period_default,
        "date_from": date_from.isoformat() if date_from is not None else None,
        "date_to": date_to.isoformat() if date_to is not None else None,
    }
