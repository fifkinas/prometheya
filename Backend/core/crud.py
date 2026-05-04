import logging
# ДОБАВИЛИ or_ для поиска по нескольким колонкам
from sqlalchemy import select, cast, Integer, exists, or_
from sqlalchemy.orm import Session, aliased
from database.models import Worker, PrintLog

logger = logging.getLogger("db_crud")

def get_next_worker_code(db: Session) -> str:

    w1 = aliased(Worker)
    w2 = aliased(Worker)

    is_first_taken = db.scalar(select(exists().where(Worker.unique_code == "001")))
    if not is_first_taken:
        return "001"

    # Выносим математику в отдельную переменную для чистоты
    next_code_expr = cast(w1.unique_code, Integer) + 1

    stmt = (
        select(next_code_expr)
        .select_from(w1)
        .outerjoin(w2, cast(w2.unique_code, Integer) == next_code_expr)
        .where(w2.id.is_(None)) # type: ignore
        .where(w1.unique_code.op('~')('^[0-9]+$')) # type: ignore
        .order_by(next_code_expr) # ИСПРАВЛЕНО: Сортируем по переменной
        .limit(1)
    )

    result: int | None = db.scalar(stmt)

    if result is None:
        return "001"

    if result > 999:
        raise ValueError("Лимит рабочих (999) превышен")

    return f"{result:03d}"


def create_print_log(db: Session, worker_code: str, role: str, amount: int) -> tuple[Worker | None, PrintLog | None]:

    worker: Worker | None = db.scalar(select(Worker).where(Worker.unique_code == worker_code))

    if worker is None:
        return None, None

    new_log = PrintLog(worker_id=worker.id, role=role, amount=amount)
    db.add(new_log)

    try:
        db.commit()
        db.refresh(new_log)
        return worker, new_log
    except Exception as e:
        db.rollback()
        logger.error(f"Ошибка при сохранении лога печати: {e}")
        return None, None


def get_worker_by_contact(db: Session, contact_info: str) -> Worker | None:
    # ИСПРАВЛЕНО: Теперь база проверяет совпадение ИЛИ по телефону, ИЛИ по почте
    stmt = select(Worker).where(
        or_(
            Worker.phone == contact_info,
            Worker.email == contact_info
        )
    )
    return db.scalar(stmt)


# --- ФУНКЦИИ ДЛЯ ЭКСПОРТА В EXCEL ---

def get_logs_for_export(db: Session):
    """Возвращает генератор логов печати (пачками по 1000 для экономии ОЗУ)"""
    return db.query(PrintLog, Worker).outerjoin(Worker, PrintLog.worker_id == Worker.id).yield_per(1000)


def get_workers_for_export(db: Session):
    """Возвращает генератор всех сотрудников (пачками по 100 для экономии ОЗУ)"""
    return db.query(Worker).yield_per(100)