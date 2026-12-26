"""The table PIN («З-5b», 11.09.2026): setting it, and checking it at a station.

A station PC is signed in as nobody -- it holds the kiosk cookie and nothing
else -- so a person who wants to take a table without a phone types two things
there: the payroll number and 4-6 digits. This module keeps both halves:
setting the digits (the person's own «Мій профіль», or whoever holds
`register_workers` from the dossier) and checking them at
POST /auth/station-login.

Four rules the routes lean on:

- **One refusal for every failure.** An unknown number, a person with no PIN, a
  wrong PIN and an archived person all hear LOGIN_REFUSED, and every one of
  them costs one bcrypt check first: a refusal that came back faster for an
  unknown number would say which numbers exist.
- **The digits live only in the hash.** Not in the journal, not in a log line,
  not in an answer. A journal line says that a PIN was set, by whom, for whom.
- **A PIN never mints a password-and-Telegram session.** Four digits typed at a
  shared table are not a second factor, so a person whose post signs in with a
  password and Telegram (seniors included) is bound to the table and given no
  cookie. See `may_hold_station_cookie`.
- **bcrypt runs off the event loop.** One check is about a quarter of a second,
  and a station login is the one route where somebody may be trying ten in a
  row; `asyncio.to_thread` keeps the rest of the plant answering meanwhile.
"""

import asyncio
import re
from datetime import timedelta
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.passwords import burn_verification_time, hash_secret, looks_like_bcrypt, verify_secret
from core.role_registry import password_2fa_roles
from core.sessions import open_session
from core.stealth import is_unknown_to
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Worker, WorkerSession
from services import worker_journal
from services.removed_numbers import resolve_typed_number

# The plan's refusal, word for word. It names both places a PIN is set, which
# is the repair for every one of the four failures it stands for.
LOGIN_REFUSED = (
    "Номер або пароль невірні. Пароль для столу задається у «Мій профіль» або у відділі кадрів."
)
PIN_RULE = "Пароль для столу - від 4 до 6 цифр."
NOT_FOUND = "Співробітника не знайдено"

# ASCII digits only: `\d` would also accept Arabic-Indic and full-width digits,
# which no station keyboard types and bcrypt would hash as different bytes.
_PIN_RE = re.compile(r"[0-9]{4,6}")

# «a 12-hour cookie» (plan, «З-5b»). The same length as a QR login's, spelled
# out rather than borrowed from ACCESS_TOKEN_EXPIRE_MINUTES: a plant that
# lengthens the QR session must not lengthen a PIN's with it.
STATION_SESSION_LIFETIME = timedelta(hours=12)

# The label the person reads in «Пристрої». worker_sessions.device_label is 80
# wide and a workplace code at most 16, so it always fits.
STATION_SESSION_LABEL = "Стіл {code}"

# The plant-wide journal's type for credential changes, shared with the
# password reset (services/admin_roles.py).
JOURNAL_ACTION = "Паролі"

# A payroll number is short. Anything longer is not one, and is not worth a
# query -- it still costs the bcrypt check, like every other refusal.
NUMBER_MAX = 32


def _clean_pin(pin: str | None) -> str:
    text = (pin or "").strip()
    if not _PIN_RE.fullmatch(text):
        raise HTTPException(status_code=422, detail=PIN_RULE)
    return text


def pin_state(worker: Worker) -> dict[str, Any]:
    """What a screen may know about somebody's PIN: whether, and since when."""
    set_at = worker.station_pin_set_at
    return {
        "is_set": worker.station_pin_hash is not None,
        "set_at": set_at.isoformat() if set_at is not None else None,
    }


def _journal(db: AsyncSession, actor: Worker, target: Worker, verb: str) -> None:
    """One line in each journal. `verb` is «set», «changed» or «cleared»."""
    if actor.id == target.id:
        sentence = {
            "set": "Задав собі пароль для входу за столом",
            "changed": "Змінив свій пароль для входу за столом",
            "cleared": "Прибрав свій пароль для входу за столом",
        }[verb]
    else:
        subject = f"{target.full_name} (№{target.unique_code})"
        sentence = {
            "set": f"Задав пароль для входу за столом: {subject}",
            "changed": f"Змінив пароль для входу за столом: {subject}",
            "cleared": f"Прибрав пароль для входу за столом: {subject}",
        }[verb]
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=sentence,
            subject_worker_id=target.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=target.id,
        actor_name=actor.full_name,
        # «Ж-15» D1c: a sign-in secret is a «Права» line, as the plan names it;
        # rows written as «other» before 19.12.2026 stay where they are.
        action_type="rights",
        details=sentence,
    )


async def set_pin(
    db: AsyncSession, target: Worker, pin: str | None, actor: Worker
) -> dict[str, Any]:
    """Set `target`'s PIN to `pin`, or clear it when `pin` is None.

    The caller has decided who may: the person's own session for their own
    PIN, the rank ladder for the dossier. Clearing a PIN that is not there
    writes nothing and says so by returning the same state.
    """
    had_pin = target.station_pin_hash is not None
    if pin is None:
        if not had_pin:
            return pin_state(target)
        target.station_pin_hash = None
        target.station_pin_set_at = None
        _journal(db, actor, target, "cleared")
    else:
        digits = _clean_pin(pin)
        target.station_pin_hash = await asyncio.to_thread(hash_secret, digits)
        target.station_pin_set_at = now_kyiv()
        _journal(db, actor, target, "changed" if had_pin else "set")
    await db.commit()
    return pin_state(target)


async def authenticate(db: AsyncSession, payroll_number: str, pin: str) -> Worker:
    """The person these two strings name, or LOGIN_REFUSED -- the same for every miss.

    A malformed PIN is not refused with PIN_RULE here: that would be a second
    answer, and the only thing it could tell a stranger is the shape of what
    they are guessing, which the profile already says. It is checked like any
    other and fails like any other.
    """
    number = (payroll_number or "").strip()
    worker: Worker | None = None
    if number and len(number) <= NUMBER_MAX:
        # A merged duplicate's number names the card that stayed («ДЛ-1b»).
        worker = await resolve_typed_number(db, number)

    stored = worker.station_pin_hash if worker is not None else None
    candidate = pin or ""
    # A value that is not bcrypt cannot be checked, and it is the one shape a
    # hand-edited row could hold; the migration clears those, this does not
    # trust it either.
    #
    # An empty PIN takes this path too (review of 11.09.2026). verify_secret
    # answers an empty string at once, without bcrypt, so an empty PIN sent
    # against a real hash came back a quarter-second sooner than against an
    # unknown number and told a caller which numbers carry a PIN. Burning it
    # as "0000" against the dummy hash, never against the person's own, keeps
    # the price at one check without letting an empty field match a real
    # «0000».
    if worker is None or not looks_like_bcrypt(stored) or not candidate:
        await asyncio.to_thread(burn_verification_time, candidate or "0000")
        raise HTTPException(status_code=401, detail=LOGIN_REFUSED)

    matches = await asyncio.to_thread(verify_secret, candidate, stored)
    # Archived is checked after the hash, not before: the stopwatch must read
    # the same for somebody who left as for somebody who typed a wrong digit.
    if not matches or worker.archived_at is not None:
        raise HTTPException(status_code=401, detail=LOGIN_REFUSED)
    return worker


def may_hold_station_cookie(worker: Worker) -> bool:
    """Whether a PIN at a table may sign this person in, not only seat them.

    The live bundle list, as get_current_user reads it: everyone whose post
    signs in with a password and Telegram is out, because a session minted by
    four digits would be that login without either.
    """
    return worker.system_role not in password_2fa_roles()


async def open_station_session(
    db: AsyncSession, worker: Worker, request: Request, workplace_code: str
) -> str:
    """The `worker_sessions` row a PIN or a badge opens, labelled with its table.

    `open_session` names a device from its user agent, and every station is the
    same Chromium on the same Linux: «Chrome на Linux» five times in a list
    tells nobody which table. The table's code does. No commit -- the caller
    commits with the cookie it is about to mint.
    """
    # «СК-24»: a PIN or a badge typed at a kiosk behind the STATION gate is a
    # presence proof at that very table, so the row is born proved there.
    jti = await open_session(
        db,
        worker,
        request,
        STATION_SESSION_LIFETIME,
        proved=True,
        proved_station_code=workplace_code,
    )
    row = (await db.execute(select(WorkerSession).where(WorkerSession.jti == jti))).scalar_one()
    row.device_label = STATION_SESSION_LABEL.format(code=workplace_code)
    # «Т-1»: the table, as data rather than inside a label -- the pay reads
    # refuse a session that carries one, and the badge opens the same kind.
    row.station_code = workplace_code
    return jti


async def load_target(db: AsyncSession, worker_id: int, viewer: Worker) -> Worker:
    """The person of the table PIN's and the badge's cards; a hidden one is nobody below the gate."""
    worker = await db.get(Worker, worker_id)
    if worker is None or is_unknown_to(viewer, worker):
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return worker
