import enum
from sqlalchemy import Column, Integer, String, Boolean, ForeignKey, Date, Enum
from sqlalchemy.orm import relationship
from database.config import Base

# --- 1. СТРОГИЕ ENUM ДЛЯ БАЗЫ ДАННЫХ ---
class TaskType(str, enum.Enum):
    SOLDERING = "Пайка"
    WELDING = "Сварка"
    ASSEMBLY = "Збірка"

class SystemRole(str, enum.Enum):
    WORKER = "worker"
    FOREMAN = "foreman"
    ADMIN = "admin"

class ShiftStatus(str, enum.Enum):
    OPEN = "open"
    CLOSED = "closed"

# --- 2. МОДЕЛИ ДАННЫХ ---
class Worker(Base):
    __tablename__ = "workers"
    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String, nullable=False)
    unique_code = Column(String, unique=True, index=True)
    phone = Column(String, unique=True, nullable=True)
    email = Column(String, unique=True, nullable=True)
    tg_chat_id = Column(String, nullable=True)
    system_role = Column(Enum(SystemRole), default=SystemRole.WORKER)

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
    foreman_id = Column(Integer, ForeignKey("workers.id"))
    status = Column(Enum(ShiftStatus), default=ShiftStatus.CLOSED)

class Attendance(Base):
    __tablename__ = "attendances"
    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id"))
    worker_id = Column(Integer, ForeignKey("workers.id"))
    is_present = Column(Boolean, default=False)

class WorkLog(Base):
    __tablename__ = "work_logs"
    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id"))
    worker_id = Column(Integer, ForeignKey("workers.id"))
    order_id = Column(Integer, ForeignKey("production_orders.id"))
    task_type = Column(Enum(TaskType), nullable=False)
    amount = Column(Integer, nullable=False)

class PrintLog(Base):
    __tablename__ = "print_logs"
    id = Column(Integer, primary_key=True, index=True)
    worker_id = Column(Integer, ForeignKey("workers.id"))
    role = Column(String)
    amount = Column(Integer)