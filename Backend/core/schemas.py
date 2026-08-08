# core/schemas.py
from enum import Enum
from typing import List, Optional
from datetime import date
from pydantic import BaseModel, Field

from database.models import TaskType

ROLE_TRANSLATIONS = {
    'solderer': 'Пайщик', 'welder': 'Сварщик', 'handyman': 'Різноробочий',
    'packer': 'Упаковщик', 'preparator': 'Препаратор', 'feeder': 'Фідер',
    'assembler': 'Оператор позиції комплектування', 'trainee': 'Стажер',
    'student': 'Студент', 'senior_solderer': 'Старший пайщик',
    'senior_welder': 'Старший сварщик', 'group_leader': 'Груп лідер',
    'industrial_engineer': 'Індастріал інженер', 'product_engineer': 'Продукт інженер',
    'shift_supervisor': 'Керівник зміни', 'director': 'Директор',
    'worker': 'Різноробочий', 'sub_admin': 'Бригадир', 'super_admin': 'Керівник',
    'hr': 'HR-Менеджер'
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
    print_token: Optional[str] = None

class AttendanceUpdate(BaseModel):
    is_present: bool
    hours: int = Field(default=0, ge=0, le=24)
    minutes: int = Field(default=0, ge=0, le=59)
    absence_reason: str | None = None

class AttendanceItem(AttendanceUpdate):
    worker_id: int

class WorkLogCreate(BaseModel):
    worker_id: int
    battery_name: str = "Невідомо"
    order_id: Optional[int] = None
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
    attendances: List[AttendanceItem]
    work_logs: List[WorkLogItem]

class BroadcastRequest(BaseModel):
    text: str
    target: str

class MaterialCreate(BaseModel):
    name: str
    unit: str
    initial_stock: float = 0.0

class MaterialTxCreate(BaseModel):
    material_id: int
    amount: float
    tx_type: str
    comment: Optional[str] = None
    target_foreman_id: Optional[int] = None

class BatterySpecCreate(BaseModel):
    battery_name: str
    material_id: int
    quantity_per_unit: float