"""Whether the shelf holds what an order needs («У-6», 02.10.2026).

The owner's «разместил → очікуйте → зелёный или красный»: an order's
components are totalled from the battery cards' needs (`card_needs`: the
typed `battery_specs` plus the cells line of the article, «Ж-10»), set against
the «Склад» book, and the answer is stored with the order when it is placed
or corrected (`stock_status`, `stock_report`) and re-read live on every screen that shows it.

The honest caveat, said on the order page too: the answer is as true as the
book. Arrivals are booked by hand on «Склад», and nothing leaves the shelf by
scan until «У-7» is switched on -- the foreman's book writes off by shift, and
its rows belong to no order. Two orders cannot both count one reel: each is set
against the stock left after every *other* order in work takes what it still
needs (`reserved`), and «still needs» is its total minus what the scans have
already written off for it (the «У-7» rows carry the order).

Nothing here writes: the latch that turns a short order green once and says
so is `order_service.recheck_short`.
"""

from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.strategy_options import _AbstractLoad

from core.timeutils import now_kyiv
from database.models import (
    BatteryConfig,
    Material,
    MaterialTransaction,
    ProductionOrder,
    ProductionOrderItem,
)
from services import card_needs

OK, SHORT, UNKNOWN = "ok", "short", "unknown"

# The order page lists what arrived for it; a hundred deliveries is a year of
# one order, and the list is bounded (invariant 20).
ARRIVALS_LIMIT = 100

ZERO = Decimal(0)

# One order's rows: (battery id, quantity, article).
Rows = list[tuple[int, int, str]]


def quantity_words(value: Decimal) -> str:
    """«500», «44,4» -- a stored Numeric(18, 4) as a person writes it."""
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _number(value: Decimal) -> float:
    # Quantities are Numeric(18, 4); four places survive a float exactly
    # enough for a screen, and the JSON has no decimal type.
    return float(value.quantize(Decimal("0.0001")))


async def _specs(
    db: AsyncSession, battery_ids: Iterable[int]
) -> tuple[dict[int, list[tuple[int, Decimal]]], set[int]]:
    """battery id → [(material id, per pack)], and the cards whose only line is the cells one.

    Through `card_needs` («Ж-10»), the one reader of a card's needs: the stored
    lines plus the cells line derived from the article.
    """
    found = await card_needs.needs_for(db, battery_ids)
    specs: dict[int, list[tuple[int, Decimal]]] = defaultdict(list)
    for battery_id, needs in found.items():
        specs[battery_id] = needs.lines
    return specs, {b for b, needs in found.items() if needs.derived_only}


async def _placed_rows(db: AsyncSession) -> dict[int, Rows]:
    """order id → its rows, for every order in work."""
    rows = await db.execute(
        select(
            ProductionOrderItem.order_id,
            ProductionOrderItem.battery_id,
            ProductionOrderItem.quantity,
            BatteryConfig.name,
        )
        .join(ProductionOrder, ProductionOrder.id == ProductionOrderItem.order_id)
        .join(BatteryConfig, BatteryConfig.id == ProductionOrderItem.battery_id)
        .where(ProductionOrder.status == "placed")
    )
    out: dict[int, Rows] = defaultdict(list)
    for order_id, battery_id, quantity, name in rows.all():
        out[order_id].append((battery_id, quantity, name))
    return out


async def _written_off(db: AsyncSession, order_ids: Iterable[int]) -> dict[int, dict[int, Decimal]]:
    """order id → material id → what the scans already took off the shelf for it («У-7»)."""
    ids = set(order_ids)
    out: dict[int, dict[int, Decimal]] = defaultdict(dict)
    if not ids:
        return out
    rows = await db.execute(
        select(
            MaterialTransaction.order_id,
            MaterialTransaction.material_id,
            func.sum(MaterialTransaction.amount),
        )
        .where(
            MaterialTransaction.tx_type == "AUTO_SPEND",
            MaterialTransaction.order_id.in_(ids),
            MaterialTransaction.material_id.is_not(None),
        )
        .group_by(MaterialTransaction.order_id, MaterialTransaction.material_id)
    )
    for order_id, material_id, total in rows.all():
        # A write-off is stored negative; what was taken is its opposite.
        out[order_id][material_id] = -Decimal(total or 0)
    return out


def _needs(
    rows: Rows, specs: dict[int, list[tuple[int, Decimal]]]
) -> tuple[dict[int, Decimal], list[str]]:
    """material id → the order's total need, and the articles with no bill of material."""
    need: dict[int, Decimal] = defaultdict(lambda: ZERO)
    missing: list[str] = []
    for battery_id, quantity, name in rows:
        lines = specs.get(battery_id)
        if not lines:
            missing.append(name)
            continue
        for material_id, per_unit in lines:
            need[material_id] += per_unit * quantity
    return dict(need), missing


def _remaining(need: dict[int, Decimal], taken: dict[int, Decimal]) -> dict[int, Decimal]:
    return {m: max(ZERO, n - taken.get(m, ZERO)) for m, n in need.items()}


class _Book:
    """Every order in work, its remaining need per material, and the shelf."""

    def __init__(
        self,
        rows: dict[int, Rows],
        specs: dict[int, list[tuple[int, Decimal]]],
        taken: dict[int, dict[int, Decimal]],
        materials: dict[int, Material],
        cells_only: set[int] | None = None,
    ) -> None:
        self.rows = rows
        self.specs = specs
        self.cells_only = cells_only or set()
        self.taken = taken
        self.materials = materials
        self.remaining: dict[int, dict[int, Decimal]] = {}
        self.reserved_total: dict[int, Decimal] = defaultdict(lambda: ZERO)
        for order_id, order_rows in rows.items():
            need, _ = _needs(order_rows, specs)
            left = _remaining(need, taken.get(order_id, {}))
            self.remaining[order_id] = left
            for material_id, amount in left.items():
                self.reserved_total[material_id] += amount

    def reserved_except(self, order_id: int | None) -> dict[int, Decimal]:
        own = self.remaining.get(order_id, {}) if order_id is not None else {}
        return {m: total - own.get(m, ZERO) for m, total in self.reserved_total.items()}

    def answer(self, rows: Rows, order_id: int | None) -> dict[str, Any]:
        need, missing = _needs(rows, self.specs)
        taken = self.taken.get(order_id, {}) if order_id is not None else {}
        reserved = self.reserved_except(order_id)
        found: list[tuple[Decimal, Material, dict[str, Any]]] = []
        for material_id, needed in need.items():
            material = self.materials.get(material_id)
            if material is None:
                continue
            written = taken.get(material_id, ZERO)
            still = max(ZERO, needed - written)
            in_stock = Decimal(material.current_stock or 0)
            held = reserved.get(material_id, ZERO)
            # Clamped at the order's own need: when other orders already hold
            # more than the shelf has, this order is short by what it needs,
            # not by the whole hole in the book.
            free = max(ZERO, in_stock - held)
            short = max(ZERO, still - free)
            found.append(
                (
                    short,
                    material,
                    {
                        "material_id": material_id,
                        "name": material.name,
                        "unit": material.unit,
                        "needed": _number(needed),
                        "written_off": _number(written),
                        "in_stock": _number(in_stock),
                        "reserved": _number(held),
                        "short": _number(short),
                    },
                )
            )
        # The short lines first: they are what the reader came for.
        found.sort(key=lambda entry: (entry[0] == 0, entry[1].name))
        lines = [line for _, _, line in found]
        short_words = ", ".join(
            f"{material.name} {quantity_words(short)} {material.unit}"
            for short, material, _ in found
            if short > 0
        )
        if short_words:
            status = SHORT
        elif missing:
            status = UNKNOWN
        else:
            status = OK
        # «Ж-10» E5: a card counted by its cells line alone had only its cells
        # checked; the form says so rather than overstate «Складу вистачає».
        partial = any(battery_id in self.cells_only for battery_id, _, _ in rows)
        return {
            "status": status,
            "lines": lines,
            "missing": missing,
            "partial": partial,
            "short_words": short_words,
            "sentence": sentence(status, short_words, missing),
        }


def sentence(status: str, short_words: str, missing: list[str]) -> str:
    """The one line the form, the list and the order page draw."""
    words = []
    if status == SHORT:
        words.append(f"Не вистачає: {short_words}")
    elif status == OK:
        words.append("Складу вистачає")
    if missing:
        words.append(
            f"Для {', '.join(missing)} не заповнено комплектуючі "
            "(Батареї → картка → Комплектуючі) — перевірку не виконано"
        )
    return ". ".join(words)


async def _book(db: AsyncSession, extra: Rows | None = None) -> _Book:
    rows = await _placed_rows(db)
    battery_ids = {b for order_rows in rows.values() for b, _, _ in order_rows}
    battery_ids |= {b for b, _, _ in extra or []}
    specs, cells_only = await _specs(db, battery_ids)
    taken = await _written_off(db, rows.keys())
    material_ids = {m for lines in specs.values() for m, _ in lines}
    materials = {}
    if material_ids:
        materials = {
            m.id: m
            for m in (
                await db.execute(
                    select(Material)
                    .where(Material.id.in_(material_ids))
                    # The stock is moved by a bare UPDATE (`process_transaction`,
                    # the shift charge) that the ORM never sees; a row already in
                    # the session would answer with the stock it had before.
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        }
    return _Book(rows, specs, taken, materials, cells_only)


async def check(db: AsyncSession, rows: Rows, order_id: int | None = None) -> dict[str, Any]:
    """The answer for one order's rows -- a draft (`order_id` None) or a stored one.

    A stored order is set against everybody else; its own reservation is not
    counted twice.
    """
    book = await _book(db, extra=rows)
    return book.answer(rows, order_id)


def with_items() -> _AbstractLoad:
    """The order's rows with their cards -- what `order_rows` reads."""
    return selectinload(ProductionOrder.items).selectinload(ProductionOrderItem.battery)


def order_rows(order: ProductionOrder) -> Rows:
    return [
        (
            item.battery_id,
            item.quantity,
            item.battery.name if item.battery else f"#{item.battery_id}",
        )
        for item in order.items
    ]


async def answers(db: AsyncSession, orders: list[ProductionOrder]) -> dict[int, dict[str, Any]]:
    """The live answer of each order in work, in one pass over the book."""
    placed = [o for o in orders if o.status == "placed"]
    if not placed:
        return {}
    book = await _book(db)
    return {o.id: book.answer(order_rows(o), o.id) for o in placed}


def report(answer: dict[str, Any]) -> dict[str, Any]:
    """What is stored with the order: the answer as it stood, and when."""
    return {**answer, "checked_at": now_kyiv().isoformat()}


def notice(order: ProductionOrder, answer: dict[str, Any]) -> str:
    """The Telegram body of `order_stock_short` / `order_stock_ok` (HTML-escaped by the caller)."""
    title = f"№ {order.id}"
    if answer["status"] == SHORT:
        return f"Для замовлення {title} ({order.customer}) не вистачає: {answer['short_words']}"
    return f"Для замовлення {title} ({order.customer}) складу тепер вистачає"


def transition(old: str | None, new: str) -> str | None:
    """The kind a change of answer sends, once: into short, or out of it to green."""
    if new == SHORT and old != SHORT:
        return "order_stock_short"
    if old == SHORT and new == OK:
        return "order_stock_ok"
    return None


async def arrivals(db: AsyncSession, order_id: int) -> list[dict[str, Any]]:
    """What the warehouse booked «до замовлення» for this order, newest first."""
    rows = await db.execute(
        select(MaterialTransaction, Material.name, Material.unit)
        .join(Material, Material.id == MaterialTransaction.material_id)
        .where(MaterialTransaction.order_id == order_id, MaterialTransaction.tx_type == "IN")
        .order_by(MaterialTransaction.timestamp.desc(), MaterialTransaction.id.desc())
        .limit(ARRIVALS_LIMIT)
    )
    return [
        {
            "id": tx.id,
            "material": name,
            "unit": unit,
            "amount": _number(Decimal(tx.amount)),
            "comment": tx.comment,
            "at": tx.timestamp.isoformat() if tx.timestamp else None,
        }
        for tx, name, unit in rows.all()
    ]


async def arrival_orders(db: AsyncSession) -> list[dict[str, Any]]:
    """The orders in work an arrival may be booked for, with what each is short of.

    The warehouse's «До замовлення» picker: the storekeeper sees which order
    is waiting for the material in his hands.
    """
    orders = list(
        (
            await db.execute(
                select(ProductionOrder)
                .where(ProductionOrder.status == "placed")
                .options(with_items())
                .order_by(ProductionOrder.due_date.asc().nulls_last(), ProductionOrder.id)
            )
        )
        .scalars()
        .all()
    )
    live = await answers(db, orders)
    out = []
    for order in orders:
        answer = live.get(order.id, {})
        out.append(
            {
                "id": order.id,
                "customer": order.customer,
                "due_date": order.due_date.isoformat()
                if isinstance(order.due_date, date)
                else None,
                "short": {
                    str(line["material_id"]): line["short"]
                    for line in answer.get("lines", [])
                    if line["short"] > 0
                },
            }
        )
    return out
