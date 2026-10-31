"""A battery card's norms as dated rows, and the one rule for the norm on a day («КЯ-18»).

The owner on card «В-47» (31.10.2026) asked for a norm change to be recorded
independently of the days already worked. Until this the four norms
were integer columns of `battery_configs`, and `norms_service` read them live
for whatever day it priced -- so a norm typed today re-priced every unpaid day
of the norm balance back to the last reset, and every past day's percent on the
board and the timeline. Now each change is a row of `battery_norms`, and a day
is priced by the norm that was in force on it.

**The norm on a day** (`norms_on`, one query) is «Щ»'s rule for a salary
amount (`services/pay_rates.py`), one rule for both tables: the card's row for
the task with the greatest `valid_from` not after that day, or the earliest row
when the day precedes them all. A correction lasts until the next dated change,
as a salary rate does: rows «діє з 10.11» = Z, then, typed later, «діє з 15.10»
= X and «діє з 20.10» = Y give X for 15-19.10, Y for 20.10-09.11 and Z from
10.11 -- a newer change is never overridden by an older-dated one typed after
it («КЯ-18b»). The seed rows start at `HISTORY_FLOOR` (the floor of the
record), so a correction dated before the migration's day is not cut by them.

**The column is today's cache.** `set_norm` writes the row and then the card's
column in one transaction, the column set to the norm in force today read back
from the rows -- not to the value just written, which a correction behind a
newer dated change does not reach (`cache_drift` lists any card where the two
differ; the tests hold it at zero). So every screen that shows
today's norm -- the pickers, the current battery, the station, the xlsx
comparison -- keeps reading the column, and only a reader that prices a day
reads the rows.

**A card with no row for a task** (one written straight into the table: a test
fixture, raw SQL) is read from its column by `norms_service`, which is today's
behaviour; every writer in this repository goes through `set_norm`.

Nothing is deleted (the «Ш» rule). A wrong row is corrected by a newer one;
a second write for the same card, task and date replaces that day's row
(`uq_battery_norms_from`, `INSERT … ON CONFLICT DO UPDATE`). The only delete is
with a card nothing was recorded against (`director_batteries.delete_battery_config`).
Nothing here commits -- the callers do.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from sqlalchemy import case, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.norms import Task
from core.timeutils import now_kyiv, today_kyiv
from database.models import BatteryConfig, BatteryNorm, Worker

# The card's column that caches each task's norm for today.
TASK_COLUMN: dict[Task, str] = {
    "soldering": "norm",
    "welding": "norm_weld",
    "assembly": "norm_assemble",
    "testing": "norm_test",
}

# The task as a journal line names it: «норма паяння», «норма ВТК».
TASK_LABEL: dict[Task, str] = {
    "soldering": "паяння",
    "welding": "зварювання",
    "assembly": "збирання",
    "testing": "ВТК",
}

# Who a row carries when nobody signed it (the migration's seed).
SEED_NAME = "картка батареї"
SEED_NOTE = "перенесено з картки"

FUTURE_REFUSAL = (
    "Дата «діє з» не може бути пізнішою за сьогодні — виберіть сьогодні або минулу дату"
)

# The floor of the record («КЯ-18b»): the seed rows run from it, so every day
# before the first dated change reads the norm the card carried; a row at it is
# «від початку обліку» on the card (`valid_from: null`). A date before it is a
# typo, refused in the service (no CHECK: the schema has no other use for it).
HISTORY_FLOOR = date(2020, 1, 1)
FLOOR_REFUSAL = "Дата «діє з» не може бути раніше 01.01.2020"


def _in_force(day: date, battery_ids: Iterable[int] | None = None) -> Any:
    """`DISTINCT ON (battery_id, task)`, the row in force on `day` first («Щ»'s rule).

    `uq_battery_norms_from` leaves no ties: one row per card, task and date.
    """
    started = BatteryNorm.valid_from <= day
    stmt = (
        select(
            BatteryNorm.battery_id,
            BatteryNorm.task,
            BatteryNorm.norm,
            BatteryNorm.valid_from,
        )
        .distinct(BatteryNorm.battery_id, BatteryNorm.task)
        .order_by(
            BatteryNorm.battery_id,
            BatteryNorm.task,
            # Started rows first; among them the greatest «діє з» ...
            started.desc(),
            case((started, BatteryNorm.valid_from)).desc().nulls_last(),
            # ... and when none had started, the earliest.
            BatteryNorm.valid_from.asc(),
        )
    )
    if battery_ids is not None:
        stmt = stmt.where(BatteryNorm.battery_id.in_(sorted(set(battery_ids))))
    return stmt


async def in_force_on(
    db: AsyncSession, day: date, battery_ids: Iterable[int] | None = None
) -> dict[tuple[int, str], tuple[int | None, date]]:
    """(card, task) → (the norm in force on `day`, the date its row runs from)."""
    if battery_ids is not None:
        battery_ids = list(battery_ids)
        if not battery_ids:
            return {}
    rows = (await db.execute(_in_force(day, battery_ids))).all()
    return {
        (int(battery_id), str(task)): (norm, valid_from)
        for battery_id, task, norm, valid_from in rows
    }


async def norms_on(
    db: AsyncSession, day: date, battery_ids: Iterable[int] | None = None
) -> dict[tuple[int, str], int | None]:
    """(card, task) → the norm in force on `day`, in one query.

    Only the pairs that have rows are keys; a None value is «не задана» from a
    date. `battery_ids` narrows the read to the cards a day touches.
    """
    return {key: norm for key, (norm, _from) in (await in_force_on(db, day, battery_ids)).items()}


async def norm_on(db: AsyncSession, battery_id: int, task: Task, day: date) -> int | None:
    """One card's norm for one task on one day; the column when the card has no row."""
    found = (await in_force_on(db, day, [battery_id])).get((battery_id, task))
    if found is not None:
        return found[0]
    column = getattr(BatteryConfig, TASK_COLUMN[task])
    return (await db.execute(select(column).where(BatteryConfig.id == battery_id))).scalar()


def check_valid_from(valid_from: date | None) -> date:
    """The date a norm runs from: today when none is given; never future, never before the floor."""
    today = today_kyiv()
    if valid_from is None:
        return today
    if valid_from > today:
        raise ValidationError(FUTURE_REFUSAL)
    if valid_from < HISTORY_FLOOR:
        raise ValidationError(FLOOR_REFUSAL)
    return valid_from


async def set_norm(
    db: AsyncSession,
    battery: BatteryConfig,
    task: Task,
    norm: int | None,
    valid_from: date | None,
    actor: Worker,
    note: str | None = None,
) -> date:
    """Write the norm from a date: the row, then the card's column, one transaction.

    Returns the date written. A second write for the same card, task and date
    replaces that day's row. The column is then recomputed as the norm in force
    today, read back from the rows -- not the value written: a correction dated
    behind a newer dated change ends at that change and does not reach today, so
    it leaves the column alone. The card must have an id (flush a new one
    first). Nothing is committed here.
    """
    if task not in TASK_COLUMN:
        raise ValidationError("Невідомий етап для норми батареї")
    if norm is not None and norm <= 0:
        raise ValidationError("Норма має бути більшою за нуль")
    if norm is None and task == "soldering":
        raise ValidationError("Норму паяння не можна лишити порожньою — вкажіть число")
    starts = check_valid_from(valid_from)
    now = now_kyiv()
    values = {
        "battery_id": battery.id,
        "task": task,
        "norm": norm,
        "valid_from": starts,
        "set_at": now,
        "set_by_id": actor.id,
        "set_by_name": actor.full_name,
        "note": note,
    }
    stmt = pg_insert(BatteryNorm).values(**values)
    await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_battery_norms_from",
            set_={
                "norm": stmt.excluded.norm,
                "set_at": stmt.excluded.set_at,
                "set_by_id": stmt.excluded.set_by_id,
                "set_by_name": stmt.excluded.set_by_name,
                "note": stmt.excluded.note,
            },
        )
    )
    in_force = (await in_force_on(db, today_kyiv(), [battery.id]))[(battery.id, task)]
    setattr(battery, TASK_COLUMN[task], in_force[0])
    return starts


def _norm_text(norm: int | None) -> str:
    return str(norm) if norm is not None else "не задана"


def journal_line(name: str, task: Task, old: int | None, new: int | None, starts: date) -> str:
    """The journal sentence for one change, «діє з 15.10.2026» and a back-dated mark included."""
    line = (
        f"Змінив норму {TASK_LABEL[task]} батареї «{name}»: "
        f"{_norm_text(old)} → {_norm_text(new)}, діє з {starts.strftime('%d.%m.%Y')}"
    )
    if starts < today_kyiv():
        line += " — виправлення заднім числом"
    return line


def _from_text(valid_from: date) -> str | None:
    """The ISO date a row runs from; None for a row at the floor («від початку обліку»)."""
    return None if valid_from <= HISTORY_FLOOR else valid_from.isoformat()


async def history(db: AsyncSession, battery_id: int) -> list[dict[str, Any]]:
    """Every row of the card, the latest «діє з» first: what «Історія норм» lists."""
    rows = (
        await db.execute(
            select(BatteryNorm)
            .where(BatteryNorm.battery_id == battery_id)
            .order_by(BatteryNorm.valid_from.desc(), BatteryNorm.set_at.desc())
        )
    ).scalars()
    return [
        {
            "id": row.id,
            "task": row.task,
            "norm": row.norm,
            "valid_from": _from_text(row.valid_from),
            "set_at": row.set_at.isoformat(),
            "set_by_name": row.set_by_name,
            "note": row.note,
        }
        for row in rows
    ]


async def card_norms(db: AsyncSession, battery_id: int) -> dict[str, Any]:
    """`GET /director/batteries/{id}/norms`: today's norm per task with its date, and the history."""
    current = await in_force_on(db, today_kyiv(), [battery_id])
    return {
        "in_force": [
            {"task": task, "norm": norm, "valid_from": _from_text(valid_from)}
            for (_card, task), (norm, valid_from) in sorted(current.items())
        ],
        "history": await history(db, battery_id),
    }


async def cache_drift(
    db: AsyncSession, battery_ids: Iterable[int] | None = None
) -> list[tuple[int, str, int | None, int | None]]:
    """(card, task, column, row) wherever a card's column is not the norm in force today.

    Empty on a healthy database: the cache invariant every writer keeps.
    A card with no row for a task is not drift -- it is read from its column.
    """
    ids = list(battery_ids) if battery_ids is not None else None
    current = await in_force_on(db, today_kyiv(), ids)
    if not current:
        return []
    cards = (
        await db.execute(
            select(BatteryConfig).where(
                BatteryConfig.id.in_(sorted({card for card, _task in current}))
            )
        )
    ).scalars()
    drift: list[tuple[int, str, int | None, int | None]] = []
    for card in cards:
        for task, column in TASK_COLUMN.items():
            if (card.id, task) not in current:
                continue
            row = current[(card.id, task)][0]
            cached = getattr(card, column)
            if cached != row:
                drift.append((card.id, task, cached, row))
    return drift
