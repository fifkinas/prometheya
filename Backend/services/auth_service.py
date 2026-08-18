import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.role_registry import password_2fa_roles
from core.schemas import WorkerRegistration
from database.models import PrintLog, Worker
from services.ws_manager import manager

# A child of "prometheya": a bare name propagates to the handler-less root
# and every INFO line silently vanishes from app.log.
logger = logging.getLogger("prometheya.auth_service")

# Postgres advisory lock key. The value is arbitrary; what matters is that it is
# the same in every process: the backend runs several workers, so a Python-level
# lock would achieve nothing.
_WORKER_CODE_LOCK_KEY = 0x70726F6D  # "prom"


# 🔥 Asynchronous code generation (moved here for isolation and speed)
async def get_next_worker_code_async(db: AsyncSession) -> str:
    # Finding a free number and inserting the row have to be indivisible.
    # Without this, two simultaneous registrations read the same table state, got the
    # same code, and the second died on the unique index -- the person saw a
    # "database error" for no visible reason.
    # The lock is held to the end of the transaction and released on commit/rollback.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": _WORKER_CODE_LOCK_KEY},
    )

    stmt = select(Worker.unique_code)
    result = await db.execute(stmt)
    existing_codes = [int(c) for c in result.scalars().all() if c and c.isdigit()]

    next_code = 1
    for code in sorted(existing_codes):
        if code == next_code:
            next_code += 1
        elif code > next_code:
            break
    return f"{next_code:03d}"


# 🔥 Counting today's print statistics (asynchronously)
async def get_today_prints(db: AsyncSession, worker_id: int) -> dict:
    today_start = datetime.now(ZoneInfo("Europe/Kyiv")).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    stmt = (
        select(PrintLog.role, func.sum(PrintLog.amount))
        .where(PrintLog.worker_id == worker_id, PrintLog.timestamp >= today_start)
        .group_by(PrintLog.role)
    )

    result = await db.execute(stmt)
    # Filter out empty roles (just in case)
    return {role: (amount or 0) for role, amount in result.all() if role}


async def process_registration(data: WorkerRegistration, db: AsyncSession) -> Worker:
    # The one writer that used to take `specialization` as free text, while
    # every dashboard path goes through this check. specialization ==
    # 'shift_supervisor' is treated as management elsewhere (director_service),
    # so self-registering with "role": "shift_supervisor" planted exactly the
    # privilege ladder MANAGEMENT_SPECIALIZATIONS exists to prevent.
    #
    # Imported here, not at module scope: admin_service imports this module for
    # the code generator, so a top-level import would be a cycle.
    from services.admin_service import _assert_assignable_specialization

    await _assert_assignable_specialization(db, data.role)

    # 1. Check whether this phone or email already belongs to a DIFFERENT person
    stmt_conflict = select(Worker).where(
        or_(Worker.email == data.email, Worker.phone == data.phone)
    )
    res_conflict = await db.execute(stmt_conflict)

    if res_conflict.scalar_one_or_none():
        raise HTTPException(
            status_code=400, detail="Співробітник з такою поштою або телефоном вже існує"
        )

    # 2. SMART MERGE: look for an exact case-insensitive match on full name
    stmt_existing = select(Worker).where(
        func.lower(Worker.full_name) == data.full_name.strip().lower()
    )
    res_existing = await db.execute(stmt_existing)
    existing_worker = res_existing.scalar_one_or_none()

    try:
        if existing_worker:
            # The merge is for shop-floor workers a foreman typed into the
            # dashboard, and ONLY for them. It used to key on the name alone,
            # so registering under a manager's name took over their account:
            # password_hash and tg_chat_id survive the merge, the router then
            # minted a cookie for that row, and the rewritten unique_code
            # broke the real person's session and changed their payroll
            # number. Contacts are optional by design when a foreman creates
            # a worker, so every promoted account was a standing target.
            if existing_worker.system_role != "worker":
                raise HTTPException(
                    status_code=400, detail="Співробітник з таким ім'ям вже має обліковий запис."
                )

            # If the person exists (added by a foreman) but has no contacts -> UPDATE (merge)
            if not existing_worker.phone and not existing_worker.email:
                existing_worker.phone = data.phone
                existing_worker.email = data.email
                existing_worker.specialization = data.role
                existing_worker.unique_code = await get_next_worker_code_async(db)
                existing_worker.pin_code = None  # No passwords for shop-floor workers

                await db.commit()
                await db.refresh(existing_worker)

                if data.session_id:
                    today_prints = await get_today_prints(db, existing_worker.id)
                    # The row is already saved, so a delivery failure to the tablet does not
                    # undo the registration -- it only leaves the tablet on the QR screen.
                    if not await manager.send_auth_success(
                        data.session_id,
                        existing_worker.unique_code,
                        existing_worker.full_name,
                        today_prints,
                    ):
                        logger.warning(
                            "Планшет не отримав auth_success для %s", existing_worker.unique_code
                        )

                return existing_worker
            else:
                # Contacts already present -> either a namesake or someone already registered
                raise HTTPException(
                    status_code=400, detail="Співробітник з таким ім'ям вже має обліковий запис."
                )

        # 3. No such full name -> CREATE A NEW ONE
        new_code = await get_next_worker_code_async(db)
        new_worker = Worker(
            full_name=data.full_name.strip(),
            email=data.email,
            phone=data.phone,
            unique_code=new_code,
            specialization=data.role,
            system_role="worker",
            pin_code=None,  # No passwords
        )
        db.add(new_worker)
        await db.commit()
        await db.refresh(new_worker)

        if data.session_id:
            today_prints = await get_today_prints(db, new_worker.id)
            if not await manager.send_auth_success(
                data.session_id, new_worker.unique_code, new_worker.full_name, today_prints
            ):
                logger.warning("Планшет не отримав auth_success для %s", new_worker.unique_code)

        return new_worker

    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Помилка БД: порушення унікальності")


async def process_login(
    contact_info: str, db: AsyncSession, session_id: str | None = None
) -> Worker:
    stmt = select(Worker).where(or_(Worker.phone == contact_info, Worker.email == contact_info))
    result = await db.execute(stmt)
    worker = result.scalar_one_or_none()

    if not worker:
        raise HTTPException(status_code=404, detail="Користувача не знайдено")

    # A QR scan plus a phone number is the WORKER credential, and the router
    # mints the cookie with session_expire_minutes(worker.system_role) — so
    # typing the director's phone number here handed out a full director
    # session, for 30 days, with no password and no second factor. Management
    # phone numbers are not secret (they are in the workers export, and the
    # leaderboard is public), get_current_user exempts long-session roles from
    # the LAN check, and token_version never changes — so nothing revoked it.
    # Management has its own door and must use it.
    if worker.system_role in password_2fa_roles():
        raise HTTPException(
            status_code=403,
            detail="Для цього облікового запису вхід через QR недоступний. "
            "Скористайтеся кнопкою «Вхід для керівництва».",
        )

    if session_id:
        today_prints = await get_today_prints(db, worker.id)
        # This used to catch any exception and hand the error text to the client in
        # detail -- leaking internal details outward.
        if not await manager.send_auth_success(
            session_id, worker.unique_code, worker.full_name, today_prints
        ):
            raise HTTPException(
                status_code=409,
                detail="Планшет не відповідає або QR-код застарів. Оновіть код на планшеті.",
            )

    return worker
