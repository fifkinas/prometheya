"""«Ж-14» (P-239, 18.12.2026): the journal of acts with people, across people, by period.

The owner (18.12.2026) asked that the HR manager read who added a person, who
changed a card and who moved somebody to another post. Every one of those acts
already writes a line into `worker_journal`, keyed by the person; until now
the only read was one person's card (`GET /admin/worker/{id}/journal`). This
module is the other read, `GET /admin/people-journal`: the lines of every
person over a period, newest first, a page of 200 at a time.

- **Which kinds** a reader receives is `worker_journal.journal_reach`'s answer
  and nobody else's: the same function filters the card's tab, so the two
  screens cannot disagree about a line. `kind` narrows inside that answer; a
  kind outside it is refused in words rather than answered empty.
- **The period** is inclusive Kyiv days, `[from 00:00, to + 1 day 00:00)` in
  Europe/Kyiv (invariant 2), the last 30 days when neither end is given and
  never longer than 366 days, so a read is bounded by its period and its page
  (invariant 20).
- **The person** is joined with `outerjoin` (invariant 3): a line about a card
  deleted since keeps its words with `worker_id` NULL, and an archived
  person's line names them as the card does.
- **Whose lines** («Ж-15» D1) is `worker_journal.JournalSubjects`'s answer, the
  card's tab asks the same: a hidden person's lines are filtered in SQL for a
  reader who does not see hidden people (so the page and the cursor count
  only shown lines), and a contact value the reader may not read on the card
  is «приховано». So is a hidden actor's name («Ж-15» D6), and the actor
  filter never finds such a line for that reader.
- **The order** is `created_at` then `id`, both descending: one transaction
  stamps its lines with one `now()`, and the cursor is that pair, so a page
  boundary inside such a group neither repeats nor skips a line.
- **The WHERE** follows the indexes: `worker_id` then `created_at` when one
  person is asked for (`ix_worker_journal_worker_created`), `created_at` alone
  otherwise (`ix_worker_journal_created`, a7c4e2f9d318).

Not in it, by the design: photographs (never written here) and attendance
changes (their own history, merged into the card's tab only).
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from core.errors import ForbiddenError, ValidationError
from core.permissions import PERMISSION_LABELS, Permission
from core.stealth import stealth_mask
from core.timeutils import start_of_day_kyiv, to_kyiv, today_kyiv
from database.models import Worker, WorkerJournalEntry
from services.director_journal import check_period, parse_day
from services.worker_journal import (
    ACCESS_ACTION_TYPES,
    JOURNAL_ACTION_TYPES,
    SENSITIVE_ACTION_TYPES,
    JournalReach,
    JournalSubjects,
)

PAGE = 200
DEFAULT_DAYS = 30
MAX_DAYS = 366

PERIOD_TOO_LONG = f"Журнал показує не більше ніж {MAX_DAYS} днів за раз - оберіть коротший період."
UNKNOWN_KIND = "Невідомий вид запису: «{kind}». Оберіть один із видів над списком."
BAD_CURSOR = "Не вдалося продовжити список з цього місця - оновіть сторінку."
KIND_CLOSED = "Записи «{kind}» відкриває право «{right}»."

# The chip a kind is shown under on «Люди › Журнал», for the refusal above.
KIND_LABELS = {
    "registration": "Додано",
    "profile": "Дані",
    "post": "Посада",
    "archive": "Архів",
    "payout": "Виплати",
    "access": "Доступи",
    "other": "Інше",
    "rights": "Права",
}


def period(first_raw: str | None, last_raw: str | None) -> tuple[date, date]:
    """The inclusive Kyiv days asked for, with the defaults and the bound applied."""
    first = parse_day(first_raw)
    last = parse_day(last_raw)
    if last is None:
        last = today_kyiv() if first is None else max(first, today_kyiv())
    if first is None:
        first = last - timedelta(days=DEFAULT_DAYS - 1)
    check_period(first, last)
    if (last - first).days + 1 > MAX_DAYS:
        raise ValidationError(PERIOD_TOO_LONG)
    return first, last


def _missing_right(kind: str) -> Permission:
    """The right that would open a kind `journal_reach` withheld."""
    if kind in SENSITIVE_ACTION_TYPES:
        return Permission.EXPORT_SALARY
    if kind in ACCESS_ACTION_TYPES:
        return Permission.MANAGE_ACCESSES
    return Permission.VIEW_ACTION_LOGS


def check_kind(kind: str | None, reach: JournalReach) -> None:
    """A kind the reader may ask for: known, and inside the reader's reach."""
    if kind is None:
        return
    if kind not in JOURNAL_ACTION_TYPES:
        raise ValidationError(UNKNOWN_KIND.format(kind=kind))
    if not reach.admits(kind):
        raise ForbiddenError(
            KIND_CLOSED.format(
                kind=KIND_LABELS.get(kind, kind),
                right=PERMISSION_LABELS[_missing_right(kind)],
            )
        )


# Whole microseconds from the epoch, in integers: a float of seconds loses the
# last microsecond, and the cursor must name the very stamp it stopped at.
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
ONE_MICROSECOND = timedelta(microseconds=1)


def _encode(stamp: datetime, row_id: int) -> str:
    return f"{(stamp - EPOCH) // ONE_MICROSECOND}.{row_id}"


def _decode(cursor: str) -> tuple[datetime, int]:
    try:
        micros_raw, id_raw = cursor.split(".", 1)
        stamp = EPOCH + timedelta(microseconds=int(micros_raw))
        row_id = int(id_raw)
    except (ValueError, OverflowError):
        raise ValidationError(BAD_CURSOR) from None
    return stamp, row_id


def _after(cursor: str) -> ColumnElement[bool]:
    """The lines older than the last one the previous page showed."""
    stamp, row_id = _decode(cursor)
    return or_(
        WorkerJournalEntry.created_at < stamp,
        and_(WorkerJournalEntry.created_at == stamp, WorkerJournalEntry.id < row_id),
    )


async def read(
    db: AsyncSession,
    reach: JournalReach,
    *,
    subjects: JournalSubjects,
    first: date,
    last: date,
    kind: str | None = None,
    worker_id: int | None = None,
    actor: str | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """One page of the period's lines the reader may see, newest first."""
    check_kind(kind, reach)
    where: list[ColumnElement[bool]] = []
    if worker_id is not None:
        where.append(WorkerJournalEntry.worker_id == worker_id)
    where += [
        WorkerJournalEntry.created_at >= start_of_day_kyiv(first),
        WorkerJournalEntry.created_at < start_of_day_kyiv(last + timedelta(days=1)),
    ]
    if cursor:
        where.append(_after(cursor))
    where.append(reach.clause())
    hidden = subjects.clause()
    if hidden is not None:
        where.append(hidden)
    if kind is not None:
        where.append(WorkerJournalEntry.action_type == kind)
    name = (actor or "").strip()
    if name:
        where.append(WorkerJournalEntry.actor_name.icontains(name, autoescape=True))
        # «Ж-15» D6: a search never finds a hidden actor's line for a reader
        # who reads that actor as «приховано»: not the rows, not the cursor.
        shown = subjects.actor_unmasked(WorkerJournalEntry.actor_name)
        if shown is not None:
            where.append(shown)

    rows = (
        await db.execute(
            select(WorkerJournalEntry, Worker, subjects.actor_hidden(WorkerJournalEntry.actor_name))
            .outerjoin(Worker, Worker.id == WorkerJournalEntry.worker_id)
            .where(*where)
            .order_by(WorkerJournalEntry.created_at.desc(), WorkerJournalEntry.id.desc())
            .limit(PAGE + 1)
        )
    ).all()
    page = rows[:PAGE]
    mask = await stealth_mask(db, subjects.reader)
    following = None
    if len(rows) > PAGE:
        last_line = page[-1][0]
        following = _encode(last_line.created_at, last_line.id)
    return {
        "data": [
            {
                "id": entry.id,
                "at": to_kyiv(entry.created_at).isoformat(),
                "kind": entry.action_type,
                "actor": subjects.actor(entry.actor_name, actor_hidden),
                "worker_id": entry.worker_id,
                "worker_name": person.full_name if person is not None else None,
                "worker_archived": person is not None and person.archived_at is not None,
                "details": mask.scrub(subjects.details(entry.details, person)),
            }
            for entry, person, actor_hidden in page
        ],
        "next": following,
        "from": first.isoformat(),
        "to": last.isoformat(),
        # The chips the screen draws: the known kinds this reader receives.
        "kinds": [code for code in JOURNAL_ACTION_TYPES if code in reach.kinds],
    }
