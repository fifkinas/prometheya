from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from database.config import get_db
from database.models import Worker
from core.security import get_current_user
from services import stats_service

router = APIRouter(prefix="/api/v1/stats", tags=["stats"])

@router.get("/{target_worker_code}")
async def get_worker_stats(
        target_worker_code: str,
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(get_current_user)
):
    data = await stats_service.get_worker_stats_data(target_worker_code, db, current_user)
    return {"status": "success", "data": data}