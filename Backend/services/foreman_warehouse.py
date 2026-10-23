"""The foreman's phone takes from and returns to the warehouse («Ж-4b», 23.10.2026).

«Взяв зі складу» is an `OUT` and «Повернув на склад» a `RETURN`, each recorded
by the signed-in person about himself: he is the actor AND the counterparty —
the foreman takes a reel for his brigade and brings back what is left. Both go
through the one writer, `warehouse_ledger.apply`, so the balance test, the
shelf and the Σ invariant are the same ones the storekeeper's forms live by.

Four decisions shape this module (the design's decision 9, the brief of
23.10.2026, and its review):

* **No person id travels in the body.** The counterparty is the session, which
  `get_current_user` already proved alive and not archived. `warehouse_service
  ._person` is for an id a client SENDS; calling it on the actor himself would
  refuse a hidden foreman his own take («Людину не знайдено»), which protects
  nobody. Where a hidden person could leak — the Telegram to the storekeepers —
  the name is masked per recipient by the same gate «Рухи» uses.
* **A retry is the same movement** (`DEDUPE_SECONDS`). A phone whose answer was
  lost cannot tell a lost request from a lost response, and sends again. The
  same actor, material, warehouse, type and quantity within a minute answers the
  row already written instead of writing a second one. The material row is
  locked BEFORE the look-up, so a retry that races the first request waits for
  its commit and then finds its row. No migration: the look-up runs on
  `ix_material_transactions_warehouse_ts` (warehouse, then time — invariant 20).
* **The storekeepers confirm it.** Each new movement sends the existing
  «warehouse_confirm» message to the MANAGE_WAREHOUSE holders (never to the
  actor), worded for this direction; its button is the bot's `confirm_tx_{id}`,
  which stamps «[ПІДТВЕРДЖЕНО]» into the row's comment — the confirmation the
  ledger has always carried. Only a MANAGE_WAREHOUSE holder who is not the
  actor may press it on such a row (`auth_bot._may_confirm`). A note may not
  contain that stamp either: a foreman could confirm his own take by typing it.
* **A return is capped at what is out on him** (`outstanding`). Without a
  ceiling anybody with SUBMIT_REPORTS could put any amount of a material he
  never took on a shelf before a storekeeper saw it, and `recheck_short`
  would turn short orders green on it. With the cap the effect is bounded
  by material he really holds, and the refusal quotes his own number.

After the commit nothing answers with an error (`_after_the_write`): the
row is written, and a 5xx would send the phone's retry past the dedupe
window into a second row.

The foreman sees names and units, never stock: VIEW_WAREHOUSE is the office's
door. An overdraw is refused by the writer; the shelf's sentence, which names
the remainder, reaches only a VIEW_WAREHOUSE holder — everybody else is told
the material is short and to see the storekeeper.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from decimal import Decimal
from typing import Any, Literal

from fastapi import BackgroundTasks
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, InsufficientStockError, NotFoundError, ValidationError
from core.permissions import Permission
from core.schemas import ForemanMoveCreate
from core.security import permissions_for
from database.models import Material, MaterialTransaction, Warehouse, Worker
from services import notification_prefs, order_service, warehouse_ledger
from services.order_stock import quantity_words
from services.role_service import workers_with_permission
from services.telegram_service import send_warehouse_confirmation
from services.warehouse_service import HIDDEN_NAME, sees_hidden
from services.ws_manager import manager

logger = logging.getLogger(f"prometheya.{__name__}")

Move = Literal["OUT", "RETURN"]
# One piece of the work after the commit (`_after_the_write`).
Step = Callable[[], Awaitable[None]]

# A second identical request inside this window is the first one repeated.
DEDUPE_SECONDS = 60
# «Мої рухи»: the newest rows, over at most the history's own quarter, so the
# read stays bounded on the timestamp index whoever asks (invariant 20).
MY_MOVES_LIMIT = 20
MY_MOVES_DAYS = 92

# What the bot writes in front of the comment when somebody presses its
# button (`auth_bot.callback_confirm_tx`). Read here, never written.
CONFIRMED_STAMP = "[ПІДТВЕРДЖЕНО]"

# Numeric(18, 4): fourteen digits before the point, four after.
MAX_PLACES = 4
TOO_MUCH = Decimal("1e14")
MAX_NOTE = 500

QUANTITY_NOT_POSITIVE = "Вкажіть кількість, більшу за нуль"
QUANTITY_PLACES = "Кількість — не більше чотирьох знаків після коми"
QUANTITY_TOO_BIG = "Кількість завелика — перевірте число"
NOTE_TOO_LONG = f"Примітка — не більше {MAX_NOTE} символів"
NOTE_STAMP = (
    f"Примітка не може містити «{CONFIRMED_STAMP}» — цю позначку ставить комірник, "
    "коли підтверджує рух у Telegram"
)
NO_MATERIAL = "Матеріал не знайдено — оновіть список і оберіть його ще раз"
# An overdraw said without the remainder, to whoever may not read the stock.
SHORTAGE_WITHOUT_STOCK = "Недостатньо «{material}» на складі — зверніться до комірника"
# A phone return above what is out on the person; {left} is his own number.
RETURN_OVER = "Повернути можна не більше, ніж узято на вас: {left} з цього складу"
RETURN_NOTHING_OUT = RETURN_OVER + " — повернення оформлює комірник"


def checked(data: ForemanMoveCreate) -> tuple[Decimal, str | None]:
    """The quantity and the note as they may be written, or the sentence why not."""
    quantity = Decimal(data.quantity)
    if quantity <= 0:
        raise ValidationError(QUANTITY_NOT_POSITIVE)
    exponent = quantity.normalize().as_tuple().exponent
    if isinstance(exponent, int) and -exponent > MAX_PLACES:
        raise ValidationError(QUANTITY_PLACES)
    if quantity >= TOO_MUCH:
        raise ValidationError(QUANTITY_TOO_BIG)
    note = (data.note or "").strip() or None
    if note is not None:
        if len(note) > MAX_NOTE:
            raise ValidationError(NOTE_TOO_LONG)
        if CONFIRMED_STAMP in note:
            raise ValidationError(NOTE_STAMP)
    return quantity, note


async def materials(db: AsyncSession) -> list[dict[str, Any]]:
    """The picker: every material's id, name and unit — and not a number of stock."""
    rows = await db.execute(select(Material.id, Material.name, Material.unit).order_by(Material.id))
    return [{"id": i, "name": name, "unit": unit or ""} for i, name, unit in rows.all()]


async def warehouses(db: AsyncSession) -> list[dict[str, Any]]:
    """The switched-on warehouses, the default first — what the chooser offers.

    Its own list behind SUBMIT_REPORTS rather than `GET /director/warehouses`:
    a senior holds SUBMIT_REPORTS and not VIEW_WAREHOUSE, and the office's list
    carries the keepers' names, which the phone has no use for.
    """
    rows = await db.execute(
        select(Warehouse.id, Warehouse.name, Warehouse.is_default)
        .where(Warehouse.is_active.is_(True))
        .order_by(Warehouse.is_default.desc(), Warehouse.id)
    )
    return [{"id": i, "name": name, "is_default": bool(main)} for i, name, main in rows.all()]


def _shape(row: tuple[Any, ...]) -> dict[str, Any]:
    """One row of «Мої рухи» — also the answer to the write that made it."""
    tx_id, at, tx_type, amount, comment, m_id, m_name, m_unit, w_id, w_name = row
    text = comment or ""
    confirmed = CONFIRMED_STAMP in text
    note = text.replace(CONFIRMED_STAMP, "").strip() or None
    return {
        "id": tx_id,
        "at": at.isoformat() if at else None,
        "tx_type": tx_type,
        "type_label": warehouse_ledger.TX_WORDS.get(tx_type, tx_type),
        "material": {
            "id": m_id,
            "name": m_name if m_id is not None else "Видалений матеріал",
            "unit": (m_unit or "") if m_id is not None else "",
        },
        # A JSON number, signed as the ledger stores it (invariant 5).
        "amount": float(Decimal(amount).quantize(Decimal("0.0001"))),
        "warehouse": {"id": w_id, "name": w_name},
        "note": note,
        "confirmed": confirmed,
    }


def _rows() -> Select[Any]:
    return (
        select(
            MaterialTransaction.id,
            MaterialTransaction.timestamp,
            MaterialTransaction.tx_type,
            MaterialTransaction.amount,
            MaterialTransaction.comment,
            Material.id,
            Material.name,
            Material.unit,
            Warehouse.id,
            Warehouse.name,
        )
        .select_from(MaterialTransaction)
        .outerjoin(Material, Material.id == MaterialTransaction.material_id)
        .join(Warehouse, Warehouse.id == MaterialTransaction.warehouse_id)
    )


async def _one(db: AsyncSession, tx_id: int) -> dict[str, Any]:
    row = (await db.execute(_rows().where(MaterialTransaction.id == tx_id))).one()
    return _shape(tuple(row))


async def my_moves(db: AsyncSession, actor: Worker) -> list[dict[str, Any]]:
    """What this person took and brought back from the phone, newest first.

    Only the rows he recorded about himself — an `OUT` or a `RETURN` with him
    on both sides. A director who also issues from the panel would otherwise
    read his issues to other people here under «Взяв зі складу».
    """
    since = func.now() - timedelta(days=MY_MOVES_DAYS)
    rows = await db.execute(
        _rows()
        .where(
            # The timestamp first: the column of ix_material_transactions_ts.
            MaterialTransaction.timestamp >= since,
            MaterialTransaction.actor_id == actor.id,
            MaterialTransaction.counterparty_id == actor.id,
            MaterialTransaction.tx_type.in_(("OUT", "RETURN")),
        )
        .order_by(MaterialTransaction.timestamp.desc(), MaterialTransaction.id.desc())
        .limit(MY_MOVES_LIMIT)
    )
    return [_shape(tuple(row)) for row in rows.all()]


async def _twin(
    db: AsyncSession,
    *,
    actor: Worker,
    material_id: int,
    warehouse_id: int,
    tx_type: Move,
    delta: Decimal,
) -> int | None:
    """The same movement by the same person inside the window, if there is one.

    About himself, too: an issue he wrote from the panel to somebody else a
    moment ago is a different movement, however alike the numbers are.
    """
    found = await db.scalar(
        select(MaterialTransaction.id)
        .where(
            # Warehouse, then the time: ix_material_transactions_warehouse_ts.
            MaterialTransaction.warehouse_id == warehouse_id,
            MaterialTransaction.timestamp >= func.now() - timedelta(seconds=DEDUPE_SECONDS),
            MaterialTransaction.material_id == material_id,
            MaterialTransaction.actor_id == actor.id,
            MaterialTransaction.counterparty_id == actor.id,
            MaterialTransaction.tx_type == tx_type,
            MaterialTransaction.amount == delta,
        )
        .order_by(MaterialTransaction.timestamp.desc(), MaterialTransaction.id.desc())
        .limit(1)
    )
    return int(found) if found is not None else None


async def outstanding(
    db: AsyncSession, *, actor_id: int, material_id: int, warehouse_id: int
) -> Decimal:
    """What is out on this person: of this material, from this warehouse.

    Every `OUT` with him as the counterparty (his own phone takes AND the
    storekeeper's issues to him) less every `RETURN` from him, whoever booked
    it. The ledger signs the rows, an issue negative, so it is the sum turned
    over, and never below zero. A row written before «Ж-4a» names no
    counterparty and counts for nobody: that material comes back over the
    storekeeper's panel. Read under the material's lock, which every write
    of this material waits for, so nothing lands between the sum and the
    return it caps.
    """
    signed = await db.scalar(
        select(func.coalesce(func.sum(MaterialTransaction.amount), 0)).where(
            # The material first: ix_material_tx_material_ts leads with it.
            MaterialTransaction.material_id == material_id,
            MaterialTransaction.warehouse_id == warehouse_id,
            MaterialTransaction.counterparty_id == actor_id,
            MaterialTransaction.tx_type.in_(("OUT", "RETURN")),
        )
    )
    out = -Decimal(signed or 0)
    # Never «-0»: an exhausted cap reads 0 in the sentence.
    return out if out > 0 else Decimal(0)


async def record(
    db: AsyncSession,
    data: ForemanMoveCreate,
    tx_type: Move,
    actor: Worker,
    background_tasks: BackgroundTasks,
) -> tuple[dict[str, Any], bool]:
    """Write one take or return (or find the one already written); the row, and
    whether it is new. Commits."""
    quantity, note = checked(data)
    # Refused before the lock: a warehouse switched off or never there.
    # `usable_warehouse` takes it FOR SHARE, the order `process_transaction`
    # takes its locks in — the warehouse, then the material.
    warehouse = await warehouse_ledger.usable_warehouse(db, data.warehouse_id)
    material = (
        await db.execute(
            select(Material.id, Material.name, Material.unit)
            .where(Material.id == data.material_id)
            .with_for_update()
        )
    ).one_or_none()
    if material is None:
        raise NotFoundError(NO_MATERIAL)

    delta = quantity if tx_type == "RETURN" else -quantity
    twin = await _twin(
        db,
        actor=actor,
        material_id=material.id,
        warehouse_id=warehouse.id,
        tx_type=tx_type,
        delta=delta,
    )
    if twin is not None:
        # Nothing to write; the commit only lets go of the material row.
        await db.commit()
        return await _one(db, twin), False

    if tx_type == "RETURN":
        # After the twin: a retry of a return that used up the cap answers
        # its row, not a refusal.
        out_on_him = await outstanding(
            db, actor_id=actor.id, material_id=material.id, warehouse_id=warehouse.id
        )
        if quantity > out_on_him:
            sentence = RETURN_OVER if out_on_him > 0 else RETURN_NOTHING_OUT
            words = (quantity_words(out_on_him), str(material.unit or ""))
            raise ConflictError(sentence.format(left=" ".join(w for w in words if w)))

    # A short shelf is refused here, and the writer has put back what it
    # touched — nothing to roll back but the lock, which the request's session
    # releases.
    try:
        row = await warehouse_ledger.apply(
            db,
            material_id=material.id,
            warehouse_id=warehouse.id,
            delta=delta,
            tx_type=tx_type,
            actor=actor,
            counterparty=actor,
            comment=note,
        )
    except InsufficientStockError as refused:
        # The shelf's sentence names what lies there — stock, which is
        # VIEW_WAREHOUSE's to see, and a senior opens this door without it
        # («Ж-4b» security amendment). Its holders keep the exact sentence.
        if Permission.VIEW_WAREHOUSE in permissions_for(actor):
            raise
        raise InsufficientStockError(
            SHORTAGE_WITHOUT_STOCK.format(material=material.name), code=refused.code
        ) from None
    tx_id = row.id
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    answer = await _one(db, tx_id)

    async def ask() -> None:
        await _tell_the_storekeepers(
            db,
            background_tasks,
            actor=actor,
            tx_id=tx_id,
            tx_type=tx_type,
            material_name=str(material.name),
            unit=str(material.unit or ""),
            quantity=quantity,
            warehouse_name=warehouse.name,
            note=note,
        )

    async def refresh() -> None:
        await warehouse_ledger.announce(db)

    async def recheck() -> None:
        # A return may cover an order's shortage («У-6»), exactly as the
        # storekeeper's return does on `POST /director/transaction`.
        if await order_service.recheck_short(db, actor, background_tasks):
            await manager.notify_dashboard("orders")

    steps = [("the storekeepers' prompt", ask), ("the panels' refresh", refresh)]
    if tx_type == "RETURN":
        steps.append(("the orders' shortage re-check", recheck))
    await _after_the_write(db, tx_id, steps)
    return answer, True


async def _after_the_write(db: AsyncSession, tx_id: int, steps: Sequence[tuple[str, Step]]) -> None:
    """Each step after the commit, a failure logged and never answered.

    The row is committed by now. A 5xx from here would tell the phone it was
    not, and its retry after the dedupe window would write a second one
    (invariant 29 turned inside out). The rollback clears a failed
    statement so the next step can still run.
    """
    for what, step in steps:
        try:
            await step()
        except Exception:
            logger.warning(
                f"[WAREHOUSE] {what} failed after movement {tx_id} was written",
                exc_info=True,
            )
            with contextlib.suppress(Exception):
                await db.rollback()


async def _tell_the_storekeepers(
    db: AsyncSession,
    background_tasks: BackgroundTasks,
    *,
    actor: Worker,
    tx_id: int,
    tx_type: Move,
    material_name: str,
    unit: str,
    quantity: Decimal,
    warehouse_name: str,
    note: str | None,
) -> None:
    """«warehouse_confirm» to whoever may book the warehouse — never to the actor.

    The audience is the right, not a role list (`workers_with_permission`:
    a chat, not archived, not in stealth), filtered by each person's own
    preference («К-N17»). A hidden actor is «приховано» to a recipient below
    the stealth gate, as he is on «Рухи».
    """
    audience = await workers_with_permission(db, Permission.MANAGE_WAREHOUSE, exclude_id=actor.id)
    kept = await notification_prefs.filter_workers(db, "warehouse_confirm", audience)
    sent: set[str] = set()
    for person in kept:
        chat = person.tg_chat_id
        if not chat or chat in sent:
            continue
        sent.add(chat)
        who = (
            HIDDEN_NAME
            if actor.is_hidden is True and not sees_hidden(person)
            else str(actor.full_name)
        )
        background_tasks.add_task(
            send_warehouse_confirmation,
            chat,
            tx_id,
            material_name,
            quantity,
            unit=unit,
            recorded_by=who,
            tx_type=tx_type,
            warehouse_name=warehouse_name,
            note=note,
        )
