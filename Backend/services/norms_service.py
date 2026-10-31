"""One person's day measured in norms, read from the database (batch «З», «З-7», 11.09.2026).

`core/norms.py` is the arithmetic and does no I/O; this module decides which
rows that arithmetic is handed. Two books can describe the same day, and the
rule for choosing between them is the plan's:

* **Scans first, net of defects** («КЯ-3», 25.10.2026). The units are the
  credit lines of `core/credit.py` that land on that Kyiv day: a pack's first
  scan of a stage +1, the redo of a stage a defect named +1, a pass-through 0,
  and −1 for each defect charged to the person, on the day it was found.
  Until «КЯ-3» it was pass 1 only — a rework counted for nobody and a defect
  cost its maker nothing. Which day's book a person is read from is still
  decided by the raw scans: any welded or soldered scan, any pass.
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

A card's norm for a task is the one in force on the day priced («КЯ-18»,
`services/battery_norms.py`), then `core.norms.norm_for`: welding reads the
welding norm (NULL is «не задано», never 1), soldering the soldering one. The live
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
from typing import Any, Literal, TypedDict

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core import tempo
from core.credit import CreditLine
from core.norms import (
    ClockScan,
    NormClock,
    Task,
    UnitTick,
    bonus_kopecks,
    norm_clock,
    norm_for,
    over_norm_units,
    percent_of_norm,
)
from core.output import consolidate_output
from core.timeutils import KYIV_TZ, start_of_day_kyiv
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
from services import battery_norms, credit_reads, presence

TASKS: tuple[Task, ...] = ("assembly", "welding", "soldering", "testing")

# The scan stage that finishes each task. Assembly and testing joined on
# 02.10.2026 («У-5a»): every person who scans has a norm to count down. A
# reprint is a label, not a unit, and is no task.
STAGE_TASK: dict[str, Task] = {
    "assembled": "assembly",
    "welded": "welding",
    "soldered": "soldering",
    "tested_ok": "testing",
    "tested_defect": "testing",
}

# The two tasks both books keep. The foreman's book has welding and soldering
# rows only, so the choice of book for a day («scans first») and «Звірка» look
# at these two; assembly and testing are read from the scans whatever book the
# other two came from — there is no paper version of them to prefer.
BOOK_TASKS: tuple[Task, ...] = ("welding", "soldering")
BOOK_STAGE_TASK: dict[str, Task] = {"welded": "welding", "soldered": "soldering"}

# The tempo family each task is timed by (`core.tempo.FAMILY_OF_STAGE`).
FAMILY_OF_TASK: dict[Task, str] = {
    "assembly": "assembled",
    "welding": "welded",
    "soldering": "soldered",
    "testing": "testing",
}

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
    clock: dict[str, Any] | None


ForemanKey = tuple[int | None, str, Task]


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """The Kyiv calendar day as a half-open UTC range, converted once.

    From Kyiv midnight to the next Kyiv midnight, so a DST day is 23 or 25
    hours long, as it was on the floor.
    """
    start = start_of_day_kyiv(day)
    end = start_of_day_kyiv(day + timedelta(days=1))
    return start.astimezone(UTC), end.astimezone(UTC)


async def break_spans(db: AsyncSession, first: date, last: date) -> list[tempo.Span]:
    """The plant's deducted breaks of every Kyiv day in `[first, last]`, as aware spans.

    «КЯ-11»: the tempo takes a scheduled break off a gap before it divides
    the gap among a batch's units. The «ХК-7» dictionary is read once
    (`presence.load_breaks`) and each day keeps only the rows in force on it,
    merged as the day's arithmetic merges them (`presence.merged_spans`).
    """
    rules = await presence.load_breaks(db)
    spans: list[tempo.Span] = []
    day = first
    while day <= last:
        for starts, ends in presence.merged_spans(rules, day, deducted_only=True):
            spans.append(
                (
                    datetime.combine(day, starts, tzinfo=KYIV_TZ),
                    datetime.combine(day, ends, tzinfo=KYIV_TZ),
                )
            )
        day += timedelta(days=1)
    return spans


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
    norm_assemble: int | None = None
    norm_test: int | None = None

    def norm_of(self, task: Task) -> int | None:
        return norm_for(task, self.norm, self.norm_weld, self.norm_assemble, self.norm_test)


async def _cards(
    db: AsyncSession, day: date, battery_ids: set[int], battery_names: set[str]
) -> tuple[dict[int, _Card], dict[str, _Card]]:
    """The cards a day touches, each with the norms in force ON THAT DAY («КЯ-18»).

    The norms come from `battery_norms` through `battery_norms.norms_on` -- the
    norm a past day was worked under, not the one typed since -- so an edit
    today re-prices no day before its own date. A card with no row for a task
    (written straight into the table: a fixture, raw SQL) is read from its
    column, which is what every day read before «КЯ-18».
    """
    conditions = []
    if battery_ids:
        conditions.append(BatteryConfig.id.in_(sorted(battery_ids)))
    if battery_names:
        conditions.append(BatteryConfig.name.in_(sorted(battery_names)))
    cards_by_id: dict[int, _Card] = {}
    cards_by_name: dict[str, _Card] = {}
    if not conditions:
        return cards_by_id, cards_by_name
    rows = (
        await db.execute(
            select(
                BatteryConfig.id,
                BatteryConfig.name,
                BatteryConfig.norm,
                BatteryConfig.norm_weld,
                BatteryConfig.norm_assemble,
                BatteryConfig.norm_test,
            ).where(or_(*conditions))
        )
    ).all()
    dated = await battery_norms.norms_on(db, day, [row[0] for row in rows])
    for card_id, name, *columns in rows:
        cached = dict(zip(("soldering", "welding", "assembly", "testing"), columns, strict=True))
        on_day = {
            task: dated[(card_id, task)] if (card_id, task) in dated else cached[task]
            for task in cached
        }
        card = _Card(
            card_id,
            name,
            on_day["soldering"],
            on_day["welding"],
            on_day["assembly"],
            on_day["testing"],
        )
        cards_by_id[card_id] = card
        cards_by_name[name] = card
    return cards_by_id, cards_by_name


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
    debits: list[UnitTick] | None = None,
) -> NormTask:
    percent, without_norm = percent_of_norm(counts, norms)
    over = over_norm_units(ticks, threshold, debits or ())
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


# The clock's money fields. A wall and a table tablet are shared screens, and
# money opens on the person's own phone only («Т-1», the cabinet's premium line).
CLOCK_MONEY_KEYS = frozenset({"bonus_kopecks", "rate_missing"})


def clock_without_money(clock: dict[str, Any]) -> dict[str, Any]:
    """The clock a shared screen may draw: the time and the units, no hryvnia."""
    return {key: value for key, value in clock.items() if key not in CLOCK_MONEY_KEYS}


def _clock_view(
    clock: NormClock | None,
    block: NormTask | None,
    rate: int | None,
    now: datetime | None,
    day: date,
) -> dict[str, Any] | None:
    """The clock as the screens read it: times in ISO, the hour of the day, the premium beside it.

    `finish_at` is drawn only on the day itself — on a past day the hour
    the norm would close is a time that has gone. The premium is the task block's own figure
    (the threshold walk priced it); `rate_missing` says that the article in
    hand has no rate for the post it was scanned under, so the screen can name
    the gap instead of drawing ₴0.
    """
    if clock is None:
        return None
    finish_at = None
    if now is not None and clock["seconds_left"] is not None:
        local_now = now.astimezone(KYIV_TZ)
        if local_now.date() == day:
            finish_at = (local_now + timedelta(seconds=clock["seconds_left"])).isoformat()
    over = block["over_norm_units"] if block else 0
    return {
        **clock,
        "segments": [
            {**segment, "start": segment["start"].isoformat(), "end": segment["end"].isoformat()}
            for segment in clock["segments"]
        ],
        "finish_at": finish_at,
        "over_norm_units": over,
        "bonus_kopecks": block["bonus_kopecks"] if block else 0,
        "rate_missing": over > 0 and rate is None,
    }


async def day_norms(
    db: AsyncSession,
    day: date,
    worker_ids: list[int] | None = None,
    now: datetime | None = None,
    lines: list[CreditLine] | None = None,
) -> dict[int, NormDay]:
    """Every requested person's `NormDay` for one Kyiv day, in six queries.

    With `worker_ids` every id gets an entry, an empty `tasks` list included;
    without it, everybody who scanned a counted stage that day or appears in
    the foreman's welding or soldering rows. `tasks` lists only the tasks the
    person has units in, in the line's order: assembly, welding, soldering,
    testing.

    Which units count is `core/credit.py`'s rule («КЯ-3»): first scans and
    redos +1, pass-throughs 0, the defects charged to the person −1 on the day
    they were found; testing every verdict at a table. A desk decision is
    nobody's testing. The book for welding and soldering is chosen on those
    two tasks alone (`BOOK_TASKS`); assembly and testing come from the scans
    either way. On a day read from the foreman's book the scan debits of
    welding and soldering are left out: that book carries its own defect rows,
    and `consolidate_output` has already taken them off.

    `clock` is «до норми» for the task the person is on now
    (`core.norms.norm_clock`), timed by their own median between scans today;
    `now` gives it the hour of the day. `lines` are the day's credit lines
    when the caller has read them already (the people board does); they are
    read here otherwise.
    """
    start, end = day_bounds(day)
    scan_stmt = (
        select(
            StageEvent.id,
            StageEvent.worker_id,
            StageEvent.stage,
            StageEvent.scanned_at,
            StageEvent.workplace_id,
            StageEvent.source,
            BatteryUnit.battery_id,
        )
        .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
        .where(
            StageEvent.stage.in_(tuple(STAGE_TASK)),
            StageEvent.scanned_at >= start,
            StageEvent.scanned_at < end,
            StageEvent.worker_id.isnot(None),
            # «КЯ-1»: a defect found at a work table is nobody's testing task.
            StageEvent.source != "found",
        )
        # The order the tempo reads them in: two scans in the same instant
        # go by event id.
        .order_by(StageEvent.scanned_at, StageEvent.id)
    )
    if worker_ids is not None:
        scan_stmt = scan_stmt.where(StageEvent.worker_id.in_(worker_ids))

    events: dict[int, list[tempo.TempoEvent]] = defaultdict(list)
    scanning: set[int] = set()
    scanned_any: set[int] = set()
    for (
        event_id,
        worker_id,
        stage,
        scanned_at,
        workplace_id,
        event_source,
        battery_id,
    ) in (await db.execute(scan_stmt)).all():
        if worker_id is None:
            continue
        task = STAGE_TASK[stage]
        scanned_any.add(worker_id)
        events[worker_id].append(
            tempo.TempoEvent(event_id, stage, workplace_id, scanned_at, event_source, battery_id)
        )
        # Any pass of a book task makes the scan book the source for those two
        # tasks; what counts inside it is the credit rule's.
        if task in BOOK_TASKS:
            scanning.add(worker_id)

    if lines is None:
        lines = await credit_reads.window_lines(db, start, end, worker_ids)
    credited: dict[int, list[CreditLine]] = defaultdict(list)
    for line in lines:
        if worker_ids is None or line.worker_id in worker_ids:
            credited[line.worker_id].append(line)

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
        # A person charged with a defect found today is on the day even with
        # no scan of their own on it.
        people = sorted(scanned_any | set(fallback) | set(credited))

    battery_ids = {line.battery_id for rows in credited.values() for line in rows}
    battery_names = {name for _, name, _ in foreman}
    cards_by_id, cards_by_name = await _cards(db, day, battery_ids, battery_names)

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
    breaks = await break_spans(db, day, day) if events else []

    result: dict[int, NormDay] = {}
    for worker_id in people:
        counts: dict[Task, dict[int, int]] = {task: defaultdict(int) for task in TASKS}
        ticks: dict[Task, list[UnitTick]] = {task: [] for task in TASKS}
        names: dict[int, str] = {}
        norms: dict[Task, dict[int, int | None]] = {task: {} for task in TASKS}
        debits: dict[Task, list[UnitTick]] = {task: [] for task in TASKS}
        clock_scans: list[ClockScan] = []
        clock_debits: list[ClockScan] = []
        last_spec: str | None = None

        source: Literal["scans", "foreman"] = "scans"
        jobs: list[tuple[str, Task, int]] = []
        if worker_id not in scanning:
            jobs = sorted(
                (name, task, net)
                for (wid, name, task), net in foreman.items()
                if wid == worker_id and net > 0
            )
            if jobs:
                source = "foreman"

        for line in credited.get(worker_id, []):
            if source == "foreman" and line.task in BOOK_TASKS:
                continue
            card = cards_by_id[line.battery_id]
            norm = card.norm_of(line.task)
            names[card.id] = card.name
            norms[line.task][card.id] = norm
            counts[line.task][card.id] += line.delta
            tick = UnitTick(card.id, line.specialization_code, line.at, norm)
            clocked = ClockScan(line.task, card.id, card.name, line.at, norm)
            if line.delta > 0:
                ticks[line.task].append(tick)
                clock_scans.append(clocked)
                last_spec = line.specialization_code
            else:
                debits[line.task].append(tick)
                clock_debits.append(clocked)

        if source == "foreman":
            post = current_post.get(worker_id)
            for name, task, net in jobs:
                known = cards_by_name.get(name)
                battery_id = known.id if known else unknown_ids[name]
                norm = known.norm_of(task) if known else None
                names[battery_id] = name
                norms[task][battery_id] = norm
                counts[task][battery_id] += net
                ticks[task].extend(UnitTick(battery_id, post, day_start, norm) for _ in range(net))

        blocks = {
            task: _task_block(
                task, counts[task], names, norms[task], ticks[task], threshold, rates, debits[task]
            )
            for task in TASKS
            if counts[task]
        }

        clock_view = None
        if clock_scans:
            current_task = clock_scans[-1].task
            summary = tempo.summarise_intervals(
                tempo.by_family(events[worker_id], breaks).get(FAMILY_OF_TASK[current_task], [])
            )
            clock = norm_clock(
                clock_scans,
                summary["median_seconds"] if summary else None,
                threshold,
                clock_debits,
            )
            rate = (
                rates.get((clock_scans[-1].battery_id, last_spec))
                if last_spec is not None
                else None
            )
            clock_view = _clock_view(clock, blocks.get(current_task), rate, now, day)

        result[worker_id] = {
            "date": day.isoformat(),
            "worker_id": worker_id,
            "source": source,
            "tasks": list(blocks.values()),
            "bonus_enabled": enabled,
            "threshold": threshold,
            "clock": clock_view,
        }
    return result


async def worker_norms(
    db: AsyncSession, worker_id: int, day: date, now: datetime | None = None
) -> NormDay:
    """One person's `NormDay` — `day_norms` for a list of one."""
    return (await day_norms(db, day, [worker_id], now))[worker_id]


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
