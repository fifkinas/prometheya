import logging
from sqlalchemy import select, or_, func
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from database.models import Worker, PrintLog

logger = logging.getLogger("db_crud")

def get_next_worker_code(db: Session) -> str:
    """
    Генерує наступний унікальний код, ЗАПОВНЮЮЧИ ПРОГАЛИНИ.
    Шукає найменше вільне число від 1 і вище.
    """
    try:
        # Отримуємо всі існуючі коди
        existing_codes = db.query(Worker.unique_code).all()

        numeric_codes = []
        for code_tuple in existing_codes:
            code_str = code_tuple[0]
            if code_str and code_str.isdigit():
                numeric_codes.append(int(code_str))

        numeric_codes.sort()

        # Шукаємо першу вільну дірку, починаючи з 1
        next_code = 1
        for code in numeric_codes:
            if code == next_code:
                next_code += 1
            elif code > next_code:
                break # Знайшли прогалину!

        return f"{next_code:03d}"

    except SQLAlchemyError as e:
        logger.error(f"[БАЗА ДАНИХ] Помилка генерації нового коду співробітника: {e}")
        raise

def create_print_log(db: Session, worker_code: str, role: str, amount: int) -> tuple[Worker | None, PrintLog | None]:
    worker = db.scalar(select(Worker).where(Worker.unique_code == worker_code))

    if not worker:
        return None, None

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
        logger.error(f"[БАЗА ДАНИХ] Помилка при збереженні логу: {e}")
        return None, None

def get_worker_by_contact(db: Session, contact_info: str) -> Worker | None:
    stmt = select(Worker).where(
        or_(
            Worker.phone == contact_info,
            Worker.email == contact_info
        )
    )
    return db.scalar(stmt)

def get_logs_for_export(db: Session):
    return db.query(PrintLog, Worker).outerjoin(Worker, PrintLog.worker_id == Worker.id).yield_per(1000)

def get_workers_for_export(db: Session):
    return db.query(Worker).yield_per(100)