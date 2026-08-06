import os
import asyncio
import traceback
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, Query, HTTPException, BackgroundTasks
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel

from database.config import get_db
from core.security import RequirePermission, Permission
from database.models import (
    Worker, Shift, PrintLog, Attendance,
    WorkLog, AdminActionLog, BatteryConfig
)
from services.broadcast_service import play_factory_announcement, send_telegram_broadcast
from services import director_service  # 🔥 НАШ НОВИЙ СЕРВІС

router = APIRouter(prefix="/api/v1/director", tags=["director"])
KYIV_TZ = ZoneInfo("Europe/Kyiv")

class BroadcastRequest(BaseModel):
    text: str
    target: str

class DirectorAttendanceUpdate(BaseModel):
    is_present: bool
    hours: int
    minutes: int
    absence_reason: str | None = None

class BatteryConfigPayload(BaseModel):
    name: str
    norm: int
    weight: str = None
    is_active: bool = True

def _to_kyiv_time(dt: datetime) -> datetime:
    if not dt: return None
    return dt.astimezone(KYIV_TZ) if dt.tzinfo else dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)

# ==========================================
# ДАШБОРД ТА АНАЛІТИКА
# ==========================================

@router.get("/shifts/live")
async def get_live_shifts_status(db: AsyncSession = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    # 🔥 Роутер просто викликає сервіс
    data = await director_service.get_live_shifts_status(db)
    return {"status": "success", "data": data}

@router.get("/shifts/live-attendance")
async def get_live_attendance_board(
        target_date_str: str = Query(None, alias="date"),
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    if target_date_str:
        try:
            target_date = datetime.strptime(target_date_str, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=422, detail="Невірний формат дати. Очікується РРРР-ММ-ДД")
    else:
        target_date = datetime.now(KYIV_TZ).date()
    # 🔥 Роутер просто викликає сервіс
    is_empty, data = await director_service.get_live_attendance_board(db, target_date)
    return {"status": "success", "is_empty": is_empty, "data": data}

@router.get("/export/salary")
async def export_salary_report(
        start_date: str, end_date: str, rate_high: float = Query(180), rate_low: float = Query(150),
        db: AsyncSession = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    try:
        # 🔥 Роутер просто викликає сервіс
        output = await director_service.generate_salary_report(db, start_date, end_date, rate_high, rate_low)
        safe_filename = f"Salary_{start_date}_to_{end_date}.xlsx"
        headers = {'Content-Disposition': f'attachment; filename="{safe_filename}"'}
        return StreamingResponse(output, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers=headers)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))