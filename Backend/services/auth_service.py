import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, or_, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.role_registry import password_2fa_roles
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


# process_registration lived here: the phone-side «Новий співробітник» form,
# with a smart merge onto a foreman's contactless draft row. Both are gone.
#
# The form was the one caller that spent a QR code without signing anyone in,
# and it was the half of the QR screen that broke: a phone with a live cookie
# unlocked the tablet through /auth/check on arrival, burning the code, and the
# registration button next to it then answered «QR-код недійсний». Registration
# now happens where the payroll number is assigned — admin_service
# .create_worker_manually, behind REGISTER_WORKERS.
#
# The merge went with it. A person a foreman entered without a phone number has
# no way to be recognised at the QR door, so give them one: fill the number in
# from «Штат» (RosterPanel edits it). That is one field for the foreman instead
# of a name-matching heuristic that could be aimed at somebody else's account.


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
