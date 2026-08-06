# api/routers/stats.py
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from database.config import get_db
from database.models import Worker
from core.security import get_current_user
from services import stats_service

router = APIRouter(prefix="/api/v1/stats", tags=["stats"])

@router.get("/{target_worker_code}")
def get_worker_stats(
        target_worker_code: str,
        db: Session = Depends(get_db),
        current_user: Worker = Depends(get_current_user)
):
    data = stats_service.get_worker_stats_data(target_worker_code, db, current_user)
    return {"status": "success", "data": data}