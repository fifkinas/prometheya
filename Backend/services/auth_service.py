import logging
import re
import secrets
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, or_, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.redis_client import redis_client
from core.role_registry import password_2fa_roles
from core.security import payroll_number
from database.models import PrintLog, Worker
from services.ws_manager import manager

# A child of "prometheya": a bare name propagates to the handler-less root
# and every INFO line silently vanishes from app.log.
logger = logging.getLogger("prometheya.auth_service")

# Postgres advisory lock key. The value is arbitrary; what matters is that it is
# the same in every process: the backend runs several workers, so a Python-level
# lock would achieve nothing.
_WORKER_CODE_LOCK_KEY = 0x70726F6D  # "prom"


# One door instead of three.
#
# The plant used to ask the person to know which of them they were: a QR code
# for a worker, a separate «Вхід для керівництва» button for management, and a
# plaque telling anybody else to go and find a foreman. The owner, 21.08.2026:
# one field, and the system works out the rest.
#
# What it must NOT work out loud. A payroll number is 001, 002, 003 — walk it
# and you have a directory of the plant, which is why `process_auth_request`
# and the bot answer «no such number» and «not a management account» with one
# sentence. Phone numbers do not run in sequence, so telling a manager's phone
# from a stranger's is not the same gift; a worker's is, because the answer
# would confirm the person exists and hand over their payroll number. So
# `worker` and `unknown` leave here as one outcome with identical fields.
IdentifyOutcome = Literal["management", "promoted", "worker", "unknown"]

# The number the door needs, held server-side and handed out as an opaque
# string. The login screen learns a phone number belongs to a manager; it must
# not learn which manager, and a payroll number in the browser is exactly that.
LOGIN_TICKET_PREFIX = "login:ticket:"
# The same idea for the bot: a deep link carries this instead of «/start 007».
TG_LINK_PREFIX = "tg:link:"
TICKET_TTL_SECONDS = 600


def normalise_contact(contact: str) -> str:
    """What the person typed, in the shape the column holds.

    A phone keyboard adds spaces, brackets and dashes, and half the plant
    writes 067… where the database holds +38067…. Both doors run it, so a
    contact that identifies as a worker is the same contact /auth/login then
    finds — otherwise the unified screen would send somebody to a 404 it had
    just told them was an account.
    """
    trimmed = contact.strip()
    if "@" in trimmed:
        return trimmed
    digits = re.sub(r"[^\d+]", "", trimmed)
    if digits.startswith("+"):
        return digits
    if digits.startswith("380"):
        return f"+{digits}"
    if digits.startswith("0") and len(digits) == 10:
        return f"+38{digits}"
    return trimmed


def contact_variants(contact: str) -> list[str]:
    """Every shape the column may hold for the one thing a person typed.

    Normalising the input is only half the job, because the column is not
    normalised either: registration has written down whatever the foreman
    typed since the plant opened, so `0502248506`, `+380502248506` and
    `380502248506` are all real rows. Matching a single shape would lose the
    others, and the worker whose row is the local form would meet a 404 on the
    screen that had just told them they were an account.
    """
    trimmed = contact.strip()
    if "@" in trimmed:
        return [trimmed]
    normalised = normalise_contact(trimmed)
    shapes = [trimmed, normalised]
    if normalised.startswith("+38") and len(normalised) == 13:
        shapes.append(normalised[1:])  # 380XXXXXXXXX
        shapes.append(normalised[3:])  # 0XXXXXXXXX
    return list(dict.fromkeys(shape for shape in shapes if shape))


async def _find_by_contact(contact: str, db: AsyncSession) -> Worker | None:
    shapes = contact_variants(contact)
    res = await db.execute(
        select(Worker)
        .where(or_(Worker.phone.in_(shapes), Worker.email.in_(shapes)))
        .order_by(Worker.id)
    )
    # Not `scalar_one_or_none`: the same person can hold two rows written in
    # two shapes, and a login screen that answers 500 to that is worse than one
    # that picks the older row.
    return res.scalars().first()


async def identify_contact(contact: str, db: AsyncSession) -> tuple[IdentifyOutcome, Worker | None]:
    """Which of the four doors this phone number or email opens.

    `promoted` is the one the plant kept tripping over: somebody was moved into
    a role that signs in with a password, on a day when nobody told them, and
    every screen they knew answered «спробуйте ще раз». It is a distinct
    outcome so the answer can be «вас підвищено», which is a thing a person can
    act on.
    """
    worker = await _find_by_contact(contact, db)
    if worker is None:
        return "unknown", None
    # Archived is `unknown` here for the same reason `worker` is: this outcome
    # decides whether the screen offers the Telegram bot link, and that link
    # binds a chat to an account and greets it by name and payroll number.
    # Somebody who has left the plant must not be reachable through it, and the
    # answer must not differ from a stranger's — see the note on IdentifyOutcome.
    if worker.archived_at is not None:
        return "unknown", None
    if worker.system_role not in password_2fa_roles():
        return "worker", worker
    if not worker.password_hash and not worker.pin_code:
        return "promoted", worker
    return "management", worker


async def issue_login_ticket(worker: Worker) -> str:
    """A ten-minute stand-in for a payroll number, for /foreman/request-auth.

    Deliberately NOT single-use. A password typed wrong is the ordinary case,
    and burning the ticket on the first attempt would send the person back to
    re-enter their phone number for every typo. Nothing is protected by that:
    the ticket alone opens no door — the password and the Telegram confirmation
    behind it are untouched, and `auth_request` is rate limited either way.
    """
    ticket = secrets.token_urlsafe(24)
    await redis_client.setex(
        f"{LOGIN_TICKET_PREFIX}{ticket}", TICKET_TTL_SECONDS, payroll_number(worker)
    )
    return ticket


async def resolve_login_ticket(ticket: str) -> str | None:
    value = await redis_client.get(f"{LOGIN_TICKET_PREFIX}{ticket}")
    if value is None:
        return None
    return value.decode() if isinstance(value, bytes) else str(value)


async def issue_telegram_ticket(worker: Worker) -> str:
    """The payload of a `t.me/…?start=lnk_…` link. Single-use, unlike the above.

    Redeeming it either binds a chat to an account or pre-fills a payroll
    number, and neither should be repeatable from a link that lives in somebody
    else's browser history.
    """
    ticket = secrets.token_urlsafe(24)
    await redis_client.setex(f"{TG_LINK_PREFIX}{ticket}", TICKET_TTL_SECONDS, str(worker.id))
    return ticket


async def resolve_telegram_ticket(ticket: str) -> int | None:
    """Spend the ticket and return whose it was. A miss is not an error.

    The bot falls back to asking for a payroll number, which is also what an
    expired link does — and what a link minted for a contact belonging to
    nobody does, because the login screen mints one either way rather than
    letting the presence of a button answer «that person exists».
    """
    key = f"{TG_LINK_PREFIX}{ticket}"
    value = await redis_client.get(key)
    if value is None:
        return None
    await redis_client.delete(key)
    raw = value.decode() if isinstance(value, bytes) else str(value)
    return int(raw) if raw.isdigit() else None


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
    worker = await _find_by_contact(contact_info, db)

    if not worker:
        raise HTTPException(status_code=404, detail="Користувача не знайдено")

    # An archived account gets the answer a stranger gets, and the sameness is
    # the point: /auth/identify already refuses to tell a worker apart from a
    # stranger so the login form cannot be asked «does this person work here»,
    # and «цей номер був, але він в архіві» would answer exactly that question
    # about everybody who has ever left. Somebody archived by mistake goes to
    # the HR manager, who has «Повернути з архіву» on the same screen that put
    # them there.
    if worker.archived_at is not None:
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
        # The button this used to name is gone: there is one login screen now,
        # and it asks for a password by itself when the contact belongs to a
        # management account. Reaching this line means something bypassed
        # /auth/identify, so the sentence has to stand on its own.
        raise HTTPException(
            status_code=403,
            detail="Для облікового запису керівництва вхід через QR недоступний. "
            "Введіть номер телефону на сторінці входу — система запитає пароль.",
        )

    if session_id:
        today_prints = await get_today_prints(db, worker.id)
        # This used to catch any exception and hand the error text to the client in
        # detail -- leaking internal details outward.
        if not await manager.send_auth_success(
            session_id, payroll_number(worker), worker.full_name, today_prints
        ):
            raise HTTPException(
                status_code=409,
                detail="Планшет не відповідає або QR-код застарів. Оновіть код на планшеті.",
            )

    return worker
