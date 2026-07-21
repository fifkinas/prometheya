import logging
from sqlalchemy import select, cast, Integer, or_, func
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from database.models import Worker, PrintLog

logger = logging.getLogger("db_crud")

def get_next_worker_code(db: Session) -> str:
    """
    Генерує наступний унікальний код для нового співробітника.
    Використовує MAX() існуючого номера для запобігання колізіям.
    """
    try:
        # Безпечно шукаємо максимальний числовий код, ігноруючи текстові домішки за допомогою Regex
        stmt = (
            select(func.max(cast(Worker.unique_code, Integer)))
            .where(Worker.unique_code.op('~')('^[0-9]+$'))
        )
        max_code = db.scalar(stmt)

        if max_code is None:
            return "001"

        next_code = max_code + 1

        # 🔥 ШТУЧНИЙ ЛІМІТ У 999 ВИДАЛЕНО!
        # Формат :03d додає нулі спереду для чисел < 1000 (напр. 005),
        # але спокійно пропускає 1000, 1001, 15000 і т.д.
        return f"{next_code:03d}"

    except SQLAlchemyError as e:
        logger.error(f"[БАЗА ДАНИХ] Помилка генерації нового коду співробітника: {e}")
        raise


def create_print_log(db: Session, worker_code: str, role: str, amount: int) -> tuple[Worker | None, PrintLog | None]:
    """
    Створює запис про друк в БД та АВТОМАТИЧНО оновлює спеціалізацію звичайного робітника.
    Виконується як єдина атомарна транзакція.
    """
    worker = db.scalar(select(Worker).where(Worker.unique_code == worker_code))

    if not worker:
        return None, None

    # 🔥 АВТОЗАПОВНЕННЯ: Якщо це звичайний робітник, жорстко прив'язуємо йому обрану при друку роль
    if worker.system_role not in ("sub_admin", "super_admin"):
        worker.specialization = role

    new_log = PrintLog(worker_id=worker.id, role=role, amount=amount)
    db.add(new_log)

    try:
        db.commit()
        db.refresh(new_log)
        return worker, new_log
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"[БАЗА ДАНИХ] Помилка при збереженні логу друку для ID {worker_code}: {e}")
        return None, None


def get_worker_by_contact(db: Session, contact_info: str) -> Worker | None:
    """
    Універсальний пошук співробітника за номером телефону АБО email'ом.
    """
    stmt = select(Worker).where(
        or_(
            Worker.phone == contact_info,
            Worker.email == contact_info
        )
    )
    return db.scalar(stmt)


# ==========================================
# ФУНКЦІЇ ДЛЯ ЕКСПОРТУ В EXCEL (Оптимізація пам'яті)
# ==========================================

def get_logs_for_export(db: Session):
    """
    Повертає генератор логів друку (yield_per для захисту оперативної пам'яті сервера).
    """
    return db.query(PrintLog, Worker).outerjoin(Worker, PrintLog.worker_id == Worker.id).yield_per(1000)


def get_workers_for_export(db: Session):
    """
    Повертає генератор усіх співробітників (yield_per для економії ОЗП).
    """
    return db.query(Worker).yield_per(100)