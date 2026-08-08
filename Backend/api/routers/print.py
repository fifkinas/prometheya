# api/routers/print.py
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional

from database.config import get_db
from database.models import Worker
from core.security import RequirePermission, Permission
from services import printer_service

router = APIRouter(prefix="/api/v1/print", tags=["print"])

class PrintRequest(BaseModel):
    role: str
    amount: int = Field(gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)
    target_worker_code: Optional[str] = None

    @field_validator('target_worker_code')
    def clean_target_code(cls, v):
        if v is not None:
            v = v.strip()
            return v if v else None
        return v

class BatteryPrintRequest(BaseModel):
    battery_type: str
    date_str: str
    amount: int = Field(gt=0, le=1000)

@router.post("/mobile")
async def create_mobile_print_job(
        request: PrintRequest,
        # get_db returns an AsyncSession -- the Session annotation here was simply misleading.
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS))
):
    target_name = await printer_service.submit_mobile_print_job(db, request, current_user)
    return {"status": "success", "message": f"Відправлено на принтер для {target_name}!"}

@router.post("/battery")
async def create_battery_print_job(
        request: BatteryPrintRequest,
        current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS))
):
    # This route used to be open: anyone on the plant network could send a queue of
    # up to 1000 labels to the physical printer.
    await printer_service.submit_battery_print_job(request)
    return {"status": "success", "message": f"Черга батарей {request.battery_type} запущена!"}