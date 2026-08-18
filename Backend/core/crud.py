# core/crud.py
import logging

from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from database.models import PrintLog, Worker

# A child of "prometheya": a bare name propagates to the handler-less root
# and every INFO line silently vanishes from app.log.
logger = logging.getLogger("prometheya.db_crud")

# get_next_worker_code lived here and is gone. It read every unique_code in the
# table into Python on each registration, and it took no lock, so two people
# registering at the same moment were handed the same payroll number. The live
# implementation is auth_service.get_next_worker_code_async, which holds a
# pg_advisory_xact_lock for the read and the write. Nothing called this copy.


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
    stmt = select(Worker).where(or_(Worker.phone == contact_info, Worker.email == contact_info))
    res = await db.execute(stmt)
    return res.scalar_one_or_none()


async def create_trainee_print_log(
    db: AsyncSession, trainee_code: str, amount: int, printed_by_id: int
) -> PrintLog | None:
    """Records a label run for a trainee, who has no worker card.

    Deliberately not a branch inside create_print_log: that function's whole
    body is "find the worker or give up", and a trainee print has no worker to
    find. `worker_id` stays NULL, so the row never reaches a leaderboard, the
    QR counter or anyone's piece rate -- but `printed_by_id` still names who
    sent 500 labels to the printer, which is the question this log exists for.
    """
    new_log = PrintLog(
        worker_id=None,
        printed_by_id=printed_by_id,
        role="trainee",
        trainee_code=trainee_code,
        amount=amount,
    )
    db.add(new_log)

    try:
        await db.commit()
        await db.refresh(new_log)
        return new_log
    except SQLAlchemyError as e:
        await db.rollback()
        logger.error(f"[БАЗА ДАНИХ] Помилка при збереженні логу друку стажера: {e}")
        return None
