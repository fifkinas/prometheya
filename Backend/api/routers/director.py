import asyncio
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.security import Permission, RequirePermission
from core.timeutils import content_disposition
from database.config import get_db
from database.models import Worker
from services import director_service  # 🔥 The new service
from services.broadcast_service import play_factory_announcement, send_telegram_broadcast
from services.ws_manager import manager

router = APIRouter(prefix="/api/v1/director", tags=["director"])
KYIV_TZ = ZoneInfo("Europe/Kyiv")


class BroadcastRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    target: Literal["telegram", "audio"]


class DirectorAttendanceUpdate(BaseModel):
    is_present: bool
    hours: int = Field(default=0, ge=0, le=24)
    minutes: int = Field(default=0, ge=0, le=59)
    absence_reason: str | None = None


class BatteryConfigPayload(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    norm: int = Field(default=1, gt=0)
    weight: str | None = None
    is_active: bool = True


# ==========================================
# DASHBOARD AND ANALYTICS
# ==========================================


@router.get("/shifts/live")
async def get_live_shifts_status(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    # 🔥 The router just calls the service
    data = await director_service.get_live_shifts_status(db)
    return {"status": "success", "data": data}


@router.get("/shifts/live-attendance")
async def get_live_attendance_board(
    target_date_str: str = Query(None, alias="date"),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    if target_date_str:
        try:
            target_date = date.fromisoformat(target_date_str)
        except ValueError:
            raise HTTPException(
                status_code=422, detail="Невірний формат дати. Очікується РРРР-ММ-ДД"
            )
    else:
        target_date = datetime.now(KYIV_TZ).date()
    # 🔥 The router just calls the service
    is_empty, data = await director_service.get_live_attendance_board(db, target_date)
    return {"status": "success", "is_empty": is_empty, "data": data}


@router.get("/analytics/prints")
async def get_print_analytics(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    data = await director_service.get_print_analytics(db)
    return {"status": "success", **data}


@router.get("/analytics/phases")
async def get_phases_analytics(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    data = await director_service.get_phases_analytics(db)
    return {"status": "success", "data": data}


@router.get("/export/salary")
async def export_salary_report(
    start_date: date,
    end_date: date,
    # Decimal, not float: these rates multiply into wages. Pydantic parses the
    # query text straight into Decimal, so 150.10 stays exactly 150.10.
    rate_high: Decimal = Query(Decimal(180), gt=0),
    rate_low: Decimal = Query(Decimal(150), gt=0),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    # Typed as date, not str: FastAPI returns 422 on a malformed date by itself. The raw
    # string used to travel into strptime inside the service, where a ValueError turned
    # into a 404 carrying the exception text -- so a bad format and missing data looked
    # identical to the client.
    if start_date > end_date:
        raise HTTPException(status_code=422, detail="Початкова дата пізніша за кінцеву")

    try:
        output = await director_service.generate_salary_report(
            db, start_date, end_date, rate_high, rate_low
        )
        headers = content_disposition(f"Зарплата_{start_date}_{end_date}.xlsx")
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers=headers,
        )
    except ValueError as e:
        # Only "no closed shifts in this period" reaches here, with its own message.
        raise HTTPException(status_code=404, detail=str(e))


# ==========================================
# TIMESHEET OVERRIDE
# ==========================================


@router.put("/attendance/{att_id}/override")
async def override_attendance(
    att_id: int,
    data: DirectorAttendanceUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    await director_service.override_attendance(db, att_id, data, current_user)
    # The dashboard is open to more people than whoever just edited the timesheet.
    await manager.notify_dashboard("attendance_override")
    return {"status": "success", "message": "Табель перезаписано"}


# ==========================================
# SHOP-FLOOR ANNOUNCEMENTS
# ==========================================


@router.post("/broadcast")
async def broadcast(
    payload: BroadcastRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    if payload.target == "telegram":
        await send_telegram_broadcast(current_user.full_name, payload.text, db)
        return {"status": "success", "message": "Повідомлення надіслано в Telegram"}

    # Speech synthesis blocks the loop (mpg123 + gTTS), so it goes to its own thread.
    try:
        await asyncio.to_thread(play_factory_announcement, payload.text)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Не вдалося озвучити: {e}")
    return {"status": "success", "message": "Оголошення відтворено в цеху"}


# ==========================================
# BATTERY CATALOGUE
# ==========================================


@router.get("/batteries")
async def list_batteries(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    data = await director_service.list_battery_configs(db)
    return {"status": "success", "data": data}


@router.post("/batteries")
async def create_battery(
    payload: BatteryConfigPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    data = await director_service.create_battery_config(db, payload, current_user)
    return {"status": "success", "data": data}


@router.put("/batteries/{battery_id}")
async def update_battery(
    battery_id: int,
    payload: BatteryConfigPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    await director_service.update_battery_config(db, battery_id, payload, current_user)
    return {"status": "success"}


# ==========================================
# ACTION LOG
# ==========================================


@router.get("/action-logs")
async def get_action_logs(
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    data = await director_service.get_action_logs(db, limit)
    return {"status": "success", "data": data}
