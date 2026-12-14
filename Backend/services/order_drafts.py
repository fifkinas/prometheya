"""The orders begun and not placed («ЗВ-8», P-211).

One browser kept one draft until now, so an order begun at one desk could not
be finished at another and a second one wrote over the first. A draft is
scratch and not the plant's record: its author alone reads it, `DELETE`
really deletes it, and the journal says nothing about it. Another person's
token is answered exactly like one that never existed.

The payload is the form's own fields as typed (`DraftFields` of the panel's
`useOrderDraft.ts`), not an order: an empty customer, a quantity not filled in
and a term already past are all drafts. What is checked is only that it is a
draft of this form: the keys, the order's own text limits, the number of
lines, its size.

The placement takes the draft away in its own transaction
(`order_service.place_order`), by the one-press token the two share.
"""

import json
import re
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.timeutils import now_kyiv
from database.models import BatteryConfig, ProductionOrder, ProductionOrderDraft, Worker
from services.order_reads import _iso, grouped
from services.order_service import CUSTOMER_MAX, EXTERNAL_NUMBER_MAX, NOTE_MAX, _text

DRAFTS_MAX = 50
DRAFT_LINES_MAX = 200
DRAFT_MAX_BYTES = 64 * 1024
TOKEN_MAX = 36
INT4_MAX = 2_147_483_647

DRAFT_NOT_FOUND = "Чернетку не знайдено. Можливо, її вже видалено або замовлення розміщено"
DRAFTS_FULL = f"Чернеток уже {DRAFTS_MAX}. Видаліть зайві, щоб зберегти нову."
DRAFT_TOO_LARGE = "Чернетка завелика. Приберіть частину виробів і збережіть ще раз"
DRAFT_TOO_MANY_LINES = f"У чернетці до {DRAFT_LINES_MAX} виробів"
NO_KEY = "Чернетка не має ключа. Відкрийте нове замовлення ще раз і повторіть"
OTHER_KEY = "Чернетка збережена під іншим ключем. Відкрийте її зі списку ще раз"
DRAFT_BAD_DUE = "Термін у чернетці записано неправильно. Оберіть дату ще раз"
DRAFT_PLACED = "Це замовлення вже розміщено, чернетка більше не потрібна"

# The first half of the advisory lock's key («ЗВ-8»); the second is the owner.
# It only orders two new drafts of one person, so the count under it is true.
_CAP_LOCK = 211_008


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DraftColor(_Strict):
    bg: str = Field(max_length=40)
    fg: str = Field(max_length=40)


class DraftLine(_Strict):
    battery_id: int = Field(ge=1, le=INT4_MAX)
    article: str = Field(max_length=300)
    display_name: str | None = Field(max_length=300)
    color: DraftColor | None
    media: Any
    # As typed and grouped by the form: «1 500»; empty until somebody fills it.
    quantity: str = Field(max_length=20)
    made: int = Field(ge=0, le=INT4_MAX)


class DraftRoute(_Strict):
    assembly: bool
    welding: bool
    soldering: bool
    testing: bool
    packing: bool


class DraftPayload(_Strict):
    """The form's `DraftFields`; `saved_at` is the moment its browser copy carries.

    The text bounds here only stop a body nobody typed, as in `OrderDraft` of
    the orders' router: the real ones are the sentences of `save`."""

    customer: str = Field(max_length=400)
    external_number: str = Field(max_length=200)
    due: str = Field(max_length=10)
    note: str = Field(max_length=4000)
    lines: list[DraftLine] = Field(max_length=1000)
    token: str = Field(max_length=200)
    files: int = Field(ge=0, le=1000)
    route: DraftRoute | None = None
    saved_at: str | None = Field(default=None, max_length=40)


def _key(value: str) -> str:
    """The token as the placement will look for it: trimmed, never blank."""
    token = value.strip()
    if not token or len(token) > TOKEN_MAX:
        raise ValidationError(NO_KEY)
    return token


def _checked(token: str, draft: DraftPayload) -> dict[str, Any]:
    """The payload as it will be stored, refused in one sentence."""
    if draft.token.strip() != token:
        # The placement would look for the other one and leave this draft behind.
        raise ValidationError(OTHER_KEY)
    _text(draft.customer, CUSTOMER_MAX, f"Замовник: до {CUSTOMER_MAX} символів", "customer")
    _text(
        draft.external_number,
        EXTERNAL_NUMBER_MAX,
        f"Номер замовника: до {EXTERNAL_NUMBER_MAX} символів",
        "external_number",
    )
    _text(draft.note, NOTE_MAX, f"Примітка: до {NOTE_MAX} символів", "note")
    if draft.due:
        try:
            date.fromisoformat(draft.due)
        except ValueError:
            raise ValidationError(DRAFT_BAD_DUE) from None
    if len(draft.lines) > DRAFT_LINES_MAX:
        raise ValidationError(DRAFT_TOO_MANY_LINES)
    body = draft.model_dump(mode="json", exclude_unset=True)
    if len(json.dumps(body, ensure_ascii=False).encode()) > DRAFT_MAX_BYTES:
        raise ValidationError(DRAFT_TOO_LARGE)
    return body


async def save(
    db: AsyncSession, owner: Worker, token: str, draft: DraftPayload
) -> ProductionOrderDraft:
    """The draft under its token, new or written over; the 51st of one person is refused.

    An update never counts against the cap. A token an order was already
    placed by is refused: an autosave that arrives after the press would
    otherwise bring the draft back beside the order it became."""
    token = _key(token)
    body = _checked(token, draft)
    placed = (
        await db.execute(
            select(ProductionOrder.id).where(
                ProductionOrder.client_token == token, ProductionOrder.placed_by_id == owner.id
            )
        )
    ).scalar_one_or_none()
    if placed is not None:
        raise ConflictError(DRAFT_PLACED)
    await db.execute(select(func.pg_advisory_xact_lock(_CAP_LOCK, owner.id)))
    if await _find(db, owner, token) is None and await count_own(db, owner) >= DRAFTS_MAX:
        raise ConflictError(DRAFTS_FULL)
    now = now_kyiv()
    row = (
        await db.execute(
            pg_insert(ProductionOrderDraft)
            .values(owner_id=owner.id, token=token, payload=body, created_at=now, updated_at=now)
            .on_conflict_do_update(
                index_elements=[ProductionOrderDraft.owner_id, ProductionOrderDraft.token],
                set_={"payload": body, "updated_at": now},
            )
            .returning(ProductionOrderDraft)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    await db.commit()
    return row


async def _find(db: AsyncSession, owner: Worker, token: str) -> ProductionOrderDraft | None:
    return (
        await db.execute(
            select(ProductionOrderDraft)
            .where(
                ProductionOrderDraft.owner_id == owner.id,
                ProductionOrderDraft.token == token.strip(),
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def get(db: AsyncSession, owner: Worker, token: str) -> dict[str, Any]:
    """The payload as stored, for the form to open on."""
    row = await _find(db, owner, token)
    if row is None:
        raise NotFoundError(DRAFT_NOT_FOUND)
    payload: dict[str, Any] = row.payload
    return payload


async def remove(db: AsyncSession, owner: Worker, token: str) -> None:
    """Really deleted; a second press finds nothing and says so."""
    gone = (
        await db.execute(
            delete(ProductionOrderDraft)
            .where(
                ProductionOrderDraft.owner_id == owner.id,
                ProductionOrderDraft.token == token.strip(),
            )
            .returning(ProductionOrderDraft.id)
        )
    ).scalar_one_or_none()
    if gone is None:
        raise NotFoundError(DRAFT_NOT_FOUND)
    await db.commit()


def _pieces(quantity: str) -> int:
    """«1 500» → 1500; a quantity not filled in yet is 0."""
    digits = re.sub(r"[^0-9]", "", quantity)
    return int(digits) if digits else 0


async def list_own(db: AsyncSession, owner: Worker) -> list[dict[str, Any]]:
    """Each draft as a row of the list, the newest change first.

    The articles are named by the card as it is today. A card no longer
    ordered is named the way the form names it when it opens the draft, and
    its pieces are not in the total: the form drops that line."""
    drafts = (
        (
            await db.execute(
                select(ProductionOrderDraft)
                .where(ProductionOrderDraft.owner_id == owner.id)
                .order_by(ProductionOrderDraft.updated_at.desc(), ProductionOrderDraft.id.desc())
                # A merge of two cards may leave more than the cap; still bounded.
                .limit(DRAFTS_MAX * 2)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    wanted = {line["battery_id"] for draft in drafts for line in draft.payload["lines"]}
    names: dict[int, tuple[str, bool]] = {}
    if wanted:
        cards = await db.execute(
            select(BatteryConfig.id, BatteryConfig.name, BatteryConfig.is_active).where(
                BatteryConfig.id.in_(wanted)
            )
        )
        names = {card_id: (name, active is True) for card_id, name, active in cards}
    rows = []
    for draft in drafts:
        words = []
        total = 0
        for line in draft.payload["lines"]:
            name, active = names.get(line["battery_id"], (line["article"], False))
            if not active:
                words.append(f"{name} більше не замовляється")
                continue
            pieces = _pieces(line["quantity"])
            total += pieces
            words.append(f"{name} × {grouped(pieces)}" if pieces else name)
        rows.append(
            {
                "token": draft.token,
                "updated_at": _iso(draft.updated_at),
                "customer": draft.payload["customer"],
                "items": ", ".join(words),
                "total": total,
                "due": draft.payload["due"] or None,
            }
        )
    return rows


async def count_own(db: AsyncSession, owner: Worker) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(ProductionOrderDraft)
            .where(ProductionOrderDraft.owner_id == owner.id)
        )
    ).scalar_one()
