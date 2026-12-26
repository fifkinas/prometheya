"""What an order looks like on a screen («У-2», 02.10.2026).

Nothing here writes. How much of an order is made is never a stored counter:
it is read from `battery_units.order_id`, the one place the floor writes to,
so the number the partner in Dnipro reads is the scan log and nothing else.

«Made» has one definition, `order_made.LIVE_EXCLUDED`, shared by the order
page, the refusal to cut a quantity below what is made, the station picker's
«залишилось» («У-4») and the mint's refusal to print over an order («У-8»).
"""

import asyncio
import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.strategy_options import _AbstractLoad

from core import eta, tempo
from core.battery_colors import color_of
from core.errors import NotFoundError, ValidationError
from core.permissions import Permission
from core.redis_client import redis_client, redis_get_str
from core.route import FULL_ROUTE, KINDS, Route, stage_word
from core.security import permissions_for
from core.stealth import copied_name, mask_authors, stealth_mask
from core.timeutils import start_of_day_kyiv, to_kyiv, today_kyiv
from database.models import (
    BatteryCell,
    BatteryConfig,
    BatteryUnit,
    CellManufacturer,
    ProductionOrder,
    ProductionOrderDraft,
    ProductionOrderFile,
    ProductionOrderItem,
    ProductionOrderRevision,
    ProductionOrderShipment,
    ProductionOrderTruck,
    StageEvent,
    Worker,
    Workplace,
)
from services import (
    catalog_media_service,
    norms_service,
    order_stock,
    production_service,
    productivity,
)
from services.order_made import LIVE_EXCLUDED, live, stage_counts
from services.order_route import order_route, route_of_flags
from services.production_reads import masked_people

logger = logging.getLogger(f"prometheya.{__name__}")

STATUSES = ("placed", "shipped", "cancelled")
# «ЗВ-9»: the fourth list and not a status: the shipped and the cancelled put away.
ARCHIVED = "archived"

# The list is bounded (invariant 20): an order a working day for a year is
# well under it, and the shipped tab is newest first.
LIST_LIMIT = 200


async def shipped_counts(db: AsyncSession, order_ids: list[int]) -> dict[int, dict[int, int]]:
    """order id → item id → packs sent («ЗВ-1»): the sum of the live shipment rows.

    Never stored: a voided row drops out of the sum the moment it is voided,
    and the partial index `ix_production_order_shipments_order_live` makes it
    one `GROUP BY` for any number of orders.
    """
    out: dict[int, dict[int, int]] = defaultdict(dict)
    if not order_ids:
        return out
    rows = await db.execute(
        select(
            ProductionOrderShipment.order_id,
            ProductionOrderShipment.item_id,
            func.sum(ProductionOrderShipment.quantity),
        )
        .where(
            ProductionOrderShipment.order_id.in_(order_ids),
            ProductionOrderShipment.voided_at.is_(None),
        )
        .group_by(ProductionOrderShipment.order_id, ProductionOrderShipment.item_id)
    )
    for order_id, item_id, n in rows.all():
        out[order_id][item_id] = int(n or 0)
    return out


def grouped(n: int) -> str:
    """A count as the plant writes it: «2 000»."""
    return f"{n:,}".replace(",", " ")


def shelf(ready: int, shipped: int, quantity: int) -> dict[str, int]:
    """The derived numbers of one article («ЗВ-1»; P-106a).

    `on_shelf` -- packs done for the order and not sent, never below zero:
    when the route grows after a shipment (assembly alone, then testing too),
    fewer packs count as done than were already sent, and the shelf reads
    empty rather than negative. `remaining` -- what the order still owes.
    `sendable` -- what one truck may take: the shelf, at most what is owed.
    """
    on_shelf = max(0, ready - shipped)
    remaining = max(0, quantity - shipped)
    return {
        "shipped": shipped,
        "on_shelf": on_shelf,
        "remaining": remaining,
        "sendable": min(on_shelf, remaining),
    }


def article(item: ProductionOrderItem) -> str:
    """The article as the label prints it -- what both sides call the battery."""
    return item.battery.name if item.battery is not None else f"#{item.battery_id}"


FIELD_WORDS = {
    "customer": "замовник",
    "external_number": "номер замовника",
    "due_date": "термін",
    "note": "примітка",
}


def day_words(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value is not None else "-"


def _day_iso(value: str | None) -> str:
    return day_words(date.fromisoformat(value)) if value else "-"


def change_line(change: dict[str, Any]) -> str:
    """One correction in words -- the line under the order and in Telegram.

    Composed here, not in the page: the revision stores the facts
    (`{field, old, new}`), and one function turns them into the sentence both
    the panel and the phone read, so the two never word it differently.
    """
    field = change.get("field")
    old, new = change.get("old"), change.get("new")
    if field == "quantity":
        name = change.get("article") or f"#{change.get('battery_id')}"
        if old is None:
            return f"{name}: додано {new} шт"
        if new is None:
            return f"{name}: прибрано (було {old} шт)"
        return f"{name}: {old} → {new} шт"
    if field == "due_date":
        return f"термін: {_day_iso(old)} → {_day_iso(new)}"
    if field == "note":
        return "примітку змінено"
    if field == "route":
        # «ЗВ-5» (P-183 S7): the ticks before and after, in the stage words.
        return f"етапи: {_route_words(old)} → {_route_words(new)}"
    if field == "status":
        # «ЗВ-7» (P-183 C2): the marker a continue opens its revision with.
        return "замовлення продовжено"
    word = FIELD_WORDS.get(str(field), str(field))
    return f"{word}: {old or '-'} → {new or '-'}"


def _iso(value: datetime | date | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_kyiv(value).isoformat()
    return value.isoformat()


def _route_words(kinds: Any) -> str:
    """A stored route (its ticked kinds) in words; «—» for a malformed one."""
    if not isinstance(kinds, list) or not kinds:
        return "-"
    return route_of_flags({kind: kind in kinds for kind in KINDS}).words()


def _item_view(
    item: ProductionOrderItem,
    stages: dict[str, int],
    route: Route = FULL_ROUTE,
    shipped: int = 0,
) -> dict[str, Any]:
    passed = eta.passed(stages)
    bar = eta.stage_bar(passed, item.quantity, route)
    ready = route.done(stages)
    bar_view = bar.view()
    # P-99 §6: the sent packs are the far-left part of `done`, never more than it.
    bar_view["shipped"] = min(shipped, bar.done)
    return {
        "item_id": item.id,
        "battery_id": item.battery_id,
        "article": article(item),
        "display_name": item.battery.display_name if item.battery is not None else None,
        "quantity": item.quantity,
        "counts": dict(stages),
        # The four work stages only (`eta.WORK_STAGES`): packing is `packed`.
        "passed": {stage: passed[stage] for stage in eta.WORK_STAGES},
        "made": live(stages),
        # Done for the order: past the last ticked stage (`core.route`).
        "ready": ready,
        # «ЗВ-3»: the packs at `packed`, ticked or not -- «Упаковано».
        "packed": passed["packed"],
        "percent": eta.weighted_percent([(item.quantity, stages)], route),
        # «ЗВ-2a»: the segments and each ticked stage's share, drawn as sent.
        "bar": bar_view,
        "stage_percent": bar.stage_percent,
        # «ЗВ-1»: sent, on the shelf, still owed -- derived, never stored.
        **shelf(ready, shipped, item.quantity),
    }


def _order_view(
    order: ProductionOrder,
    counts: dict[int, dict[str, int]],
    shipped: dict[int, int] | None = None,
) -> dict[str, Any]:
    # «ЗВ-5»: the order's own ticks, shipped orders included.
    route = order_route(order)
    sent = shipped or {}
    items = [
        _item_view(item, counts.get(item.battery_id, {}), route, sent.get(item.id, 0))
        for item in order.items
    ]
    bar = eta.StageBar.empty(route)
    for item in items:
        passed = {**item["passed"], "packed": item["packed"]}
        bar = bar + eta.stage_bar(passed, item["quantity"], route)
    bar_view = bar.view()
    bar_view["shipped"] = sum(i["bar"]["shipped"] for i in items)
    return {
        "id": order.id,
        "order_number": order.order_number,
        "status": order.status,
        "customer": order.customer,
        "external_number": order.external_number,
        "placed_by_name": copied_name(order.placed_by_name, order.placed_by_id),
        "placed_at": _iso(order.placed_at),
        "due_date": _iso(order.due_date),
        "note": order.note,
        "shipped_at": _iso(order.shipped_at),
        "shipped_by_name": order.shipped_by_name,
        "cancelled_at": _iso(order.cancelled_at),
        "cancelled_by_name": order.cancelled_by_name,
        "cancel_reason": order.cancel_reason,
        # «ЗВ-9»: NULL is an order cancelled before the list of kinds.
        "cancel_kind": order.cancel_kind,
        "closed_short": order.closed_short,
        "close_reason": order.close_reason,
        # What a close by hand left behind, per article; empty for any other order.
        "unsent": [
            {"item_id": i["item_id"], "article": i["article"], "quantity": i["remaining"]}
            for i in items
            if order.closed_short and i["remaining"] > 0
        ],
        "archived_at": _iso(order.archived_at),
        "archived_by_name": copied_name(order.archived_by_name, order.archived_by_id),
        "stock_status": order.stock_status,
        "shortage_note": order.shortage_note,
        "shortage_eta": _iso(order.shortage_eta),
        "items": items,
        "total": sum(i["quantity"] for i in items),
        "made": sum(i["made"] for i in items),
        "ready": sum(i["ready"] for i in items),
        "packed": sum(i["packed"] for i in items),
        "shipped": sum(i["shipped"] for i in items),
        "on_shelf": sum(i["on_shelf"] for i in items),
        "remaining": sum(i["remaining"] for i in items),
        "percent": eta.weighted_percent([(i["quantity"], i["counts"]) for i in items], route),
        # «ЗВ-0a»: the stage readiness is counted by, in code and in words, and
        # whether every stage is scanned -- the page's two lines read these.
        "ready_stage": route.last,
        "ready_stage_word": stage_word(route.last),
        "route_full": route.is_full,
        # «ЗВ-2a»: the ticked stages in code and in words, and the stages nobody
        # scans -- the lines under the bar read these, never a list of their own.
        "route_stages": list(route.stages),
        "route_words": route.words(),
        # «ЗВ-5»: the five ticks themselves, for the form's «Етапи зі сканером».
        "route": route.view(),
        "unscanned_words": route.unscanned_words(),
        "bar": bar_view,
        "stage_percent": bar.stage_percent,
        "shipped_stage": order.shipped_stage,
        "passed": {stage: sum(i["passed"][stage] for i in items) for stage in eta.WORK_STAGES},
        "spoiled": {
            stage: sum(i["counts"].get(stage, 0) for i in items) for stage in sorted(LIVE_EXCLUDED)
        },
    }


def _with_items() -> _AbstractLoad:
    return selectinload(ProductionOrder.items).selectinload(ProductionOrderItem.battery)


async def load_order(db: AsyncSession, order_id: int) -> ProductionOrder:
    """The order with its items and their cards, or the sentence for a gone one."""
    order = (
        await db.execute(
            select(ProductionOrder)
            .where(ProductionOrder.id == order_id)
            .options(_with_items())
            # Fresh after a write in the same session: the identity map would
            # otherwise hand back the rows as they were before the correction.
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if order is None:
        raise NotFoundError("Замовлення не знайдено - можливо, його номер змінився. Оновіть список")
    return order


# «ЗВ-9»: the page a closed list is drawn by; `LIST_LIMIT` is the most one read takes.
LIST_PAGE = 100
BAD_PERIOD = "Початок періоду пізніше за кінець. Поміняйте дати місцями"


def _closed_orders(
    status: str, q: str | None, date_from: date | None, date_to: date | None
) -> Select[tuple[ProductionOrder]]:
    """One of the three closed lists («ЗВ-9»): shipped, cancelled, or the archive of both.

    Every word of `q` must be somewhere on the order: its number, the
    customer, the customer's number, an article, or the reason it was closed
    or cancelled for. The period is read off the day the order ended."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValidationError(BAD_PERIOD)
    # An order ends once: a continue clears `shipped_at`, so one of the two is set.
    ended: Any = {
        "shipped": ProductionOrder.shipped_at,
        "cancelled": ProductionOrder.cancelled_at,
    }.get(status, func.coalesce(ProductionOrder.shipped_at, ProductionOrder.cancelled_at))
    query = select(ProductionOrder)
    if status == ARCHIVED:
        query = query.where(ProductionOrder.archived_at.is_not(None)).order_by(
            ProductionOrder.archived_at.desc(), ProductionOrder.id.desc()
        )
    else:
        query = query.where(
            ProductionOrder.status == status, ProductionOrder.archived_at.is_(None)
        ).order_by(ended.desc(), ProductionOrder.id.desc())
    if date_from is not None:
        query = query.where(ended >= start_of_day_kyiv(date_from))
    if date_to is not None and date_to < date.max:
        query = query.where(ended < start_of_day_kyiv(date_to + timedelta(days=1)))
    # «№ 12» is how people call an order; the stored number is `ORD-00012`.
    for word in (q or "").replace("№", " ").split():
        named = (
            select(ProductionOrderItem.id)
            .join(BatteryConfig, BatteryConfig.id == ProductionOrderItem.battery_id)
            .where(
                ProductionOrderItem.order_id == ProductionOrder.id,
                or_(
                    BatteryConfig.name.icontains(word, autoescape=True),
                    BatteryConfig.display_name.icontains(word, autoescape=True),
                ),
            )
        )
        query = query.where(
            or_(
                ProductionOrder.order_number.icontains(word, autoescape=True),
                ProductionOrder.customer.icontains(word, autoescape=True),
                ProductionOrder.external_number.icontains(word, autoescape=True),
                ProductionOrder.cancel_reason.icontains(word, autoescape=True),
                ProductionOrder.close_reason.icontains(word, autoescape=True),
                named.exists(),
            )
        )
    return query


async def list_orders(
    db: AsyncSession,
    status: str = "placed",
    *,
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = LIST_LIMIT,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """One list at a time: the orders in work by due date, the rest newest first.

    `archived` («ЗВ-9») is the archive of both closed statuses, and the two
    closed lists no longer show what lies in it. The orders in work are always
    read whole: their list is the queue the estimate walks, and a page or a
    filter of it would move every date."""
    if status == "placed":
        query = (
            select(ProductionOrder)
            .where(ProductionOrder.status == status)
            .order_by(
                ProductionOrder.due_date.asc().nulls_last(),
                ProductionOrder.placed_at,
                ProductionOrder.id,
            )
            .limit(LIST_LIMIT)
        )
    else:
        query = (
            _closed_orders(status, q, date_from, date_to)
            .limit(min(limit, LIST_LIMIT))
            .offset(offset)
        )
    orders = list((await db.execute(query.options(_with_items()))).scalars().all())
    counts = await stage_counts(db, [o.id for o in orders])
    sent = await shipped_counts(db, [o.id for o in orders])
    revisions = await _last_revisions(db, [o.id for o in orders])
    # Live, not the stored answer: an arrival turns the row green the moment
    # it is booked. Orders in work only -- a shipped order needs nothing.
    stock = await order_stock.answers(db, orders)
    # The list of orders in work IS the queue, in the queue's order, so the
    # estimate reads it as it is; a shipped or cancelled order needs none.
    estimates = await estimate(db, orders, counts) if status == "placed" else {}
    rows = []
    for order in orders:
        row = _order_view(order, counts.get(order.id, {}), sent.get(order.id))
        row["last_revision"] = revisions.get(order.id)
        row["stock"] = stock.get(order.id)
        row["eta"] = estimates.get(order.id)
        rows.append(row)
    return rows


async def order_counts(db: AsyncSession, viewer: Worker) -> dict[str, int]:
    """The numbers on the tabs («ЗВ-9»); `drafts` is the viewer's own («ЗВ-8»)."""
    away = ProductionOrder.archived_at.is_not(None)
    rows = await db.execute(
        select(ProductionOrder.status, away, func.count()).group_by(ProductionOrder.status, away)
    )
    counts = {**dict.fromkeys(STATUSES, 0), ARCHIVED: 0}
    for status, archived, n in rows:
        counts[ARCHIVED if archived else status] += n
    counts["drafts"] = (
        await db.execute(
            select(func.count())
            .select_from(ProductionOrderDraft)
            .where(ProductionOrderDraft.owner_id == viewer.id)
        )
    ).scalar_one()
    return counts


async def _last_revisions(db: AsyncSession, order_ids: list[int]) -> dict[int, dict[str, Any]]:
    """The latest correction of each order (revision > 0), for the line under its row."""
    if not order_ids:
        return {}
    newest = (
        select(
            ProductionOrderRevision.order_id,
            func.max(ProductionOrderRevision.revision).label("revision"),
        )
        .where(
            ProductionOrderRevision.order_id.in_(order_ids),
            ProductionOrderRevision.revision > 0,
        )
        .group_by(ProductionOrderRevision.order_id)
        .subquery()
    )
    rows = await db.execute(
        select(ProductionOrderRevision).join(
            newest,
            (ProductionOrderRevision.order_id == newest.c.order_id)
            & (ProductionOrderRevision.revision == newest.c.revision),
        )
    )
    return {rev.order_id: _revision_view(rev) for rev in rows.scalars().all()}


def _revision_lines(changes: list[dict[str, Any]]) -> list[str]:
    """The revision's lines; a continue («ЗВ-7») reads as one: «Замовлення продовжено: …»."""
    if changes and changes[0].get("field") == "status":
        rest = "; ".join(change_line(c) for c in changes[1:])
        return [f"Замовлення продовжено: {rest}" if rest else "Замовлення продовжено"]
    return [change_line(c) for c in changes]


def _revision_view(rev: ProductionOrderRevision) -> dict[str, Any]:
    return {
        "revision": rev.revision,
        "changed_by_name": copied_name(rev.changed_by_name, rev.changed_by_id),
        "changed_at": _iso(rev.changed_at),
        "changes": rev.changes or [],
        "lines": _revision_lines(rev.changes or []),
        "note": rev.note,
    }


def acts(order: ProductionOrder, view: dict[str, Any], viewer: Worker) -> dict[str, Any]:
    """What this viewer may do to this order, decided here so the page keeps no copy.

    `ship_refusal` is the sentence beside a greyed «Відвантажено» -- the plant
    knows why it cannot press it yet, instead of pressing and being told.
    """
    rights = permissions_for(viewer)
    approver = Permission.APPROVE_ORDERS in rights
    # «ЗВ-6» (P-183 T5): the waybill opens for either right -- the director
    # sends, the office attaches the scan.
    waybill_hand = approver or Permission.MANAGE_ORDERS in rights
    placed = order.status == "placed"
    is_placer = order.placed_by_id is not None and order.placed_by_id == viewer.id
    short = [i for i in view["items"] if i["ready"] < i["quantity"]]
    ship_refusal = None
    if placed and approver and short:
        ship_refusal = ship_sentence(short[0], view.get("ready_stage", "ready"))
    # «ЗВ-1»: a truck may leave with whatever is on the shelf and still owed.
    sendable = any(i.get("sendable", 0) > 0 for i in view["items"])
    send_refusal = None
    if placed and approver and not sendable:
        send_refusal = nothing_to_send(view.get("ready_stage", "ready"))
    # «ЗВ-9»: a close by hand needs a truck that went and stands.
    close_refusal = None
    if placed and approver and view["shipped"] == 0:
        close_refusal = CLOSE_NOTHING_SENT
    shelvable = Permission.MANAGE_ORDERS in rights and not placed
    return {
        "may_edit": placed,
        "may_cancel": placed and (approver or (is_placer and view["made"] == 0)),
        "may_ship": placed and approver and not short,
        "ship_refusal": ship_refusal,
        "may_send": placed and approver and sendable,
        "send_refusal": send_refusal,
        # A void of a closed order's row reopens it, so it is offered there too.
        "may_void": approver and order.status != "cancelled",
        # A waybill is added any time the order is not cancelled; its file is
        # deleted only while the order is in work, like the order's own papers.
        "may_waybill": waybill_hand and order.status != "cancelled",
        "may_delete_waybill_file": waybill_hand and placed,
        # «ЗВ-7» (P-183 C1): a shipped order goes on under its number by a
        # correction that leaves something owed -- the correction's own right.
        "may_continue": order.status == "shipped" and Permission.MANAGE_ORDERS in rights,
        "may_close": placed and approver and close_refusal is None,
        "close_refusal": close_refusal,
        "may_archive": shelvable and order.archived_at is None,
        "may_unarchive": shelvable and order.archived_at is not None,
    }


# «ЗВ-9»: beside a greyed «Закрити замовлення», and the refusal of the press itself.
CLOSE_NOTHING_SENT = "Нічого не відправлено. Таке замовлення скасовують, а не закривають."


def scan_first(ready_stage: str) -> str:
    """The stage whose scans put packs on the shelf, as the refusals end."""
    if ready_stage == "ready":
        return "спершу скани ВТК"
    return f"спершу скани на етапі «{stage_word(ready_stage)}»"


def nothing_to_send(ready_stage: str) -> str:
    """Why the send button is greyed: no pack is both done and still owed."""
    return f"На полиці немає готових виробів для відправки - {scan_first(ready_stage)}"


def shipment_view(
    row: ProductionOrderShipment, names: dict[int, str], numbers: dict[int, int] | None = None
) -> dict[str, Any]:
    """One row of the shipments block; a voided one says who voided it and why."""
    return {
        "id": row.id,
        "truck_id": row.truck_id,
        "truck_number": (numbers or {}).get(row.truck_id),
        "item_id": row.item_id,
        "article": names.get(row.item_id, f"#{row.item_id}"),
        "quantity": row.quantity,
        "shipped_at": _iso(row.shipped_at),
        "shipped_by_name": copied_name(row.shipped_by_name, row.shipped_by_id),
        "note": row.note,
        "voided_at": _iso(row.voided_at),
        "voided_by_name": copied_name(row.voided_by_name, row.voided_by_id),
        "void_reason": row.void_reason,
    }


def truck_view(
    truck: ProductionOrderTruck,
    rows: list[dict[str, Any]],
    files: list[dict[str, Any]],
) -> dict[str, Any]:
    """One truck of the «Відправки» block («ЗВ-6», P-183 T6): its rows, note, waybill and scans.

    The sender and the note are the rows' own (one press writes them alike);
    `voided` is true when every row of the truck is voided -- the truck then
    reads «Відправку № k скасовано» and keeps its waybill.
    """
    first = rows[-1] if rows else None
    return {
        "id": truck.id,
        "number": truck.number,
        "sent_at": _iso(truck.sent_at),
        "sent_by_name": first["shipped_by_name"] if first else "",
        "note": first["note"] if first else None,
        "waybill_number": truck.waybill_number,
        "waybill_by_name": truck.waybill_by_name,
        "waybill_at": _iso(truck.waybill_at),
        "voided": bool(rows) and all(row["voided_at"] is not None for row in rows),
        "rows": rows,
        "files": files,
    }


def without_waybill(trucks: list[dict[str, Any]]) -> int:
    """The trucks still owing their paper: live, with neither a number nor a live scan."""
    return sum(
        1
        for truck in trucks
        if not truck["voided"]
        and not truck["waybill_number"]
        and not any(f["voided_at"] is None for f in truck["files"])
    )


def ship_sentence(item: dict[str, Any], ready_stage: str = "ready") -> str:
    """Why an order cannot ship yet; «ВТК» as the last stage keeps the old words («ЗВ-0a»)."""
    if ready_stage == "ready":
        return (
            f"{item['article']}: готово {item['ready']} з {item['quantity']} - "
            "відвантажити можна після ВТК решти"
        )
    return (
        f"{item['article']}: готово {item['ready']} з {item['quantity']} - "
        f"відвантажити можна після етапу «{stage_word(ready_stage)}» решти"
    )


async def order_detail(db: AsyncSession, order_id: int, viewer: Worker) -> dict[str, Any]:
    """The order page: items with their stage counts, the corrections, the files, the acts."""
    order = await load_order(db, order_id)
    counts = (await stage_counts(db, [order.id])).get(order.id, {})
    sent = (await shipped_counts(db, [order.id])).get(order.id, {})
    view = _order_view(order, counts, sent)
    revisions = (
        (
            await db.execute(
                select(ProductionOrderRevision)
                .where(ProductionOrderRevision.order_id == order.id)
                .order_by(ProductionOrderRevision.revision.desc())
            )
        )
        .scalars()
        .all()
    )
    files = (
        (
            await db.execute(
                select(ProductionOrderFile)
                .where(ProductionOrderFile.order_id == order.id)
                # The invoice first: it is what the plant opens the order for;
                # a truck's waybill scans («ЗВ-6») are listed under their truck.
                .order_by(
                    ProductionOrderFile.truck_id.is_not(None),
                    (ProductionOrderFile.kind != "invoice"),
                    ProductionOrderFile.uploaded_at,
                    ProductionOrderFile.id,
                )
            )
        )
        .scalars()
        .all()
    )
    shipments = (
        (
            await db.execute(
                select(ProductionOrderShipment)
                .where(ProductionOrderShipment.order_id == order.id)
                .order_by(
                    ProductionOrderShipment.shipped_at.desc(), ProductionOrderShipment.id.desc()
                )
            )
        )
        .scalars()
        .all()
    )
    trucks = (
        (
            await db.execute(
                select(ProductionOrderTruck)
                .where(ProductionOrderTruck.order_id == order.id)
                .order_by(ProductionOrderTruck.number.desc())
            )
        )
        .scalars()
        .all()
    )
    names = {item.id: article(item) for item in order.items}
    numbers = {truck.id: truck.number for truck in trucks}
    view["revisions"] = [_revision_view(rev) for rev in revisions]
    # «ЗВ-1»: every truck, the voided ones too -- the partner reads them as well.
    view["shipments"] = [shipment_view(row, names, numbers) for row in shipments]
    view["files"] = [file_view(f) for f in files if f.truck_id is None]
    # «ЗВ-6»: the same rows drawn by truck, newest first, each with its waybill.
    rows_by_truck: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in view["shipments"]:
        rows_by_truck[row["truck_id"]].append(row)
    files_by_truck: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for f in files:
        if f.truck_id is not None:
            files_by_truck[f.truck_id].append(file_view(f))
    view["trucks"] = [
        truck_view(truck, rows_by_truck.get(truck.id, []), files_by_truck.get(truck.id, []))
        for truck in trucks
    ]
    view["without_waybill"] = without_waybill(view["trucks"])
    view["stock"] = (await order_stock.answers(db, [order])).get(order.id)
    view["arrivals"] = await order_stock.arrivals(db, order.id)
    view["acts"] = acts(order, view, viewer)
    view["eta"] = await order_eta(db, order) if order.status == "placed" else None
    # «Хто робив» names the plant's people and their tempo: the plant reads it
    # (VIEW_PRODUCTION), the partner in Dnipro reads the counts and the date.
    # Below the stealth gate a hidden person reads «приховано» (M2-21a, F20).
    mask = await stealth_mask(db, viewer)
    view["people"] = (
        masked_people(await productivity.people(db, *_order_span(order), order_id=order.id), mask)
        if Permission.VIEW_PRODUCTION in permissions_for(viewer)
        else None
    )
    masked: dict[str, Any] = mask_authors(view, mask)
    return masked


# «ЗВ-2»: the packs behind one article line of the board, a page at a time.
UNITS_PAGE = 200


async def order_units(
    db: AsyncSession,
    order_id: int,
    item_id: int,
    viewer: Worker,
    stage: str | None = None,
    page: int = 1,
) -> dict[str, Any]:
    """The packs of one article of one order («ЗВ-2», P-91 §2): «провалиться в батареї».

    Bounded: 200 a page, the serials in mint order, so a page never shifts
    under a reader while the floor scans. Three queries whatever the page --
    the count, the page, and the last scan of each pack on it (`DISTINCT ON`
    over `ix_stage_events_unit_scanned`); the units by `ix_battery_units_order_stage`.
    A reprint is paper, not a scan, so it is never «the last scan».

    The person on a pack names the plant's people: only a `VIEW_PRODUCTION`
    holder gets the key at all (the «Хто робив» rule of «У-3»), and below the
    stealth gate a hidden person reads «приховано».
    """
    order = await load_order(db, order_id)
    item = next((i for i in order.items if i.id == item_id), None)
    if item is None:
        raise NotFoundError("Цього виробу в замовленні немає - оновіть сторінку")
    where = [BatteryUnit.order_id == order.id, BatteryUnit.battery_id == item.battery_id]
    if stage is not None:
        where.append(BatteryUnit.current_stage == stage)
    total = int(
        (await db.execute(select(func.count()).select_from(BatteryUnit).where(*where))).scalar_one()
    )
    pages = max(1, -(-total // UNITS_PAGE))
    page = min(max(1, page), pages)
    rows = (
        await db.execute(
            select(BatteryUnit.id, BatteryUnit.serial, BatteryUnit.current_stage)
            .where(*where)
            .order_by(BatteryUnit.serial)
            .offset((page - 1) * UNITS_PAGE)
            .limit(UNITS_PAGE)
        )
    ).all()
    ids = [row.id for row in rows]
    last: dict[int, tuple[datetime, int | None]] = {}
    if ids:
        scans = await db.execute(
            select(StageEvent.unit_id, StageEvent.scanned_at, StageEvent.worker_id)
            .where(StageEvent.unit_id.in_(ids), StageEvent.stage != "reprint")
            .order_by(StageEvent.unit_id, StageEvent.scanned_at.desc(), StageEvent.id.desc())
            .distinct(StageEvent.unit_id)
        )
        last = {unit_id: (at, worker_id) for unit_id, at, worker_id in scans.all()}
    shows_people = Permission.VIEW_PRODUCTION in permissions_for(viewer)
    names: dict[int, str] = {}
    mask = await stealth_mask(db, viewer) if shows_people else None
    if shows_people:
        worker_ids = {w for _, w in last.values() if w is not None}
        if worker_ids:
            found = await db.execute(
                select(Worker.id, Worker.full_name).where(Worker.id.in_(worker_ids))
            )
            names = dict(found.tuples().all())
    units = []
    for row in rows:
        at, worker_id = last.get(row.id, (None, None))
        unit: dict[str, Any] = {
            "serial": row.serial,
            "stage": row.current_stage,
            "last_scan_at": _iso(at),
        }
        if mask is not None:
            if worker_id is None:
                unit["person"] = None
            elif mask.hides(worker_id):
                unit["person"] = {"worker_id": None, "full_name": mask.word}
            else:
                unit["person"] = {"worker_id": worker_id, "full_name": names.get(worker_id, "-")}
        units.append(unit)
    return {
        "item_id": item.id,
        "article": article(item),
        "stage": stage,
        "page": page,
        "pages": pages,
        "page_size": UNITS_PAGE,
        "total": total,
        "shows_people": shows_people,
        "units": units,
    }


async def station_orders(db: AsyncSession, workplace: Workplace | None = None) -> dict[str, Any]:
    """The assembly picker's orders («У-4», 02.10.2026), in the queue's order.

    Every assembly table sees the same queue: an order belongs to the plant,
    not to a bench. `remaining` is the order's quantity less what is made
    (`live`, the one definition), never below zero; since «У-8» the mint
    refuses a run over it, and an item at 0 is drawn as printed, not offered.
    The stock answer is the
    sentence only: the bench reads «не вистачає …» as a warning, never a
    block, and the material lines stay on the order page.

    `mode` rides along so the picker knows whether «За виробом» is offered
    without a second request, and so does `label_run_default_quantity`
    («ДР-7»), the number the confirm card's field opens with. Each item's
    `fit_warning` («НЛ-3a») is the estimate for the unit label on the machine
    the asking table (`workplace`) prints on.
    """
    settings = await production_service.ensure_settings(db)
    orders = list(
        (
            await db.execute(
                select(ProductionOrder)
                .where(ProductionOrder.status == "placed")
                .options(_with_items())
                .order_by(
                    ProductionOrder.due_date.asc().nulls_last(),
                    ProductionOrder.placed_at,
                    ProductionOrder.id,
                )
                .limit(LIST_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    counts = await stage_counts(db, [o.id for o in orders])
    stock = await order_stock.answers(db, orders)
    batteries = {
        item.battery.id: item.battery
        for order in orders
        for item in order.items
        if item.battery is not None
    }
    cards = await production_service.battery_cards(db, batteries.values())
    printer = await production_service.unit_label_printer(db, workplace)
    warnings = await asyncio.to_thread(
        production_service.unit_fit_warnings, list(batteries.values()), printer
    )
    rows = []
    for order in orders:
        by_battery = counts.get(order.id, {})
        answer = stock.get(order.id)
        items = []
        for item in order.items:
            made = live(by_battery.get(item.battery_id, {}))
            items.append(
                {
                    "battery_id": item.battery_id,
                    "article": article(item),
                    "quantity": item.quantity,
                    "made": made,
                    "remaining": max(0, item.quantity - made),
                    "battery": cards.get(item.battery_id),
                    "fit_warning": warnings.get(item.battery_id),
                }
            )
        rows.append(
            {
                "id": order.id,
                "customer": order.customer,
                "external_number": order.external_number,
                "due_date": _iso(order.due_date),
                "stock": (
                    {"status": answer["status"], "sentence": answer["sentence"]}
                    if answer is not None
                    else None
                ),
                "items": items,
            }
        )
    return {
        "mode": settings.assembly_pick_mode,
        "label_run_default_quantity": settings.label_run_default_quantity,
        "orders": rows,
    }


def _order_span(order: ProductionOrder) -> tuple[date, date]:
    """From the day it was placed to today, held to the period bound a read may take."""
    today = today_kyiv()
    placed = to_kyiv(order.placed_at).date() if order.placed_at is not None else today
    return max(placed, today - timedelta(days=productivity.MAX_RANGE_DAYS - 1)), today


STAGE_WORDS = {
    "assembled": "збирання",
    "welded": "зварювання",
    "soldered": "паяння",
    "testing": "ВТК",
    "packed": "пакування",
}

STATUS_WORDS = {"placed": "у роботі", "shipped": "відвантажено", "cancelled": "скасовано"}


def eta_words(answer: dict[str, Any] | None) -> str:
    """The date in one phrase, for the sheet and the Telegram line alike."""
    if answer is None:
        return "-"
    if answer["state"] == "done":
        last = answer.get("last")
        return f"усе пройшло {STAGE_WORDS[last]}" if last else "усе пройшло ВТК"
    if answer["state"] == "unknown":
        return f"темп {STAGE_WORDS[answer['unknown_stage']]} ще не виміряно"
    at = date.fromisoformat(answer["at"]).strftime("%d.%m.%Y")
    return f"до {at} · вузьке місце - {STAGE_WORDS[answer['bottleneck']]}"


def sheet_rows(orders: list[dict[str, Any]]) -> tuple[list[str], list[list[Any]]]:
    """The orders as a sheet: a line an order × an article."""
    headers = [
        "Замовлення",
        "Номер замовника",
        "Замовник",
        "Стан",
        "Розміщено",
        "Термін",
        "Виріб",
        "Замовлено",
        "Зібрано",
        "Зварено",
        "Спаяно",
        "Пройшло ВТК",
        "Упаковано",
        "Відправлено",
        "Залишилось",
        "Готовність, %",
        "Орієнтовно",
        "Склад",
    ]
    lines: list[list[Any]] = []
    for order in orders:
        stock = order.get("stock") or {}
        for item in order["items"]:
            done = item["passed"]
            lines.append(
                [
                    order["order_number"] or f"#{order['id']}",
                    order["external_number"] or "",
                    order["customer"],
                    STATUS_WORDS.get(order["status"], order["status"]),
                    _sheet_day(order["placed_at"]),
                    _sheet_day(order["due_date"]),
                    item["article"],
                    item["quantity"],
                    done["assembled"],
                    done["welded"],
                    done["soldered"],
                    done["testing"],
                    item.get("packed", 0),
                    item.get("shipped", 0),
                    item.get("remaining", item["quantity"]),
                    item["percent"],
                    eta_words(order.get("eta")),
                    _stock_word(stock.get("status") or order.get("stock_status")),
                ]
            )
    return headers, lines


def _sheet_day(value: str | None) -> str:
    if not value:
        return ""
    return date.fromisoformat(value[:10]).strftime("%d.%m.%Y")


def _stock_word(status: str | None) -> str:
    return {"ok": "вистачає", "short": "не вистачає", "unknown": "не перевірено"}.get(
        status or "", ""
    )


async def articles(db: AsyncSession) -> list[dict[str, Any]]:
    """The cards a new order may name, with what the picker groups and draws by.

    Its own read under MANAGE_ORDERS because the catalogue's list
    (`GET /director/batteries`) is VIEW_ALL_LOGS, which the partner does not
    hold and must not: it carries norms, weights and label lines the plant
    keeps to itself. Here: the article, the plain name, the cell and whose cell
    it is, the scheme, and the media digests for the thumbnail. Active cards
    only -- a retired article is not something to order.
    """
    rows = (
        await db.execute(
            select(BatteryConfig, CellManufacturer.name)
            .outerjoin(BatteryCell, BatteryCell.code == BatteryConfig.cell_code)
            .outerjoin(CellManufacturer, CellManufacturer.code == BatteryCell.manufacturer_code)
            .where(BatteryConfig.is_active.is_(True))
            .order_by(BatteryConfig.name)
        )
    ).all()
    versions = await catalog_media_service.versions_for(db, "battery", [b.id for b, _ in rows])
    return [
        {
            "id": card.id,
            "name": card.name,
            "display_name": card.display_name,
            "cell_code": card.cell_code,
            "manufacturer": manufacturer,
            "cells_series": card.cells_series,
            "cells_parallel": card.cells_parallel,
            "media": catalog_media_service.media_block(versions, card.id),
            # «Ж-8»: the picker draws each article in its colour.
            "color": color_of(card),
        }
        for card, manufacturer in rows
    ]


def file_view(row: ProductionOrderFile) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "truck_id": row.truck_id,
        "filename": row.filename,
        "content_type": row.content_type,
        "size_bytes": row.size_bytes,
        "uploaded_by_name": row.uploaded_by_name,
        "uploaded_at": _iso(row.uploaded_at),
        # «ЗВ-16»: a waybill scan taken off stays listed, struck through.
        "voided_at": _iso(row.voided_at),
        "voided_by_name": row.voided_by_name,
        "void_reason": row.void_reason,
    }


# ── The date beside the bar («У-3a») ─────────────────────────────────────────
#
# One read of the scan log serves every order: the window's medians and the
# stages' output do not depend on which order asks. It is kept in Redis under
# today's date and the newest scan's id, so a new scan is a new key and the
# number is never older than the log -- the cache only saves the walk when
# nothing has been scanned since (a night, a Sunday, two panels in a second).

ETA_CACHE_PREFIX = "order_eta:window"
ETA_CACHE_TTL_SECONDS = 300

# «ЗВ-3»: packing is read too, so a route ending at packing has a date; the
# tempo does not know the stage, and `_read_window` times it on its own.
PACKED = "packed"
ETA_WORK_STAGES = ("assembled", "welded", "soldered", "tested_ok", "tested_defect", PACKED)


async def eta_window(db: AsyncSession, today: date) -> eta.Window:
    """The window's intervals, scans and worked days, from the log or from the cache."""
    newest = (await db.execute(select(func.max(StageEvent.id)))).scalar_one_or_none()
    key = f"{ETA_CACHE_PREFIX}:{today.isoformat()}:{newest or 0}"
    try:
        cached = await redis_get_str(key)
        if cached:
            return eta.Window.from_json(json.loads(cached))
    except Exception:  # a cache that does not answer is no cache, not an error
        logger.warning("order ETA cache unreadable; reading the scan log", exc_info=True)
    window = await _read_window(db, today)
    try:
        await redis_client.set(key, json.dumps(window.to_json()), ex=ETA_CACHE_TTL_SECONDS)
    except Exception:
        logger.warning("order ETA cache unwritable", exc_info=True)
    return window


async def _read_window(db: AsyncSession, today: date) -> eta.Window:
    """Every work scan of the window, cut into each person's days for the tempo.

    A person's day is timed as `core.tempo` times it -- runs at one table, the
    person's own breaks left out -- and every interval is charged to the
    article of the pack that closed it. Scans without a person (an unbound
    table) count as output and time nothing.

    Packing («ЗВ-3») is no tempo family -- it must never reach the board, the
    charts or the norm clock -- so its scans are kept apart and timed by the
    same runs-at-one-table rule (`tempo.table_runs`), under the stage `packed`.
    """
    days = eta.window_days(today)
    start = start_of_day_kyiv(min(days))
    per_day: dict[tuple[int, date], list[tempo.TempoEvent]] = defaultdict(list)
    packing_days: dict[tuple[int, date], list[tempo.TempoEvent]] = defaultdict(list)
    window = eta.Window()
    worked: dict[str, set[date]] = defaultdict(set)
    rows = await db.execute(
        select(
            StageEvent.id,
            StageEvent.worker_id,
            StageEvent.stage,
            StageEvent.workplace_id,
            StageEvent.scanned_at,
            StageEvent.source,
            BatteryUnit.battery_id,
        )
        .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
        .where(StageEvent.stage.in_(ETA_WORK_STAGES), StageEvent.scanned_at >= start)
    )
    for row in rows.all():
        event = tempo.TempoEvent(
            key=row.id,
            stage=row.stage,
            workplace_id=row.workplace_id,
            scanned_at=row.scanned_at,
            source=row.source,
            battery_id=row.battery_id,
        )
        family = PACKED if row.stage == PACKED else tempo.family_of(event)
        if family is None:
            continue
        day = to_kyiv(row.scanned_at).date()
        worked[family].add(day)
        key = (family, row.battery_id)
        window.scans[key] = window.scans.get(key, 0) + 1
        if row.worker_id is not None:
            (packing_days if family == PACKED else per_day)[(row.worker_id, day)].append(event)
    # «КЯ-11»: the deducted breaks come off a gap before a pile's units share it.
    timed = per_day or packing_days
    breaks = await norms_service.break_spans(db, min(days), today) if timed else []
    by_family = [tempo.by_family(events, breaks) for events in per_day.values()]
    by_family += [
        {PACKED: tempo.intervals(tempo.table_runs(events), breaks, family=PACKED)}
        for events in packing_days.values()
    ]
    for day_families in by_family:
        for family, family_intervals in day_families.items():
            for interval in tempo.without_breaks(family_intervals):
                battery_id = interval.event.battery_id
                assert battery_id is not None  # noqa: S101 — every event above carries one
                window.article_seconds.setdefault((family, battery_id), []).append(interval.seconds)
                window.stage_seconds.setdefault(family, []).append(interval.seconds)
    window.days_worked = {family: len(dates) for family, dates in worked.items()}
    return window


def _placement_ranks(orders: list[ProductionOrder]) -> dict[int, int]:
    """Each order's rank by placement (`placed_at`, then id) -- the queue's tie rule."""
    ranked = sorted(orders, key=lambda o: (o.placed_at, o.id))
    return {order.id: rank for rank, order in enumerate(ranked)}


def _queued(
    orders: list[ProductionOrder],
    counts: dict[int, dict[int, dict[str, int]]],
    ranks: dict[int, int] | None = None,
) -> list[eta.QueuedOrder]:
    """The orders as the queue walks them; `ranks` when an order outside them is ranked too."""
    ranks = ranks if ranks is not None else _placement_ranks(orders)
    return [
        eta.QueuedOrder(
            order_id=order.id,
            rows=[
                eta.Row(
                    battery_id=item.battery_id,
                    quantity=item.quantity,
                    counts=counts.get(order.id, {}).get(item.battery_id, {}),
                )
                for item in order.items
            ],
            due_date=order.due_date,
            seq=ranks[order.id],
            route=order_route(order),
        )
        for order in orders
    ]


async def estimate(
    db: AsyncSession,
    orders: list[ProductionOrder],
    counts: dict[int, dict[int, dict[str, int]]],
) -> dict[int, dict[str, Any]]:
    """Every order's answer, for orders already in the queue's order, each over its own route."""
    today = today_kyiv()
    window = await eta_window(db, today)
    return eta.estimate_queue(window, _queued(orders, counts), today)


async def _placed_queue(db: AsyncSession) -> list[ProductionOrder]:
    """The orders in work in the queue's order: due date first, undated last, then placement."""
    return list(
        (
            await db.execute(
                select(ProductionOrder)
                .where(ProductionOrder.status == "placed")
                .options(_with_items())
                .order_by(
                    ProductionOrder.due_date.asc().nulls_last(),
                    ProductionOrder.placed_at,
                    ProductionOrder.id,
                )
                .limit(LIST_LIMIT)
            )
        )
        .scalars()
        .all()
    )


async def _shipped_order(db: AsyncSession, order_id: int) -> ProductionOrder | None:
    """A shipped order with its items, the one a continue («ЗВ-7») puts back; None otherwise."""
    return (
        await db.execute(
            select(ProductionOrder)
            .where(ProductionOrder.id == order_id, ProductionOrder.status == "shipped")
            .options(_with_items())
        )
    ).scalar_one_or_none()


async def order_eta(db: AsyncSession, order: ProductionOrder) -> dict[str, Any] | None:
    """One order's answer: the whole queue is walked, because what stands before it counts."""
    queue = await _placed_queue(db)
    counts = await stage_counts(db, [o.id for o in queue])
    return (await estimate(db, queue, counts)).get(order.id)


async def draft_eta(
    db: AsyncSession,
    rows: list[tuple[int, int]],
    due_date: date | None,
    order_id: int | None = None,
    route: Route | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The draft's date and its place in the queue, before the press («У-9b», P-167 D3).

    A pure read: the placed queue is loaded as `order_eta` loads it, the draft
    goes in where its term places it (`eta.with_draft`) -- or, with `order_id`
    of an order in work, that order is MOVED there with the rows as typed and
    its own scans -- and `eta.estimate_queue` runs with and without it. The
    answer is the draft's `OrderEta`, plus `clean_due` when the term is set and
    not clean (late itself, or pushing somebody past theirs): the earliest term
    that is (`eta.earliest_clean_due`). The queue is `ahead` (the ids before
    it) and `late` (`eta.pushed_late`). The window is the cached one
    (`eta_window`), so the walk costs the arithmetic and three short reads.

    `route` is the form's «Етапи зі сканером» as ticked («ЗВ-5», P-183 S6),
    so the date redraws when a tick moves; None -- an older tab -- is the
    moved order's own route, or the four work stages of a new order.

    «ЗВ-7» (P-183 C2): a shipped order being continued is not in the queue
    yet; it goes in as that order would on the press -- its own scans, ticks
    and placement rank -- never as a new draft from nothing.
    """
    orders = await _placed_queue(db)
    continued = await _shipped_order(db, order_id) if order_id is not None else None
    ranked = orders + ([continued] if continued is not None else [])
    counts = await stage_counts(db, [o.id for o in ranked])
    today = today_kyiv()
    window = await eta_window(db, today)
    ranks = _placement_ranks(ranked)
    queue = _queued(orders, counts, ranks)
    own = order_id is not None and order_id in ranks
    draft_id = order_id if own and order_id is not None else eta.DRAFT_ID
    own_counts = counts.get(draft_id, {}) if own else {}
    if route is None:
        stored = next((o for o in ranked if o.id == draft_id), None) if own else None
        route = order_route(stored) if stored is not None else FULL_ROUTE
    draft = eta.QueuedOrder(
        order_id=draft_id,
        rows=[
            eta.Row(battery_id=battery_id, quantity=quantity, counts=own_counts.get(battery_id, {}))
            for battery_id, quantity in rows
        ],
        due_date=due_date,
        # A new draft is the newest placement; a moved order keeps its own rank.
        seq=ranks[draft_id] if own else len(ranks),
        route=route,
    )
    before = eta.estimate_queue(window, queue, today)
    after = eta.estimate_queue(window, eta.with_draft(queue, draft), today)
    answer = dict(after[draft_id])
    late = eta.pushed_late(queue, before, after, draft_id)
    if due_date is not None and answer.get("state") == "estimate":
        in_time = date.fromisoformat(answer["at"]) <= due_date
        if late or not in_time:
            clean = eta.earliest_clean_due(window, queue, draft, today)
            if clean is not None:
                answer["clean_due"] = clean.isoformat()
    return answer, {"ahead": list(answer.get("ahead", [])), "late": late}


CUSTOMERS_LIMIT = 20


async def customers(db: AsyncSession) -> list[str]:
    """The customers of the orders not cancelled, newest first, at most twenty (P-167 D4).

    Each name once, by its newest order: the form offers them under «Замовник»
    so a typo does not become a second customer."""
    newest = func.max(ProductionOrder.placed_at)
    rows = await db.execute(
        select(ProductionOrder.customer)
        .where(ProductionOrder.status != "cancelled", ProductionOrder.customer != "")
        .group_by(ProductionOrder.customer)
        .order_by(newest.desc(), ProductionOrder.customer)
        .limit(CUSTOMERS_LIMIT)
    )
    return [name for (name,) in rows.all()]
