from sqlalchemy import Column, Integer, String, DateTime, ForeignKey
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

    logs = relationship("PrintLog", back_populates="worker", cascade="all, delete-orphan")

class PrintLog(Base):
    __tablename__ = "print_logs"

    id = Column(Integer, primary_key=True, index=True)
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"))
    role = Column(String)
    amount = Column(Integer)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    worker = relationship("Worker", back_populates="logs")