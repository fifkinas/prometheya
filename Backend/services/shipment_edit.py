"""Correcting a truck that already left («ЗВ-11», P-211).

The plant counted 480 packs into a truck and typed 500. Until now the only way
out was to void the row and send the rest as a second truck that never drove.
Here the truck keeps its number, its waybill and its sender, and the counts
are stated as they should have been.

What a correction may touch and how:

- **Counts are targets.** The body says what the truck carried, not a
  difference, so the same press sent twice changes nothing the second time
  (invariant 7, on shipments). An article the body does not name is left alone.
- **Nothing is deleted and no count is updated in place.** The wrong row is
  voided with «Виправлення: …» and a new row with the right count is written on
  the same truck, so the order page shows both, and who changed it.
- **The caps are the sending's own**: what is still owed and what stands on the
  shelf, with the same sentence (`refusal_over_shelf`). Only a raised count can
  meet them: lowering one gives packs back.
- **The order closes and reopens by the result** (`settle_after_correction`).

Everything runs under the order's row lock, the one a sending and a void take,
so two people correcting one truck cannot add their numbers together.
"""

import html
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from fastapi import BackgroundTasks
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.timeutils import KYIV_TZ, now_kyiv, to_kyiv
from database.models import (
    BatteryConfig,
    ProductionOrder,
    ProductionOrderItem,
    ProductionOrderRevision,
    ProductionOrderShipment,
    ProductionOrderTruck,
    Worker,
)
from services import order_service
from services.order_made import stage_counts
from services.order_reads import article, grouped, shipped_counts
from services.order_route import order_route

REASON_MAX = order_service.REASON_MAX
NOTE_MAX = order_service.SHIPMENT_NOTE_MAX

TRUCK_NOT_FOUND = "Відправку не знайдено"
REASON_REQUIRED = "Напишіть причину виправлення"
REASON_TOO_LONG = f"Причина виправлення: до {REASON_MAX} символів"
NOTE_TOO_LONG = f"Примітка до відправки: до {NOTE_MAX} символів"
ALL_ZERO = "Щоб прибрати відправку цілком, скасуйте її з причиною."
ORDER_CANCELLED = "Замовлення скасовано, його відправки не змінюються"
TWICE = "Цей виріб уже є у відправці, змініть кількість у його рядку"
IN_FUTURE = "Час відправки не може бути в майбутньому"
BEFORE_ORDER = "Час відправки не може бути раніше, ніж розміщено замовлення"

# What opens the reason of a row a correction voided; the order page tells such
# a row from a cancelled one by it.
VOID_PREFIX = "Виправлення: "

CLOSED_WORDS = "усе замовлене відправлено, замовлення закрито"
REOPENED_WORDS = order_service.REOPENED

Settled = Literal["closed", "reopened"]


@dataclass
class Correction:
    """What the body asks for. `None` in `waybill`/`note` with its flag set clears the field."""

    items: list[tuple[int, int]] = field(default_factory=list)
    sent_at: datetime | None = None
    reason: str | None = None
    waybill_number: str | None = None
    waybill_given: bool = False
    note: str | None = None
    note_given: bool = False


def _void_reason(reason: str) -> str:
    """«Виправлення: …» within the column; the revision keeps the reason whole."""
    text = f"{VOID_PREFIX}{reason}"
    limit = order_service.VOID_REASON_MAX
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _minute(moment: datetime) -> datetime:
    """A moment to the minute in Kyiv time: what the form shows and sends back."""
    local = moment.replace(tzinfo=KYIV_TZ) if moment.tzinfo is None else to_kyiv(moment)
    return local.replace(second=0, microsecond=0)


def _minute_words(moment: datetime) -> str:
    return to_kyiv(moment).strftime("%d.%m.%Y %H:%M")


def _new_time(
    order: ProductionOrder, truck: ProductionOrderTruck, asked: datetime | None
) -> datetime | None:
    """The corrected time, or None when it is the time the truck already has.

    Compared to the minute: the form shows «14:05» for a truck stamped at
    14:05:33 and sends 14:05 back, and that is not a change.
    """
    if asked is None or _minute(asked) == _minute(truck.sent_at):
        return None
    moment = _minute(asked)
    if moment > now_kyiv():
        raise ValidationError(IN_FUTURE)
    if moment < _minute(order.placed_at):
        raise ValidationError(BEFORE_ORDER)
    return moment


def _targets(order: ProductionOrder, items: list[tuple[int, int]]) -> dict[int, int]:
    """item id → the count the truck should carry, each article one of the order's own."""
    if len(items) > order_service.ITEMS_MAX:
        raise ValidationError(f"У відправці до {order_service.ITEMS_MAX} позицій")
    if len({battery_id for battery_id, _ in items}) != len(items):
        raise ValidationError(TWICE)
    by_battery = {item.battery_id: item for item in order.items}
    out: dict[int, int] = {}
    for battery_id, count in items:
        item = by_battery[battery_id]
        if not 0 <= count <= order_service.QUANTITY_MAX:
            raise ValidationError(f"{article(item)}: кількість у відправці від 0 до 100 000")
        out[item.id] = count
    return out


async def _assert_in_order(
    db: AsyncSession, order: ProductionOrder, items: list[tuple[int, int]]
) -> None:
    """A battery that is not in the order is refused by its name."""
    known = {item.battery_id for item in order.items}
    for battery_id, _ in items:
        if battery_id in known:
            continue
        name = await db.scalar(select(BatteryConfig.name).where(BatteryConfig.id == battery_id))
        raise ValidationError(
            f"{name or f'#{battery_id}'}: цього виробу немає в замовленні "
            f"{order_service.order_title(order)}"
        )


async def _assert_caps(
    db: AsyncSession,
    order: ProductionOrder,
    changed: list[tuple[ProductionOrderItem, int, int]],
    sent: dict[int, int],
) -> None:
    """The two refusals of a sending, for the part a correction adds to the truck."""
    route = order_route(order)
    counts = (await stage_counts(db, [order.id])).get(order.id, {})
    for item, old, new in changed:
        more = new - old
        if more <= 0:
            continue
        shipped = sent.get(item.id, 0)
        owed = max(0, item.quantity - shipped)
        if more > owed:
            raise ConflictError(
                f"{article(item)}: замовлено {grouped(item.quantity)}, "
                f"відправлено {grouped(shipped)}, у цій відправці {grouped(old)}. "
                f"Більше {grouped(old + owed)} поставити не можна"
            )
        ready = route.done(counts.get(item.battery_id, {}))
        if more > max(0, ready - shipped):
            raise ConflictError(
                order_service.refusal_over_shelf(article(item), ready, shipped, more, route.last)
            )


def settle_after_correction(
    order: ProductionOrder, sent: dict[int, int], actor: Worker
) -> Settled | None:
    """The order's state after a truck was corrected: the one place that decides it.

    Everything ordered is sent: closed as a sending closes it. Something is
    owed again on a closed order: back in work as a void puts it. An order
    closed by hand («ЗВ-9») owed its rest when it was closed, so a corrected
    count says nothing new about that and it stays closed.
    """
    owes = any(item.quantity > sent.get(item.id, 0) for item in order.items)
    if order.status == "placed" and not owes:
        order_service.close_as_shipped(order, actor, order_route(order).last)
        return "closed"
    if order.status == "shipped" and owes and not order.closed_short:
        order_service.reopen_order(order)
        return "reopened"
    return None


async def _next_revision(db: AsyncSession, order_id: int) -> int:
    """The next number of the order's history; the caller holds the order's lock."""
    last = await db.scalar(
        select(func.coalesce(func.max(ProductionOrderRevision.revision), -1)).where(
            ProductionOrderRevision.order_id == order_id
        )
    )
    return int(last if last is not None else -1) + 1


async def correct_truck(
    db: AsyncSession,
    truck_id: int,
    actor: Worker,
    asked: Correction,
    *,
    background_tasks: BackgroundTasks,
) -> ProductionOrder:
    """The truck as it should have been written: refused whole, or written whole.

    Counts and the time need a reason, go into the order's history and are told
    to the group that saw the truck. The waybill and the note need none and are
    one journal line, as `set_waybill` writes it.
    """
    reason = order_service.clean_text(asked.reason, REASON_MAX, REASON_TOO_LONG)
    waybill = order_service.clean_waybill(asked.waybill_number)
    note = order_service.clean_text(asked.note, NOTE_MAX, NOTE_TOO_LONG) or None

    order_id = await db.scalar(
        select(ProductionOrderTruck.order_id).where(ProductionOrderTruck.id == truck_id)
    )
    if order_id is None:
        raise NotFoundError(TRUCK_NOT_FOUND)
    order = await order_service.lock_order(db, order_id)
    # Read again under the lock: the number above only said which order to lock.
    truck = (
        await db.execute(
            select(ProductionOrderTruck)
            .where(ProductionOrderTruck.id == truck_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if truck is None:
        raise NotFoundError(TRUCK_NOT_FOUND)
    if order.status == "cancelled":
        raise ConflictError(ORDER_CANCELLED)
    rows = list(
        (
            await db.execute(
                select(ProductionOrderShipment)
                .where(ProductionOrderShipment.truck_id == truck.id)
                .order_by(ProductionOrderShipment.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    live: dict[int, list[ProductionOrderShipment]] = defaultdict(list)
    for row in rows:
        if row.voided_at is None:
            live[row.item_id].append(row)
    if not live:
        raise ConflictError(f"Відправку № {truck.number} уже скасовано, змінити її не можна")

    await _assert_in_order(db, order, asked.items)
    targets = _targets(order, asked.items)
    on_truck = {item_id: sum(row.quantity for row in own) for item_id, own in live.items()}
    changed = [
        (item, on_truck.get(item.id, 0), targets[item.id])
        for item in order.items
        if item.id in targets and targets[item.id] != on_truck.get(item.id, 0)
    ]
    if sum(on_truck.values()) + sum(new - old for _, old, new in changed) == 0:
        raise ValidationError(ALL_ZERO)
    new_time = _new_time(order, truck, asked.sent_at)
    if (changed or new_time is not None) and not reason:
        raise ValidationError(REASON_REQUIRED)

    sent = (await shipped_counts(db, [order.id])).get(order.id, {})
    await _assert_caps(db, order, changed, sent)

    now = now_kyiv()
    head = f"Відправка № {truck.number}"
    changes: list[dict[str, Any]] = []
    told: list[str] = []
    # The sender and the note are the truck's, written alike on every row of
    # one press (`truck_view`): a corrected row keeps them, and who corrected
    # it stands on the voided one.
    first = rows[0]
    note_now = note if asked.note_given else first.note
    if new_time is not None:
        was, becomes = _minute_words(truck.sent_at), _minute_words(new_time)
        changes.append({"field": f"{head}, час", "old": was, "new": becomes})
        told.append(f"Час відправки: {was} → {becomes}")
        truck.sent_at = new_time
        for row in rows:
            row.shipped_at = new_time
    for item, old, new in changed:
        changes.append(
            {"field": f"{head}, {article(item)}", "old": grouped(old), "new": grouped(new)}
        )
        told.append(f"{article(item)}: {grouped(old)} → {grouped(new)}")
        for row in live.get(item.id, []):
            row.voided_at = now
            row.voided_by_id = actor.id
            row.voided_by_name = actor.full_name
            row.void_reason = _void_reason(reason)
        if new > 0:
            db.add(
                ProductionOrderShipment(
                    order_id=order.id,
                    truck_id=truck.id,
                    item_id=item.id,
                    quantity=new,
                    shipped_at=truck.sent_at,
                    shipped_by_id=first.shipped_by_id,
                    shipped_by_name=first.shipped_by_name,
                    note=note_now,
                )
            )
        sent[item.id] = sent.get(item.id, 0) + new - old

    paper: list[str] = []
    if asked.waybill_given and waybill != truck.waybill_number:
        was_number = f"«{truck.waybill_number}»" if truck.waybill_number else "немає"
        paper.append(f"ТТН: {was_number} → " + (f"«{waybill}»" if waybill else "немає"))
        truck.waybill_number = waybill
        truck.waybill_by_name = actor.full_name if waybill else None
        truck.waybill_at = now if waybill else None
    if asked.note_given and note != first.note:
        paper.append(f"примітка: «{note}»" if note else "примітку прибрано")
        for row in rows:
            row.note = note

    if not changes and not paper:
        # The same body again: nothing to write, nobody to tell. The lock goes
        # with the request's transaction.
        return order
    await db.flush()

    settled = settle_after_correction(order, sent, actor) if changed else None
    settled_words = {"closed": CLOSED_WORDS, "reopened": REOPENED_WORDS}.get(settled or "")
    if changes:
        db.add(
            ProductionOrderRevision(
                order_id=order.id,
                revision=await _next_revision(db, order.id),
                changed_by_id=actor.id,
                changed_by_name=actor.full_name,
                changed_at=now,
                changes=changes,
                note=reason,
            )
        )
    description = f"{order_service.truck_head(order, truck)}: виправлено. " + "; ".join(
        [*told, *paper]
    )
    if changes:
        description += f". Причина: {reason}"
    if settled_words:
        description += f"; {settled_words}"
    order_service.write_journal(db, actor, description)
    await db.commit()

    if changes:
        message = (
            f"<b>Відправку № {truck.number} замовлення {order_service.order_title(order)} "
            f"виправлено</b>: {html.escape(actor.full_name)}. "
            f"{html.escape('; '.join(told))}. Причина: {html.escape(reason)}"
        )
        if settled_words:
            message += f"\n{settled_words[0].upper()}{settled_words[1:]}"
        await order_service.announce(db, "order_shipped", actor, message, background_tasks)
    return order
