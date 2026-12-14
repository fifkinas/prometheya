"""The orders begun and not placed («ЗВ-8», P-211): a person's own drafts.

The right is the placement's, MANAGE_ORDERS: who may place an order may begin
one. Every read and write is the caller's own drafts and nobody else's, and
another person's token answers 404 exactly like one that never existed. No
panel is told on the socket: a draft concerns its author alone.

The bodies and the sentences are `services/order_drafts.py`'s.
"""

from fastapi import APIRouter, Depends, Path
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import Permission
from core.ratelimit import RateLimit
from core.security import RequirePermission
from database.config import get_db
from database.models import Worker
from services import order_drafts
from services.order_reads import _iso

router = APIRouter(prefix="/api/v1/order-drafts", tags=["orders"])

_drafts_read = Depends(RateLimit("order_drafts_read", limit=240, window=600))
# The form saves on its own a moment after the typing stops, so the budget is
# an evening's typing and not an evening's presses.
_drafts_write = Depends(RateLimit("order_drafts_write", limit=300, window=600))

_may_order = RequirePermission(Permission.MANAGE_ORDERS)


@router.get("", dependencies=[_drafts_read])
async def list_drafts(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """«Чернетки»: the caller's own, the newest change first."""
    return {"status": "success", "data": await order_drafts.list_own(db, current_user)}


@router.get("/{token}", dependencies=[_drafts_read])
async def get_draft(
    token: str = Path(max_length=200),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """The form's fields as they were stored."""
    return {"status": "success", "data": await order_drafts.get(db, current_user, token)}


@router.put("/{token}", dependencies=[_drafts_write])
async def save_draft(
    data: order_drafts.DraftPayload,
    token: str = Path(max_length=200),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """Saved under the form's one-press token: a new draft, or the same one written over."""
    row = await order_drafts.save(db, current_user, token, data)
    return {
        "status": "success",
        "data": {"token": row.token, "updated_at": _iso(row.updated_at)},
    }


@router.delete("/{token}", dependencies=[_drafts_write])
async def delete_draft(
    token: str = Path(max_length=200),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """«Видалити»: the row goes for good."""
    await order_drafts.remove(db, current_user, token)
    return {"status": "success"}
