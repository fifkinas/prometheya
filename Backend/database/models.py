import enum
from sqlalchemy import Column, Integer, String, Boolean, ForeignKey, Date, Enum as SqlEnum, DateTime, Index
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database.config import Base
from sqlalchemy.types import Float

# --- Про індекси ---
# До цього моменту в базі не було жодного індексу, крім первинних ключів
# і кількох унікальних колонок. Кожен звіт, кожне відкриття панелі бригадира
# і кожен вхід через QR виливалися в послідовне читання таблиць, які ростуть
# щодня: print_logs поповнюється на кожен друк етикетки, work_logs і
# attendances — на кожну зміну.
#
# Складені індекси описані під конкретні гарячі запити, а не «про всяк
# випадок»: порядок колонок у них збігається з порядком умов у WHERE.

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

    # Історичний PIN (несолений SHA-256). Лишається лише для плавного переходу:
    # при першому вдалому вході значення переїжджає в password_hash (bcrypt),
    # а тут очищається. Нових записів сюди не робимо.
    pin_code = Column(String, nullable=True)

    # Пароль керівництва — bcrypt. У рядових робітників порожній:
    # вони входять лише через QR-код планшета.
    password_hash = Column(String, nullable=True)

    system_role = Column(String, default="worker")
    specialization = Column(String, nullable=True)

    hourly_rate = Column(Integer, default=0)
    rate_solder = Column(Integer, default=0)
    rate_weld = Column(Integer, default=0)
    rate_assemble = Column(Integer, default=0)

    # NOT NULL + server_default: раніше в старих записів тут був NULL,
    # а умова `is_hidden == False` у SQL дає NULL замість TRUE — через це
    # працівники мовчки зникали зі списків (порожня панель директора).
    is_hidden = Column(Boolean, default=False, server_default="false", nullable=False)

    __table_args__ = (
        # Списки працівників усюди фільтруються за роллю разом з is_hidden
        # (get_allowed_workers, панель директора, розсилка керівництву).
        Index("ix_workers_role_hidden", "system_role", "is_hidden"),
        Index("ix_workers_spec_hidden", "specialization", "is_hidden"),
        # Пошук отримувачів сповіщень у Telegram.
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
        # Вечірній експорт і надолуження пропущених: WHERE date = ? AND status = ?
        Index("ix_shifts_date_status", "date", "status"),
        # get_or_create_shift — найгарячіший запит панелі бригадира:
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

    # 🔥 Причина відсутності (лікарняний, за свій рахунок тощо)
    absence_reason = Column(String, nullable=True)
    edited_by_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        # Табель зміни читається цілком на кожен звіт і кожне відкриття панелі.
        Index("ix_attendances_shift_worker", "shift_id", "worker_id"),
        # Історія явки конкретної людини (картка працівника, зарплата).
        Index("ix_attendances_worker_id", "worker_id"),
    )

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

    __table_args__ = (
        Index("ix_attendance_audit_attendance_id", "attendance_id"),
    )


class WorkLog(Base):
    __tablename__ = "work_logs"
    id = Column(Integer, primary_key=True, index=True)

    # ondelete="CASCADE": без нього видалення зміни падало з ForeignKeyViolation,
    # і нічне очищення старих змін щоразу відкочувалося.
    shift_id = Column(Integer, ForeignKey("shifts.id", ondelete="CASCADE"))

    # Раніше зовнішнього ключа не було зовсім, а працівників видаляють назавжди
    # (admin_service.remove_worker). Тому в таблиці лишалися записи виробітку
    # з посиланням у нікуди, і внутрішнє з'єднання зі звітами мовчки їх ховало.
    # SET NULL зберігає сам факт виробітку навіть без прив'язки до людини.
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)

    # Панель бригадира надсилала сюди 0 — посилання на неіснуюче замовлення.
    order_id = Column(Integer, ForeignKey("production_orders.id", ondelete="SET NULL"), nullable=True)

    battery_name = Column(String, default="Невідомо") # 🔥 НОВЕ ПОЛЕ
    task_type = Column(String, nullable=False)
    amount = Column(Integer, nullable=False)
    time_period = Column(String, default="MORNING")
    is_defect = Column(Boolean, default=False)

    __table_args__ = (
        # Виробіток зміни: WHERE shift_id IN (...) — у кожному звіті.
        Index("ix_work_logs_shift_id", "shift_id"),
        Index("ix_work_logs_worker_id", "worker_id"),
    )


class PrintLog(Base):
    __tablename__ = "print_logs"

    id = Column(Integer, primary_key=True, index=True)
    worker_id = Column(Integer, ForeignKey("workers.id", ondelete="CASCADE"))
    printed_by_id = Column(Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True) # 🔥 Хто натиснув кнопку
    role = Column(String)
    amount = Column(Integer)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        # Найшвидше зростаюча таблиця: рядок на кожну надруковану етикетку.
        # (worker_id, timestamp) обслуговує get_today_prints — він виконується
        # при КОЖНОМУ вході через QR, тобто десятки разів на зміну.
        Index("ix_print_logs_worker_ts", "worker_id", "timestamp"),
        # Аналітика друку за період і рейтинг цеху.
        Index("ix_print_logs_timestamp", "timestamp"),
    )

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
    # RESTRICT: історія рухів по складу — це фінансовий документ. Матеріал,
    # за яким є проводки, не можна видалити «непомітно».
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="RESTRICT"))
    amount = Column(Float, nullable=False) # Може бути + (прихід) або - (розхід/списання)
    tx_type = Column(String, nullable=False) # 'IN' (Прихід), 'OUT' (Ручний розхід), 'AUTO_SPEND' (Авто-списання за виробіток)
    comment = Column(String, nullable=True) # Наприклад: "Списано за зміну 2026-07-28" або "Приїхало від постачальника"
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    material = relationship("Material")

    __table_args__ = (
        # Щоденний прогноз запасів рахує витрату за 7 днів по кожному матеріалу.
        Index("ix_material_tx_material_ts", "material_id", "timestamp"),
    )

# 🔥 СУТНІСТЬ 3: Специфікації (Скільки матеріалу йде на 1 батарею)
class BatterySpec(Base):
    __tablename__ = "battery_specs"
    id = Column(Integer, primary_key=True, index=True)
    battery_name = Column(String, index=True, nullable=False) # Назва батареї з фронтенду (напр. "🔋 Батарея 6s3p")
    # CASCADE: специфікація без матеріалу не має сенсу.
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="CASCADE"))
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

    __table_args__ = (
        # Журнал завжди читається як ORDER BY timestamp DESC LIMIT n.
        Index("ix_admin_action_logs_timestamp", "timestamp"),
    )