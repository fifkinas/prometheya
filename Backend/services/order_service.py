"""Writing an order («У-2», 02.10.2026).

The partner in Dnipro places an order, corrects it, attaches the invoice; the
plant ships it or cancels it. Every write here is one transaction and one
journal row, and every one the plant should hear about goes out after the
commit through the route's BackgroundTasks -- a notice about an order that
failed to save is worse than no notice.

A correction is never a silent overwrite: each one is a numbered row in
`production_order_revisions` with the difference in words («було → стало»),
because the owner's ask was exactly that -- «исправили такое число на такое».
Revision 0 is the order as placed.

What is made is read, never stored (`order_made.live_units`), so the two
refusals that depend on it -- a quantity below what is made, a placer
cancelling an order already in work -- read the scan log at the moment of the
write, under the order's row lock.
"""

import hashlib
import html
import io
import re
import zipfile
from datetime import date, datetime
from typing import Any, Literal

from fastapi import BackgroundTasks
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.notification_kinds import audience, kind
from core.permissions import Permission
from core.role_registry import get_role
from core.route import FULL_ROUTE, Route, stage_word
from core.security import permissions_for
from core.stealth import stealth_mask
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    ProductionOrder,
    ProductionOrderDraft,
    ProductionOrderFile,
    ProductionOrderItem,
    ProductionOrderRevision,
    ProductionOrderShipment,
    ProductionOrderTruck,
    Worker,
)
from services import order_stock
from services.notification_prefs import filter_chats
from services.order_made import live_units, stage_counts
from services.order_reads import (
    CLOSE_NOTHING_SENT,
    article,
    change_line,
    day_words,
    draft_eta,
    grouped,
    scan_first,
    ship_sentence,
    shipped_counts,
)
from services.order_route import order_route, route_values
from services.role_service import workers_with_permission

# Imported as a module, not by name: the autouse test fixture stubs
# `telegram_service.send_message`, and a `from … import` here would bind the
# real function before the stub is installed (invariant 26).
from services import telegram_service  # isort: skip

JOURNAL_TYPE = "Замовлення"

# The bounds the schema also holds (`ck_production_order_items_quantity`,
# `ck_production_order_files_size`), checked here first so the refusal is the
# sentence and not a constraint name.
QUANTITY_MAX = 100_000
# An order is a handful of articles; fifty rows is a catalogue, and the list
# the panel draws is bounded (invariant 20).
ITEMS_MAX = 50
# 10 MiB since «ЗВ-16» (P-215, 17.12.2026): a waybill photographed on a phone
# and a scanned PDF of several sheets did not fit in 5. nginx lets 15m through
# on /api/ (the multipart envelope rides on top), so this is the ceiling a
# person meets, in this sentence.
ORDER_FILE_MAX_BYTES = 10 * 1024 * 1024
FILE_TOO_BIG = "Файл більший за 10 МБ. Зменшіть його або сфотографуйте ТТН."
# The order's own papers (an invoice, a contract) are no waybill to photograph.
PAPER_TOO_BIG = "Файл більший за 10 МБ. Зменшіть його або зробіть PDF."
ORDER_FILES_MAX = 10
# A truck's waybill scans: three live at most («ЗВ-6»). Since «ЗВ-16» a scan is
# taken off, never deleted, and keeps its bytes for good («Ш»: nothing is
# deleted), so the live three alone would let upload, take off and upload
# again run without end, 10 MiB a time. Twelve in all, the ones taken off
# included, bound a truck at about 120 MiB. The order's own papers need no
# such bound: their delete is a real delete and their ten count every row.
TRUCK_FILES_MAX = 3
TRUCK_FILES_EVER_MAX = 12
TRUCK_FILES_SPENT = (
    f"До цієї відправки вже додано {TRUCK_FILES_EVER_MAX} файлів ТТН разом із прибраними, "
    "більше не можна. Номер ТТН вписується й далі; щоб замінити файл, зверніться до програміста."
)
FILENAME_MAX = 160

CUSTOMER_MAX = 120
EXTERNAL_NUMBER_MAX = 40
NOTE_MAX = 1000
REASON_MAX = 300

PDF = "application/pdf"
PNG = "image/png"
JPEG = "image/jpeg"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# The extension a stored file is served under follows its bytes, not the name
# it arrived with: «invoice.exe» that is a PDF downloads as «invoice.exe.pdf».
EXTENSIONS = {
    PDF: (".pdf",),
    PNG: (".png",),
    JPEG: (".jpg", ".jpeg"),
    XLSX: (".xlsx",),
    DOCX: (".docx",),
}

FILE_KINDS = ("invoice", "other")


def order_title(order: ProductionOrder) -> str:
    """How people call an order: «№ 12». The stored `ORD-00012` is for the export."""
    return f"№ {order.id}"


# «У-9b» (P-167 D10): the fields of the order form a refusal can stand at.
WhereField = Literal["customer", "external_number", "due_date", "note", "items", "route"]


def where(field: WhereField, battery_id: int | None = None) -> dict[str, Any]:
    """The refusal's place on the form: a field, or one line of «Вироби».

    The sentence stays the server's; the form puts that same sentence beside
    the field or the line instead of under the button."""
    place: dict[str, Any] = {"field": field}
    if battery_id is not None:
        place["battery_id"] = battery_id
    return {"where": place}


def _text(value: str | None, limit: int, sentence: str, field: WhereField | None = None) -> str:
    cleaned = (value or "").strip()
    if len(cleaned) > limit:
        raise ValidationError(sentence, extra=where(field) if field else None)
    return cleaned


# «ЗВ-5» (P-183 S6): the refusal at «Етапи зі сканером» -- the form disables
# the last tick, so only an older tab or a hand-made request meets it.
ROUTE_EMPTY = "Позначте хоча б один етап зі сканером"


def _route(flags: dict[str, bool]) -> Route:
    """The order's ticks as sent; none ticked is refused at the block."""
    try:
        return Route.from_flags(flags)
    except ValueError:
        raise ValidationError(ROUTE_EMPTY, extra=where("route")) from None


def _customer(value: str | None) -> str:
    customer = _text(value, CUSTOMER_MAX, f"Замовник - до {CUSTOMER_MAX} символів", "customer")
    if not customer:
        raise ValidationError("Вкажіть замовника - від кого це замовлення", extra=where("customer"))
    return customer


def _external_number(value: str | None) -> str | None:
    number = _text(
        value,
        EXTERNAL_NUMBER_MAX,
        f"Номер замовника - до {EXTERNAL_NUMBER_MAX} символів",
        "external_number",
    )
    return number or None


def _note(value: str | None) -> str:
    return _text(value, NOTE_MAX, f"Примітка - до {NOTE_MAX} символів", "note")


def _due(value: date | None) -> date | None:
    if value is not None and value < today_kyiv():
        raise ValidationError("Термін не може бути в минулому", extra=where("due_date"))
    return value


async def _checked_items(
    db: AsyncSession, items: list[tuple[int, int]]
) -> dict[int, BatteryConfig]:
    """The rows as asked, refused before anything is written; battery id → card."""
    if not items:
        raise ValidationError("Додайте хоча б один виріб", extra=where("items"))
    if len(items) > ITEMS_MAX:
        raise ValidationError(f"У замовленні до {ITEMS_MAX} позицій", extra=where("items"))
    seen: set[int] = set()
    for battery_id, quantity in items:
        if battery_id in seen:
            raise ValidationError(
                "Цей виріб уже є в замовленні - змініть кількість у його рядку",
                extra=where("items", battery_id),
            )
        seen.add(battery_id)
        if not 1 <= quantity <= QUANTITY_MAX:
            raise ValidationError(
                "Кількість у позиції - від 1 до 100 000", extra=where("items", battery_id)
            )
    cards = (
        (await db.execute(select(BatteryConfig).where(BatteryConfig.id.in_(seen)))).scalars().all()
    )
    found = {card.id: card for card in cards}
    missing = next((battery_id for battery_id, _ in items if battery_id not in found), None)
    if missing is not None:
        raise NotFoundError(
            "Виріб не знайдено - оновіть сторінку і оберіть його ще раз",
            extra=where("items", missing),
        )
    return found


def _items_line(order: ProductionOrder) -> str:
    return _items_words(order.items)


def _items_words(items: list[ProductionOrderItem]) -> str:
    return ", ".join(f"{article(item)} × {item.quantity}" for item in items)


async def _locked_order(db: AsyncSession, order_id: int) -> ProductionOrder:
    """The order under its row lock, so two corrections cannot share a revision."""
    order = (
        await db.execute(
            select(ProductionOrder)
            .where(ProductionOrder.id == order_id)
            .options(selectinload(ProductionOrder.items).selectinload(ProductionOrderItem.battery))
            .with_for_update(of=ProductionOrder)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if order is None:
        raise NotFoundError("Замовлення не знайдено - можливо, його номер змінився. Оновіть список")
    return order


def _assert_placed(order: ProductionOrder) -> None:
    if order.status == "shipped":
        raise ConflictError("Замовлення вже відвантажено - зміни неможливі, оформіть нове")
    if order.status == "cancelled":
        raise ConflictError("Замовлення скасовано - зміни неможливі, оформіть нове")


def _journal(db: AsyncSession, actor: Worker, description: str) -> None:
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_TYPE,
            description=description,
        )
    )


# The first half of the advisory lock's key («ЗВ-8»); the second is the owner.
_DRAFTS_LOCK = 211_008


async def lock_drafts(db: AsyncSession, owner_id: int) -> None:
    """One writer of one person's drafts at a time, until the transaction ends.

    Two things stand on it: the count under the cap is true, and a save that
    races the placement of its own order ends on one side of it or the other."""
    await db.execute(select(func.pg_advisory_xact_lock(_DRAFTS_LOCK, owner_id)))


async def place_order(
    db: AsyncSession,
    actor: Worker,
    *,
    customer: str,
    external_number: str | None,
    due_date: date | None,
    note: str | None,
    items: list[tuple[int, int]],
    acknowledge_short: bool = False,
    client_token: str | None = None,
    route: dict[str, bool] | None = None,
    background_tasks: BackgroundTasks,
) -> ProductionOrder:
    """A new order with its rows and revision 0; everybody it concerns is told.

    `route` is the form's «Етапи зі сканером» («ЗВ-5», P-183): the stages its
    packs are scanned at. None -- an older tab -- is the four work stages,
    «Пакування» off, the default every new order takes.

    The stock is checked again here, whatever the form showed: a short answer
    places the order only with `acknowledge_short` -- the partner pressed
    «Розмістити попри нестачу» having read the lines.

    «У-9b» (P-167 D7): with `client_token` the press is placed once. The same
    token from the same placer returns the FIRST order -- no second row, no
    second journal line, no second notice -- whatever the shelf says by now;
    a token another placer holds is refused. The row goes in by `INSERT … ON
    CONFLICT DO NOTHING` on `uq_production_orders_client_token` and the read
    after it, so two presses racing each other are one order too.

    «ЗВ-8»: the draft kept under that token goes in this same transaction, so
    a refused placement leaves it where it was.
    """
    token = (client_token or "").strip() or None
    if token is not None:
        first = await _placed_by_token(db, actor, token)
        if first is not None:
            return first
    customer = _customer(customer)
    external = _external_number(external_number)
    note_text = _note(note)
    due = _due(due_date)
    chosen = _route(route) if route is not None else FULL_ROUTE
    cards = await _checked_items(db, items)
    stock = await order_stock.check(db, _rows(items, cards))
    if stock["status"] == order_stock.SHORT and not acknowledge_short:
        raise ConflictError("Складу не вистачає - підтвердіть розміщення попри нестачу")

    now = now_kyiv()
    inserted = (
        await db.execute(
            pg_insert(ProductionOrder)
            .values(
                status="placed",
                customer=customer,
                external_number=external,
                due_date=due,
                note=note_text,
                placed_by_id=actor.id,
                placed_by_name=actor.full_name,
                placed_at=now,
                stock_status=stock["status"],
                stock_report=order_stock.report(stock),
                client_token=token,
                **route_values(chosen),
            )
            .on_conflict_do_nothing(constraint=ONE_PRESS_KEY)
            .returning(ProductionOrder.id)
        )
    ).scalar_one_or_none()
    if inserted is None:
        # The same token won a race a moment ago: the read after the conflict.
        assert token is not None  # noqa: S101 — a NULL token never conflicts
        first = await _placed_by_token(db, actor, token)
        if first is None:
            raise ConflictError(ALREADY_PLACED)
        return first
    order = (
        await db.execute(
            select(ProductionOrder)
            .where(ProductionOrder.id == inserted)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    order.order_number = f"ORD-{order.id:05d}"
    rows = [
        ProductionOrderItem(
            order_id=order.id, battery_id=battery_id, quantity=quantity, position=index
        )
        for index, (battery_id, quantity) in enumerate(items)
    ]
    for row in rows:
        row.battery = cards[row.battery_id]
    db.add_all(rows)
    db.add(
        ProductionOrderRevision(
            order_id=order.id,
            revision=0,
            changed_by_id=actor.id,
            changed_by_name=actor.full_name,
            changed_at=now,
            changes=[],
            note=None,
        )
    )
    _journal(
        db,
        actor,
        f"Розмістив замовлення {order_title(order)} ({customer}): {_items_words(rows)}",
    )
    if token is not None:
        # An autosave still in flight waits here and then finds the order placed.
        await lock_drafts(db, actor.id)
        await db.execute(
            delete(ProductionOrderDraft).where(
                ProductionOrderDraft.owner_id == actor.id, ProductionOrderDraft.token == token
            )
        )
    await db.commit()

    total = sum(row.quantity for row in rows)
    lines = [
        f"<b>Нове замовлення {order_title(order)}</b> від {html.escape(customer)}",
        f"Розмістив(ла): {html.escape(actor.full_name)}",
        html.escape(_items_words(rows)),
        f"Разом {total} шт" + (f", термін {day_words(due)}" if due else ""),
    ]
    if external:
        lines.append(f"Номер замовника: {html.escape(external)}")
    await announce(db, "order_placed", actor, "\n".join(lines), background_tasks)
    await announce_stock(db, order, stock, None, actor, background_tasks)
    return order


ONE_PRESS_KEY = "uq_production_orders_client_token"
ALREADY_PLACED = "Це замовлення вже розміщено - оновіть список"


async def _placed_by_token(db: AsyncSession, actor: Worker, token: str) -> ProductionOrder | None:
    """The order this press already placed, or None; another placer's token is refused.

    The same answer for any state the first order is in by now: the route
    reads it whole, so a repeated press shows what the first one made of it."""
    first = (
        await db.execute(
            select(ProductionOrder)
            .where(ProductionOrder.client_token == token)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if first is None:
        return None
    if first.placed_by_id is None or first.placed_by_id != actor.id:
        raise ConflictError(ALREADY_PLACED)
    return first


def _rows(items: list[tuple[int, int]], cards: dict[int, BatteryConfig]) -> order_stock.Rows:
    return [(battery_id, quantity, cards[battery_id].name) for battery_id, quantity in items]


async def check_draft(
    db: AsyncSession,
    items: list[tuple[int, int]],
    *,
    due_date: date | None = None,
    order_id: int | None = None,
    route: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """«Завод відповідає»: the shelf, the date and the queue for the rows as typed.

    Nothing written. `order_id` is the order being corrected: the shelf does
    not count it against itself, and the queue moves it rather than adding a
    second one («У-9b», P-167 D11). `eta` and `queue` are new keys beside the
    stock answer, so a form that reads only the shelf reads it as before.
    `route` is the form's ticks as they stand («ЗВ-5»): the date follows them."""
    chosen = _route(route) if route is not None else None
    cards = await _checked_items(db, items)
    answer = await order_stock.check(db, _rows(items, cards), order_id)
    answer["eta"], answer["queue"] = await draft_eta(db, items, due_date, order_id, chosen)
    return answer


async def update_order(
    db: AsyncSession,
    order_id: int,
    actor: Worker,
    *,
    customer: str,
    external_number: str | None,
    due_date: date | None,
    note: str | None,
    items: list[tuple[int, int]],
    change_note: str | None,
    route: dict[str, bool] | None = None,
    background_tasks: BackgroundTasks,
) -> ProductionOrder:
    """A correction: the new state in full, stored as its difference from the old.

    `route` («ЗВ-5», P-183 S7): new ticks are one more correction, one line
    «етапи: було → стало»; None -- an older tab -- keeps the stored ones.

    «ЗВ-7» (P-183 C1–C4): a shipped order is continued by the same correction
    when, after it, some article is owed more than was sent -- it goes back in
    work under its number, and the revision opens with a status marker. A
    continue may not keep a term already past; a cancelled order is not
    continued.
    """
    order = await _locked_order(db, order_id)
    if order.status == "cancelled":
        raise ConflictError("Замовлення скасовано - зміни неможливі, оформіть нове")
    continuing = order.status == "shipped"
    customer = _customer(customer)
    external = _external_number(external_number)
    note_text = _note(note)
    reason = _text(change_note, REASON_MAX, f"Пояснення до зміни - до {REASON_MAX} символів")
    old_route = order_route(order)
    new_route = _route(route) if route is not None else old_route
    cards = await _checked_items(db, items)

    changes: list[dict[str, Any]] = []
    for field, new in (
        ("customer", customer),
        ("external_number", external),
        ("note", note_text),
    ):
        old = getattr(order, field)
        if (old or None) != (new or None):
            changes.append({"field": field, "old": old or None, "new": new or None})
    kept_past = due_date is not None and due_date == order.due_date and due_date < today_kyiv()
    if continuing and kept_past:
        raise ValidationError(
            f"Термін {day_words(due_date)} уже минув - вкажіть новий або приберіть його",
            extra=where("due_date"),
        )
    if due_date != order.due_date:
        _due(due_date)
        changes.append(
            {
                "field": "due_date",
                "old": order.due_date.isoformat() if order.due_date else None,
                "new": due_date.isoformat() if due_date else None,
            }
        )
    if new_route != old_route:
        # The ticked kinds, in the line's order: `change_line` words them.
        changes.append(
            {"field": "route", "old": list(old_route.kinds), "new": list(new_route.kinds)}
        )

    made = await live_units(db, order.id)
    wanted = dict(items)
    current = {item.battery_id: item for item in order.items}
    # «ЗВ-1»: what is sent is a floor before what is made -- a truck that left
    # cannot be un-ordered; an article with any shipment row, even a voided
    # one, stays on the order, because the row names it.
    sent = (await shipped_counts(db, [order.id])).get(order.id, {})
    with_rows = await _items_with_shipments(db, order.id)
    for battery_id, item in current.items():
        new_quantity = wanted.get(battery_id)
        if new_quantity is None and item.id in with_rows:
            raise ConflictError(
                f"Для {article(item)} вже є відправки - прибрати виріб із замовлення не можна",
                extra=where("items", battery_id),
            )
        n_sent = sent.get(item.id, 0)
        if new_quantity is not None and new_quantity < n_sent:
            raise ConflictError(
                f"{article(item)}: не нижче відправленого: {grouped(n_sent)}",
                extra=where("items", battery_id),
            )
    for battery_id, item in current.items():
        n = made.get(battery_id, 0)
        new_quantity = wanted.get(battery_id)
        if new_quantity is None and n:
            raise ConflictError(
                f"Для {article(item)} вже виготовлено {n} - прибрати виріб із замовлення не можна",
                extra=where("items", battery_id),
            )
        if new_quantity is not None and new_quantity < n:
            raise ConflictError(
                f"Для {article(item)} вже виготовлено {n} - менше вказати не можна",
                extra=where("items", battery_id),
            )
    for battery_id, item in current.items():
        if battery_id not in wanted:
            changes.append(
                {
                    "field": "quantity",
                    "battery_id": battery_id,
                    "article": article(item),
                    "old": item.quantity,
                    "new": None,
                }
            )
    for battery_id, quantity in items:
        existing = current.get(battery_id)
        if existing is None:
            changes.append(
                {
                    "field": "quantity",
                    "battery_id": battery_id,
                    "article": cards[battery_id].name,
                    "old": None,
                    "new": quantity,
                }
            )
        elif existing.quantity != quantity:
            changes.append(
                {
                    "field": "quantity",
                    "battery_id": battery_id,
                    "article": article(existing),
                    "old": existing.quantity,
                    "new": quantity,
                }
            )
    if continuing:
        # Owed after the change: a raised quantity above what was sent, or a
        # new article. Anything else would close the order again at once.
        owes = any(
            quantity > (sent.get(current[battery_id].id, 0) if battery_id in current else 0)
            for battery_id, quantity in items
        )
        if not owes:
            raise ValidationError(CONTINUE_OWES_NOTHING, extra=where("items"))
        changes.insert(0, {"field": "status", "old": "shipped", "new": "placed"})
    if not changes:
        raise ValidationError("Нічого не змінено - виправте кількість, термін чи примітку")

    order.customer = customer
    order.external_number = external
    order.note = note_text
    order.due_date = due_date
    for column, value in route_values(new_route).items():
        setattr(order, column, value)
    kept = []
    for index, (battery_id, quantity) in enumerate(items):
        row = current.get(battery_id)
        if row is None:
            row = ProductionOrderItem(battery_id=battery_id, quantity=quantity, position=index)
            row.battery = cards[battery_id]
        else:
            row.quantity = quantity
            row.position = index
        kept.append(row)
    # delete-orphan on the relationship: a row left out of the list is deleted.
    order.items = kept
    # «ЗВ-1»: a short order is closed by bringing every quantity down to what
    # was sent -- the correction itself is the act that closes it.
    closes = not continuing and all(
        row.id is not None and row.quantity <= sent.get(row.id, 0) for row in order.items
    )
    if closes:
        _close(order, actor, new_route.last)
    if continuing:
        _reopen(order)
    # The answer follows the quantities: a correction upward can make the
    # order short, and the warehouse hears it the way it heard the placement.
    stock_before = order.stock_status
    stock = await order_stock.check(db, _rows(items, cards), order.id)
    order.stock_status = stock["status"]
    order.stock_report = order_stock.report(stock)

    revision = (
        await db.execute(
            select(func.coalesce(func.max(ProductionOrderRevision.revision), -1)).where(
                ProductionOrderRevision.order_id == order.id
            )
        )
    ).scalar_one() + 1
    db.add(
        ProductionOrderRevision(
            order_id=order.id,
            revision=revision,
            changed_by_id=actor.id,
            changed_by_name=actor.full_name,
            changed_at=now_kyiv(),
            changes=changes,
            note=reason or None,
        )
    )
    # The status marker is the revision's; the journal and the notice say it in words.
    told = [c for c in changes if c["field"] != "status"]
    words = "; ".join(change_line(c) for c in told)
    closed_words = f"; {CLOSED_BY_CORRECTION}" if closes else ""
    reopened_words = f"; {REOPENED}" if continuing else ""
    _journal(
        db,
        actor,
        f"Змінив замовлення {order_title(order)} (виправлення {revision}): "
        f"{words}{closed_words}{reopened_words}",
    )
    await db.commit()

    head = (
        f"<b>{CONTINUED}: {order_title(order)}</b>"
        if continuing
        else f"<b>Замовлення {order_title(order)} змінено</b>"
    )
    lines = [
        f"{head} ({html.escape(order.customer)})",
        f"Змінив(ла): {html.escape(actor.full_name)}",
        *(html.escape(change_line(c)) for c in told),
    ]
    if reason:
        lines.append(f"Пояснення: {html.escape(reason)}")
    if closes:
        lines.append(CLOSED_BY_CORRECTION)
    await announce(db, "order_changed", actor, "\n".join(lines), background_tasks)
    if not closes:
        # A closed order needs nothing more from the shelf; its notice would be noise.
        await announce_stock(db, order, stock, stock_before, actor, background_tasks)
    return order


SHORTAGE_NOTE_MAX = 300


async def set_shortage(
    db: AsyncSession,
    order_id: int,
    actor: Worker,
    *,
    note: str | None,
    eta: date | None,
) -> ProductionOrder:
    """«Довеземо до {dd.mm}: {note}» -- the placer's word on the missing parts.

    Both empty clears it. The date may not be in the past: a promise already
    broken is not a promise to write down.
    """
    text = _text(note, SHORTAGE_NOTE_MAX, f"Примітка до нестачі - до {SHORTAGE_NOTE_MAX} символів")
    if eta is not None and eta < today_kyiv():
        raise ValidationError("Дата довезення не може бути в минулому")
    order = await _locked_order(db, order_id)
    _assert_placed(order)
    order.shortage_note = text or None
    order.shortage_eta = eta
    if text or eta:
        when = f"до {day_words(eta)}" if eta else "без дати"
        words = f"Довезе {when}" + (f": {text}" if text else "")
    else:
        words = "Прибрав примітку про довезення"
    _journal(db, actor, f"Замовлення {order_title(order)}: {words}")
    await db.commit()
    return order


async def announce_stock(
    db: AsyncSession,
    order: ProductionOrder,
    answer: dict[str, Any],
    before: str | None,
    actor: Worker,
    background_tasks: BackgroundTasks,
) -> None:
    """The stock kind a change of answer sends: into short, or out of it to green."""
    code = order_stock.transition(before, answer["status"])
    if code is None:
        return
    await announce(
        db, code, actor, html.escape(order_stock.notice(order, answer)), background_tasks
    )


async def recheck_short(
    db: AsyncSession, actor: Worker, background_tasks: BackgroundTasks
) -> list[int]:
    """After an arrival: every order stored short is read again; a green one is said once.

    Any arrival, not only one booked «до замовлення»: a delivery booked plain
    covers a shortage just as well, and the order should not stay red because
    the storekeeper did not pick it in the list. The stored status is the
    latch -- the second arrival finds the order already green and says nothing.
    """
    short_orders = list(
        (
            await db.execute(
                select(ProductionOrder)
                .where(
                    ProductionOrder.status == "placed",
                    ProductionOrder.stock_status == order_stock.SHORT,
                )
                .options(order_stock.with_items())
                .with_for_update(of=ProductionOrder)
            )
        )
        .scalars()
        .all()
    )
    if not short_orders:
        return []
    live = await order_stock.answers(db, short_orders)
    turned: list[tuple[ProductionOrder, dict[str, Any]]] = []
    for order in short_orders:
        answer = live[order.id]
        if answer["status"] == order_stock.SHORT:
            continue
        order.stock_status = answer["status"]
        order.stock_report = order_stock.report(answer)
        turned.append((order, answer))
    await db.commit()
    for order, answer in turned:
        await announce_stock(db, order, answer, order_stock.SHORT, actor, background_tasks)
    return [order.id for order, _ in turned]


# «ЗВ-9»: the kinds of a cancel off the list, with the words stored as the
# reason when nobody typed more. «Інше» has no phrase: it needs the text.
CANCEL_OTHER = "other"
CANCEL_PHRASES = {
    "mistake": "Помилка при введенні",
    "customer": "Клієнт відмовився",
    "replaced": "Замінено іншим замовленням",
}


async def cancel_order(
    db: AsyncSession,
    order_id: int,
    actor: Worker,
    reason: str,
    background_tasks: BackgroundTasks,
    *,
    cancel_kind: str = CANCEL_OTHER,
) -> ProductionOrder:
    """The placer cancels while nothing is made; the plant (APPROVE_ORDERS) at any time.

    `cancel_kind` («ЗВ-9») is the reason picked off the list; a listed one may
    come without a text, and its phrase is then the reason stored and said.
    An older tab sends none and is «Інше», which asks for the text as before.
    """
    if cancel_kind != CANCEL_OTHER and cancel_kind not in CANCEL_PHRASES:
        raise ValidationError("Оберіть причину скасування зі списку")
    text = _text(reason, REASON_MAX, f"Причина - до {REASON_MAX} символів")
    text = text or CANCEL_PHRASES.get(cancel_kind, "")
    if not text:
        raise ValidationError("Вкажіть причину скасування")
    order = await _locked_order(db, order_id)
    _assert_placed(order)
    if Permission.APPROVE_ORDERS not in permissions_for(actor):
        if order.placed_by_id != actor.id:
            raise ForbiddenError(
                "Скасувати замовлення може той, хто його розмістив, "
                "або керівник зміни, директор чи програміст"
            )
        made = sum((await live_units(db, order.id)).values())
        if made:
            raise ConflictError(
                f"За замовленням уже виготовлено {made} шт - скасувати його тепер можуть "
                "лише керівник зміни, директор і програміст"
            )

    order.status = "cancelled"
    order.cancelled_at = now_kyiv()
    order.cancelled_by_name = actor.full_name
    order.cancel_reason = text
    order.cancel_kind = cancel_kind
    _journal(db, actor, f"Скасував замовлення {order_title(order)} ({order.customer}): {text}")
    await db.commit()

    await announce(
        db,
        "order_cancelled",
        actor,
        f"<b>Замовлення {order_title(order)} скасовано</b> ({html.escape(order.customer)})\n"
        f"Скасував(ла): {html.escape(actor.full_name)}\n"
        f"Причина: {html.escape(text)}",
        background_tasks,
    )
    return order


async def ship_order(
    db: AsyncSession,
    order_id: int,
    actor: Worker,
    background_tasks: BackgroundTasks,
) -> ProductionOrder:
    """The whole remainder in one act -- the old «Відвантажено», kept for an old tab.

    Every row must have as many packs done as were ordered; done is past the
    last stage the order's own route ticks («ЗВ-5», `core.route`) -- «ВТК»
    while all four are ticked. Since «ЗВ-1» it is a thin wrapper over the shipments: it
    writes one row per article for what is still owed (all of it is on the
    shelf, or the sentence refuses) and closes the order, with the journal
    line and the message it always had. The order keeps the stage
    (`shipped_stage`), so it reads whole after the route moves.
    """
    order = await _locked_order(db, order_id)
    _assert_placed(order)
    route = order_route(order)
    counts = (await stage_counts(db, [order.id])).get(order.id, {})
    sent = (await shipped_counts(db, [order.id])).get(order.id, {})
    for item in order.items:
        ready = route.done(counts.get(item.battery_id, {}))
        if ready < item.quantity:
            raise ConflictError(
                ship_sentence(
                    {"article": article(item), "ready": ready, "quantity": item.quantity},
                    route.last,
                )
            )

    now = now_kyiv()
    # «ЗВ-6» (P-183 T5): the old act is one truck too, without a waybill yet.
    truck = await _new_truck(db, order, actor, now, None)
    for item in order.items:
        owed = item.quantity - sent.get(item.id, 0)
        if owed > 0:
            db.add(_shipment_row(order, truck, item, owed, actor, now, None))
    _close(order, actor, route.last, now)
    total = sum(item.quantity for item in order.items)
    by_stage = "" if route.last == "ready" else f", готовність за етапом «{stage_word(route.last)}»"
    _journal(
        db,
        actor,
        f"Відвантажив замовлення {order_title(order)} ({order.customer}), "
        f"відправка № {truck.number}: {total} шт{by_stage}",
    )
    await db.commit()

    await announce(
        db,
        "order_shipped",
        actor,
        f"<b>Замовлення {order_title(order)} відвантажено</b> ({html.escape(order.customer)}), "
        f"відправка № {truck.number}\n"
        f"Відвантажив(ла): {html.escape(actor.full_name)}\n"
        f"{html.escape(_items_line(order))} - разом {total} шт",
        background_tasks,
    )
    return order


# ── Shipments per article («ЗВ-1», 15.11.2026) ──────────────────────────────
#
# The owner, 07.11.2026: the shift lead opens the order and marks what went
# out; the screen shows packed, lying ready, sent, and what is still left. One
# act is one truck: a row per article, the order's row locked, the shelf read
# under the lock, so two trucks racing for the same packs cannot both leave.

SHIPMENT_NOTE_MAX = 300
VOID_REASON_MAX = 300
CLOSED_BY_CORRECTION = "усе замовлене відправлено - замовлення закрито"


def _close(order: ProductionOrder, actor: Worker, stage: str, at: datetime | None = None) -> None:
    """Status «shipped» by this act, with the stage readiness was counted by («ЗВ-0a»)."""
    order.status = "shipped"
    order.shipped_at = at or now_kyiv()
    order.shipped_by_name = actor.full_name
    order.shipped_stage = stage


def _reopen(order: ProductionOrder) -> None:
    """Back in work: a void that leaves something owed, or a continue («ЗВ-7», P-183 C2).

    «ЗВ-9»: the mark of a close by hand and the archive's go with the close:
    an order in work carries neither, and the schema says the same."""
    order.status = "placed"
    order.shipped_at = None
    order.shipped_by_name = None
    order.shipped_stage = None
    order.closed_short = False
    order.close_reason = None
    _out_of_archive(order)


# ── The close by hand and the archive («ЗВ-9», P-211) ───────────────────────
#
# An order whose rest is not going to leave used to be closed by a correction
# that cut the quantities down to what was sent, and the number ordered was
# lost. Now it is closed as it is: the quantities stay, and the order says by
# whom, why and how much did not go.

CLOSED_ALREADY = "Замовлення вже закрите"
CLOSED_BY_HAND_SEND = "Замовлення закрито вручну. Щоб відправити ще, продовжіть його"


async def close_order(
    db: AsyncSession,
    order_id: int,
    actor: Worker,
    reason: str,
    background_tasks: BackgroundTasks,
) -> ProductionOrder:
    """«Закрити замовлення»: shipped by this act with something still owed, and why.

    Only an order in work from which a truck went and stands: with nothing
    sent it is a cancel. The quantities are not touched, so what did not go is
    read from them for ever; a continue («ЗВ-7») takes the mark off. Everybody
    a truck is said to hears this too, by the same kind (`order_shipped`).
    """
    text = _text(reason, REASON_MAX, f"Причина закриття: до {REASON_MAX} символів")
    if not text:
        raise ValidationError("Вкажіть причину закриття")
    order = await _locked_order(db, order_id)
    if order.status == "shipped":
        raise ConflictError(CLOSED_ALREADY)
    _assert_placed(order)
    sent = (await shipped_counts(db, [order.id])).get(order.id, {})
    if not any(sent.values()):
        raise ConflictError(CLOSE_NOTHING_SENT)
    _close(order, actor, order_route(order).last)
    order.closed_short = True
    order.close_reason = text
    unsent = ", ".join(
        f"{article(item)} × {grouped(item.quantity - sent.get(item.id, 0))}"
        for item in order.items
        if item.quantity > sent.get(item.id, 0)
    )
    head = f"Замовлення {order_title(order)} закрито вручну"
    rest = f": {actor.full_name}. Причина: {text.rstrip('.')}."
    if unsent:
        rest += f" Не відвантажено: {unsent}"
    _journal(db, actor, head + rest)
    await db.commit()

    await announce(
        db, "order_shipped", actor, f"<b>{head}</b>{html.escape(rest)}", background_tasks
    )
    return order


def _out_of_archive(order: ProductionOrder) -> None:
    order.archived_at = None
    order.archived_by_id = None
    order.archived_by_name = None


async def archive_order(db: AsyncSession, order_id: int, actor: Worker) -> ProductionOrder:
    """«В архів»: a finished order leaves the closed lists; nobody is written to."""
    order = await _locked_order(db, order_id)
    if order.status == "placed":
        raise ConflictError("В архів кладуть закрите або скасоване замовлення")
    if order.archived_at is not None:
        when = to_kyiv(order.archived_at).strftime("%d.%m.%Y о %H:%M")
        mask = await stealth_mask(db, actor)
        first = mask.author(order.archived_by_name, order.archived_by_id) or "хтось інший"
        raise ConflictError(f"Замовлення вже в архіві: {first}, {when}")
    order.archived_at = now_kyiv()
    order.archived_by_id = actor.id
    order.archived_by_name = actor.full_name
    _journal(db, actor, f"Поклав в архів замовлення {order_title(order)} ({order.customer})")
    await db.commit()
    return order


async def unarchive_order(db: AsyncSession, order_id: int, actor: Worker) -> ProductionOrder:
    """«Повернути з архіву»: back among the shipped or the cancelled, as it was."""
    order = await _locked_order(db, order_id)
    if order.archived_at is None:
        raise ConflictError("Замовлення не в архіві. Оновіть список")
    _out_of_archive(order)
    _journal(db, actor, f"Повернув з архіву замовлення {order_title(order)} ({order.customer})")
    await db.commit()
    return order


# «ЗВ-7» (P-183 C1, C3): the refusals of a continue and the words it writes.
CONTINUE_OWES_NOTHING = "Щоб продовжити замовлення, збільште кількість або додайте виріб"
CONTINUED = "Замовлення продовжено"
REOPENED = "замовлення знову в роботі"


# ── The truck and its waybill («ЗВ-6», P-183 T1–T7) ─────────────────────────
#
# A truck is a row: its number counts the order's trucks from 1 and is never
# reused, the waybill («ТТН») number is written once on it, and the scans of
# the paper are files hung on it. Numbering runs under the order's row lock;
# `uq_production_order_trucks_order_number` is the floor.

WAYBILL_MAX = 40
# T2 ★: the waybill is optional when the truck leaves -- the paper is often
# written while it is loaded, and a refused press at the gate is worse than a
# visible debt («ТТН не додано»). Setting this True makes it a refusal.
WAYBILL_REQUIRED = False
WAYBILL_MISSING = "Вкажіть номер ТТН - без нього відправку не записано"
TRUCK_NOT_FOUND = "Відправку не знайдено в цьому замовленні"


def _waybill(value: str | None) -> str | None:
    """The waybill number as typed, trimmed; blank is none."""
    number = (value or "").strip()
    if len(number) > WAYBILL_MAX:
        raise ValidationError(f"Номер ТТН - до {WAYBILL_MAX} символів")
    return number or None


def truck_head(order: ProductionOrder, truck: ProductionOrderTruck) -> str:
    """How a truck's journal line opens: «Замовлення № 12 (замовник), відправка № 3»."""
    return f"Замовлення {order_title(order)} ({order.customer}), відправка № {truck.number}"


async def _new_truck(
    db: AsyncSession,
    order: ProductionOrder,
    actor: Worker,
    at: datetime,
    waybill: str | None,
) -> ProductionOrderTruck:
    """The order's next truck; the caller holds the order's row lock."""
    number = (
        await db.execute(
            select(func.coalesce(func.max(ProductionOrderTruck.number), 0)).where(
                ProductionOrderTruck.order_id == order.id
            )
        )
    ).scalar_one() + 1
    truck = ProductionOrderTruck(
        order_id=order.id,
        number=number,
        sent_at=at,
        waybill_number=waybill,
        waybill_by_name=actor.full_name if waybill else None,
        waybill_at=at if waybill else None,
    )
    db.add(truck)
    await db.flush()
    return truck


def _shipment_row(
    order: ProductionOrder,
    truck: ProductionOrderTruck,
    item: ProductionOrderItem,
    quantity: int,
    actor: Worker,
    at: datetime,
    note: str | None,
) -> ProductionOrderShipment:
    return ProductionOrderShipment(
        order_id=order.id,
        truck_id=truck.id,
        item_id=item.id,
        quantity=quantity,
        shipped_at=at,
        shipped_by_id=actor.id,
        shipped_by_name=actor.full_name,
        note=note,
    )


async def _items_with_shipments(db: AsyncSession, order_id: int) -> set[int]:
    """The order's items any shipment row names, a voided one included."""
    rows = await db.execute(
        select(ProductionOrderShipment.item_id)
        .where(ProductionOrderShipment.order_id == order_id)
        .distinct()
    )
    return set(rows.scalars().all())


def _assert_sendable(order: ProductionOrder) -> None:
    if order.closed_short:
        raise ConflictError(CLOSED_BY_HAND_SEND)
    if order.status == "shipped":
        raise ConflictError("Замовлення вже відправлено повністю - відправляти більше нічого")
    if order.status == "cancelled":
        raise ConflictError("Замовлення скасовано - відправити його не можна")


def refusal_over_shelf(name: str, ready: int, shipped: int, asked: int, ready_stage: str) -> str:
    """«3S4P: готових 2 000, відправлено 1 500 — ще 500 можна відправити, 700 ні; спершу скани ВТК»."""
    on_shelf = max(0, ready - shipped)
    head = f"{name}: готових {grouped(ready)}, відправлено {grouped(shipped)}"
    if on_shelf == 0:
        return (
            f"{head} - на полиці нічого, {grouped(asked)} відправити не можна; "
            f"{scan_first(ready_stage)}"
        )
    return (
        f"{head} - ще {grouped(on_shelf)} можна відправити, {grouped(asked - on_shelf)} ні; "
        f"{scan_first(ready_stage)}"
    )


async def send_shipment(
    db: AsyncSession,
    order_id: int,
    actor: Worker,
    *,
    lines: list[tuple[int, int]],
    note: str | None,
    waybill_number: str | None = None,
    background_tasks: BackgroundTasks,
) -> tuple[ProductionOrder, ProductionOrderTruck]:
    """One truck: `lines` are (item id, packs). Refused whole, in one sentence, or written whole.

    A line is capped by what is still owed and by the shelf -- packs done for
    the order (`Route.done`) less what already went. When every article is
    owed nothing more the order closes by this act (`shipped_stage` =
    `Route.last`, the «ЗВ-0a» rule). The journal and Telegram name each
    article with what went and what is left, the truck's number and the
    waybill number when one was typed («ЗВ-6»). The truck is returned so the
    answer can name it and the form can hang the waybill's file on it.
    """
    note_text = _text(
        note, SHIPMENT_NOTE_MAX, f"Примітка до відправки - до {SHIPMENT_NOTE_MAX} символів"
    )
    waybill = _waybill(waybill_number)
    if WAYBILL_REQUIRED and waybill is None:
        raise ValidationError(WAYBILL_MISSING)
    # The form leaves out the articles nobody typed a number for; a 0 that
    # arrives is a line somebody meant, and it is refused by name below.
    wanted = list(lines)
    if not wanted:
        raise ValidationError("Вкажіть, скільки відправляєте, хоча б для одного виробу")
    if len(lines) > ITEMS_MAX:
        raise ValidationError(f"У відправці до {ITEMS_MAX} позицій")
    if len({item_id for item_id, _ in lines}) != len(lines):
        raise ValidationError("Цей виріб уже є у відправці - змініть кількість у його рядку")

    order = await _locked_order(db, order_id)
    _assert_sendable(order)
    route = order_route(order)
    counts = (await stage_counts(db, [order.id])).get(order.id, {})
    sent = (await shipped_counts(db, [order.id])).get(order.id, {})
    items = {item.id: item for item in order.items}

    for item_id, quantity in wanted:
        item = items.get(item_id)
        if item is None:
            raise ValidationError(
                f"Цього виробу немає в замовленні {order_title(order)} - оновіть сторінку"
            )
        if not 1 <= quantity <= QUANTITY_MAX:
            raise ValidationError(f"{article(item)}: кількість у відправці - від 1 до 100 000")
        shipped = sent.get(item.id, 0)
        owed = item.quantity - shipped
        if quantity > owed:
            raise ConflictError(
                f"{article(item)}: замовлено {grouped(item.quantity)}, "
                f"відправлено {grouped(shipped)} - більше {grouped(max(0, owed))} "
                "відправити не можна"
            )
        ready = route.done(counts.get(item.battery_id, {}))
        if quantity > ready - shipped:
            raise ConflictError(
                refusal_over_shelf(article(item), ready, shipped, quantity, route.last)
            )

    now = now_kyiv()
    truck = await _new_truck(db, order, actor, now, waybill)
    words: list[str] = []
    told: list[str] = []
    label = order.external_number or order_title(order)
    for item_id, quantity in wanted:
        item = items[item_id]
        db.add(_shipment_row(order, truck, item, quantity, actor, now, note_text or None))
        sent[item.id] = sent.get(item.id, 0) + quantity
        left = item.quantity - sent[item.id]
        words.append(f"{grouped(quantity)} × {article(item)} (залишилось {grouped(left)})")
        told.append(
            f"{label}: {article(item)} - відправлено {grouped(quantity)}, "
            f"залишилось {grouped(left)}"
        )
    closes = all(item.quantity <= sent.get(item.id, 0) for item in order.items)
    if closes:
        _close(order, actor, route.last, now)
    by_stage = "" if route.last == "ready" else f", готовність за етапом «{stage_word(route.last)}»"
    description = f"{truck_head(order, truck)}: відправлено " + ", ".join(words)
    if waybill:
        description += f"; ТТН № {waybill}"
    if note_text:
        description += f"; примітка: {note_text}"
    if closes:
        description += f"; усе відправлено - замовлення закрито{by_stage}"
    _journal(db, actor, description)
    await db.commit()

    message = [
        f"<b>Відправка № {truck.number} за замовленням {order_title(order)}</b> "
        f"({html.escape(order.customer)})",
        f"Відправив(ла): {html.escape(actor.full_name)}",
        *(html.escape(line) for line in told),
    ]
    if waybill:
        message.append(f"ТТН № {html.escape(waybill)}")
    if note_text:
        message.append(f"Примітка: {html.escape(note_text)}")
    if closes:
        message.append("Усе замовлене відправлено - замовлення закрито")
    await announce(db, "order_shipped", actor, "\n".join(message), background_tasks)
    return order, truck


async def void_shipment(
    db: AsyncSession,
    order_id: int,
    shipment_id: int,
    actor: Worker,
    reason: str,
    *,
    background_tasks: BackgroundTasks,
) -> ProductionOrder:
    """A wrong row voided with its reason; a closed order owed something again reopens.

    Nothing is deleted: the row stays listed with who voided it and why, and
    drops out of «відправлено» the moment this commits. The group that saw
    the truck (`order_shipped`) is told it was cancelled and what is left, so
    the chat keeps no number that no longer exists. A refusal tells nobody.
    """
    text = _text(reason, VOID_REASON_MAX, f"Причина - до {VOID_REASON_MAX} символів")
    if not text:
        raise ValidationError("Вкажіть причину скасування відправки")
    order = await _locked_order(db, order_id)
    if order.status == "cancelled":
        raise ConflictError("Замовлення скасовано - його відправки не змінюються")
    row = (
        await db.execute(
            select(ProductionOrderShipment)
            .where(
                ProductionOrderShipment.id == shipment_id,
                ProductionOrderShipment.order_id == order.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Відправку не знайдено - оновіть сторінку замовлення")
    if row.voided_at is not None:
        first = (await stealth_mask(db, actor)).author(row.voided_by_name, row.voided_by_id)
        raise ConflictError(
            f"Цю відправку вже скасовано - {first or 'хтось інший'}, "
            f"{day_words(to_kyiv(row.voided_at).date())}"
        )
    row.voided_at = now_kyiv()
    row.voided_by_id = actor.id
    row.voided_by_name = actor.full_name
    row.void_reason = text
    await db.flush()

    reopened = False
    sent = (await shipped_counts(db, [order.id])).get(order.id, {})
    if order.status == "shipped" and any(
        item.quantity > sent.get(item.id, 0) for item in order.items
    ):
        _reopen(order)
        reopened = True
    item = next((item for item in order.items if item.id == row.item_id), None)
    name = article(item) if item is not None else "виріб"
    day = day_words(to_kyiv(row.shipped_at).date())
    description = (
        f"Замовлення {order_title(order)}: скасовано відправку {grouped(row.quantity)} × {name} "
        f"від {day}: {text}"
    )
    if reopened:
        description += "; замовлення знову в роботі"
    _journal(db, actor, description)
    await db.commit()

    label = order.external_number or order_title(order)
    left = item.quantity - sent.get(item.id, 0) if item is not None else 0
    message = [
        f"<b>Скасовано відправку за замовленням {order_title(order)}</b> "
        f"({html.escape(order.customer)})",
        f"Скасував(ла): {html.escape(actor.full_name)}",
        html.escape(
            f"{label}: {name} - скасовано {grouped(row.quantity)} від {day}, "
            f"залишилось {grouped(left)}"
        ),
        f"Причина: {html.escape(text)}",
    ]
    if reopened:
        message.append("Замовлення знову в роботі")
    await announce(db, "order_shipped", actor, "\n".join(message), background_tasks)
    return order


def sniff(data: bytes) -> str | None:
    """The file's type from its first bytes; None for anything off the list.

    An Office file is a zip: the signature alone admits any archive, so the
    central directory is read (names only -- nothing is inflated, so a zip
    bomb costs a directory listing) and must carry the OOXML manifest and the
    part folder of a workbook or a document.
    """
    if data.startswith(b"%PDF-"):
        return PDF
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = archive.namelist()
        except (zipfile.BadZipFile, ValueError):
            return None
        if "[Content_Types].xml" not in names:
            return None
        if any(name.startswith("xl/") for name in names):
            return XLSX
        if any(name.startswith("word/") for name in names):
            return DOCX
    return None


_UNSAFE = re.compile(r"[\x00-\x1f\x7f\"<>|:*?]")


def safe_filename(raw: str | None, content_type: str) -> str:
    """The base name only, no control characters, ≤ 160, its extension true to the bytes."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = _UNSAFE.sub("_", name).strip(" .")
    allowed = EXTENSIONS[content_type]
    if not name.lower().endswith(allowed):
        name = f"{name or 'файл'}{allowed[0]}"
    if len(name) > FILENAME_MAX:
        suffix = "." + name.rsplit(".", 1)[-1]
        name = name[: FILENAME_MAX - len(suffix)] + suffix
    return name


async def add_file(
    db: AsyncSession,
    order_id: int,
    actor: Worker,
    *,
    filename: str | None,
    data: bytes,
    file_kind: str,
) -> ProductionOrderFile:
    """An invoice or another paper beside the order; the type is read from the bytes."""
    if file_kind not in FILE_KINDS:
        raise ValidationError("Невідомий вид файлу - накладна або інший документ")
    if not data:
        raise ValidationError("Файл порожній")
    if len(data) > ORDER_FILE_MAX_BYTES:
        raise ValidationError(PAPER_TOO_BIG)
    content_type = sniff(data)
    if content_type is None:
        raise ValidationError("Файл має бути PDF, зображенням або документом Office")
    order = await _locked_order(db, order_id)
    if order.status == "cancelled":
        raise ConflictError("Замовлення скасовано - файли до нього не додаються")
    # A truck's waybill scans («ЗВ-6») have their own three and are not counted here.
    count = (
        await db.execute(
            select(func.count())
            .select_from(ProductionOrderFile)
            .where(
                ProductionOrderFile.order_id == order.id,
                ProductionOrderFile.truck_id.is_(None),
            )
        )
    ).scalar_one()
    if count >= ORDER_FILES_MAX:
        raise ConflictError(
            f"До замовлення можна прикріпити до {ORDER_FILES_MAX} файлів - видаліть зайвий"
        )
    name = safe_filename(filename, content_type)
    row = ProductionOrderFile(
        order_id=order.id,
        kind=file_kind,
        filename=name,
        content_type=content_type,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        data=data,
        uploaded_by_name=actor.full_name,
        uploaded_at=now_kyiv(),
    )
    db.add(row)
    word = "накладну" if file_kind == "invoice" else "файл"
    _journal(db, actor, f"Прикріпив {word} «{name}» до замовлення {order_title(order)}")
    await db.commit()
    return row


async def _order_file(db: AsyncSession, order_id: int, file_id: int) -> ProductionOrderFile:
    """One of the order's own papers; a truck's waybill is reached through its truck."""
    row = (
        await db.execute(
            select(ProductionOrderFile).where(
                ProductionOrderFile.id == file_id,
                ProductionOrderFile.order_id == order_id,
                ProductionOrderFile.truck_id.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Файл не знайдено - можливо, його вже видалили. Оновіть сторінку")
    return row


async def file_bytes(db: AsyncSession, order_id: int, file_id: int) -> ProductionOrderFile:
    """The file with its bytes (the column is deferred everywhere else)."""
    row = await _order_file(db, order_id, file_id)
    await db.refresh(row, ["data"])
    return row


async def delete_file(db: AsyncSession, order_id: int, file_id: int, actor: Worker) -> None:
    """Only while the order is in work: a shipped order keeps its papers."""
    order = await _locked_order(db, order_id)
    _assert_placed(order)
    row = await _order_file(db, order_id, file_id)
    name = row.filename
    await db.delete(row)
    _journal(db, actor, f"Видалив файл «{name}» із замовлення {order_title(order)}")
    await db.commit()


# ── The waybill on a truck («ЗВ-6», P-183 T3, T5, T7) ───────────────────────
#
# A number or a file added after the truck left writes the journal only: the
# group heard about the truck when it left, and a scan arriving an hour later
# is the office's housekeeping, not news.


async def _order_truck(
    db: AsyncSession, order: ProductionOrder, truck_id: int
) -> ProductionOrderTruck:
    truck = (
        await db.execute(
            select(ProductionOrderTruck)
            .where(ProductionOrderTruck.id == truck_id, ProductionOrderTruck.order_id == order.id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if truck is None:
        raise NotFoundError(TRUCK_NOT_FOUND)
    return truck


def _assert_waybill_open(order: ProductionOrder) -> None:
    if order.status == "cancelled":
        raise ConflictError("Замовлення скасовано - ТТН до нього не додаються")


async def set_waybill(
    db: AsyncSession,
    order_id: int,
    truck_id: int,
    actor: Worker,
    number: str | None,
) -> ProductionOrder:
    """The truck's waybill number written, changed or cleared; the same one again is a no-op."""
    waybill = _waybill(number)
    order = await _locked_order(db, order_id)
    _assert_waybill_open(order)
    truck = await _order_truck(db, order, truck_id)
    old = truck.waybill_number
    if old == waybill:
        return order
    truck.waybill_number = waybill
    truck.waybill_by_name = actor.full_name if waybill else None
    truck.waybill_at = now_kyiv() if waybill else None
    head = truck_head(order, truck)
    if old is None:
        description = f"{head}: ТТН № «{waybill}»"
    else:
        description = f"{head}: ТТН: «{old}» → " + (f"«{waybill}»" if waybill else "-")
    _journal(db, actor, description)
    await db.commit()
    return order


async def add_truck_file(
    db: AsyncSession,
    order_id: int,
    truck_id: int,
    actor: Worker,
    *,
    filename: str | None,
    data: bytes,
) -> ProductionOrderFile:
    """A scan of the waybill: three live and twelve in all a truck, 10 MiB each, typed by its bytes."""
    if not data:
        raise ValidationError("Файл порожній")
    if len(data) > ORDER_FILE_MAX_BYTES:
        raise ValidationError(FILE_TOO_BIG)
    content_type = sniff(data)
    if content_type is None:
        raise ValidationError("Файл має бути PDF, зображенням або документом Office")
    order = await _locked_order(db, order_id)
    _assert_waybill_open(order)
    truck = await _order_truck(db, order, truck_id)
    # Counted under the order's and the truck's row locks, so two uploads at
    # once are counted one after the other. A file taken off («ЗВ-16») leaves
    # the live three but stays in the lifetime twelve.
    ever, live = (
        await db.execute(
            select(
                func.count(ProductionOrderFile.id),
                func.count(ProductionOrderFile.id).filter(ProductionOrderFile.voided_at.is_(None)),
            ).where(ProductionOrderFile.truck_id == truck.id)
        )
    ).one()
    if ever >= TRUCK_FILES_EVER_MAX:
        raise ConflictError(TRUCK_FILES_SPENT)
    if live >= TRUCK_FILES_MAX:
        raise ConflictError("До однієї відправки можна додати не більше трьох файлів ТТН")
    name = safe_filename(filename, content_type)
    row = ProductionOrderFile(
        order_id=order.id,
        truck_id=truck.id,
        kind="waybill",
        filename=name,
        content_type=content_type,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        data=data,
        uploaded_by_name=actor.full_name,
        uploaded_at=now_kyiv(),
    )
    db.add(row)
    _journal(db, actor, f"{truck_head(order, truck)}: додано файл ТТН «{name}»")
    await db.commit()
    return row


async def _truck_file(
    db: AsyncSession, order_id: int, truck_id: int, file_id: int
) -> ProductionOrderFile:
    row = (
        await db.execute(
            select(ProductionOrderFile).where(
                ProductionOrderFile.id == file_id,
                ProductionOrderFile.order_id == order_id,
                ProductionOrderFile.truck_id == truck_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Файл не знайдено - можливо, його вже видалили. Оновіть сторінку")
    return row


async def truck_file_bytes(
    db: AsyncSession, order_id: int, truck_id: int, file_id: int
) -> ProductionOrderFile:
    """A waybill scan with its bytes (the column is deferred everywhere else)."""
    row = await _truck_file(db, order_id, truck_id, file_id)
    await db.refresh(row, ["data"])
    return row


async def void_truck_file(
    db: AsyncSession, order_id: int, truck_id: int, file_id: int, actor: Worker, reason: str | None
) -> ProductionOrderFile:
    """«Прибрати» a waybill scan with its reason («ЗВ-16»): a status, never a delete.

    The bytes stay and the file stays listed under its truck, struck through
    with who took it off, when and why («Ш»: nothing is deleted); it leaves the
    three a truck holds and the register's clip. While the order is in work
    only, as the delete it replaces was: a shipped order keeps its papers.
    """
    text = _text(reason, VOID_REASON_MAX, f"Причина: до {VOID_REASON_MAX} символів")
    if not text:
        raise ValidationError("Вкажіть, чому прибираєте файл ТТН")
    order = await _locked_order(db, order_id)
    _assert_placed(order)
    truck = await _order_truck(db, order, truck_id)
    row = await _truck_file(db, order.id, truck.id, file_id)
    if row.voided_at is not None:
        raise ConflictError(
            f"Цей файл уже прибрано: {row.voided_by_name or 'хтось інший'}, "
            f"{day_words(to_kyiv(row.voided_at).date())}"
        )
    row.voided_at = now_kyiv()
    row.voided_by_name = actor.full_name
    row.void_reason = text
    _journal(db, actor, f"{truck_head(order, truck)}: прибрано файл ТТН «{row.filename}»: {text}")
    await db.commit()
    return row


def hears_of_orders(worker: Worker, code: str) -> bool:
    """Management, the seniors and everybody above them (the owner, 14.12.2026).

    A right is handed out one person at a time, so a right alone would let a
    line worker's phone hear of every customer's order. The post decides: a
    senior's rank or an office post. An outside partner still hears that his
    order was shipped, but a new order is the plant's own news.
    """
    role = get_role(worker.system_role)
    if role is None or (role.is_external and code == "order_placed"):
        return False
    return role.rank >= 1 or role.is_management


async def announce(
    db: AsyncSession,
    code: str,
    actor: Worker,
    text: str,
    background_tasks: BackgroundTasks,
) -> None:
    """Whom the kind is offered to and `hears_of_orders`, minus the actor and whoever muted it."""
    entry = kind(code)
    if entry is None:
        raise ValueError(f"unknown notification kind {code!r}")
    audience_by_id: dict[int, Worker] = {}
    for right in audience(entry):
        for worker in await workers_with_permission(db, right, exclude_id=actor.id):
            if hears_of_orders(worker, code):
                audience_by_id[worker.id] = worker
    chat_ids = await filter_chats(db, code, audience_by_id.values())
    if not chat_ids:
        return
    background_tasks.add_task(telegram_service.notify_chats, chat_ids, text)


# ── What the correction of a truck borrows («ЗВ-11») ────────────────────────
#
# `services/shipment_edit.py` writes under the same lock, with the same journal
# type, the same waybill rule and the same close and reopen as the sending and
# the void above. Public names for those pieces, so there is one of each.


async def lock_order(db: AsyncSession, order_id: int) -> ProductionOrder:
    """The order under the row lock every write of its shipments takes."""
    return await _locked_order(db, order_id)


def write_journal(db: AsyncSession, actor: Worker, description: str) -> None:
    """One journal row of the «Замовлення» type."""
    _journal(db, actor, description)


def clean_waybill(value: str | None) -> str | None:
    """A waybill number as the truck stores it; blank is none."""
    return _waybill(value)


def clean_text(value: str | None, limit: int, sentence: str) -> str:
    """Trimmed text within its limit, or the refusal in `sentence`."""
    return _text(value, limit, sentence)


def close_as_shipped(order: ProductionOrder, actor: Worker, stage: str) -> None:
    """Closed the way a full sending closes it; `close_order` is the close by hand."""
    _close(order, actor, stage)


def reopen_order(order: ProductionOrder) -> None:
    """Back in work the way a void puts it."""
    _reopen(order)
