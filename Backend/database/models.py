import enum
from sqlalchemy import Column, Integer, String, Boolean, ForeignKey, Date, Enum as SqlEnum, DateTime, Index
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database.config import Base
from sqlalchemy.types import Float

# --- On indexes ---
# Until this point the database had no indexes beyond primary keys and a few
# unique columns. Every report, every opening of the foreman panel and every QR
# login turned into a sequential scan of tables that grow daily: print_logs gains
# a row per printed label, work_logs and attendances gain rows every shift.
# 
#
# The composite indexes are shaped around specific hot queries rather than added
# just in case: their column order matches the order of the conditions in the WHERE.

class TaskType(str, enum.Enum):
    SOLDERING = "Пайка"
    WELDING = "Сварка"
    ASSEMBLY = "Збірка"

# --- 2. DATA MODELS ---
class Worker(Base):
    __tablename__ = "workers"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String, nullable=False)
    unique_code = Column(String, unique=True, index=True)
    phone = Column(String, unique=True, nullable=True)
    email = Column(String, unique=True, nullable=True)
    tg_chat_id = Column(String, nullable=True)

    # Legacy PIN (unsalted SHA-256). Kept only for a smooth transition: on the first
    # successful login the value moves to password_hash (bcrypt) and is cleared here.
    # No new rows are written to it.
    pin_code = Column(String, nullable=True)

    # Management password -- bcrypt. Empty for ordinary workers:
    # they only ever sign in through the tablet's QR code.
    password_hash = Column(String, nullable=True)

    system_role = Column(String, default="worker")
    specialization = Column(String, nullable=True)

    hourly_rate = Column(Integer, default=0)
    rate_solder = Column(Integer, default=0)
    rate_weld = Column(Integer, default=0)
    rate_assemble = Column(Integer, default=0)

    # NOT NULL + server_default: older rows used to hold NULL here, and the condition
    # `is_hidden == False` yields NULL rather than TRUE in SQL -- which is how workers
    # silently vanished from lists (the director's panel came up empty).
    is_hidden = Column(Boolean, default=False, server_default="false", nullable=False)

    __table_args__ = (
        # Worker lists are filtered by role together with is_hidden everywhere
        # (get_allowed_workers, the director's panel, management broadcasts).
        Index("ix_workers_role_hidden", "system_role", "is_hidden"),
        Index("ix_workers_spec_hidden", "specialization", "is_hidden"),
        # Finding Telegram notification recipients.
        Index("ix_workers_tg_chat_id", "tg_chat_id"),
    )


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

    __table_args__ = (
        # The evening export and the catch-up for missed ones: WHERE date = ? AND status = ?
        Index("ix_shifts_date_status", "date", "status"),
        # get_or_create_shift -- the hottest query in the foreman panel:
        # WHERE date = ? AND foreman_id = ?
        Index("ix_shifts_foreman_date", "foreman_id", "date"),
    )


class Attendance(Base):
    __tablename__ = "attendances"

    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id", ondelete="CASCADE"))
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"))
    is_present = Column(Boolean, default=True)
    hours = Column(Integer, default=9)
    minutes = Column(Integer, default=0)

    # 🔥 Reason for absence (sick leave, unpaid leave and so on)
    absence_reason = Column(String, nullable=True)
    edited_by_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        # A shift's timesheet is read in full for every report and every panel opening.
        Index("ix_attendances_shift_worker", "shift_id", "worker_id"),
        # One person's attendance history (worker profile, payroll).
        Index("ix_attendances_worker_id", "worker_id"),
    )

# 🔥 NEW TABLE: audit log (tracking what directors do)
class AttendanceAudit(Base):
    __tablename__ = "attendance_audit"

    id = Column(Integer, primary_key=True, index=True)
    attendance_id = Column(Integer, ForeignKey("attendances.id", ondelete="CASCADE"))
    director_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL")) # Who made the change

    old_is_present = Column(Boolean)
    new_is_present = Column(Boolean)
    old_hours = Column(Integer)
    new_hours = Column(Integer)
    old_reason = Column(String, nullable=True)
    new_reason = Column(String, nullable=True)

    changed_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_attendance_audit_attendance_id", "attendance_id"),
    )


class WorkLog(Base):
    __tablename__ = "work_logs"
    id = Column(Integer, primary_key=True, index=True)

    # ondelete="CASCADE": without it, deleting a shift died with a ForeignKeyViolation,
    # and the nightly cleanup of old shifts rolled back every time.
    shift_id = Column(Integer, ForeignKey("shifts.id", ondelete="CASCADE"))

    # There used to be no foreign key at all, and workers are deleted permanently
    # (admin_service.remove_worker). So output rows were left pointing nowhere, and
    # an inner join with the reports silently hid them.
    # SET NULL keeps the fact of the output even with no person attached to it.
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)

    # The foreman panel sent 0 here -- a reference to an order that does not exist.
    order_id = Column(Integer, ForeignKey("production_orders.id", ondelete="SET NULL"), nullable=True)

    battery_name = Column(String, default="Невідомо") # 🔥 NEW FIELD
    task_type = Column(String, nullable=False)
    amount = Column(Integer, nullable=False)
    time_period = Column(String, default="MORNING")
    is_defect = Column(Boolean, default=False)

    __table_args__ = (
        # A shift's output: WHERE shift_id IN (...) -- in every report.
        Index("ix_work_logs_shift_id", "shift_id"),
        Index("ix_work_logs_worker_id", "worker_id"),
    )


class PrintLog(Base):
    __tablename__ = "print_logs"

    id = Column(Integer, primary_key=True, index=True)
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"))
    printed_by_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True) # 🔥 Who pressed the button
    role = Column(String)
    amount = Column(Integer)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        # The fastest-growing table: one row per printed label.
        # (worker_id, timestamp) serves get_today_prints, which runs on EVERY QR
        # login -- dozens of times a shift.
        Index("ix_print_logs_worker_ts", "worker_id", "timestamp"),
        # Print analytics over a period, and the shop leaderboard.
        Index("ix_print_logs_timestamp", "timestamp"),
    )

# ... the older models ...

# 🔥 ENTITY 1: warehouse materials
class Material(Base):
    __tablename__ = "materials"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False) # "18650 cells"
    unit = Column(String, nullable=False) # "pcs", "metres", "kg"
    current_stock = Column(Float, default=0.0) # Current stock

# 🔥 ENTITY 2: movement history (receipts / issues)
class MaterialTransaction(Base):
    __tablename__ = "material_transactions"
    id = Column(Integer, primary_key=True, index=True)
    # RESTRICT: warehouse movement history is a financial record. A material with
    # transactions against it must not be deleted quietly.
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="RESTRICT"))
    amount = Column(Float, nullable=False) # Can be + (receipt) or - (issue/write-off)
    tx_type = Column(String, nullable=False) # 'IN' (receipt), 'OUT' (manual issue), 'AUTO_SPEND' (automatic write-off against output)
    comment = Column(String, nullable=True) # For example: "Written off for shift 2026-07-28" or "Delivered by supplier"
    # Which shift's output caused this movement. Set on AUTO_SPEND only; manual
    # receipts and issues have no shift and stay NULL.
    #
    # This is what makes a re-sent shift report safe. The tablet's offline queue
    # retries a report whenever the response was lost -- which says nothing about
    # whether the server committed -- and each arrival used to deduct the same
    # material again. The already-charged quantity is now a fact that can be read
    # back per shift, so a repeat applies the difference (usually zero) instead.
    #
    # SET NULL rather than CASCADE: cleanup_old_shifts deletes shifts over 90 days
    # old, and the ledger is a financial record that has to outlive them.
    shift_id = Column(Integer, ForeignKey("shifts.id", ondelete="SET NULL"), nullable=True)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    material = relationship("Material")

    __table_args__ = (
        # The daily stock forecast computes 7 days of consumption per material.
        Index("ix_material_tx_material_ts", "material_id", "timestamp"),
        # "What has this shift already been charged?" -- read on the sync path,
        # inside the request that closes a shift.
        Index("ix_material_transactions_shift_id", "shift_id"),
    )

# 🔥 ENTITY 3: bills of material (how much goes into one battery)
class BatterySpec(Base):
    __tablename__ = "battery_specs"
    id = Column(Integer, primary_key=True, index=True)
    battery_name = Column(String, index=True, nullable=False) # Battery name from the frontend (e.g. "🔋 Battery 6s3p")
    # CASCADE: a bill of material without its material is meaningless.
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="CASCADE"))
    quantity_per_unit = Column(Float, nullable=False) # How much material one battery of this kind takes

    material = relationship("Material")

# 🔥 ENTITY 4: battery configuration (master data)
class BatteryConfig(Base):
    __tablename__ = "battery_configs"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False) # e.g. PRO-6S3P-21700-EVE50E-01
    norm = Column(Integer, nullable=False, default=1) # Target per shift
    weight = Column(String, nullable=True) # Weight, if the labels need it
    is_active = Column(Boolean, default=True) # If False, foremen do not see it

# 🔥 ENTITY 5: administrative action log (audit)
class AdminActionLog(Base):
    __tablename__ = "admin_action_logs"
    id = Column(Integer, primary_key=True, index=True)
    admin_name = Column(String, nullable=False) # Who made the change
    action_type = Column(String, nullable=False) # "Edit", "Delete"
    description = Column(String, nullable=False) # What exactly was changed
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        # The log is always read as ORDER BY timestamp DESC LIMIT n.
        Index("ix_admin_action_logs_timestamp", "timestamp"),
    )