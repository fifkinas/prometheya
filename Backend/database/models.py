from sqlalchemy import Column, Integer, String, DateTime, Date, Boolean, ForeignKey
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship
from database.config import Base

class Worker(Base):
    __tablename__ = "workers"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String, nullable=False)
    email = Column(String, unique=True, index=True)
    phone = Column(String, unique=True, index=True)
    unique_code = Column(String, unique=True, index=True)
    system_role = Column(String, default='worker')
    tg_chat_id = Column(String, unique=True, nullable=True)

    logs = relationship("PrintLog", back_populates="worker", cascade="all, delete-orphan")

class PrintLog(Base):
    __tablename__ = "print_logs"

    id = Column(Integer, primary_key=True, index=True)
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"))
    role = Column(String)
    amount = Column(Integer)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    worker = relationship("Worker", back_populates="logs")

class Shift(Base):
    __tablename__ = "shifts"

    id = Column(Integer, primary_key=True, index=True)
    date = Column(Date, nullable=False, index=True)
    foreman_id = Column(Integer, ForeignKey("workers.id", ondelete="RESTRICT"), nullable=False)
    status = Column(String, default="closed") # "open" или "closed"

    # Связи
    foreman = relationship("Worker")
    attendances = relationship("Attendance", back_populates="shift", cascade="all, delete-orphan")
    work_logs = relationship("WorkLog", back_populates="shift", cascade="all, delete-orphan")

class Attendance(Base):
    __tablename__ = "attendance"

    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id", ondelete="CASCADE"), nullable=False)
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"), nullable=False)
    is_present = Column(Boolean, default=True)

    shift = relationship("Shift", back_populates="attendances")
    worker = relationship("Worker")

class ProductionOrder(Base):
    __tablename__ = "production_orders"

    id = Column(Integer, primary_key=True, index=True)
    order_number = Column(String, unique=True, index=True, nullable=False)
    description = Column(String, nullable=True)
    status = Column(String, default="active") # active, completed

class WorkLog(Base):
    __tablename__ = "work_logs"

    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id", ondelete="CASCADE"), nullable=False)
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"), nullable=False)
    order_id = Column(Integer, ForeignKey("production_orders.id", ondelete="CASCADE"), nullable=False)

    task_type = Column(String, nullable=False) # пайка, сварка и т.д.
    amount = Column(Integer, nullable=False, default=0)

    shift = relationship("Shift", back_populates="work_logs")
    worker = relationship("Worker")
    order = relationship("ProductionOrder")