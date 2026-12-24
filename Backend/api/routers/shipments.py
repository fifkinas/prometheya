"""«Відвантаження»: every truck of every order, and the correction of one («ЗВ-10», «ЗВ-11»).

The list is behind MANAGE_ORDERS, the right the orders themselves are read by;
the correction behind APPROVE_ORDERS, the plant's act, as a sending and its
void are (`api/routers/orders.py`). A correction answers with the order's
detail and tells the same two sockets, so a page drawn from a sending needs
nothing new to draw from a correction.
"""

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import Permission
from core.ratelimit import RateLimit
from core.security import RequirePermission
from core.stealth import stealth_mask
from database.config import get_db
from database.models import Worker
from services import order_reads, shipment_edit, shipment_register
from services.ws_manager import manager

router = APIRouter(prefix="/api/v1/shipments", tags=["orders"])

# The orders' own buckets: the register and the order page are one reader.
_orders_read = Depends(RateLimit("orders_read", limit=240, window=600))
_orders_write = Depends(RateLimit("orders_write", limit=60, window=600))

_may_order = RequirePermission(Permission.MANAGE_ORDERS)
_may_ship = RequirePermission(Permission.APPROVE_ORDERS)

# A date the calendar can hold a day beyond; the plant's records start in 2026.
KyivDay = Annotated[date | None, Query(ge=date(2000, 1, 1), le=date(2100, 12, 31))]


class TruckItem(BaseModel):
    battery_id: int = Field(ge=1, le=2**31 - 1)
    # The count the truck should carry, not a difference; 0 takes the article off.
    count: int


class TruckCorrection(BaseModel):
    """The truck as it should have been written.

    A key left out stays as it is; `waybill_number` or `note` sent as null or
    blank is cleared. The real bounds are the service's sentences; these only
    stop a body nobody typed.
    """

    items: list[TruckItem] = Field(default_factory=list, max_length=200)
    sent_at: datetime | None = None
    waybill_number: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=1000)
    reason: str | None = Field(default=None, max_length=1000)


@router.get("", dependencies=[_orders_read])
async def list_shipments(
    q: Annotated[str | None, Query(max_length=200)] = None,
    date_from: KyivDay = None,
    date_to: KyivDay = None,
    waybill: shipment_register.WaybillFilter = "any",
    limit: Annotated[int, Query(ge=1, le=shipment_register.PAGE_MAX)] = (
        shipment_register.PAGE_DEFAULT
    ),
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """The trucks newest first, a page at a time, with the totals of the whole filter."""
    return {
        "status": "success",
        "data": await shipment_register.register(
            db,
            q=q,
            date_from=date_from,
            date_to=date_to,
            waybill=waybill,
            limit=limit,
            cursor=cursor,
            mask=await stealth_mask(db, current_user),
        ),
    }


@router.put("/{truck_id}", dependencies=[_orders_write])
async def correct_shipment(
    truck_id: int,
    data: TruckCorrection,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_ship),
) -> dict:
    """«Змінити відправку»: target counts, the time, the waybill, the note, the reason."""
    order = await shipment_edit.correct_truck(
        db,
        truck_id,
        current_user,
        shipment_edit.Correction(
            items=[(item.battery_id, item.count) for item in data.items],
            sent_at=data.sent_at,
            reason=data.reason,
            waybill_number=data.waybill_number,
            waybill_given="waybill_number" in data.model_fields_set,
            note=data.note,
            note_given="note" in data.model_fields_set,
        ),
        background_tasks=background_tasks,
    )
    await manager.notify_dashboard("orders")
    await manager.notify_topic("production", "orders")
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }
