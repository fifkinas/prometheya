"""One person's day measured in norms, read from the database (batch «З», «З-7», 11.09.2026).

`core/norms.py` is the arithmetic and does no I/O; this module decides which
rows that arithmetic is handed. Two books can describe the same day, and the
rule for choosing between them is the plan's:

* **Scans first.** `stage_events` of that person on that Kyiv day — `welded`
  counted as welding, `soldered` as soldering — and **pass 1 only**. A later
  pass is a pack the shift lead reopened off the defect shelf («переробка»);
  it was counted the first time through, and counting it again would pay the
  same pack twice.
* **The foreman's book when the scans are silent.** A person with no welded or
  soldered scan that day (any pass) is read from `work_logs`, through
  `core.output.consolidate_output` and its `net` figure, never a raw sum: two
  foremen who both wrote down the same forty units would otherwise double the
  percentage. That read is `foreman_net`, and the reconciliation calls the
  same function, so the two screens cannot disagree about what the foreman's
  side of a day said.

The foreman's book has no scan times and no post snapshot, so the over-norm
walk over it is an approximation and is labelled as one by `source: "foreman"`:
each consolidated article becomes that many ticks at the day's start,
articles in the order of their names, priced by the person's CURRENT post.
Deterministic, and never paid — the premium is paid only once
`payroll_settings.piece_bonus_enabled` is on, and the owner turns it on only
after the scan book and the foreman's book reconcile.

Premium rates are `battery_role_bonuses`, keyed by the scan's own
`specialization_code` snapshot (a promotion next month does not reprice this
month). The threshold and the toggle come from `payroll_settings`; the
premium line is computed whether or not the toggle is on, because it is
shown in reconciliation before anybody is paid from it. Nothing here writes,
and `services/payments.py` and the salary workbook do not read this module.

A card's norm for a task goes through `core.norms.norm_for`: welding reads
`norm_weld` (NULL is «не задано», never 1), soldering reads `norm`. The live
cards carry `norm = 1`, the form's default, and 1 is taken as the value it
is — a soldering day over such a card can read thousands of percent until the
cards carry measured norms. Telling a placeholder from a measurement is the
card's job, not this module's.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal, TypedDict

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.norms import (
    Task,
    UnitTick,
    bonus_kopecks,
    norm_for,
    over_norm_units,
    percent_of_norm,
)
from core.output import consolidate_output
from core.timeutils import start_of_day_kyiv
from database.models import (
    BatteryConfig,
    BatteryRoleBonus,
    BatteryUnit,
    PayrollSettings,
    Shift,
    StageEvent,
    TaskType,
    Worker,
    WorkLog,
)

TASKS: tuple[Task, ...] = ("welding", "soldering")

# The scan stage that finishes each task. Test results and reprints are not a
# task anybody has a norm for.
STAGE_TASK: dict[str, Task] = {"welded": "welding", "soldered": "soldering"}

# The foreman's book stores the task as the legacy Ukrainian `TaskType` value.
# Mapped here and read only through this map; «Збірка» and anything
# unrecognised have no norm and are left out.
LEGACY_TASK: dict[str, Task] = {
    TaskType.WELDING.value: "welding",
    TaskType.SOLDERING.value: "soldering",
}

# What `payroll_settings` ships with, used when a database has never had the
# row. Read-only on purpose: `payments.payroll_settings` would insert it, and
# a GET has no business writing the payroll singleton.
DEFAULT_THRESHOLD = 105


class NormArticle(TypedDict):
    battery_id: int
    battery_name: str
    count: int
    norm: int | None
    percent: float | None


class NormTask(TypedDict):
    task: Task
    percent: float | None
    without_norm: int
    articles: list[NormArticle]
    over_norm_units: int
    bonus_kopecks: int


class NormDay(TypedDict):
    date: str
    worker_id: int
    source: Literal["scans", "foreman"]
    tasks: list[NormTask]
    bonus_enabled: bool
    threshold: int


ForemanKey = tuple[int | None, str, Task]


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """The Kyiv calendar day as a half-open UTC range, converted once.

    From Kyiv midnight to the next Kyiv midnight, so a DST day is 23 or 25
    hours long, as it was on the floor.
    """
    start = start_of_day_kyiv(day)
    end = start_of_day_kyiv(day + timedelta(days=1))
    return start.astimezone(UTC), end.astimezone(UTC)


async def foreman_net(
    db: AsyncSession, day: date, worker_ids: Iterable[int] | None = None
) -> dict[ForemanKey, int]:
    """The foreman's book for one day: net units per (worker, battery name, task).

    Welding and soldering rows only, dated by their shift. Read through
    `consolidate_output` — rows inside one shift add up, the same job filed by
    two foremen takes the smaller figure, and defects subtract — and keyed by
    `worker_id`, never by a name. A deleted worker's rows keep `None` as the
    id (the `work_logs` FK is SET NULL) and pool into one entry per job, the
    convention `director_analytics.get_worker_output` and the export share.

    `battery_name` is the string the foreman's row carries, which is the
    card's `name` — the identity every work log joins on.
    """
    stmt = (
        select(
            WorkLog.worker_id,
            WorkLog.battery_name,
            WorkLog.task_type,
            WorkLog.shift_id,
            WorkLog.amount,
            WorkLog.is_defect,
        )
        .join(Shift, WorkLog.shift_id == Shift.id)
        .where(Shift.date == day, WorkLog.task_type.in_(tuple(LEGACY_TASK)))
    )
    if worker_ids is not None:
        stmt = stmt.where(WorkLog.worker_id.in_(list(worker_ids)))

    rows = [
        {
            "key": (worker_id, battery_name, LEGACY_TASK[task_type]),
            "shift_id": shift_id,
            "amount": amount,
            "is_defect": is_defect,
        }
        for worker_id, battery_name, task_type, shift_id, amount, is_defect in (
            await db.execute(stmt)
        ).all()
    ]
    return {key: int(merged["net"]) for key, merged in consolidate_output(rows).items()}


@dataclass(frozen=True, slots=True)
class _Card:
    id: int
    name: str
    norm: int | None
    norm_weld: int | None


@dataclass(frozen=True, slots=True)
class _Scan:
    task: Task
    battery_id: int
    specialization_code: str | None
    scanned_at: datetime


async def _bonus_settings(db: AsyncSession) -> tuple[bool, int]:
    row = (
        await db.execute(
            select(
                PayrollSettings.piece_bonus_enabled, PayrollSettings.piece_bonus_threshold
            ).where(PayrollSettings.id == 1)
        )
    ).first()
    if row is None:
        return False, DEFAULT_THRESHOLD
    return bool(row[0]), int(row[1])


def _article_percent(count: int, norm: int | None) -> float | None:
    return percent_of_norm({0: count}, {0: norm})[0]


def _task_block(
    task: Task,
    counts: Mapping[int, int],
    names: Mapping[int, str],
    norms: Mapping[int, int | None],
    ticks: list[UnitTick],
    threshold: int,
    rates: Mapping[tuple[int, str], int],
) -> NormTask:
    percent, without_norm = percent_of_norm(counts, norms)
    over = over_norm_units(ticks, threshold)
    articles: list[NormArticle] = [
        {
            "battery_id": battery_id,
            "battery_name": names[battery_id],
            "count": counts[battery_id],
            "norm": norms.get(battery_id),
            "percent": _article_percent(counts[battery_id], norms.get(battery_id)),
        }
        for battery_id in sorted(counts, key=lambda bid: (names[bid], bid))
    ]
    return {
        "task": task,
        "percent": percent,
        "without_norm": without_norm,
        "articles": articles,
        "over_norm_units": len(over),
        "bonus_kopecks": bonus_kopecks(over, rates),
    }


async def day_norms(
    db: AsyncSession, day: date, worker_ids: list[int] | None = None
) -> dict[int, NormDay]:
    """Every requested person's `NormDay` for one Kyiv day, in five queries.

    With `worker_ids` every id gets an entry, an empty `tasks` list included;
    without it, everybody who scanned a weld or a solder that day or appears
    in the foreman's welding or soldering rows. `tasks` lists only the tasks
    the person has units in, welding before soldering.
    """
    start, end = day_bounds(day)
    scan_stmt = (
        select(
            StageEvent.worker_id,
            StageEvent.stage,
            StageEvent.pass_no,
            StageEvent.specialization_code,
            StageEvent.scanned_at,
            BatteryUnit.battery_id,
        )
        .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
        .where(
            StageEvent.stage.in_(tuple(STAGE_TASK)),
            StageEvent.scanned_at >= start,
            StageEvent.scanned_at < end,
            StageEvent.worker_id.isnot(None),
        )
        # The order `over_norm_units` walks, and the tie-break core/norms asks
        # for: two scans in the same instant go by event id.
        .order_by(StageEvent.scanned_at, StageEvent.id)
    )
    if worker_ids is not None:
        scan_stmt = scan_stmt.where(StageEvent.worker_id.in_(worker_ids))

    scans: dict[int, list[_Scan]] = defaultdict(list)
    scanning: set[int] = set()
    for worker_id, stage, pass_no, spec, scanned_at, battery_id in (
        await db.execute(scan_stmt)
    ).all():
        if worker_id is None:
            continue
        # Any pass makes the scan book the source for the day; only pass 1
        # counts inside it.
        scanning.add(worker_id)
        if pass_no == 1:
            scans[worker_id].append(_Scan(STAGE_TASK[stage], battery_id, spec, scanned_at))

    if worker_ids is not None:
        fallback = [wid for wid in worker_ids if wid not in scanning]
        foreman = await foreman_net(db, day, fallback) if fallback else {}
        people = list(dict.fromkeys(worker_ids))
    else:
        foreman = {
            key: net
            for key, net in (await foreman_net(db, day)).items()
            if key[0] is not None and key[0] not in scanning
        }
        fallback = sorted({key[0] for key in foreman if key[0] is not None})
        people = sorted(scanning | set(fallback))

    battery_ids = {scan.battery_id for rows in scans.values() for scan in rows}
    battery_names = {name for _, name, _ in foreman}
    cards_by_id: dict[int, _Card] = {}
    cards_by_name: dict[str, _Card] = {}
    conditions = []
    if battery_ids:
        conditions.append(BatteryConfig.id.in_(sorted(battery_ids)))
    if battery_names:
        conditions.append(BatteryConfig.name.in_(sorted(battery_names)))
    if conditions:
        for card_id, name, norm, norm_weld in (
            await db.execute(
                select(
                    BatteryConfig.id,
                    BatteryConfig.name,
                    BatteryConfig.norm,
                    BatteryConfig.norm_weld,
                ).where(or_(*conditions))
            )
        ).all():
            card = _Card(card_id, name, norm, norm_weld)
            cards_by_id[card_id] = card
            cards_by_name[name] = card

    # A foreman's row can name an article no card carries (a card deleted
    # since, or the column's «Невідомо» default). It still counts, without a
    # norm, under a negative id: `NormArticle.battery_id` is an int and no
    # real card id is below one.
    unknown_ids = {
        name: -(index + 1)
        for index, name in enumerate(sorted(n for n in battery_names if n not in cards_by_name))
    }

    rates: dict[tuple[int, str], int] = {}
    if cards_by_id:
        for battery_id, spec_code, kopecks in (
            await db.execute(
                select(
                    BatteryRoleBonus.battery_id,
                    BatteryRoleBonus.specialization_code,
                    BatteryRoleBonus.bonus_kopecks,
                ).where(BatteryRoleBonus.battery_id.in_(list(cards_by_id)))
            )
        ).all():
            rates[(battery_id, spec_code)] = kopecks

    current_post: dict[int, str | None] = {}
    if fallback:
        for worker_id, spec in (
            await db.execute(
                select(Worker.id, Worker.specialization).where(Worker.id.in_(fallback))
            )
        ).all():
            current_post[worker_id] = spec

    enabled, threshold = await _bonus_settings(db)
    day_start = start_of_day_kyiv(day)

    result: dict[int, NormDay] = {}
    for worker_id in people:
        counts: dict[Task, dict[int, int]] = {task: defaultdict(int) for task in TASKS}
        ticks: dict[Task, list[UnitTick]] = {task: [] for task in TASKS}
        names: dict[int, str] = {}
        norms: dict[Task, dict[int, int | None]] = {task: {} for task in TASKS}

        source: Literal["scans", "foreman"]
        if worker_id in scanning:
            source = "scans"
            for scan in scans.get(worker_id, []):
                card = cards_by_id[scan.battery_id]
                norm = norm_for(scan.task, card.norm, card.norm_weld)
                names[card.id] = card.name
                norms[scan.task][card.id] = norm
                counts[scan.task][card.id] += 1
                ticks[scan.task].append(
                    UnitTick(card.id, scan.specialization_code, scan.scanned_at, norm)
                )
        else:
            source = "foreman"
            post = current_post.get(worker_id)
            jobs = sorted(
                (name, task, net)
                for (wid, name, task), net in foreman.items()
                if wid == worker_id and net > 0
            )
            for name, task, net in jobs:
                known = cards_by_name.get(name)
                battery_id = known.id if known else unknown_ids[name]
                norm = norm_for(task, known.norm, known.norm_weld) if known else None
                names[battery_id] = name
                norms[task][battery_id] = norm
                counts[task][battery_id] += net
                ticks[task].extend(UnitTick(battery_id, post, day_start, norm) for _ in range(net))

        result[worker_id] = {
            "date": day.isoformat(),
            "worker_id": worker_id,
            "source": source,
            "tasks": [
                _task_block(task, counts[task], names, norms[task], ticks[task], threshold, rates)
                for task in TASKS
                if counts[task]
            ],
            "bonus_enabled": enabled,
            "threshold": threshold,
        }
    return result


async def worker_norms(db: AsyncSession, worker_id: int, day: date) -> NormDay:
    """One person's `NormDay` — `day_norms` for a list of one."""
    return (await day_norms(db, day, [worker_id]))[worker_id]


def day_percent(norm_day: NormDay) -> tuple[float | None, int]:
    """The whole day across BOTH tasks: `(percent, without_norm)`.

    The mixed-article rule extended across tasks: Σ(count / norm) × 100 over
    every (task, article) pair that has a norm for its task, the units of the
    pairs without one reported beside it, None when no pair has a norm. It is
    the people board's single bar; the per-task figures in `tasks` stay the
    ones the premium is decided on, because the threshold is a per-task rule.
    """
    counts: dict[int, int] = {}
    norms: dict[int, int | None] = {}
    index = 0
    for task in norm_day["tasks"]:
        for article in task["articles"]:
            counts[index] = article["count"]
            norms[index] = article["norm"]
            index += 1
    return percent_of_norm(counts, norms)
