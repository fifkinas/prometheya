# api/routers/admin.py
from datetime import date
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel
import asyncio

from database.config import get_db
from database.models import Worker
from core.security import RequirePermission, Permission
from services.excel_service import create_excel_response, generate_shift_report_buffer
from services import admin_service # 🔥 ПІДКЛЮЧИЛИ НАШ НОВИЙ СЕРВІС

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

class SpecUpdate(BaseModel):
    unique_code: str | None = None
    specialization: str | None = None
    hourly_rate: float = 0.0
    rate_solder: float = 0.0
    rate_weld: float = 0.0
    rate_assemble: float = 0.0
    is_hidden: bool = False

@router.get("/leaderboard")
def get_leaderboard(db: Session = Depends(get_db)):
    # Вся логіка захована у сервісі!
    data = admin_service.get_leaderboard_data(db)
    return {"status": "success", "data": data}

@router.put("/worker/{worker_id}/specialization")
def update_worker_specialization(
        worker_id: int,
        data: SpecUpdate,
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS))
):
    admin_service.update_worker_profile(db, worker_id, data, current_user)
    return {"status": "success"}

@router.delete("/worker/{worker_id}")
def delete_worker(
        worker_id: int,
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.DELETE_WORKERS))
):
    admin_service.remove_worker(db, worker_id, current_user)
    return {"status": "success"}

@router.get("/export/logs")
async def export_logs(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))):
    df = admin_service.get_logs_dataframe(db)
    return await create_excel_response(df, "factory_logs")

@router.get("/export/workers")
async def export_workers(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))):
    df = admin_service.get_workers_dataframe(db)
    return await create_excel_response(df, "all_staff")

@router.get("/export/stats")
async def export_stats(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))):
    df = admin_service.get_stats_dataframe(db)
    return await create_excel_response(df, "factory_stats")

@router.get("/export/daily_shift")
async def export_daily_shift(target_date: date, db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL))):
    att_data, log_data = admin_service.get_daily_shift_data(db, target_date)

    # Генерацію самого Excel залишаємо в asyncio.to_thread, бо це блокує Event Loop
    output_buffer = await asyncio.to_thread(generate_shift_report_buffer, att_data, log_data, target_date)
    output_buffer.seek(0)

    headers = {'Content-Disposition': f'attachment; filename="Звіт_виробництва_{target_date}.xlsx"'}
    return StreamingResponse(
        output_buffer,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers=headers
    )