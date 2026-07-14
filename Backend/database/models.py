import enum
from sqlalchemy import Column, Integer, String, Boolean, ForeignKey, Date, Enum as SqlEnum
from sqlalchemy.orm import relationship
from database.config import Base

class TaskType(str, enum.Enum):
    SOLDERING = "Пайка"
    WELDING = "Сварка"
    ASSEMBLY = "Збірка"

# --- 2. МОДЕЛИ ДАННЫХ ---
class Worker(Base):
    __tablename__ = "workers"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String, nullable=False)
    unique_code = Column(String, unique=True, index=True)
    phone = Column(String, unique=True, nullable=True)
    email = Column(String, unique=True, nullable=True)
    tg_chat_id = Column(String, nullable=True)
    pin_code = Column(String, nullable=False, default="0000")

    # ФІКС: Зробили звичайною строкою. Більше жодних крашів через Enum!
    system_role = Column(String, default="worker")
    specialization = Column(String, nullable=True)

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
    status = Column(String, default="closed")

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
    task_type = Column(SqlEnum(TaskType), nullable=False)
    amount = Column(Integer, nullable=False)

class PrintLog(Base):
    __tablename__ = "print_logs"
    id = Column(Integer, primary_key=True, index=True)
    worker_id = Column(Integer, ForeignKey("workers.id"))
    role = Column(String)
    amount = Column(Integer)