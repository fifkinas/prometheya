# core/schemas.py
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from database.models import TaskType

ROLE_TRANSLATIONS = {
    "solderer": "Паяльщик",
    "welder": "Зварник",
    "handyman": "Різноробочий",
    "packer": "Пакувальник",
    "preparator": "Препаратор",
    "feeder": "Фідер",
    "assembler": "Оператор позиції комплектування",
    "trainee": "Стажер",
    "student": "Студент",
    "senior_solderer": "Старший паяльщик",
    "senior_welder": "Старший зварник",
    "group_leader": "Груп лідер",
    "industrial_engineer": "Індастріал інженер",
    "product_engineer": "Продукт інженер",
    "shift_supervisor": "Керівник зміни",
    "director": "Директор",
    "worker": "Різноробочий",
    "sub_admin": "Бригадир",
    "super_admin": "Керівник",
    "hr": "HR-Менеджер",
}


class WorkerRole(str, Enum):
    WELDER = "welder"
    SOLDERER = "solderer"


class WorkerRegistration(BaseModel):
    session_id: str
    full_name: str
    email: str  # 🔥 FIX: changed from EmailStr to str. Prevents a crash when email-validator is absent.
    phone: str
    role: str


class PrintRequest(BaseModel):
    worker_id: str
    role: WorkerRole
    amount: int = Field(default=1, gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)
    # Issued by the tablet's QR unlock (ws_manager.issue_print_grant). Optional
    # in the schema so a missing token fails as "session lost" rather than a
    # generic validation error the kiosk cannot explain to the worker.
    print_token: str | None = None


class AttendanceUpdate(BaseModel):
    is_present: bool
    hours: int = Field(default=0, ge=0, le=24)
    minutes: int = Field(default=0, ge=0, le=59)
    absence_reason: str | None = None
    # None (field absent) = leave the stored note alone; "" = clear it.
    # A mark toggle therefore never eats a comment written earlier.
    comment: str | None = Field(default=None, max_length=500)


class AttendanceItem(AttendanceUpdate):
    worker_id: int


class WorkLogCreate(BaseModel):
    worker_id: int
    battery_name: str = "Невідомо"
    order_id: int | None = None
    # Validated with an enum at the boundary: an unknown phase now yields 422 rather
    # than an unhandled ValueError -> 500 inside the router.
    task_type: TaskType
    amount: int = Field(gt=0)
    time_period: str = "MORNING"
    is_defect: bool = False


class WorkLogItem(WorkLogCreate):
    pass


class SyncShiftRequest(BaseModel):
    shift_date: date
    foreman_code: str
    attendances: list[AttendanceItem]
    work_logs: list[WorkLogItem]


# Warehouse quantities are Decimal all the way in, not float.
#
# Pydantic parses a JSON number into Decimal through its text form, so 0.1 on the
# wire is Decimal("0.1") here and stays exact through the ledger. Responses are
# unaffected: FastAPI's encoder writes a Decimal back out as a JSON number, so
# the frontend contract does not change. (A `response_model` carrying a Decimal
# field would serialise it as a *string* -- none of the warehouse routes declare
# one, and none should start.)
class MaterialCreate(BaseModel):
    name: str
    unit: str
    initial_stock: Decimal = Field(default=Decimal(0), ge=0)


class MaterialTxCreate(BaseModel):
    material_id: int
    amount: Decimal
    # Was a free string checked inside the service. As a Literal it is rejected
    # at the boundary with the field named, and the set cannot drift away from
    # the CHECK constraint on the column without this line changing too.
    tx_type: Literal["IN", "OUT", "AUTO_SPEND"]
    comment: str | None = None
    target_foreman_id: int | None = None


class BatterySpecCreate(BaseModel):
    battery_name: str
    material_id: int
    # gt=0, not ge=0: a bill of materials line saying a battery consumes nothing
    # is a slip of the finger, and it silently stops that material being charged
    # against production at all.
    quantity_per_unit: Decimal = Field(gt=0)
