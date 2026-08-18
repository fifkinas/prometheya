# api/routers/print.py

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from core.security import Permission, RequirePermission
from database.config import get_db
from database.models import Worker
from services import printer_service

router = APIRouter(prefix="/api/v1/print", tags=["print"])


class PrintRequest(BaseModel):
    role: str
    amount: int = Field(gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)
    target_worker_code: str | None = None

    @field_validator("target_worker_code")
    @classmethod
    def clean_target_code(cls, v):
        if v is not None:
            v = v.strip()
            return v if v else None
        return v


class BatteryPrintRequest(BaseModel):
    # Both values are interpolated straight into the EZPL command stream sent
    # to the Godex printer (services/printer_service.py). EZPL is a line
    # protocol, so a newline in either field starts a new command — a free
    # hand over printer configuration, up to and including a reset. The
    # restriction is a pattern rather than an escape: battery names and dates
    # have never needed anything outside it.
    battery_type: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9 ._-]+$")
    date_str: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9 ./-]+$")
    amount: int = Field(gt=0, le=1000)


class TraineePrintRequest(BaseModel):
    # A whole number rather than a string, for the reason BatteryPrintRequest is
    # pattern-restricted: the value is interpolated into the EZPL stream, EZPL is
    # a line protocol, and a newline inside a field starts a new command to the
    # printer. An int cannot carry one. The ceiling is 999 because the label
    # prints three digits, the same width as a worker's code.
    trainee_number: int = Field(gt=0, le=999)
    amount: int = Field(gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)


@router.post("/mobile")
async def create_mobile_print_job(
    request: PrintRequest,
    # get_db returns an AsyncSession -- the Session annotation here was simply misleading.
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    target_name = await printer_service.submit_mobile_print_job(db, request, current_user)
    return {"status": "success", "message": f"Відправлено на принтер для {target_name}!"}


@router.post("/battery")
async def create_battery_print_job(
    request: BatteryPrintRequest,
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    # This route used to be open: anyone on the plant network could send a queue of
    # up to 1000 labels to the physical printer.
    await printer_service.submit_battery_print_job(request)
    return {"status": "success", "message": f"Черга батарей {request.battery_type} запущена!"}


@router.post("/trainee")
async def create_trainee_print_job(
    request: TraineePrintRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_TRAINEE_LABELS)),
):
    # Not PRINT_LABELS: every worker holds that one, to print their own labels.
    # A trainee's number belongs to nobody and is typed by hand, so who may
    # invent one is a right the director hands out in «Системні ролі».
    code = await printer_service.submit_trainee_print_job(db, request, current_user)
    return {"status": "success", "message": f"Відправлено на принтер для стажера {code}!"}
