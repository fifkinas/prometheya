import enum
from sqlalchemy import Column, Integer, String, Boolean, ForeignKey, Date, Enum as SqlEnum, DateTime
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database.config import Base
from sqlalchemy.types import Float

class TaskType(str, enum.Enum):
    SOLDERING = "Пайка"
    WELDING = "Сварка"
    ASSEMBLY = "Збірка"

# --- 2. МОДЕЛІ ДАНИХ ---
class Worker(Base):
    __tablename__ = "workers"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String, nullable=False)
    unique_code = Column(String, unique=True, index=True)
    phone = Column(String, unique=True, nullable=True)
    email = Column(String, unique=True, nullable=True)
    tg_chat_id = Column(String, nullable=True)
    pin_code = Column(String, nullable=True)

    system_role = Column(String, default="worker")
    specialization = Column(String, nullable=True)

    hourly_rate = Column(Integer, default=0)
    rate_solder = Column(Integer, default=0)
    rate_weld = Column(Integer, default=0)
    rate_assemble = Column(Integer, default=0)
    is_hidden = Column(Boolean, default=False)


class ProductionOrder(Base):
    __tablename__ = "production_orders"

    id = Column(Integer, primary_key=True, index=True)
    order_number = Column(String, unique=True, index=True)
    description = Column(String, nullable=True)
    status = Column(String, default="active")


class Shift(Base):
    __tablename__ = "shifts"

    id = Column(Integer, primary_key=True, index=True)
    date = Column(Date, nullable=False)
    foreman_id = Column(Integer, ForeignKey("workers.id", ondelete="RESTRICT"))
    status = Column(String, default="draft")
    submitted_at = Column(DateTime(timezone=True), nullable=True)


class Attendance(Base):
    __tablename__ = "attendances"

    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id", ondelete="CASCADE"))
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"))
    is_present = Column(Boolean, default=True)
    hours = Column(Integer, default=9)
    minutes = Column(Integer, default=0)

    # 🔥 Причина відсутності (лікарняний, за свій рахунок тощо)
    absence_reason = Column(String, nullable=True)
    edited_by_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)

# 🔥 НОВА ТАБЛИЦЯ: Журнал аудиту (Слідкуємо за Директорами)
class AttendanceAudit(Base):
    __tablename__ = "attendance_audit"

    id = Column(Integer, primary_key=True, index=True)
    attendance_id = Column(Integer, ForeignKey("attendances.id", ondelete="CASCADE"))
    director_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL")) # Хто змінив

    old_is_present = Column(Boolean)
    new_is_present = Column(Boolean)
    old_hours = Column(Integer)
    new_hours = Column(Integer)
    old_reason = Column(String, nullable=True)
    new_reason = Column(String, nullable=True)

    changed_at = Column(DateTime(timezone=True), server_default=func.now())


class WorkLog(Base):
    __tablename__ = "work_logs"
    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id"))
    worker_id = Column(Integer, nullable=False)
    order_id = Column(Integer, nullable=True) # 🔥 Зробили nullable=True
    battery_name = Column(String, default="Невідомо") # 🔥 НОВЕ ПОЛЕ
    task_type = Column(String, nullable=False)
    amount = Column(Integer, nullable=False)
    time_period = Column(String, default="MORNING")
    is_defect = Column(Boolean, default=False)


class PrintLog(Base):
    __tablename__ = "print_logs"

    id = Column(Integer, primary_key=True, index=True)
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"))
    printed_by_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True) # 🔥 Хто натиснув кнопку
    role = Column(String)
    amount = Column(Integer)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

# ... твої старі моделі ...

# 🔥 СУТНІСТЬ 1: Матеріали на складі
class Material(Base):
    __tablename__ = "materials"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False) # "Елементи 18650"
    unit = Column(String, nullable=False) # "шт", "метри", "кг"
    current_stock = Column(Float, default=0.0) # Поточний залишок

# 🔥 СУТНІСТЬ 2: Історія рухів (Прихід / Розхід)
class MaterialTransaction(Base):
    __tablename__ = "material_transactions"
    id = Column(Integer, primary_key=True, index=True)
    material_id = Column(Integer, ForeignKey("materials.id"))
    amount = Column(Float, nullable=False) # Може бути + (прихід) або - (розхід/списання)
    tx_type = Column(String, nullable=False) # 'IN' (Прихід), 'OUT' (Ручний розхід), 'AUTO_SPEND' (Авто-списання за виробіток)
    comment = Column(String, nullable=True) # Наприклад: "Списано за зміну 2026-07-28" або "Приїхало від постачальника"
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    material = relationship("Material")

# 🔥 СУТНІСТЬ 3: Специфікації (Скільки матеріалу йде на 1 батарею)
class BatterySpec(Base):
    __tablename__ = "battery_specs"
    id = Column(Integer, primary_key=True, index=True)
    battery_name = Column(String, index=True, nullable=False) # Назва батареї з фронтенду (напр. "🔋 Батарея 6s3p")
    material_id = Column(Integer, ForeignKey("materials.id"))
    quantity_per_unit = Column(Float, nullable=False) # Скільки треба матеріалу на 1 таку батарею

    material = relationship("Material")

# 🔥 СУТНІСТЬ 4: Конфігурація Батарей (Master Data)
class BatteryConfig(Base):
    __tablename__ = "battery_configs"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False) # Напр. PRO-6S3P-21700-EVE50E-01
    norm = Column(Integer, nullable=False, default=1) # Норма за зміну
    weight = Column(String, nullable=True) # Вага, якщо потрібна для етикеток
    is_active = Column(Boolean, default=True) # Якщо False - бригадири її не бачать

# 🔥 СУТНІСТЬ 5: Журнал дій адміністрації (Аудит)
class AdminActionLog(Base):
    __tablename__ = "admin_action_logs"
    id = Column(Integer, primary_key=True, index=True)
    admin_name = Column(String, nullable=False) # Хто змінив
    action_type = Column(String, nullable=False) # "Редагування", "Видалення"
    description = Column(String, nullable=False) # Що саме змінив
    timestamp = Column(DateTime(timezone=True), server_default=func.now())