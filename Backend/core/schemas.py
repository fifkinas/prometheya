from enum import Enum
from typing import List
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
    'super_admin': 'Керівник'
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
    role: str  # 🔥 ДОДАНО: Тепер обов'язково вимагаємо посаду


# ==========================================
# ПЕЧАТКА ЕТИКЕТОК
# ==========================================
class PrintRequest(BaseModel):
    worker_id: str
    role: WorkerRole
    amount: int = Field(gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)


# ==========================================
# ОБЛІК ЧАСУ (ЯВКА ТА ГОДИНИ)
# ==========================================
class AttendanceUpdate(BaseModel):
    """Використовується для оновлення конкретного працівника (worker_id передається в URL)"""
    is_present: bool
    hours: int = Field(default=0, ge=0, le=24)        # Захист: не більше 24 годин
    minutes: int = Field(default=0, ge=0, le=59)      # 🔥 ТІ САМІ ХВИЛИНИ! Захист: не більше 59 хвилин

class AttendanceItem(AttendanceUpdate):
    """Використовується для масової синхронізації (успадковує поля вище + додає worker_id)"""
    worker_id: int


# ==========================================
# ВИРОБІТОК (ЛОГИ РОБОТИ)
# ==========================================
class WorkLogCreate(BaseModel):
    """Базова схема для створення логу виконаної роботи"""
    worker_id: int
    order_id: int
    task_type: str
    amount: int = Field(gt=0)
    time_period: str = "MORNING"
    is_defect: bool = False

# Оскільки WorkLogItem (для масового бекапу) повністю ідентичний WorkLogCreate,
# просто робимо аліас (наслідування), щоб не ламати старі імпорти в інших файлах.
class WorkLogItem(WorkLogCreate):
    pass


# ==========================================
# ГЛОБАЛЬНІ PAYLOADS (СИНХРОНІЗАЦІЯ)
# ==========================================
class SyncShiftRequest(BaseModel):
    """Пакет даних за всю зміну (для майбутнього офлайн-режиму)"""
    shift_date: date
    foreman_code: str  # unique_code бригадира
    attendances: List[AttendanceItem]
    work_logs: List[WorkLogItem]