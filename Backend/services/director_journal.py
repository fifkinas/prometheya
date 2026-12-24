"""Reading the administrative action log back.

Every service in the panel writes `AdminActionLog` rows; this is the one place
that reads them. Both «Журнал» and the «Що змінилося» card on «Огляд» draw the
same rows under the same query key.

«Ж-7» (23.10.2026) adds a period: the owner asked to choose the first and the
last day the journal shows and to take that period away as a workbook. A period
is inclusive Kyiv days — `[from 00:00, to + 1 day 00:00)` in Europe/Kyiv, never
UTC days and never naive datetimes — and either end may be left open on screen.
The workbook itself is `services/journal_export.py`; it reads the same rows
through `rows_in_period`, so the file and the screen cannot disagree.

«И-5b» (24.10.2026) adds a reader: every read takes the person reading, and
`visible_to` is the one clause that keeps the «Доступи» lines — the plant's
shared credentials and who holds them — from anybody without MANAGE_ACCESSES.
The journal's own right, VIEW_ACTION_LOGS, is the shift lead's too, and
decision 8 keeps that map from him. The screen, the period, its count, its
first line and the workbook all apply it, so no total counts a line the list
does not show.

«Ж-15c» (24.12.2026) adds the stealth gate to the same clause: a reader below
it gets no line a hidden person wrote and none about one
(`core.stealth.journal_clauses`), and no answer carries the row's own id.
"""

import hashlib
import hmac
from datetime import date, timedelta

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from core import security
from core.errors import ValidationError
from core.permissions import Permission
from core.security import permissions_for
from core.stealth import journal_clauses
from core.timeutils import start_of_day_kyiv, to_kyiv
from database.models import (
    AdminActionLog,
    Worker,
)
from services.shared_accesses import JOURNAL_ACTION as ACCESS_ACTION

# The wording of `api/routers/changes.py`, the other period on the panel.
BAD_DAY = "Дата має бути у форматі РРРР-ММ-ДД: «{value}»."
BAD_PERIOD = "Початок періоду пізніше за кінець - виправте одну з дат."


def parse_day(value: str | None) -> date | None:
    """An ISO day from the query string, or None for an end left open (422 otherwise)."""
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(BAD_DAY.format(value=value)) from None


def check_period(first: date | None, last: date | None) -> None:
    """Refuse a period whose start is after its end."""
    if first and last and first > last:
        raise ValidationError(BAD_PERIOD)


def _in_period(first: date | None, last: date | None) -> list[ColumnElement[bool]]:
    """The WHERE of a period, on `ix_admin_action_logs_timestamp` alone (invariant 20).

    Aware Kyiv midnights on both ends, so a line written at 23:59 on the last
    day is in and one written at 00:00 the day after is out, whatever the
    server's or the session's timezone.
    """
    clauses: list[ColumnElement[bool]] = []
    if first is not None:
        clauses.append(AdminActionLog.timestamp >= start_of_day_kyiv(first))
    if last is not None:
        clauses.append(AdminActionLog.timestamp < start_of_day_kyiv(last + timedelta(days=1)))
    return clauses


async def visible_to(db: AsyncSession, reader: Worker | None) -> list[ColumnElement[bool]]:
    """What of the journal `reader` may read: the one WHERE every read here applies.

    - «Доступи» only with MANAGE_ACCESSES. Read off the reader's effective
      rights (`permissions_for`), so a right handed out in the dossier opens
      these lines exactly as a bundle row does. `action_type` is NOT NULL, so
      the inequality drops no other line.
    - Nothing by or about a hidden person below the stealth gate («Ж-15c»).

    `None` is a reader without the right and below the gate -- the safe answer,
    never «everything».
    """
    return [*_by_right(reader), *await journal_clauses(db, reader)]


def _by_right(reader: Worker | None) -> list[ColumnElement[bool]]:
    if reader is None or Permission.MANAGE_ACCESSES not in permissions_for(reader):
        return [AdminActionLog.action_type != ACCESS_ACTION]
    return []


# Its own label, so this key opens nothing else that is derived from the secret.
LINE_KEY_LABEL = b"prometheya:journal-line:v1"


def line_key(line_id: int) -> int:
    """What a line answers with for `id`: 48 bits that say nothing about its number.

    The row's own id is a sequence, so a list with lines left out would count
    them by its gaps («Ж-15c»). The same for every reader and every request: the
    page keys its rows by it. A JavaScript number holds 53 bits.
    """
    key = hmac.new(security.SECRET_KEY.encode("utf-8"), LINE_KEY_LABEL, hashlib.sha256).digest()
    digest = hmac.new(key, str(line_id).encode("ascii"), hashlib.sha256).digest()
    return int.from_bytes(digest[:6], "big")


def _row(log: AdminActionLog) -> dict:
    return {
        # Included so the audit list has a stable React key — it used to be
        # keyed by array index, and the list is ordered newest-first, so
        # every new entry shifted every key.
        "id": line_key(log.id),
        "admin": log.admin_name,
        "action": log.action_type,
        "desc": log.description,
        "time": to_kyiv(log.timestamp).strftime("%d.%m %H:%M") if log.timestamp else "-",
        # The same instant, machine-readable. «21.08 14:31» cannot be
        # searched by year and cannot be regrouped by day; the search box
        # the owner asked for needs both, and the screen keeps rendering
        # the short form above.
        "at": to_kyiv(log.timestamp).isoformat() if log.timestamp else None,
    }


async def get_action_logs(
    db: AsyncSession, limit: int = 500, *, reader: Worker | None
) -> list[dict]:
    """The administrative trail, newest first.

    500 rather than 50 on the owner's instruction (21.08.2026): fifty entries
    is one busy morning, so the journal answered «what happened today» and
    nothing older. The tabs and the search box are the client's — half a
    thousand rows filter in a browser faster than a round trip, and every
    keystroke would otherwise be a query against a table that only grows.
    """
    res = await db.execute(
        select(AdminActionLog)
        .where(*await visible_to(db, reader))
        .order_by(desc(AdminActionLog.timestamp))
        .limit(limit)
    )
    return [_row(log) for log in res.scalars().all()]


async def count_in_period(
    db: AsyncSession, first: date | None, last: date | None, *, reader: Worker | None
) -> int:
    """How many lines the period holds — the «з N» on screen and the workbook's cap."""
    return await _count(db, [*_in_period(first, last), *await visible_to(db, reader)])


async def _count(db: AsyncSession, where: list[ColumnElement[bool]]) -> int:
    query = select(func.count()).select_from(AdminActionLog).where(*where)
    return (await db.execute(query)).scalar_one()


async def rows_in_period(
    db: AsyncSession,
    first: date | None,
    last: date | None,
    limit: int | None = None,
    *,
    reader: Worker | None,
) -> list[AdminActionLog]:
    """The period's lines, newest first.

    `id` breaks a tie on the stamp: every line one transaction writes carries
    the same `now()`, and the screen and the workbook must list them in the
    same order. Unbounded only for the workbook, which counts first.
    """
    return await _rows(db, [*_in_period(first, last), *await visible_to(db, reader)], limit)


async def _rows(
    db: AsyncSession, where: list[ColumnElement[bool]], limit: int | None
) -> list[AdminActionLog]:
    query = (
        select(AdminActionLog)
        .where(*where)
        .order_by(desc(AdminActionLog.timestamp), desc(AdminActionLog.id))
    )
    if limit is not None:
        query = query.limit(limit)
    return list((await db.execute(query)).scalars().all())


async def get_action_logs_for_period(
    db: AsyncSession,
    first: date | None,
    last: date | None,
    limit: int = 500,
    *,
    reader: Worker | None,
) -> dict:
    """«Ж-7»: the newest `limit` lines of a period, how many it holds, and the first line ever.

    `total` lets the tab say «показано 500 з 1 240»; `first_at` is the day
    «Весь час» fills into «від», which the tab cannot know from a page of the
    newest rows. That day is the journal's, whoever is hidden: a date says
    nothing about a person.
    """
    where = [*_in_period(first, last), *await visible_to(db, reader)]
    rows = await _rows(db, where, limit)
    total = await _count(db, where)
    first_stamp = (
        await db.execute(select(func.min(AdminActionLog.timestamp)).where(*_by_right(reader)))
    ).scalar_one()
    return {
        "data": [_row(log) for log in rows],
        "total": total,
        "first_at": to_kyiv(first_stamp).isoformat() if first_stamp else None,
    }
