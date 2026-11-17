"""«Оформлення» by date: the one writer and the one reader («Ж-9», P-138 D3, P-154 B1).

`workers.employment_kind` / `_since` hold today's value — what every screen
reads. What a person held on a PAST day lives in `worker_employment_kinds`,
the shape of `worker_pay_rates` and its rule: the greatest `valid_from` not
after the day; the earliest row when the day precedes them all; «не вказано»
for a person with no row.

The table is the office's CURRENT statement of which kind held on each day
(P-154 B1); the trail is `worker_journal`, never edited and never deleted,
where every act of the card writes its sentence with the old and the new
value. Two row sets that resolve alike on every day are the same statement,
so the writer has exactly two moves and nothing else:

- `record` — upsert a row for a date (`INSERT … ON CONFLICT`, invariant 8): a
  second write on one date replaces the first, the same-day rule of the
  migration's fill;
- `refile` — re-file the rows of the current run (a date range of one person)
  to another kind.

No row is deleted and no row's date is edited. `admin_people` composes the
card's three acts — a change from a date, «Діє з» moved, the last change
cancelled — out of these two moves, in the transaction that writes the column
and the journal line; the migration's fill replays the journal by the same
rules, so the lines still rebuild the rows.

`kinds_on` is the only answer to «яке оформлення було того дня»: one query
for all rows of those people, resolved in memory, with the next change after
each day for the files' «Примітка». `previous_runs` / `card_block` answer the
card's «до того …» line from the same rows.

Nothing else reads or writes the table (`tests/test_employment_history.py`
holds it), and today's card is never asked about a past day.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Worker, WorkerEmploymentKind

# The earliest row's date when nothing in the base dated it (the migration's
# fill, D2). Never shown: no change can be dated before it.
SINCE_BEFORE_RECORDS = date(1970, 1, 1)


@dataclass(frozen=True)
class Entry:
    """One row of a person's history."""

    valid_from: date
    kind: str | None


@dataclass(frozen=True)
class KindOnDay:
    """The kind that held on a day, and the next change after it.

    `next_change` is the first later row whose kind differs (a row repeating
    the kind is skipped); None when the kind still holds today.
    """

    kind: str | None
    next_change: Entry | None


NO_RECORD = KindOnDay(kind=None, next_change=None)


async def record(
    db: AsyncSession,
    worker: Worker,
    kind: str | None,
    valid_from: date,
    actor: Worker | None,
) -> None:
    """The kind from `valid_from` on. No commit: the caller owns the transaction."""
    stmt = pg_insert(WorkerEmploymentKind).values(
        worker_id=worker.id,
        kind=kind,
        valid_from=valid_from,
        set_by_id=actor.id if actor is not None else None,
        set_by_name=actor.full_name if actor is not None else None,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_worker_employment_kinds_from",
        set_={
            "kind": stmt.excluded.kind,
            "set_at": func.now(),
            "set_by_id": stmt.excluded.set_by_id,
            "set_by_name": stmt.excluded.set_by_name,
        },
    )
    await db.execute(stmt)


async def refile(
    db: AsyncSession,
    worker: Worker,
    kind: str | None,
    actor: Worker | None,
    *,
    first: date,
    until: date | None = None,
) -> None:
    """The rows of one person dated `first` ≤ `valid_from` < `until` take `kind`.

    The second and last move (P-154 B1): the card uses it only on the rows of
    the current run — the later repeats a change dated inside it would
    otherwise hand back, the start a later «Діє з» leaves to the previous
    kind, the run a cancel returns. Dates are never edited, rows never
    deleted. No commit: the caller owns the transaction.
    """
    conditions = [
        WorkerEmploymentKind.worker_id == worker.id,
        WorkerEmploymentKind.valid_from >= first,
    ]
    if until is not None:
        conditions.append(WorkerEmploymentKind.valid_from < until)
    await db.execute(
        update(WorkerEmploymentKind)
        .where(*conditions)
        .values(
            kind=kind,
            set_at=func.now(),
            set_by_id=actor.id if actor is not None else None,
            set_by_name=actor.full_name if actor is not None else None,
        )
        .execution_options(synchronize_session=False)
    )


async def history(db: AsyncSession, worker_id: int) -> list[Entry]:
    """One person's rows, oldest first — what the card's «Діє з» is checked against."""
    rows = await db.execute(
        select(WorkerEmploymentKind.valid_from, WorkerEmploymentKind.kind)
        .where(WorkerEmploymentKind.worker_id == worker_id)
        .order_by(WorkerEmploymentKind.valid_from)
    )
    return [Entry(valid_from=row.valid_from, kind=row.kind) for row in rows.all()]


def run_start(entries: list[Entry], kind: str | None) -> int:
    """Where the current run begins: the index of the first trailing row carrying `kind`.

    `len(entries)` when the newest row carries another kind (or there is none).
    """
    run = len(entries)
    while run > 0 and entries[run - 1].kind == kind:
        run -= 1
    return run


def previous_run(entries: list[Entry], kind: str | None) -> Entry | None:
    """The block of one kind just before the current run: its kind and its FIRST row's date.

    None for a first run — and when the table holds no row of the current
    kind at all, since then there is no run to cancel.
    """
    run = run_start(entries, kind)
    if run == 0 or run == len(entries):
        return None
    before = entries[run - 1].kind
    first = run - 1
    while first > 0 and entries[first - 1].kind == before:
        first -= 1
    return entries[first]


def shown_since(day: date | None) -> date | None:
    """A date as the card may show it: `SINCE_BEFORE_RECORDS` is never shown."""
    return None if day is None or day == SINCE_BEFORE_RECORDS else day


def previous_payload(entry: Entry | None) -> dict | None:
    """`employment_previous` of the card's payload (P-154 B3)."""
    if entry is None:
        return None
    since = shown_since(entry.valid_from)
    return {"kind": entry.kind, "since": since.isoformat() if since else None}


async def previous_runs(db: AsyncSession, workers: Iterable[Worker]) -> dict[int, Entry | None]:
    """{worker_id: the previous run} for the roster's office block; one query for all."""
    people = {worker.id: worker.employment_kind for worker in workers if worker.id}
    if not people:
        return {}
    rows = await db.execute(
        select(
            WorkerEmploymentKind.worker_id,
            WorkerEmploymentKind.valid_from,
            WorkerEmploymentKind.kind,
        )
        .where(WorkerEmploymentKind.worker_id.in_(sorted(people)))
        .order_by(WorkerEmploymentKind.worker_id, WorkerEmploymentKind.valid_from)
    )
    by_person: dict[int, list[Entry]] = {}
    for row in rows.all():
        by_person.setdefault(row.worker_id, []).append(
            Entry(valid_from=row.valid_from, kind=row.kind)
        )
    return {
        worker_id: previous_run(by_person.get(worker_id, []), kind)
        for worker_id, kind in people.items()
    }


async def card_block(db: AsyncSession, worker: Worker) -> dict:
    """The card's «Оформлення» block as the save and the cancel answer it."""
    entries = await history(db, worker.id)
    return {
        "employment_kind": worker.employment_kind,
        "employment_kind_since": (
            worker.employment_kind_since.isoformat() if worker.employment_kind_since else None
        ),
        "employment_previous": previous_payload(previous_run(entries, worker.employment_kind)),
    }


def resolve(entries: list[Entry], day: date) -> KindOnDay:
    """The rule on one day over one person's rows, oldest first."""
    if not entries:
        return NO_RECORD
    index = 0
    for position, entry in enumerate(entries):
        if entry.valid_from <= day:
            index = position
        else:
            break
    kind = entries[index].kind
    following = next((entry for entry in entries[index + 1 :] if entry.kind != kind), None)
    return KindOnDay(kind=kind, next_change=following)


async def kinds_on(
    db: AsyncSession, worker_ids: Iterable[int], days: Iterable[date]
) -> dict[tuple[int, date], KindOnDay]:
    """{(worker_id, day): KindOnDay} for every pair; one query for all the rows.

    A falsy id (the pooled deleted rows of a merge carry 0) is not asked about:
    the caller files it under «не вказано».
    """
    ids = sorted({worker_id for worker_id in worker_ids if worker_id})
    wanted = sorted(set(days))
    if not ids or not wanted:
        return {}
    rows = await db.execute(
        select(
            WorkerEmploymentKind.worker_id,
            WorkerEmploymentKind.valid_from,
            WorkerEmploymentKind.kind,
        )
        .where(WorkerEmploymentKind.worker_id.in_(ids))
        .order_by(WorkerEmploymentKind.worker_id, WorkerEmploymentKind.valid_from)
    )
    by_person: dict[int, list[Entry]] = {}
    for row in rows.all():
        by_person.setdefault(row.worker_id, []).append(
            Entry(valid_from=row.valid_from, kind=row.kind)
        )
    return {
        (worker_id, day): resolve(by_person.get(worker_id, []), day)
        for worker_id in ids
        for day in wanted
    }
