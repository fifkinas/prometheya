from enum import Enum
from typing import List, Optional
from datetime import date
from pydantic import BaseModel, EmailStr, Field

ROLE_TRANSLATIONS = {
    'solderer': 'Пайщик',
    'welder': 'Сварщик',
    'handyman': 'Різноробочий',
    'packer': 'Упаковщик',
    'preparator': 'Препаратор',
    'feeder': 'Фідер',
    'assembler': 'Оператор позиції комплектування',
    'trainee': 'Стажер',
    'student': 'Студент',
    'senior_solderer': 'Старший пайщик',
    'senior_welder': 'Старший сварщик',
    'group_leader': 'Груп лідер',
    'industrial_engineer': 'Індастріал інженер',
    'product_engineer': 'Продукт інженер',
    'shift_supervisor': 'Керівник зміни',
    'director': 'Директор',
    'worker': 'Різноробочий',
    'sub_admin': 'Бригадир',
    'super_admin': 'Керівник',
    'hr': 'HR-Менеджер'
}

# ==========================================
# ENUMS (Словники системи)
# ==========================================
class WorkerRole(str, Enum):
    WELDER = "welder"
    SOLDERER = "solderer"


# ==========================================
# АВТОРИЗАЦІЯ ТА РЕЄСТРАЦІЯ
# ==========================================
class WorkerRegistration(BaseModel):
    session_id: str
    full_name: str
    email: EmailStr
    phone: str
    role: str  # Обов'язково вимагаємо посаду


# ==========================================
# ПЕЧАТКА ЕТИКЕТОК
# ==========================================
class PrintRequest(BaseModel):
    worker_id: str
    role: WorkerRole
    amount: int = Field(default=1, gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)


# ==========================================
# ОБЛІК ЧАСУ (ЯВКА ТА ГОДИНИ)
# ==========================================
class AttendanceUpdate(BaseModel):
    """Використовується для оновлення конкретного працівника"""
    is_present: bool
    hours: int = Field(default=0, ge=0, le=24)
    minutes: int = Field(default=0, ge=0, le=59)
    absence_reason: Optional[str] = None  # 🔥 Для Директора (лікарняний, відпустка тощо)

class AttendanceItem(AttendanceUpdate):
    """Використовується для масової синхронізації"""
    worker_id: int


# ==========================================
# ВИРОБІТОК (ЛОГИ РОБОТИ)
# ==========================================
class WorkLogCreate(BaseModel):
    worker_id: int
    battery_name: str = "Невідомо"
    order_id: Optional[int] = None  # 🔥 Залишено для зворотної сумісності (якщо в когось висить офлайн-звіт зі старою версією)
    task_type: str
    amount: int = Field(gt=0)
    time_period: str = "MORNING"
    is_defect: bool = False

class WorkLogItem(WorkLogCreate):
    pass


# ==========================================
# ГЛОБАЛЬНІ PAYLOADS (СИНХРОНІЗАЦІЯ)
# ==========================================
class SyncShiftRequest(BaseModel):
    """Пакет даних за всю зміну (для масового злиття та офлайну)"""
    shift_date: date
    foreman_code: str
    attendances: List[AttendanceItem]
    work_logs: List[WorkLogItem]


# ==========================================
# СИСТЕМА ОПОВІЩЕНЬ (DIRECTOR)
# ==========================================
class BroadcastRequest(BaseModel):
    text: str
    target: str  # "telegram" | "audio"


# ==========================================
# СКЛАД (WAREHOUSE - PHASE 3)
# ==========================================
class MaterialCreate(BaseModel):
    name: str
    unit: str
    initial_stock: float = 0.0

class MaterialTxCreate(BaseModel):
    material_id: int
    amount: float # Скільки додали або відняли (може бути від'ємним)
    tx_type: str  # 'IN', 'OUT', 'AUTO_SPEND'
    comment: Optional[str] = None
    target_foreman_id: Optional[int] = None # 🔥 КОМУ ВИДАЄМО

class BatterySpecCreate(BaseModel):
    battery_name: str
    material_id: int
    quantity_per_unit: float