"""The one writer of the warehouse («Ж-4a», 23.10.2026).

Every movement of stock goes through `apply` — the manual receipt, issue and
return (`warehouse_service.process_transaction`), both legs of a transfer
(`transfer`), the write-off by scan (`scan_write_off.write_off_unit`) and the
foreman's book (`foreman_service._charge_shift_for_output`). Before this module
those were three writers with three copies of the arithmetic, and the scan's
was a Python read-modify-write; now there is one, and it is SQL.

What one call does, in one transaction it never commits:

1. **The total** — `materials.current_stock + :delta`, with the balance test
   in the same `WHERE` (invariant 6), `synchronize_session=False`, the new
   value from `RETURNING`. This statement takes the material's row lock, so
   every writer of one material queues here first: two issues cannot both
   pass the test, and a transfer and its reverse cannot deadlock over two
   shelves (each takes the material row before either shelf).
2. **The shelf** — created on first touch by `INSERT … ON CONFLICT DO NOTHING`
   against `uq_material_stocks_pair` (invariant 8), then moved with the same
   rule. If the shelf is short while the total was not, the total is put back
   and nothing else has moved.
3. **The ledger row** — the warehouse, who recorded it and who took or brought
   it, each with an id AND a name (the id is SET NULL when a card goes).

A short shelf raises `InsufficientStockError` naming the shelf
("Недостатньо на «Склад 1»: залишок 12 рул, потрібно 100"). Callers that must
never refuse (the scan, the book) clamp or skip before calling.

Σ shelves = total for every material is the invariant this keeps; the gate
that says so is `scripts/check_stock_totals.py`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import InsufficientStockError, NotFoundError, ValidationError
from database.models import Material, MaterialStock, MaterialTransaction, Warehouse, Worker
from services.order_stock import quantity_words
from services.ws_manager import manager

ZERO = Decimal(0)

TxType = Literal["IN", "OUT", "RETURN", "TRANSFER", "AUTO_SPEND"]
TX_TYPES: tuple[str, ...] = ("IN", "OUT", "RETURN", "TRANSFER", "AUTO_SPEND")

# What a person reads for each kind — the history, the file.
TX_WORDS: dict[str, str] = {
    "IN": "Прихід",
    "OUT": "Видача",
    "RETURN": "Повернення",
    "TRANSFER": "Переміщення",
    "AUTO_SPEND": "Списання",
}

# Who recorded a row written before «Ж-4a», or by nobody in particular.
NOBODY = "-"

SHORT = "Недостатньо на «{warehouse}»: залишок {left} {unit}, потрібно {need}"
NO_MATERIAL = "Матеріал не знайдено"
NO_WAREHOUSE = "Склад не знайдено - оновіть сторінку й оберіть його ще раз"
WAREHOUSE_OFF = "Склад «{name}» вимкнено - оберіть інший або увімкніть його на вкладці «Склади»"
NO_DEFAULT = "Основний склад не визначено - зробіть один зі складів основним"
SAME_WAREHOUSE = "Склад, куди переміщуєте, має відрізнятися від того, звідки"
ZERO_AMOUNT = "Кількість не може дорівнювати нулю"

# The session flag `announce` reads after the caller's commit.
_MOVED = "warehouse_ledger.moved"


@dataclass(frozen=True)
class Party:
    """A person on a ledger row: the id while the card exists, the name for ever."""

    id: int | None
    name: str


def party(who: Worker | Party | None, fallback: str = NOBODY) -> Party:
    if who is None:
        return Party(None, fallback)
    if isinstance(who, Party):
        return who
    return Party(who.id, str(who.full_name or fallback))


async def default_warehouse_id(db: AsyncSession) -> int:
    """Where the scan, the book and every picker start («В-22»: the default one)."""
    found = await db.scalar(select(Warehouse.id).where(Warehouse.is_default.is_(True)))
    if found is None:
        raise ValidationError(NO_DEFAULT)
    return int(found)


async def usable_warehouse(db: AsyncSession, warehouse_id: int | None) -> Warehouse:
    """The warehouse a person picked, refused when it is gone or switched off.

    `FOR SHARE`: switching a warehouse off takes the row `FOR UPDATE` before it
    reads the shelves, so a receipt racing a switch-off waits for it and then
    sees the warehouse off, rather than landing on a shelf nobody can pick.
    """
    if warehouse_id is None:
        warehouse_id = await default_warehouse_id(db)
    found = (
        await db.execute(
            select(Warehouse).where(Warehouse.id == warehouse_id).with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if found is None:
        raise NotFoundError(NO_WAREHOUSE)
    if not found.is_active:
        raise ValidationError(WAREHOUSE_OFF.format(name=found.name))
    return found


async def _shortage(
    db: AsyncSession, material_id: int, warehouse_id: int, delta: Decimal
) -> InsufficientStockError | NotFoundError:
    """The refusal, quoting the shelf as it stands now (the UPDATE matched nothing,
    so the transaction is healthy and this read is the committed truth)."""
    unit = await db.scalar(select(Material.unit).where(Material.id == material_id))
    if unit is None:
        return NotFoundError(NO_MATERIAL)
    name = await db.scalar(select(Warehouse.name).where(Warehouse.id == warehouse_id))
    left = await db.scalar(
        select(MaterialStock.quantity).where(
            MaterialStock.material_id == material_id,
            MaterialStock.warehouse_id == warehouse_id,
        )
    )
    return InsufficientStockError(
        SHORT.format(
            warehouse=name or "?",
            left=quantity_words(Decimal(left or ZERO)),
            unit=unit,
            need=quantity_words(abs(delta)),
        )
    )


async def shelf_quantity(db: AsyncSession, material_id: int, warehouse_id: int) -> Decimal:
    found = await db.scalar(
        select(MaterialStock.quantity).where(
            MaterialStock.material_id == material_id,
            MaterialStock.warehouse_id == warehouse_id,
        )
    )
    return Decimal(found if found is not None else ZERO)


async def apply(
    db: AsyncSession,
    *,
    material_id: int,
    warehouse_id: int,
    delta: Decimal,
    tx_type: TxType,
    actor: Worker | Party | None,
    counterparty: Worker | Party | None = None,
    comment: str | None = None,
    shift_id: int | None = None,
    order_id: int | None = None,
    unit_id: int | None = None,
    transfer_group: uuid.UUID | None = None,
) -> MaterialTransaction:
    """Move one shelf and the total by `delta`, and write the row. Commits nothing."""
    delta = Decimal(delta)
    total = (
        await db.execute(
            update(Material)
            .where(Material.id == material_id, Material.current_stock + delta >= 0)
            .values(current_stock=Material.current_stock + delta)
            .returning(Material.current_stock)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()
    if total is None:
        raise await _shortage(db, material_id, warehouse_id, delta)

    await db.execute(
        pg_insert(MaterialStock)
        .values(material_id=material_id, warehouse_id=warehouse_id, quantity=ZERO)
        .on_conflict_do_nothing(constraint="uq_material_stocks_pair")
    )
    shelf = (
        await db.execute(
            update(MaterialStock)
            .where(
                MaterialStock.material_id == material_id,
                MaterialStock.warehouse_id == warehouse_id,
                MaterialStock.quantity + delta >= 0,
            )
            .values(quantity=MaterialStock.quantity + delta)
            .returning(MaterialStock.quantity)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()
    if shelf is None:
        # The total covered it and this shelf does not — the stock is on
        # another warehouse. Give the total back; nothing else has moved.
        await db.execute(
            update(Material)
            .where(Material.id == material_id)
            .values(current_stock=Material.current_stock - delta)
            .execution_options(synchronize_session=False)
        )
        raise await _shortage(db, material_id, warehouse_id, delta)

    who = party(actor)
    whom = party(counterparty) if counterparty is not None else None
    row = MaterialTransaction(
        material_id=material_id,
        warehouse_id=warehouse_id,
        amount=delta,
        tx_type=tx_type,
        comment=comment,
        shift_id=shift_id,
        order_id=order_id,
        unit_id=unit_id,
        transfer_group=transfer_group,
        actor_id=who.id,
        actor_name=who.name[:120],
        counterparty_id=whom.id if whom else None,
        counterparty_name=whom.name[:120] if whom else None,
    )
    db.add(row)
    await db.flush()
    db.info[_MOVED] = True
    return row


async def transfer(
    db: AsyncSession,
    *,
    material_id: int,
    from_warehouse_id: int,
    to_warehouse_id: int,
    amount: Decimal,
    actor: Worker | Party | None,
    comment: str | None = None,
) -> uuid.UUID:
    """Two legs, one group, one transaction: − at the source, + at the destination.

    The source's balance test is what refuses a transfer of more than lies
    there; the total does not change. Commits nothing — a failure anywhere in
    the second leg leaves the first one to the caller's rollback.
    """
    if from_warehouse_id == to_warehouse_id:
        raise ValidationError(SAME_WAREHOUSE)
    quantity = abs(Decimal(amount))
    if quantity == 0:
        raise ValidationError(ZERO_AMOUNT)
    group = uuid.uuid4()
    await apply(
        db,
        material_id=material_id,
        warehouse_id=from_warehouse_id,
        delta=-quantity,
        tx_type="TRANSFER",
        actor=actor,
        comment=comment,
        transfer_group=group,
    )
    await apply(
        db,
        material_id=material_id,
        warehouse_id=to_warehouse_id,
        delta=quantity,
        tx_type="TRANSFER",
        actor=actor,
        comment=comment,
        transfer_group=group,
    )
    return group


async def announce(db: AsyncSession) -> None:
    """After the caller's commit: tell open panels the stock moved, once."""
    if db.info.pop(_MOVED, False):
        await manager.notify_dashboard("warehouse")


async def totals_mismatch(db: AsyncSession) -> list[tuple[int, str, Decimal, Decimal]]:
    """Every material whose shelves do not add up to its total: (id, name, total, Σ).

    The read behind `scripts/check_stock_totals.py` and its structural test.
    """
    shelves = (
        select(
            MaterialStock.material_id.label("material_id"),
            func.sum(MaterialStock.quantity).label("on_shelves"),
        )
        .group_by(MaterialStock.material_id)
        .subquery()
    )
    on_shelves = func.coalesce(shelves.c.on_shelves, 0)
    rows = await db.execute(
        select(Material.id, Material.name, Material.current_stock, on_shelves)
        .outerjoin(shelves, shelves.c.material_id == Material.id)
        .where(Material.current_stock != on_shelves)
        .order_by(Material.id)
    )
    return [(int(i), str(n), Decimal(t), Decimal(s)) for i, n, t, s in rows.all()]
