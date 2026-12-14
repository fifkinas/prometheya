"""The trend of the orders and the battery page («ЗВ-13», «ЗВ-14»).

Both behind MANAGE_ORDERS, the right the orders are read by. Who scanned an
article, and the card's norms, go only to a holder of VIEW_ALL_LOGS: the
service leaves them out of the answer for anybody else, with the cause named.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import Permission
from core.ratelimit import RateLimit
from core.security import RequirePermission
from database.config import get_db
from database.models import Worker
from services import order_insight

router = APIRouter(prefix="/api/v1/order-insight", tags=["orders"])

_orders_read = Depends(RateLimit("orders_read", limit=240, window=600))
_may_order = RequirePermission(Permission.MANAGE_ORDERS)


@router.get("/trend", dependencies=[_orders_read])
async def read_trend(
    period: order_insight.Period = "day",
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """Packs made ready now against the same span before: per order, per article, the plant."""
    return {"status": "success", "data": await order_insight.trend(db, period)}


@router.get("/battery/{battery_id}", dependencies=[_orders_read])
async def read_battery(
    battery_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """Everything known about one article, each block with its numbers or its cause."""
    return {
        "status": "success",
        "data": await order_insight.battery_page(db, battery_id, current_user),
    }
