import enum
from sqlalchemy import Column, Integer, String, Boolean, ForeignKey, Date, Enum as SqlEnum, DateTime
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database.config import Base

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
    is_present = Column(Boolean, default=False)
    hours = Column(Integer, default=0)
    minutes = Column(Integer, default=0)


class WorkLog(Base):
    __tablename__ = "work_logs"

    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id", ondelete="CASCADE"))
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"))
    order_id = Column(Integer, ForeignKey("production_orders.id", ondelete="CASCADE"))
    task_type = Column(String, nullable=False)
    amount = Column(Integer, nullable=False)


class PrintLog(Base):
    __tablename__ = "print_logs"

    id = Column(Integer, primary_key=True, index=True)
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"))
    printed_by_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True) # 🔥 Хто натиснув кнопку
    role = Column(String)
    amount = Column(Integer)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())