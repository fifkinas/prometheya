import asyncio
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import ROLE_TRANSLATIONS
from core.security import Permission, RequirePermission
from core.timeutils import content_disposition
from database.config import get_db
from database.models import Worker
from services import admin_service
from services.excel_service import create_excel_response, generate_shift_report_buffer

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


class SpecUpdate(BaseModel):
    unique_code: str | None = None
    specialization: str | None = None
    hourly_rate: float = 0.0
    rate_solder: float = 0.0
    rate_weld: float = 0.0
    rate_assemble: float = 0.0
    is_hidden: bool = False


class WorkerCreate(BaseModel):
    full_name: str = Field(min_length=3, max_length=120)
    specialization: str
    # Optional on purpose: a foreman adding a new hire to today's crew rarely
    # has their phone or email, and demanding them blocked the whole flow.
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=120)


@router.get("/specializations")
async def list_specializations(
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """Posts that may be assigned from the dashboard, already translated."""
    return {
        "status": "success",
        "data": [
            {"value": spec, "label": ROLE_TRANSLATIONS.get(spec, spec)}
            for spec in admin_service.ASSIGNABLE_SPECIALIZATIONS
        ],
    }


@router.post("/workers", status_code=201)
async def create_worker(
    data: WorkerCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """
    Add a person without the tablet QR dance.

    Until now the only way into the staff list was for the new hire to scan the
    tablet with their own phone inside a two-minute window — awkward with one
    tablet and two foremen, and impossible for anyone without a smartphone.
    """
    worker = await admin_service.create_worker_manually(db, data, current_user)
    return {
        "status": "success",
        "worker": {
            "id": worker.id,
            "unique_code": worker.unique_code,
            "full_name": worker.full_name,
            "specialization": worker.specialization,
        },
    }


@router.get("/leaderboard")
async def get_leaderboard(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    # This route used to be open and anonymously returned each worker's
    # unique_code, every hourly rate and the is_hidden flag. This is where the codes
    # came from that were then passed in the admin-code header.
    data = await admin_service.get_leaderboard_data(db)
    return {"status": "success", "data": data}


@router.put("/worker/{worker_id}/specialization")
async def update_worker_specialization(
    worker_id: int,
    data: SpecUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    await admin_service.update_worker_profile(db, worker_id, data, current_user)
    return {"status": "success"}


@router.delete("/worker/{worker_id}")
async def delete_worker(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DELETE_WORKERS)),
):
    await admin_service.remove_worker(db, worker_id, current_user)
    return {"status": "success"}


@router.get("/export/logs")
async def export_logs(
    start_date: date | None = None,
    end_date: date | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    # The period is optional, but defaults to the last 90 days rather than all
    # history: the print log grows by a row per label.
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=422, detail="Початкова дата пізніша за кінцеву")

    df = await admin_service.get_logs_dataframe(db, start_date, end_date)
    return await create_excel_response(df, "factory_logs")


@router.get("/export/workers")
async def export_workers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    df = await admin_service.get_workers_dataframe(db)
    return await create_excel_response(df, "all_staff")


@router.get("/export/stats")
async def export_stats(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    df = await admin_service.get_stats_dataframe(db)
    return await create_excel_response(df, "factory_stats")


@router.get("/export/daily_shift")
async def export_daily_shift(
    target_date: date,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    att_data, log_data = await admin_service.get_daily_shift_data(db, target_date)
    output_buffer = await asyncio.to_thread(
        generate_shift_report_buffer, att_data, log_data, target_date
    )
    output_buffer.seek(0)
    headers = content_disposition(f"Звіт_виробництва_{target_date}.xlsx")
    return StreamingResponse(
        output_buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )
