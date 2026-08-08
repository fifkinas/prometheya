# core/crud.py
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import or_, func
from sqlalchemy.exc import SQLAlchemyError

from database.models import Worker, PrintLog

logger = logging.getLogger("db_crud")

async def get_next_worker_code(db: AsyncSession) -> str:
    try:
        res = await db.execute(select(Worker.unique_code))
        existing_codes = res.scalars().all()

        numeric_codes = []
        for code_str in existing_codes:
            if code_str and code_str.isdigit():
                numeric_codes.append(int(code_str))

        numeric_codes.sort()

        next_code = 1
        for code in numeric_codes:
            if code == next_code:
                next_code += 1
            elif code > next_code:
                break

        return f"{next_code:03d}"

    except SQLAlchemyError as e:
        logger.error(f"[БАЗА ДАНИХ] Помилка генерації нового коду співробітника: {e}")
        raise

async def create_print_log(
    db: AsyncSession,
    worker_code: str,
    role: str,
    amount: int,
    printed_by_id: int | None = None,
) -> tuple[Worker | None, PrintLog | None]:
    """
    Creates a row in the print log.

    printed_by_id records who actually pressed the button: when printing from a
    management panel the labels may be printed for a different worker.
    If it is not supplied, we assume the person printed for themselves.
    """
    res = await db.execute(select(Worker).where(Worker.unique_code == worker_code))
    worker = res.scalar_one_or_none()

    if not worker:
        return None, None

    new_log = PrintLog(
        worker_id=worker.id,
        role=role,
        amount=amount,
        printed_by_id=printed_by_id if printed_by_id is not None else worker.id,
    )
    db.add(new_log)

    try:
        await db.commit()
        await db.refresh(new_log)
        return worker, new_log
    except SQLAlchemyError as e:
        await db.rollback()
        logger.error(f"[БАЗА ДАНИХ] Помилка при збереженні логу: {e}")
        return None, None

async def get_worker_by_contact(db: AsyncSession, contact_info: str) -> Worker | None:
    stmt = select(Worker).where(
        or_(
            Worker.phone == contact_info,
            Worker.email == contact_info
        )
    )
    res = await db.execute(stmt)
    return res.scalar_one_or_none()
