"""What the scanned floor looks like: the board, the two books side by side, one person's day,
and the TV's four numbers (batch «З», the reading half of «З-4», 11.09.2026).

Read-only by construction. The station's writes live in
`services/production_service.py`; nothing here imports it, so the two halves
change independently and neither can make the other write.

A «day» is the Kyiv calendar day (`norms_service.day_bounds`, converted to UTC
once), and «on the day» means `scanned_at` inside it. Units are counted by
where they stand NOW (`current_stage`, a cache of the last accepted scan);
events are counted by when they happened. The two answer different questions
and neither is derived from the other.

**What counts as a scan.** The four work stages — welded, soldered,
tested_ok, tested_defect — recorded at a station or on a handheld. Two kinds
of event are left out, each for its own reason:

* A `reprint` is a label, not work. The station credits it to whoever holds
  the table, so it could be bound; but «unattributed» asks how much WORK
  nobody is credited with, and an unbound reprint costs nobody anything.
  Counting it would let a day of scuffed labels move the rate.
* A desk event — source `manual` with no table — is a decision made at a
  desk: the panel writes it as `tested_defect` under the name of whoever
  marked it (`mark_defect`). Counting it would lift `bind_rate` with events
  no table produced. For the same reason it gives nobody a place on the
  people board, and it is left out of a person's day `counts`. The defect
  shelf still names him: «who found it» is exactly what that event records.

`manual` alone is not the test: a serial typed into a station's manual field
(«Ввести серійний номер вручну») is also `manual`, and it is work done at a
table by whoever holds it — the same fact as a scan, credited and counted like one
(coordinator, 11.09.2026, after wave 3's review found typed packs credited but
missing from the board). So `_AT_A_TABLE` keeps every event that has a table
or is not manual, and the one filter feeds the board's tile, the people board
and the reconciliation's `bind_rate`, so the three agree.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from core.printer_registry import UNIT_QR_KIND
from core.schemas import post_label
from core.timeutils import today_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    LabelRun,
    ProductionSettings,
    Shift,
    StageEvent,
    Worker,
    WorkerPhoto,
    WorkLog,
    Workplace,
    WorkplaceBinding,
)
from services import norms_service
from services.norms_service import (
    STAGE_TASK,
    TASKS,
    ForemanKey,
    day_bounds,
    day_percent,
    foreman_net,
)
from services.spec_order import name_sort_key, spec_priority_map, worker_sort_key

WORK_STAGES: tuple[str, ...] = ("welded", "soldered", "tested_ok", "tested_defect")

# Every unit stage the flow board shows. Two are left out, each for its own
# reason. `scrapped`, because the shelf is kept finite by scrapping and a
# scrapped pack is no longer work in progress. `assembled`, because until
# «П-1» it is not a fact about a pack at all: `create_units` stamps it at the
# mint, so a unit standing there means a label was printed and nothing more.
# The owner read the column as thirteen assembled packs on 19.09.2026 and said
# what it actually is — «напечатано» — so the count moved to its own card
# (`printed_labels` below) and off the board the floor reads.
WIP_STAGES: tuple[str, ...] = ("welded", "soldered", "ready", "defect")

# The name a reconciliation row carries once SET NULL has erased whose it was.
DELETED_CARD = "картку видалено"

# Every event but a desk decision (the module docstring): a table was involved,
# or the event did not come from the panel at all.
_AT_A_TABLE = or_(StageEvent.source != "manual", StageEvent.workplace_id.isnot(None))


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _event_counts() -> dict[str, int]:
    """The four scanned stages, and the labels a person printed.

    Assembly mints a `battery_units` row and writes no `stage_event` («М-5»,
    17.09.2026), so the person who fills the holders is counted by no scan at
    all. The fifth key rides in here so a person's own day and the people
    board answer with the same five names.

    It is called `printed`, not `assembled`, because that is what it counts:
    labels minted. A printed label is a blank until somebody puts it on a
    filled holder, and nothing in the database yet records that moment — it is
    «П-1». Naming it after work nobody has done yet is what put «ЗІБРАНО 13»
    on the board over thirteen printed stickers (owner, 19.09.2026).
    """
    return {"printed": 0, **dict.fromkeys(WORK_STAGES, 0)}


async def _printed_on_the_day(db: AsyncSession, start: datetime, end: datetime) -> dict[int, int]:
    """How many labels each person printed that day, keyed by worker id.

    The credit is `battery_units.created_by_id`, which `create_units` takes
    from the table's open binding at the mint — on the phone path that is the
    person who pressed the button. A mint made while nobody held the table is
    credited to nobody and is left out here, as an unattributed scan is.
    """
    return {
        int(worker_id): int(count)
        for worker_id, count in (
            await db.execute(
                select(BatteryUnit.created_by_id, func.count())
                .where(
                    BatteryUnit.created_by_id.isnot(None),
                    BatteryUnit.created_at >= start,
                    BatteryUnit.created_at < end,
                )
                .group_by(BatteryUnit.created_by_id)
            )
        ).all()
    }


async def _printed_by_battery(
    db: AsyncSession, worker_id: int, start: datetime, end: datetime
) -> list[dict[str, Any]]:
    """One person's printed labels of that day split by article, the largest first.

    The owner asked which models, and one bare number over three articles
    answers a different question. No norm stands behind either figure:
    `norms_service.TASKS` is welding and soldering, and a printed label is
    paid by nothing — it is not work, it is a sticker.
    """
    return [
        {"battery_id": battery_id, "battery_name": name, "count": int(count)}
        for battery_id, name, count in (
            await db.execute(
                select(BatteryConfig.id, BatteryConfig.name, func.count())
                .join(BatteryUnit, BatteryUnit.battery_id == BatteryConfig.id)
                .where(
                    BatteryUnit.created_by_id == worker_id,
                    BatteryUnit.created_at >= start,
                    BatteryUnit.created_at < end,
                )
                .group_by(BatteryConfig.id, BatteryConfig.name)
                .order_by(func.count().desc(), BatteryConfig.name)
            )
        ).all()
    ]


async def current_battery(db: AsyncSession) -> dict[str, Any] | None:
    """The `CurrentBattery` the floor is building, or None when nobody set one."""
    row = (
        await db.execute(
            select(
                BatteryConfig.id,
                BatteryConfig.name,
                BatteryConfig.display_name,
                BatteryConfig.norm,
                BatteryConfig.norm_weld,
            )
            .join(ProductionSettings, ProductionSettings.current_battery_id == BatteryConfig.id)
            .where(ProductionSettings.id == 1)
        )
    ).first()
    if row is None:
        return None
    return {
        "id": row.id,
        "name": row.name,
        "display_name": row.display_name,
        "norm": row.norm,
        "norm_weld": row.norm_weld,
    }


async def _binding_totals(db: AsyncSession, start: datetime, end: datetime) -> tuple[int, int]:
    """`(scans, scans nobody was bound for)` on the day, by the filter in the module docstring."""
    row = (
        await db.execute(
            select(func.count(), func.count().filter(StageEvent.worker_id.is_(None))).where(
                StageEvent.stage.in_(WORK_STAGES),
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
                _AT_A_TABLE,
            )
        )
    ).one()
    return int(row[0]), int(row[1])


async def dashboard(db: AsyncSession, day: date) -> dict[str, Any]:
    """The foreman's floor for one day, in the contract's `Dashboard` shape.

    `people` is everybody with a work-stage scan on the day (a panel defect
    is not one, see the module docstring), plus — on today's board only —
    everybody holding a table now; `workplace_code` is that open binding, and
    a past day has none (a binding is a present-tense fact). Counts are every
    scan of the four stages, every pass: they are what the person scanned. `norm` is `norms_service.day_percent`, the whole
    day across BOTH tasks, pass 1 only — the pay rule, not the scan count, so
    a rework weld shows in `counts.welded` and not in the bar.
    """
    start, end = day_bounds(day)
    is_today = day == today_kyiv()

    wip: dict[int, dict[str, Any]] = {}
    for battery_id, name, stage, count in (
        await db.execute(
            select(
                BatteryUnit.battery_id,
                BatteryConfig.name,
                BatteryUnit.current_stage,
                func.count(),
            )
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .where(BatteryUnit.current_stage.in_(WIP_STAGES))
            .group_by(BatteryUnit.battery_id, BatteryConfig.name, BatteryUnit.current_stage)
        )
    ).all():
        row = wip.setdefault(
            battery_id,
            {"battery_id": battery_id, "battery_name": name, **dict.fromkeys(WIP_STAGES, 0)},
        )
        row[stage] = int(count)

    ready_today = [
        {"battery_id": battery_id, "battery_name": name, "count": int(count)}
        for battery_id, name, count in (
            await db.execute(
                select(BatteryUnit.battery_id, BatteryConfig.name, func.count())
                .select_from(StageEvent)
                .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
                .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
                .where(
                    StageEvent.stage == "tested_ok",
                    StageEvent.scanned_at >= start,
                    StageEvent.scanned_at < end,
                )
                .group_by(BatteryUnit.battery_id, BatteryConfig.name)
            )
        ).all()
    ]
    ready_today.sort(key=lambda r: (r["battery_name"], r["battery_id"]))

    _, unattributed = await _binding_totals(db, start, end)

    return {
        "date": day.isoformat(),
        "current_battery": await current_battery(db),
        "wip": sorted(wip.values(), key=lambda r: (r["battery_name"], r["battery_id"])),
        "ready_today": ready_today,
        "defect_shelf": await _defect_shelf(db),
        "people": await _people(db, day, start, end, is_today),
        "unattributed": unattributed,
    }


async def _defect_shelf(db: AsyncSession) -> list[dict[str, Any]]:
    """Units on the defect shelf, newest defect first, each with who found it and when.

    `defect_at` and `found_by_name` are the unit's LATEST `tested_defect`
    event: a pack re-tested on the shelf and failed again was found again.
    A pack in `defect` with no such event (only a hand-edited row could be)
    falls back to its own creation time and no name.
    """
    units = (
        await db.execute(
            select(
                BatteryUnit.id,
                BatteryUnit.serial,
                BatteryUnit.battery_id,
                BatteryConfig.name,
                BatteryUnit.current_stage,
                BatteryUnit.rework_pass,
                BatteryUnit.defect_reason,
                BatteryUnit.defect_stage,
                BatteryUnit.created_at,
            )
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .where(BatteryUnit.current_stage == "defect")
        )
    ).all()
    if not units:
        return []

    found: dict[int, tuple[datetime, str | None]] = {}
    for unit_id, scanned_at, full_name in (
        await db.execute(
            select(StageEvent.unit_id, StageEvent.scanned_at, Worker.full_name)
            .outerjoin(Worker, Worker.id == StageEvent.worker_id)
            .where(
                StageEvent.unit_id.in_([u.id for u in units]),
                StageEvent.stage == "tested_defect",
            )
            .order_by(StageEvent.unit_id, StageEvent.scanned_at.desc(), StageEvent.id.desc())
            .distinct(StageEvent.unit_id)
        )
    ).all():
        found[unit_id] = (scanned_at, full_name)

    shelf: list[dict[str, Any]] = []
    for u in units:
        defect_at, found_by = found.get(u.id, (u.created_at, None))
        shelf.append(
            {
                "id": u.id,
                "serial": u.serial,
                "battery_id": u.battery_id,
                "battery_name": u.name,
                "current_stage": u.current_stage,
                "rework_pass": u.rework_pass,
                "defect_reason": u.defect_reason,
                "defect_stage": u.defect_stage,
                "created_at": _iso(u.created_at),
                "defect_at": defect_at,
                "found_by_name": found_by,
            }
        )
    shelf.sort(key=lambda r: (r["defect_at"], r["id"]), reverse=True)
    for row in shelf:
        row["defect_at"] = _iso(row["defect_at"])
    return shelf


async def _people(
    db: AsyncSession, day: date, start: datetime, end: datetime, is_today: bool
) -> list[dict[str, Any]]:
    counts: dict[int, dict[str, int]] = defaultdict(_event_counts)
    last_scan: dict[int, datetime] = {}
    for worker_id, stage, count, latest in (
        await db.execute(
            select(
                StageEvent.worker_id,
                StageEvent.stage,
                func.count(),
                func.max(StageEvent.scanned_at),
            )
            .where(
                StageEvent.stage.in_(WORK_STAGES),
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
                StageEvent.worker_id.isnot(None),
                _AT_A_TABLE,
            )
            .group_by(StageEvent.worker_id, StageEvent.stage)
        )
    ).all():
        counts[worker_id][stage] = int(count)
        if worker_id not in last_scan or latest > last_scan[worker_id]:
            last_scan[worker_id] = latest

    for worker_id, made in (await _printed_on_the_day(db, start, end)).items():
        counts[worker_id]["printed"] = made

    tables: dict[int, str] = {}
    if is_today:
        for worker_id, code in (
            await db.execute(
                select(WorkplaceBinding.worker_id, Workplace.code)
                .join(Workplace, Workplace.id == WorkplaceBinding.workplace_id)
                .where(
                    WorkplaceBinding.released_at.is_(None), WorkplaceBinding.worker_id.isnot(None)
                )
            )
        ).all():
            tables[worker_id] = code

    ids = sorted(set(counts) | set(tables))
    if not ids:
        return []

    workers: dict[int, Worker] = {}
    photos: dict[int, int | None] = {}
    for worker, version in (
        await db.execute(
            select(Worker, WorkerPhoto.version)
            .outerjoin(WorkerPhoto, WorkerPhoto.worker_id == Worker.id)
            .where(Worker.id.in_(ids))
        )
    ).all():
        workers[worker.id] = worker
        photos[worker.id] = version

    norms = await norms_service.day_norms(db, day, list(workers))
    ranks = await spec_priority_map(db)
    people: list[dict[str, Any]] = []
    # «Посада → прізвище → id» (invariant 28): output never enters the order.
    for worker in sorted(workers.values(), key=lambda w: worker_sort_key(ranks, w)):
        percent, without_norm = day_percent(norms[worker.id])
        people.append(
            {
                "worker_id": worker.id,
                "full_name": worker.full_name,
                "post_label": post_label(worker.specialization) or None,
                "photo_version": photos.get(worker.id),
                "workplace_code": tables.get(worker.id),
                "counts": counts.get(worker.id, _event_counts()),
                "last_scan_at": _iso(last_scan.get(worker.id)),
                "norm": {"percent": percent, "without_norm": without_norm},
            }
        )
    return people


async def reconcile(db: AsyncSession, day: date) -> dict[str, Any]:
    """The scan book against the foreman's book, one row per (worker, article, task).

    `scanned` is welded / soldered events with `pass_no = 1` on the day — a
    rework pass is «переробка» and is never counted twice — from a bound
    worker. `foreman` is `norms_service.foreman_net`: `work_logs` through
    `consolidate_output`, net of defects, never a raw sum. The two sides meet
    on `worker_id` and on the article's NAME, because that is what a foreman's
    row stores (`work_logs.battery_name`, the card's `name`); a scan's unit is
    resolved to its card's name to match it. Two namesakes are two ids and
    stay two rows.

    `net` is good minus defect (owner decision, 18.08.2026), and a scan is
    counted whether or not the pack later failed. So on a day where both books
    are right, a worker whose packs were written off shows `delta = +defects`.
    The contract fixes `net`; comparing against `good` instead, or showing
    `defect` beside it, is an owner question and is not decided here.

    A deleted worker's foreman rows come back with `worker_id = None`, pooled
    per job, and the name «картку видалено». His scans cannot join them: the
    same SET NULL has made them indistinguishable from scans nobody was bound
    for, so they are counted in `totals.unattributed` instead.

    Rows where both sides are zero are dropped (a foreman's row that nets to
    nothing against no scans says nothing). Sorted by |delta| descending,
    then name, id, article and task, so an unchanged day never reshuffles.
    """
    start, end = day_bounds(day)

    scanned: dict[ForemanKey, int] = defaultdict(int)
    for worker_id, name, stage, count in (
        await db.execute(
            select(StageEvent.worker_id, BatteryConfig.name, StageEvent.stage, func.count())
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .where(
                StageEvent.stage.in_(tuple(STAGE_TASK)),
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
                StageEvent.pass_no == 1,
                StageEvent.worker_id.isnot(None),
            )
            .group_by(StageEvent.worker_id, BatteryConfig.name, StageEvent.stage)
        )
    ).all():
        scanned[(worker_id, name, STAGE_TASK[stage])] += int(count)

    foreman = await foreman_net(db, day)

    keys = set(scanned) | set(foreman)
    ids = sorted({key[0] for key in keys if key[0] is not None})
    names: dict[int, str] = {}
    if ids:
        names = {
            row.id: row.full_name
            for row in (
                await db.execute(select(Worker.id, Worker.full_name).where(Worker.id.in_(ids)))
            ).all()
        }

    rows: list[dict[str, Any]] = []
    for key in keys:
        worker_id, battery_name, task = key
        scan_count = scanned.get(key, 0)
        foreman_count = foreman.get(key, 0)
        if scan_count == 0 and foreman_count == 0:
            continue
        rows.append(
            {
                "worker_id": worker_id,
                "full_name": names.get(worker_id, DELETED_CARD)
                if worker_id is not None
                else DELETED_CARD,
                "battery_name": battery_name,
                "task": task,
                "scanned": scan_count,
                "foreman": foreman_count,
                "delta": scan_count - foreman_count,
            }
        )
    rows.sort(
        key=lambda r: (
            -abs(r["delta"]),
            name_sort_key(r["full_name"]),
            r["worker_id"] is None,
            r["worker_id"] or 0,
            r["battery_name"],
            TASKS.index(r["task"]),
        )
    )

    all_scans, unattributed = await _binding_totals(db, start, end)
    return {
        "date": day.isoformat(),
        "rows": rows,
        "totals": {
            "scanned": sum(r["scanned"] for r in rows),
            "foreman": sum(r["foreman"] for r in rows),
            "unattributed": unattributed,
            # Null, not zero, on a day with no scans: 0 % would read as
            # «nobody was bound», which is a different and alarming fact.
            "bind_rate": round((all_scans - unattributed) / all_scans, 4) if all_scans else None,
        },
    }


async def worker_day(db: AsyncSession, worker_id: int, day: date) -> dict[str, Any] | None:
    """One person's scans on one day, newest first, or None when the card does not exist.

    Every event of theirs is listed, reprints and panel defects included,
    because it is their history. `counts` covers the four work stages, every
    pass, and leaves desk decisions out: a defect marked at a desk is not a
    scan, and the number agrees with the same person's row on the board. The
    fifth count, `printed`, comes from the units themselves and is split by
    article beside it — minting a label leaves no scan to count.
    """
    worker = (
        await db.execute(select(Worker.id, Worker.full_name).where(Worker.id == worker_id))
    ).first()
    if worker is None:
        return None

    start, end = day_bounds(day)
    events = []
    counts = _event_counts()
    for row in (
        await db.execute(
            select(
                StageEvent.id,
                BatteryUnit.serial,
                BatteryConfig.name,
                StageEvent.stage,
                StageEvent.pass_no,
                StageEvent.worker_id,
                StageEvent.workplace_id,
                Workplace.code,
                StageEvent.scanned_at,
                StageEvent.source,
                StageEvent.defect_reason,
                StageEvent.defect_stage,
            )
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .outerjoin(Workplace, Workplace.id == StageEvent.workplace_id)
            .where(
                StageEvent.worker_id == worker_id,
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
            )
            .order_by(StageEvent.scanned_at.desc(), StageEvent.id.desc())
        )
    ).all():
        # A desk decision is listed but not counted (the module docstring); a
        # serial typed in at a table is counted like the scan it stands for.
        if row.stage in counts and (row.source != "manual" or row.workplace_id is not None):
            counts[row.stage] += 1
        events.append(
            {
                "id": row.id,
                "serial": row.serial,
                "battery_name": row.name,
                "stage": row.stage,
                "pass_no": row.pass_no,
                "worker_id": row.worker_id,
                "worker_name": worker.full_name,
                "workplace_code": row.code,
                "scanned_at": _iso(row.scanned_at),
                "source": row.source,
                "defect_reason": row.defect_reason,
                "defect_stage": row.defect_stage,
            }
        )
    by_battery = await _printed_by_battery(db, worker_id, start, end)
    counts["printed"] = sum(row["count"] for row in by_battery)
    return {
        "worker": {"id": worker.id, "full_name": worker.full_name},
        "events": events,
        "counts": counts,
        "printed_by_battery": by_battery,
    }


async def worker_exists(db: AsyncSession, worker_id: int) -> bool:
    return (
        await db.execute(select(Worker.id).where(Worker.id == worker_id))
    ).scalar_one_or_none() is not None


async def foreman_lines(db: AsyncSession, worker_id: int, day: date) -> list[dict[str, Any]]:
    """The foreman's own lines for one person and day, as written — the drilldown's other half.

    `reconcile` compares scans against `foreman_net`, which is these rows after
    `consolidate_output`: summed per shift, the smaller of two foremen's
    figures, defects subtracted. When a delta needs explaining, the brigadier
    has to see what each foreman actually wrote — both books' lines, the
    shift's half of the day, the scrap — so this returns the raw rows, welding
    and soldering only (the two tasks a scan can stand for), dated by their
    shift, in the order they were written. Nothing here is summed.
    """
    foreman = aliased(Worker, name="foreman")
    rows = (
        await db.execute(
            select(
                WorkLog.id,
                WorkLog.shift_id,
                foreman.full_name.label("foreman_name"),
                WorkLog.battery_name,
                WorkLog.task_type,
                WorkLog.amount,
                WorkLog.time_period,
                WorkLog.is_defect,
                WorkLog.defect_reason,
            )
            .join(Shift, Shift.id == WorkLog.shift_id)
            .outerjoin(foreman, foreman.id == Shift.foreman_id)
            .where(
                Shift.date == day,
                WorkLog.worker_id == worker_id,
                WorkLog.task_type.in_(tuple(norms_service.LEGACY_TASK)),
            )
            .order_by(WorkLog.shift_id, WorkLog.id)
        )
    ).all()
    return [
        {
            "id": row.id,
            "shift_id": row.shift_id,
            "foreman_name": row.foreman_name,
            "battery_name": row.battery_name,
            "task": norms_service.LEGACY_TASK[row.task_type],
            "amount": row.amount,
            "time_period": row.time_period,
            "is_defect": row.is_defect,
            "defect_reason": row.defect_reason,
        }
        for row in rows
    ]


async def production_today(db: AsyncSession) -> dict[str, int]:
    """Today's three floor counts for the TV — aggregates only, no names, no ids.

    `welded`, `soldered` and `ready` are today's welded, soldered and
    tested_ok events, every pass (a rework weld is a weld the floor did).

    A fourth tile counted today's minted labels and was titled «Зібрано». It
    is gone («П-0», 19.09.2026): a wall the whole shop reads must not show
    printed paper as output, and printed labels are read in the panel instead.
    """
    start, end = day_bounds(today_kyiv())
    by_stage = {
        stage: int(count)
        for stage, count in (
            await db.execute(
                select(StageEvent.stage, func.count())
                .where(
                    StageEvent.stage.in_(("welded", "soldered", "tested_ok")),
                    StageEvent.scanned_at >= start,
                    StageEvent.scanned_at < end,
                )
                .group_by(StageEvent.stage)
            )
        ).all()
    }
    return {
        "welded": by_stage.get("welded", 0),
        "soldered": by_stage.get("soldered", 0),
        "ready": by_stage.get("tested_ok", 0),
    }


# How far back one «Надруковано етикеток» request may reach. The same ceiling
# the period exports carry: a range is a question about a few weeks, and an
# unbounded one is a full table scan a tired hand can order by mistake.
PRINTED_MAX_DAYS = 92

# How many runs the card lists. The totals above it count every run in the
# range; this bounds only what is drawn, and the card says so when it bites.
PRINTED_RUNS_LIMIT = 500


async def printed_labels(db: AsyncSession, start_day: date, end_day: date) -> dict[str, Any]:
    """How many unit labels were printed over a range, and by whom, for what, when.

    «П-0», 19.09.2026. The floor board used to carry this count in its first
    column under the word «Зібрано», and the owner read it for what it said:
    thirteen assembled packs, where thirteen stickers had come off a printer.
    Printing is not assembly — a label is a blank until somebody puts it on a
    filled holder and scans it, which is «П-1» and does not exist yet — so the
    number lives here instead, off the board the shop floor reads, on the tab
    where tables and printers are managed.

    Two sources, because they answer two questions. `battery_units` is the
    labels themselves: every minted serial, split by article and by the person
    the table was bound to. `label_runs` is the presses of the button: who
    asked for how many, on which machine, from which screen — and `printed`
    against `requested`, so a run that half came out is visible as one.

    A unit whose card has been deleted keeps its row (`battery_id` is RESTRICT,
    so it cannot be), and a unit minted while nobody held the table is counted
    in the totals and in the article split but belongs to nobody in the person
    split — the same rule an unattributed scan follows on the board.
    """
    if end_day < start_day:
        start_day, end_day = end_day, start_day
    if (end_day - start_day).days + 1 > PRINTED_MAX_DAYS:
        raise ValueError(
            f"Проміжок довший за {PRINTED_MAX_DAYS} днів. "
            "Виберіть коротший проміжок або відкрийте два."
        )

    start = day_bounds(start_day)[0]
    end = day_bounds(end_day)[1]
    in_range = (BatteryUnit.created_at >= start, BatteryUnit.created_at < end)

    total = int(
        (
            await db.execute(select(func.count()).select_from(BatteryUnit).where(*in_range))
        ).scalar_one()
    )

    by_battery = [
        {"battery_id": battery_id, "battery_name": name, "count": int(count)}
        for battery_id, name, count in (
            await db.execute(
                select(BatteryUnit.battery_id, BatteryConfig.name, func.count())
                .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
                .where(*in_range)
                .group_by(BatteryUnit.battery_id, BatteryConfig.name)
                .order_by(func.count().desc(), BatteryConfig.name)
            )
        ).all()
    ]

    by_worker = [
        {"worker_id": worker_id, "worker_name": full_name, "count": int(count)}
        for worker_id, full_name, count in (
            await db.execute(
                select(BatteryUnit.created_by_id, Worker.full_name, func.count())
                .join(Worker, Worker.id == BatteryUnit.created_by_id)
                .where(*in_range)
                .group_by(BatteryUnit.created_by_id, Worker.full_name)
                .order_by(func.count().desc(), Worker.full_name)
            )
        ).all()
    ]
    # What is left over is what nobody was credited with: the table was free
    # at the mint. Named rather than hidden, so the two columns add up.
    unattributed = total - sum(row["count"] for row in by_worker)

    runs_in_range = (LabelRun.created_at >= start, LabelRun.created_at < end)
    run_total, requested_total = (
        await db.execute(
            select(func.count(), func.coalesce(func.sum(LabelRun.requested), 0)).where(
                LabelRun.label_kind == UNIT_QR_KIND, *runs_in_range
            )
        )
    ).one()

    runs = [
        {
            "id": row.id,
            "created_at": _iso(row.created_at),
            "worker_id": row.actor_worker_id,
            # Null, never «картку видалено»: `actor_worker_id` is SET NULL,
            # so a deleted card and a table nobody held look the same here.
            # The card writes «нікому не зараховано» over both.
            "worker_name": row.full_name,
            "workplace_code": row.code,
            "printer_code": row.printer_code,
            "source": row.source,
            "requested": row.requested,
            "printed": row.printed,
            "unprinted": len(row.unprinted) if row.unprinted else 0,
        }
        for row in (
            await db.execute(
                select(
                    LabelRun.id,
                    LabelRun.created_at,
                    LabelRun.actor_worker_id,
                    Worker.full_name,
                    Workplace.code,
                    LabelRun.printer_code,
                    LabelRun.source,
                    LabelRun.requested,
                    LabelRun.printed,
                    LabelRun.unprinted,
                )
                .outerjoin(Worker, Worker.id == LabelRun.actor_worker_id)
                .outerjoin(Workplace, Workplace.id == LabelRun.workplace_id)
                .where(LabelRun.label_kind == UNIT_QR_KIND, *runs_in_range)
                .order_by(LabelRun.created_at.desc(), LabelRun.id.desc())
                .limit(PRINTED_RUNS_LIMIT)
            )
        ).all()
    ]

    return {
        "start": start_day.isoformat(),
        "end": end_day.isoformat(),
        "total": total,
        "unattributed": unattributed,
        "runs_total": int(run_total),
        "requested_total": int(requested_total),
        "runs_shown": len(runs),
        "runs_limit": PRINTED_RUNS_LIMIT,
        "by_battery": by_battery,
        "by_worker": by_worker,
        "runs": runs,
    }
