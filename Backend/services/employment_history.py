"""«Оформлення» by date: the one writer and the one reader («Ж-9», P-138 D3).

`workers.employment_kind` / `_since` hold today's value — what every screen
reads. What a person held on a PAST day lives in `worker_employment_kinds`, a
row per change, the shape of `worker_pay_rates` and its rule: the greatest
`valid_from` not after the day; the earliest row when the day precedes them
all; «не вказано» for a person with no row.

- `record` and `record_change` are the only writes: `admin_people` calls
  them at registration and at the card's save, in the transaction that
  writes the column and the journal line. A second write on one date replaces the first (`INSERT … ON CONFLICT`,
  invariant 8) — the same-day rule of the migration's fill.
- `kinds_on` is the only answer to «яке оформлення було того дня»: one query
  for all rows of those people, resolved in memory, with the next change after
  each day for the files' «Примітка».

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


async def record_change(
    db: AsyncSession,
    worker: Worker,
    kind: str | None,
    valid_from: date,
    actor: Worker | None,
) -> None:
    """A change of the kind from `valid_from` on: its row, and every later row taking it.

    The card dates a change no earlier than the start of the run it ends, so a
    later row can only be a repeat of that run -- the old start a correction
    moved earlier («діє з … (було з …)»). Left as it is, the repeat would hand
    the old kind back from its own day. The migration's fill replays a change
    line by the same rule, so the journal still rebuilds these rows.
    """
    await record(db, worker, kind, valid_from, actor)
    await db.execute(
        update(WorkerEmploymentKind)
        .where(
            WorkerEmploymentKind.worker_id == worker.id,
            WorkerEmploymentKind.valid_from > valid_from,
        )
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
