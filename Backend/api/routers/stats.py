from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from core.security import get_current_user
from database.config import get_db
from database.models import Worker
from services import stats_service

router = APIRouter(prefix="/api/v1/stats", tags=["stats"])


@router.get("/{target_worker_code}")
async def get_worker_stats(
    target_worker_code: str,
    target_date: date | None = Query(
        None,
        alias="date",
        description="The day the cabinet shows; today when omitted",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
):
    """The cabinet's counters as of one day — the date is a query-key on the
    phone, so picking another day refetches in place (A4), never reloads."""
    data = await stats_service.get_worker_stats_data(
        target_worker_code, db, current_user, target_date
    )
    return {"status": "success", "data": data}
