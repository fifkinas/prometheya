from enum import Enum
from pydantic import BaseModel, EmailStr
from typing import List
from datetime import date

class WorkerRole(str, Enum):
    WELDER = "welder"
    SOLDERER = "solderer"

class WorkerRegistration(BaseModel):
    session_id: str
    full_name: str
    email: EmailStr
    phone: str

class PrintRequest(BaseModel):
    worker_id: str
    role: WorkerRole
    amount: int
    start_from: int = 1

# 1. Явка
class AttendanceItem(BaseModel):
    worker_id: int
    is_present: bool

# 2. Выработка
class WorkLogItem(BaseModel):
    worker_id: int
    order_id: int
    task_type: str
    amount: int

# 3. Главный Payload (Пакет данных за смену)
class SyncShiftRequest(BaseModel):
    shift_date: date
    foreman_code: str  # Принимаем unique_code бригадира
    attendances: List[AttendanceItem]
    work_logs: List[WorkLogItem]

class AttendanceItem(BaseModel):
    worker_id: int
    is_present: bool
    hours: int = 0

class AttendanceUpdate(BaseModel):
    is_present: bool
    hours: int

class WorkLogCreate(BaseModel):
    worker_id: int
    order_id: int
    task_type: str
    amount: int