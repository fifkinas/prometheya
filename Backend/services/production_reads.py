"""What the scanned floor looks like: the board, the two books side by side, one person's day,
and the TV's four numbers (batch «З», the reading half of «З-4», 11.09.2026).

Read-only by construction. The station's writes live in
`services/production_service.py`; nothing here imports it, so the two halves
change independently and neither can make the other write.

A «day» is the Kyiv calendar day (`norms_service.day_bounds`, converted to UTC
once), and «on the day» means `scanned_at` inside it. Units are counted by
where they stand NOW (`current_stage`, a cache of the last accepted scan;
the floor's racks less the packs presumed gone on trucks, P-221);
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
from datetime import date, datetime, time, timedelta
from statistics import median
from typing import Any

from sqlalchemy import Date, Integer, String, and_, cast, column, func, or_, select, tuple_, values
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from core import tempo
from core.battery_colors import effective_color
from core.credit import CreditLine, PackEvent, charged_scan
from core.defects import producer_stage
from core.errors import ValidationError
from core.permissions import Permission
from core.printer_registry import UNIT_QR_KIND
from core.role_registry import SUPERVISOR_RANK, role_rank
from core.schemas import post_label
from core.security import permissions_for

# NOT_A_SERIAL is re-exported: the router and the tests read it from here.
from core.serials import NOT_A_SERIAL as NOT_A_SERIAL
from core.serials import pad_serial, serial_for_people
from core.shipped_presumption import NOTHING_SHIPPED, Group, Presumed, presume
from core.stealth import NO_MASK, StealthMask, stealth_mask
from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.models import (
    BatteryColorGroup,
    BatteryConfig,
    BatteryUnit,
    ErasedLabel,
    LabelRun,
    LabelRunItem,
    PresenceDay,
    ProductionOrder,
    ProductionOrderItem,
    ProductionOrderShipment,
    ProductionSettings,
    Shift,
    StageEvent,
    StageEventCorrection,
    UnitCorrection,
    Worker,
    WorkerPhoto,
    WorkLog,
    Workplace,
    WorkplaceBinding,
)
from services import credit_reads, norms_service, order_made, presence
from services.norms_service import (
    BOOK_STAGE_TASK,
    BOOK_TASKS,
    FAMILY_OF_TASK,
    LEGACY_TASK,
    ForemanKey,
    day_bounds,
    day_percent,
    foreman_net,
)
from services.order_route import ROUTE_COLUMNS, route_of_flags
from services.spec_order import name_sort_key, spec_priority_map, worker_sort_key

# Every stage a scan records. `assembled` joined them with «П-1»
# (20.09.2026), when the assembly table got a scanner of its own: until
# then the person who filled the holders was counted by no scan at all.
WORK_STAGES: tuple[str, ...] = (
    "assembled",
    "welded",
    "soldered",
    "tested_ok",
    "tested_defect",
)

# Every unit stage the flow board shows. Three are left out, each for its own
# reason. `scrapped`, because the shelf is kept finite by scrapping and a
# scrapped pack is no longer work in progress. `printed` and `discarded`,
# because neither is a pack: one is a label nobody has put on a holder yet
# and the other is one somebody threw away. Both belong to the card that
# counts paper (`printed_labels` below), not to the board the floor reads —
# the owner read the old first column as thirteen assembled packs on
# 19.09.2026 over thirteen printed stickers and said what it actually was.
#
# `assembled` is back in the board since «П-1» (20.09.2026), and now it is
# honest: a unit reaches that stage when somebody scans it on a filled
# holder, so the column counts packs waiting for the welder.
WIP_STAGES: tuple[str, ...] = (
    "assembled",
    "welded",
    "soldered",
    "ready",
    "defect",
)

# The tasks a person's credited day is told in («КЯ-3»), the line's order.
CREDIT_TASKS: tuple[str, ...] = ("assembly", "welding", "soldering", "testing")

# The name a reconciliation row carries once SET NULL has erased whose it was.
DELETED_CARD = "картку видалено"

# Every event but a desk decision (the module docstring): a table was involved,
# or the event did not come from the panel at all. A defect a work table found
# («КЯ-1», source `found`) is left out too: it happened at a table, but it is a
# pack put aside, not a pack tested -- counted, it would be the holder's testing
# work and the table's «scan» nobody was bound for.
_AT_A_TABLE = and_(
    or_(StageEvent.source != "manual", StageEvent.workplace_id.isnot(None)),
    StageEvent.source != "found",
)


def nobodys_work() -> tuple[ColumnElement[bool], ...]:
    """The scans «Не зараховано нікому» counts: work stages, nobody bound, `_AT_A_TABLE`.

    One definition for the board's number (`_binding_totals`), the runs that
    explain it (`unattributed_runs`, «КЯ-13») and the batch that credits them
    (`production_service.recredit_unattributed`), so the three cannot come to
    count different scans.
    """
    return (StageEvent.stage.in_(WORK_STAGES), StageEvent.worker_id.is_(None), _AT_A_TABLE)


def _is_work(source: str, workplace_id: int | None) -> bool:
    """`_AT_A_TABLE` for one row already read: the same two exclusions in Python."""
    if source == "found":
        return False
    return source != "manual" or workplace_id is not None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _event_counts() -> dict[str, int]:
    """The five scanned stages, and the labels a person printed.

    `printed` and `assembled` sit side by side on purpose, and they are two
    different facts about the same person's day: `printed` counts the labels
    the mint made for him, `assembled` counts the packs he scanned on filled
    holders. Before «П-1» (20.09.2026) only the first existed, and it was
    named after the second — which is what put «ЗІБРАНО 13» on the board over
    thirteen printed stickers (owner, 19.09.2026). The names are kept apart
    here so a person's own day and the people board cannot drift.
    """
    return {"printed": 0, **dict.fromkeys(WORK_STAGES, 0)}


async def _printed_on_the_day(db: AsyncSession, start: datetime, end: datetime) -> dict[int, int]:
    """How many labels each person printed that day, keyed by worker id.

    The credit is `battery_units.created_by_id`, which `create_units` takes
    from the table's open binding at the mint — on the phone path that is the
    person who pressed the button. A mint made while nobody held the table is
    credited to nobody and is left out here, as an unattributed scan is.

    Labels erased for good are folded back in by `printed_at` («П-8»): the row
    is gone, the printing is not, and nobody's figure for a past day may fall
    because somebody emptied the bin a month later.
    """
    printed: dict[int, int] = {}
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
    ).all():
        printed[int(worker_id)] = int(count)
    for worker_id, count in (
        await db.execute(
            select(ErasedLabel.printed_by_id, func.count())
            .where(
                ErasedLabel.printed_by_id.isnot(None),
                ErasedLabel.printed_at >= start,
                ErasedLabel.printed_at < end,
            )
            .group_by(ErasedLabel.printed_by_id)
        )
    ).all():
        printed[int(worker_id)] = printed.get(int(worker_id), 0) + int(count)
    return printed


async def _printed_by_battery(
    db: AsyncSession, worker_id: int, start: datetime, end: datetime
) -> list[dict[str, Any]]:
    """One person's printed labels of that day split by article, the largest first.

    The owner asked which models, and one bare number over three articles
    answers a different question. No norm stands behind either figure:
    `norms_service.TASKS` are the four work stages, and a printed label is
    paid by nothing — it is not work, it is a sticker.

    Erased labels are folded in by `printed_at` («П-8») and keyed by article
    id, so a card renamed since keeps one row instead of splitting in two: the
    live name wins, and the tombstone's text copy is used only for an article
    every live label of which has already been erased.
    """
    counts: dict[int, int] = {}
    names: dict[int, str] = {}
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
        )
    ).all():
        counts[int(battery_id)] = int(count)
        names[int(battery_id)] = name
    for battery_id, name, count in (
        await db.execute(
            select(ErasedLabel.battery_id, ErasedLabel.battery_name, func.count())
            .where(
                ErasedLabel.printed_by_id == worker_id,
                ErasedLabel.printed_at >= start,
                ErasedLabel.printed_at < end,
            )
            .group_by(ErasedLabel.battery_id, ErasedLabel.battery_name)
        )
    ).all():
        counts[int(battery_id)] = counts.get(int(battery_id), 0) + int(count)
        names.setdefault(int(battery_id), name)
    return [
        {"battery_id": battery_id, "battery_name": names[battery_id], "count": count}
        for battery_id, count in sorted(counts.items(), key=lambda row: (-row[1], names[row[0]]))
    ]


async def current_battery(db: AsyncSession) -> dict[str, Any] | None:
    """The `CurrentBattery` the floor is building, or None when nobody set one."""
    row = (
        await db.execute(
            select(
                BatteryConfig.id,
                BatteryConfig.name,
                BatteryConfig.display_name,
                # «КЯ-18»: today -- the floor's current card shows today's
                # norm, which the column caches (`services/battery_norms.py`).
                BatteryConfig.norm,
                BatteryConfig.norm_weld,
                BatteryConfig.revision,
                BatteryConfig.color_override,
                BatteryColorGroup.color.label("group_color"),
            )
            .join(ProductionSettings, ProductionSettings.current_battery_id == BatteryConfig.id)
            # «Ж-8»: outer, so a card with no colour group is still the current one.
            .outerjoin(BatteryColorGroup, BatteryColorGroup.id == BatteryConfig.color_group_id)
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
        "color": effective_color(row.group_color, row.color_override, row.revision),
    }


async def _binding_totals(db: AsyncSession, start: datetime, end: datetime) -> tuple[int, int]:
    """`(scans, scans nobody was bound for)` on the day, by the filter in the module docstring."""
    row = (
        await db.execute(
            select(func.count(), func.count().filter(*nobodys_work())).where(
                StageEvent.stage.in_(WORK_STAGES),
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
                _AT_A_TABLE,
            )
        )
    ).one()
    return int(row[0]), int(row[1])


# «КЯ-13»: two nobody's scans at one table this close are one run -- one
# person who sat down without signing in. A lunch or a change of shift is
# longer, and splits the day into the runs a corrector credits one by one.
UNATTRIBUTED_RUN_GAP_MINUTES = 30


async def unattributed_runs(db: AsyncSession, day: date) -> dict[str, Any]:
    """The day's «Не зараховано нікому», told by table and by run («КЯ-13», 30.10.2026).

    The scans are exactly the board's (`nobodys_work`), so `total` is the
    board's `unattributed`. A run is a table's nobody's scans in time order
    with no gap over `UNATTRIBUTED_RUN_GAP_MINUTES` between neighbours; a
    named person's scan at the same table neither splits nor joins a run, and
    no run names anybody -- these scans are nobody's by definition, so a
    hidden person is never on this read. A handheld scan with no table cannot
    be credited by table: it is counted in `without_table` and credited one
    at a time from the pack's timeline. `event_ids` lets that timeline find
    the run one of its scans belongs to.
    """
    start, end = day_bounds(day)
    rows = (
        await db.execute(
            select(
                StageEvent.id,
                StageEvent.workplace_id,
                StageEvent.stage,
                StageEvent.scanned_at,
                Workplace.code,
                Workplace.label_uk,
            )
            .outerjoin(Workplace, Workplace.id == StageEvent.workplace_id)
            .where(*nobodys_work(), StageEvent.scanned_at >= start, StageEvent.scanned_at < end)
            .order_by(StageEvent.workplace_id, StageEvent.scanned_at, StageEvent.id)
        )
    ).all()

    gap = timedelta(minutes=UNATTRIBUTED_RUN_GAP_MINUTES)
    tables: dict[int, dict[str, Any]] = {}
    without_table = 0
    last_at: dict[int, datetime] = {}
    for event_id, workplace_id, stage, scanned_at, code, label in rows:
        if workplace_id is None:
            without_table += 1
            continue
        table = tables.setdefault(
            workplace_id,
            {
                "workplace_id": workplace_id,
                "workplace_code": code,
                "workplace_label": label,
                "count": 0,
                "runs": [],
            },
        )
        previous = last_at.get(workplace_id)
        if previous is None or scanned_at - previous > gap:
            table["runs"].append(
                {"start": scanned_at, "end": scanned_at, "count": 0, "stages": {}, "event_ids": []}
            )
        run = table["runs"][-1]
        run["end"] = scanned_at
        run["count"] += 1
        run["stages"][stage] = run["stages"].get(stage, 0) + 1
        run["event_ids"].append(event_id)
        table["count"] += 1
        last_at[workplace_id] = scanned_at

    out = sorted(tables.values(), key=lambda t: (t["workplace_code"] or "", t["workplace_id"]))
    for table in out:
        for run in table["runs"]:
            run["start"] = _iso(run["start"])
            run["end"] = _iso(run["end"])
    return {
        "date": day.isoformat(),
        "total": len(rows),
        "without_table": without_table,
        "gap_minutes": UNATTRIBUTED_RUN_GAP_MINUTES,
        "tables": out,
    }


async def dashboard(
    db: AsyncSession,
    day: date,
    scope: set[int] | None = None,
    mask: StealthMask = NO_MASK,
) -> dict[str, Any]:
    """The foreman's floor for one day, in the contract's `Dashboard` shape.

    `people` is everybody with a work-stage scan on the day (a panel defect
    is not one, see the module docstring), plus — on today's board only —
    everybody holding a table now; `workplace_code` is that open binding, and
    a past day has none (a binding is a present-tense fact). Counts are every
    scan of the four stages, every pass: they are what the person scanned.
    `credit` is what the day is worth to them («КЯ-3», `core/credit.py`):
    first scans and redos, less the defects of theirs found on the day, per
    task — so a pass-through weld shows in `counts.welded` and not in
    `credit.welding`. `norm` is `norms_service.day_percent` over that net
    count, the whole day across every task.

    `scope` («КЯ-16», `person_scope`) narrows the names on the defect shelf
    and `mask` hides the hidden ones there; the router does both to `people`.
    Everything else here is a count or an article. None is the whole plant.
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

    # What left on a truck is not on the floor (P-221): the presumption takes
    # the shipped packs off the counts, and an article left with nothing
    # standing leaves the board.
    shipped = await presumed_shipped(db)
    for (battery_id, stage), gone in shipped.by_stage.items():
        if battery_id in wip and stage in WIP_STAGES:
            wip[battery_id][stage] = max(0, wip[battery_id][stage] - gone)
    wip = {
        battery_id: row
        for battery_id, row in wip.items()
        if any(row[stage] for stage in WIP_STAGES)
    }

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

    # Whose defects were found on the day («П-5»): the producer's, not the
    # tester's — the tester's hands are «Перевірено» on the same row.
    made_counts: dict[int, int] = defaultdict(int)
    defects_unattributed = 0
    for defect in await defects_made(db, start, end):
        if defect["made_by_id"] is None:
            defects_unattributed += 1
        else:
            made_counts[int(defect["made_by_id"])] += 1

    tempo_of, tempo_by_article = await _tempo(db, start, end)
    lines = await credit_reads.window_lines(db, start, end)

    # How long the oldest pack has stood on each rack («П-2»). A fact about
    # NOW, like the counts beside it, whatever day the board is opened on.
    ages = await rack_ages(db, shipped=shipped)
    for row in wip.values():
        row["ages"] = {
            stage: ages.get((row["battery_id"], stage), {"oldest_at": None, "over_week": 0})
            for stage in RACK_STAGES
        }

    return {
        "date": day.isoformat(),
        "current_battery": await current_battery(db),
        "wip": sorted(wip.values(), key=lambda r: (r["battery_name"], r["battery_id"])),
        "ready_today": ready_today,
        "defect_shelf": await _defect_shelf(db, scope, mask),
        "people": await _people(db, day, start, end, is_today, made_counts, tempo_of, lines),
        "unattributed": unattributed,
        "defects_unattributed": defects_unattributed,
        "tempo_by_article": tempo_by_article,
    }


async def _defect_shelf(
    db: AsyncSession, scope: set[int] | None = None, mask: StealthMask = NO_MASK
) -> list[dict[str, Any]]:
    """Units on the defect shelf, newest defect first, each with who found it and when.

    `defect_at` and `found_by_name` are the unit's LATEST `tested_defect`
    event: a pack re-tested on the shelf and failed again was found again.
    A pack in `defect` with no such event (only a hand-edited row could be)
    falls back to its own creation time and no name.

    «КЯ-16»: who made the defect and who found it are people's work, so both
    read «інша дільниця» outside `scope`; the pack stays on everybody's shelf.
    A hidden person reads «приховано» there, by `mask` («Ж-15c»).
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

    found: dict[int, tuple[datetime, str | None, str | None]] = {}
    for unit_id, scanned_at, finder_id, full_name, source, table in (
        await db.execute(
            select(
                StageEvent.unit_id,
                StageEvent.scanned_at,
                StageEvent.worker_id,
                Worker.full_name,
                StageEvent.source,
                Workplace.label_uk,
            )
            .outerjoin(Worker, Worker.id == StageEvent.worker_id)
            .outerjoin(Workplace, Workplace.id == StageEvent.workplace_id)
            .where(
                StageEvent.unit_id.in_([u.id for u in units]),
                StageEvent.stage == "tested_defect",
            )
            .order_by(StageEvent.unit_id, StageEvent.scanned_at.desc(), StageEvent.id.desc())
            .distinct(StageEvent.unit_id)
        )
    ).all():
        # «КЯ-1»: a defect found at a work table names that table, so the
        # shelf can say «знайшов(ла) на столі …» rather than a tester's word.
        found[unit_id] = (
            scanned_at,
            _within(scope, finder_id, mask.person(finder_id, full_name))[1],
            table if source == "found" else None,
        )

    made = await _producers(
        db,
        [
            (u.id, u.rework_pass, stage)
            for u in units
            if (stage := producer_stage(u.defect_stage)) is not None
        ],
    )

    shelf: list[dict[str, Any]] = []
    for u in units:
        defect_at, found_by, found_at_table = found.get(u.id, (u.created_at, None, None))
        made_stage = producer_stage(u.defect_stage)
        made_by = made.get((u.id, u.rework_pass, made_stage), (None, None)) if made_stage else None
        if made_by is not None:
            made_by = _within(scope, made_by[0], mask.person(*made_by))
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
                "found_at_table": found_at_table,
                "made_stage": made_stage,
                "made_by_name": made_by[1] if made_by else None,
            }
        )
    shelf.sort(key=lambda r: (r["defect_at"], r["id"]), reverse=True)
    for row in shelf:
        row["defect_at"] = _iso(row["defect_at"])
    return shelf


def _empty_credit() -> dict[str, int]:
    return {**dict.fromkeys(CREDIT_TASKS, 0), "redos": 0, "debits": 0}


def _credit_of(lines: list[CreditLine]) -> dict[int, dict[str, int]]:
    """worker → the net count per task, and how many redos and debits went into it."""
    out: dict[int, dict[str, int]] = defaultdict(_empty_credit)
    for line in lines:
        row = out[line.worker_id]
        row[line.task] += line.delta
        if line.kind == "redo":
            row["redos"] += 1
        elif line.kind == "debit":
            row["debits"] += 1
    return out


async def _people(
    db: AsyncSession,
    day: date,
    start: datetime,
    end: datetime,
    is_today: bool,
    made_counts: dict[int, int] | None = None,
    tempo_of: dict[int, dict[str, Any]] | None = None,
    lines: list[CreditLine] | None = None,
) -> list[dict[str, Any]]:
    defects_of = made_counts or {}
    tempos = tempo_of or {}
    if lines is None:
        lines = await credit_reads.window_lines(db, start, end)
    credit_of = _credit_of(lines)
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

    # A person whose defect was found today is on today's board even with no
    # scan of their own on it: that defect is theirs to see — and so is its −1.
    ids = sorted(set(counts) | set(tables) | set(defects_of) | set(credit_of))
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

    norms = await norms_service.day_norms(db, day, list(workers), now_kyiv(), lines)
    ranks = await spec_priority_map(db)
    people: list[dict[str, Any]] = []
    # «Посада → прізвище → id» (invariant 28): output never enters the order.
    for worker in sorted(workers.values(), key=lambda w: worker_sort_key(ranks, w)):
        percent, without_norm = day_percent(norms[worker.id])
        # The board is a shared screen and draws no hryvnia (`clockLines(_, false)`);
        # since «КЯ-4» a senior reads it too, so the premium is not sent at all.
        clock = norms[worker.id]["clock"]
        people.append(
            {
                "worker_id": worker.id,
                "full_name": worker.full_name,
                "post_label": post_label(worker.specialization) or None,
                "photo_version": photos.get(worker.id),
                "workplace_code": tables.get(worker.id),
                "counts": counts.get(worker.id, _event_counts()),
                # «КЯ-3»: what the day is worth to the person — first scans and
                # redos, less the defects of theirs found on it.
                "credit": credit_of.get(worker.id, _empty_credit()),
                "defects_made": defects_of.get(worker.id, 0),
                "tempo": tempos.get(worker.id),
                "last_scan_at": _iso(last_scan.get(worker.id)),
                # «У-5»: «до норми» for the task the person is on now.
                "norm": {
                    "percent": percent,
                    "without_norm": without_norm,
                    "clock": norms_service.clock_without_money(clock) if clock else None,
                },
            }
        )
    return people


def assembly_scans_of(
    worker_id: int, start: datetime, end: datetime
) -> tuple[ColumnElement[bool], ...]:
    """One person's «Зібрано» scans in [start, end), exactly as `_people` counts them.

    The people board's `counts.assembled` is the work-stage count of
    `_people` for the stage `assembled`: the person's own scans, every pass,
    `_AT_A_TABLE`. The table's screen («Р-27w-1», P-217 W7) and its feed
    «Мій день» read the same scans through this one filter, so the big figure
    at the table and the panel's row for the same person can never disagree.
    Column order follows `ix_stage_events_worker_scanned` (invariant 20).
    """
    return (
        StageEvent.worker_id == worker_id,
        StageEvent.scanned_at >= start,
        StageEvent.scanned_at < end,
        StageEvent.stage == "assembled",
        _AT_A_TABLE,
    )


async def assembled_on(db: AsyncSession, worker_id: int, day: date) -> int:
    """How many packs one person scanned «Зібрано» on one Kyiv day (`assembly_scans_of`)."""
    start, end = day_bounds(day)
    count = await db.scalar(
        select(func.count(StageEvent.id)).where(*assembly_scans_of(worker_id, start, end))
    )
    return int(count or 0)


def masked_people(rows: list[dict[str, Any]], mask: StealthMask) -> list[dict[str, Any]]:
    """The board's people as this reader may read them (`core.stealth`, «КЯ-13»).

    A hidden person below the stealth gate is «приховано» with no id, no post
    and no photo, as a pack's timeline names him since «КЯ-10»; his figures
    stay, because the output is the plant's and only the person is masked.
    Applied last, after the scope and the idle marks have read the ids.
    """
    for row in rows:
        if mask.hides(row["worker_id"]):
            row.update(worker_id=None, full_name=mask.word, post_label=None, photo_version=None)
    return rows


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
                StageEvent.stage.in_(tuple(BOOK_STAGE_TASK)),
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
                StageEvent.pass_no == 1,
                StageEvent.worker_id.isnot(None),
            )
            .group_by(StageEvent.worker_id, BatteryConfig.name, StageEvent.stage)
        )
    ).all():
        scanned[(worker_id, name, BOOK_STAGE_TASK[stage])] += int(count)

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
            BOOK_TASKS.index(r["task"]),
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


# The dual run's exit («З-10»): five working days in a row on which at least
# 95 % of the scans were credited to a person and no row of «Звірка» differs
# from the foreman's book by more than 2 % of it. The three numbers are the
# plan's, and percents are whole numbers so every comparison is in integers —
# a bind rate rounded for display must never pass a day that missed by a hair.
EXIT_DAYS = 5
EXIT_BIND_PERCENT = 95
EXIT_DELTA_PERCENT = 2
# How far back the read looks for those five days. A month: a pilot that
# paused longer than that starts its count again, which is the honest reading.
EXIT_LOOKBACK_DAYS = 31


def _over_delta(row: dict[str, Any]) -> bool:
    """A row past the exit's 2 %, measured against the foreman's book, which pays.

    A row the foreman never wrote (`foreman == 0`) is over by construction:
    every scan of it is a difference.
    """
    return bool(abs(row["delta"]) * 100 > EXIT_DELTA_PERCENT * row["foreman"])


def _share(row: dict[str, Any]) -> float | None:
    """`|delta| / foreman` for the screen; None where the foreman wrote nothing."""
    return round(abs(row["delta"]) / row["foreman"], 4) if row["foreman"] else None


async def _book_days(db: AsyncSession, first: date, last: date) -> list[date]:
    """The Kyiv days in `[first, last]` that either book holds something for, newest first.

    A scan day by the filter `_binding_totals` counts (a work stage at a
    table), a foreman day by a welding or soldering row in a shift of that
    date. This is what «a working day» means to the exit: a day the plant
    worked and nobody wrote in either book is invisible to it, and so is a
    Sunday nobody worked.
    """
    start, _ = day_bounds(first)
    _, end = day_bounds(last)
    scan_day = cast(func.timezone(KYIV_TZ.key, StageEvent.scanned_at), Date)
    scan_days = (
        await db.execute(
            select(scan_day)
            .where(
                StageEvent.stage.in_(WORK_STAGES),
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
                _AT_A_TABLE,
            )
            .group_by(scan_day)
        )
    ).scalars()
    foreman_days = (
        await db.execute(
            select(Shift.date)
            .join(WorkLog, WorkLog.shift_id == Shift.id)
            .where(
                Shift.date >= first,
                Shift.date <= last,
                WorkLog.task_type.in_(tuple(LEGACY_TASK)),
            )
            .group_by(Shift.date)
        )
    ).scalars()
    return sorted({*scan_days, *foreman_days}, reverse=True)


async def exit_read(db: AsyncSession, today: date, mask: StealthMask = NO_MASK) -> dict[str, Any]:
    """Whether the dual run may end: the last five working days before today, each judged.

    Today is never one of them — the foreman's book for it is closed at the
    end of the shift, so a morning read would fail a day that is not over.
    A day passes when both hold: the scans credited to a person are at least
    `EXIT_BIND_PERCENT` of all of them (a day with no scans fails — the scan
    book was not kept), and no row of `reconcile` is past `EXIT_DELTA_PERCENT`
    (`_over_delta`). The worst row is named, because the plan asks for every
    larger difference to be explained by a person and this is the row to ask
    about, unless `mask` hides the person («Ж-15c»). `streak` counts passing
    days from the newest back to the first failure; `passed` is all five
    present and passing.
    """
    last = today - timedelta(days=1)
    first = today - timedelta(days=EXIT_LOOKBACK_DAYS)
    days: list[dict[str, Any]] = []
    for day in (await _book_days(db, first, last))[:EXIT_DAYS]:
        rows = (await reconcile(db, day))["rows"]
        start, end = day_bounds(day)
        all_scans, unattributed = await _binding_totals(db, start, end)
        bound = all_scans - unattributed
        bind_ok = all_scans > 0 and bound * 100 >= EXIT_BIND_PERCENT * all_scans
        over = [row for row in rows if _over_delta(row)]
        worst = max(
            rows,
            key=lambda r: abs(r["delta"]) / r["foreman"] if r["foreman"] else float("inf"),
            default=None,
        )
        days.append(
            {
                "date": day.isoformat(),
                "scans": all_scans,
                "bound": bound,
                "bind_rate": round(bound / all_scans, 4) if all_scans else None,
                "bind_ok": bind_ok,
                "rows": len(rows),
                "rows_over": len(over),
                "worst": (
                    masked_people([{**worst, "share": _share(worst)}], mask)[0]
                    if worst is not None and worst["delta"] != 0
                    else None
                ),
                "delta_ok": not over,
                "passed": bind_ok and not over,
            }
        )

    streak = 0
    for day_read in days:
        if not day_read["passed"]:
            break
        streak += 1
    return {
        "needed": EXIT_DAYS,
        "bind_percent": EXIT_BIND_PERCENT,
        "delta_percent": EXIT_DELTA_PERCENT,
        "lookback_days": EXIT_LOOKBACK_DAYS,
        "days": days,
        "streak": streak,
        "passed": len(days) == EXIT_DAYS and streak == EXIT_DAYS,
    }


async def _label_slices(
    db: AsyncSession, worker_id: int, start: datetime, end: datetime, printed: int
) -> dict[str, Any]:
    """What became of the labels one person printed that day.

    Five figures over one set, so the card on the phone adds up. `printed` is
    every label the mint made for them, erased ones included («П-8»);
    `unused` the ones still lying at stage `printed`; `discarded` the ones
    they or the brigadier threw in the bin; `erased` the ones erased for
    good; and `scanned` is the remainder — a label that is none of the other
    three has been put on a filled holder and scanned at least once.

    `scanned` is derived rather than counted from `assembled` events on
    purpose: a pack sent back for rework carries no `assembled` event at its
    new pass until somebody scans it again, and counting events would drop it
    out of the figures altogether. `unused` is counted the way the discard
    button selects — units standing at stage `printed` — and the serials come
    with it, so the list the person ticks is exactly what the button will
    take, never one label more.
    """
    by_stage = {
        stage: int(count)
        for stage, count in (
            await db.execute(
                select(BatteryUnit.current_stage, func.count())
                .where(
                    BatteryUnit.created_by_id == worker_id,
                    BatteryUnit.created_at >= start,
                    BatteryUnit.created_at < end,
                    BatteryUnit.current_stage.in_(("printed", "discarded")),
                )
                .group_by(BatteryUnit.current_stage)
            )
        ).all()
    }
    erased = int(
        (
            await db.execute(
                select(func.count())
                .select_from(ErasedLabel)
                .where(
                    ErasedLabel.printed_by_id == worker_id,
                    ErasedLabel.printed_at >= start,
                    ErasedLabel.printed_at < end,
                )
            )
        ).scalar_one()
    )
    unused_serials = list(
        (
            await db.execute(
                select(BatteryUnit.serial)
                .where(
                    BatteryUnit.created_by_id == worker_id,
                    BatteryUnit.created_at >= start,
                    BatteryUnit.created_at < end,
                    BatteryUnit.current_stage == "printed",
                )
                .order_by(BatteryUnit.serial)
            )
        )
        .scalars()
        .all()
    )
    discarded = by_stage.get("discarded", 0)
    return {
        "printed": printed,
        "scanned": printed - discarded - erased - len(unused_serials),
        "discarded": discarded,
        "erased": erased,
        "unused": len(unused_serials),
        "unused_serials": unused_serials,
    }


async def worker_day(
    db: AsyncSession, worker_id: int, day: date, viewer: Worker | None = None
) -> dict[str, Any] | None:
    """One person's scans on one day, newest first, or None when the card does not exist.

    Every event of theirs is listed, reprints and panel defects included,
    because it is their history. `counts` covers the five work stages, every
    pass, and leaves desk decisions out: a defect marked at a desk is not a
    scan, and the number agrees with the same person's row on the board.
    `assembled` joined them with «П-1» (20.09.2026), and it is credited by the
    binding like every other scan: the person who scans a filled holder is not
    always the person the label was printed for.

    The sixth count, `printed`, comes from the units themselves and is split
    by article beside it — minting a label leaves no scan to count. What
    became of those labels is `labels`, which the phone draws as a card of its
    own, so one screen never says «зібрано» twice about two different things.

    «КЯ-15» (the day drawn as a strip): every event says which pile it is in
    (`batch_head`, the first event's id, a run's untimed first pile included),
    whether it is counted (`counted`, the rule of `counts`), its stage
    `family`, its table's `workplace_label`, its article's id
    and «Ж-8» colour; beside the events come the plant's breaks in force that
    day (`breaks_schedule`), the norm per stage family of the day's articles
    (`family_norms`, `norm_articles`), the day's percent and its balance Δ
    (`day_norm`) and the attendance mark with the door's first entry
    (`attendance`). A `viewer` below the stealth gate asking for a hidden
    person gets None -- the card is answered as missing, never as hidden, by
    the mask a pack's timeline uses («КЯ-10»). The person's own phone passes
    no viewer: nobody is hidden from himself.
    """
    if viewer is not None and (await stealth_mask(db, viewer)).hides(worker_id):
        return None
    worker = (
        await db.execute(select(Worker.id, Worker.full_name).where(Worker.id == worker_id))
    ).first()
    if worker is None:
        return None

    start, end = day_bounds(day)
    events = []
    timed: list[tempo.TempoEvent] = []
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
                Workplace.label_uk,
                StageEvent.scanned_at,
                StageEvent.source,
                StageEvent.defect_reason,
                StageEvent.defect_stage,
                BatteryUnit.battery_id,
                BatteryConfig.revision,
                BatteryConfig.color_override,
                BatteryColorGroup.color.label("group_color"),
            )
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .outerjoin(BatteryColorGroup, BatteryColorGroup.id == BatteryConfig.color_group_id)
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
        counted = row.stage in counts and _is_work(row.source, row.workplace_id)
        if counted:
            counts[row.stage] += 1
        timed.append(
            tempo.TempoEvent(
                key=row.id,
                stage=row.stage,
                workplace_id=row.workplace_id,
                scanned_at=row.scanned_at,
                source=row.source,
            )
        )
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
                "counted": counted,
                # The stage family the strip colours a tick by (`core.tempo`).
                "family": tempo.FAMILY_OF_STAGE.get(row.stage),
                "workplace_label": row.label_uk,
                "battery_id": row.battery_id,
                "battery_color": effective_color(row.group_color, row.color_override, row.revision),
            }
        )
    # «П-6»: each row says how long its pack took after the previous scan of
    # the same run, and whether that gap was a break by the person's median.
    # «КЯ-11»: a pile scanned in one go shares the gap before it, per unit,
    # and its first row carries the pile's size and the one break mark.
    breaks = await norms_service.break_spans(db, day, day) if timed else []
    marks = tempo.marked_intervals(timed, breaks)
    heads = tempo.batch_heads(timed)
    for event in events:
        mark = marks.get(event["id"])
        event["interval_seconds"] = mark.seconds if mark else None
        event["is_break"] = mark.is_break if mark else False
        event["batch_size"] = mark.batch_size if mark else None
        event["batch_head"] = heads.get(event["id"])
    by_battery = await _printed_by_battery(db, worker_id, start, end)
    counts["printed"] = sum(row["count"] for row in by_battery)
    norm_day = (await norms_service.day_norms(db, day, [worker_id]))[worker_id]
    return {
        **await _day_frame(db, worker_id, day, norm_day, _sees_door(viewer, worker_id)),
        "worker": {"id": worker.id, "full_name": worker.full_name},
        "events": events,
        "counts": counts,
        "tempo": tempo.person_tempo(timed, breaks),
        # «КЯ-11»: the day's piles, so the habit is visible — «пачками по 7, 5, 7».
        "batch_sizes": tempo.batch_sizes(timed),
        "printed_by_battery": by_battery,
        "labels": await _label_slices(db, worker_id, start, end, counts["printed"]),
    }


def _clock(value: time) -> str:
    return value.strftime("%H:%M")


def _sees_door(viewer: Worker | None, worker_id: int) -> bool:
    """Whether the day's strip may carry the door's time («КЯ-15»).

    The door's own reads (`api/routers/door_events.py`) are a rank door
    (`_door_rank`, `RequireRank(SUPERVISOR_RANK)`) AND a VIEW_ALL_LOGS door
    (`_view`), and the strip applies both, through `permissions_for` -- the
    helper `RequirePermission` itself reads, so the two cannot drift. Short of
    either, another person's door time stays null and the strip starts from
    the first scan. A person reading their own day sees their own door
    (`self_production` passes the person as the viewer); no viewer is never a
    grant.
    """
    if viewer is None:
        return False
    if viewer.id == worker_id:
        return True
    return role_rank(
        viewer.system_role
    ) >= SUPERVISOR_RANK and Permission.VIEW_ALL_LOGS in permissions_for(viewer)


async def _day_frame(
    db: AsyncSession,
    worker_id: int,
    day: date,
    norm_day: norms_service.NormDay,
    sees_door: bool,
) -> dict[str, Any]:
    """What the day's strip is drawn against («КЯ-15»): breaks, norms, the mark.

    `breaks_schedule` is every `work_breaks` row in force that day
    (`BreakRule.in_force`, the rule the tempo and the door read), deducted or
    not, by its own name. `family_norms` is the article's norm per stage family when
    the day's articles of that family share one (None when they differ or
    one has none -- `norm_articles` then says each), straight from
    `day_norms`, never a second formula. `day_norm` is the people board's
    percent and the balance's Δ of the day (`norm_balance.day_delta`).
    `attendance` is the settled mark (`presence.marks_of`, the one merge
    rule) and the door's first entry, or None when neither exists. The
    door's time is left out (and does not make the block exist) unless
    `sees_door` (`_sees_door`, the door reads' own rank rule).
    """
    # Imported here: norm_balance reaches foreman_service, which reaches
    # production_service, which imports this module.
    from services.norm_balance import day_delta

    schedule = [
        {
            "name": rule.name,
            "start": _clock(rule.starts),
            "end": _clock(rule.ends),
            "deducted": rule.deducted,
        }
        for rule in await presence.load_breaks(db)
        if rule.in_force(day)
    ]
    norms: dict[str, int | None] = {}
    articles: list[dict[str, Any]] = []
    for task in norm_day["tasks"]:
        family = FAMILY_OF_TASK[task["task"]]
        values = {article["norm"] for article in task["articles"]}
        norms[family] = next(iter(values)) if len(values) == 1 else None
        articles.extend(
            {
                "family": family,
                "battery_name": article["battery_name"],
                "count": article["count"],
                "norm": article["norm"],
            }
            for article in task["articles"]
        )
    percent, without_norm = day_percent(norm_day)

    mark = (await presence.marks_of(db, day, day, [worker_id])).get((worker_id, day))
    door = (
        (
            await db.execute(
                select(PresenceDay.first_in).where(
                    PresenceDay.worker_id == worker_id, PresenceDay.day == day
                )
            )
        ).scalar_one_or_none()
        if sees_door
        else None
    )
    attendance = None
    if mark is not None or door is not None:
        attendance = {
            "is_present": bool(mark["is_present"]) if mark is not None else None,
            "hours": int(mark["hours"] or 0) if mark is not None else None,
            "minutes": int(mark["minutes"] or 0) if mark is not None else None,
            "start": _iso(door),
        }
    return {
        "breaks_schedule": schedule,
        "family_norms": norms,
        "norm_articles": articles,
        "day_norm": {
            "percent": None if percent is None else round(percent, 1),
            "without_norm": without_norm,
            "delta_percent": day_delta(norm_day),
            "source": norm_day["source"],
        },
        "attendance": attendance,
    }


async def worker_scan_days(
    db: AsyncSession, worker_id: int, first: date, last: date, viewer: Worker | None = None
) -> list[dict[str, Any]] | None:
    """The Kyiv days of `[first, last]` on which the person has a counted scan («КЯ-15»).

    `[{day, count}]`, oldest first -- what the day picker's arrows skip
    through, so ‹ and › never land on an empty day. `count` is the rule of
    `worker_day`'s `counts` (`_AT_A_TABLE`, the work stages). None for a card
    that does not exist and, for a `viewer` below the stealth gate, for a
    hidden one: the same answer `worker_day` gives.
    """
    if viewer is not None and (await stealth_mask(db, viewer)).hides(worker_id):
        return None
    if not await worker_exists(db, worker_id):
        return None
    start, _ = day_bounds(first)
    _, end = day_bounds(last)
    scan_day = cast(func.timezone(KYIV_TZ.key, StageEvent.scanned_at), Date)
    rows = (
        await db.execute(
            select(scan_day, func.count())
            .where(
                StageEvent.worker_id == worker_id,
                StageEvent.stage.in_(WORK_STAGES),
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
                _AT_A_TABLE,
            )
            .group_by(scan_day)
            .order_by(scan_day)
        )
    ).all()
    return [{"day": value.isoformat(), "count": int(count)} for value, count in rows]


async def _tempo(
    db: AsyncSession, start: datetime, end: datetime
) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """The day's tempo per person and per article × stage family («П-6»).

    Per person: `core.tempo.person_tempo` over their own events, or no key at
    all under two intervals. Per article: the median of everybody's intervals
    on packs of that article — the time a pack took is charged to the pack
    that closed the interval — with each person's own breaks left out first,
    because an article timed on two packs and a lunch would read the lunch.
    A row needs two intervals, like a person's figure.
    """
    per_worker: dict[int, list[tempo.TempoEvent]] = defaultdict(list)
    names: dict[int, str] = {}
    for row in (
        await db.execute(
            select(
                StageEvent.id,
                StageEvent.worker_id,
                StageEvent.stage,
                StageEvent.workplace_id,
                StageEvent.scanned_at,
                StageEvent.source,
                BatteryUnit.battery_id,
                BatteryConfig.name,
            )
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .where(
                StageEvent.stage.in_(WORK_STAGES),
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
                StageEvent.worker_id.isnot(None),
            )
        )
    ).all():
        names[row.battery_id] = row.name
        per_worker[row.worker_id].append(
            tempo.TempoEvent(
                key=row.id,
                stage=row.stage,
                workplace_id=row.workplace_id,
                scanned_at=row.scanned_at,
                source=row.source,
                battery_id=row.battery_id,
            )
        )

    people: dict[int, dict[str, Any]] = {}
    article_seconds: dict[tuple[int, str], list[float]] = defaultdict(list)
    article_people: dict[tuple[int, str], set[int]] = defaultdict(set)
    # «КЯ-11»: the board's day is one Kyiv day; its deducted breaks come off
    # a gap before the gap is shared among a pile's units.
    day = start.astimezone(KYIV_TZ).date()
    breaks = await norms_service.break_spans(db, day, day) if per_worker else []
    for worker_id, events in per_worker.items():
        figure = tempo.person_tempo(events, breaks)
        if figure is not None:
            people[worker_id] = figure
        for family, family_intervals in tempo.by_family(events, breaks).items():
            for interval in tempo.without_breaks(family_intervals):
                battery_id = interval.event.battery_id
                assert battery_id is not None  # noqa: S101 — every event above carries one
                article_seconds[(battery_id, family)].append(interval.seconds)
                article_people[(battery_id, family)].add(worker_id)

    by_article: list[dict[str, Any]] = []
    for (battery_id, family), seconds in article_seconds.items():
        if len(seconds) < tempo.MIN_INTERVALS:
            continue
        by_article.append(
            {
                "battery_id": battery_id,
                "battery_name": names[battery_id],
                "stage": family,
                "median_seconds": float(median(seconds)),
                "n": len(seconds),
                "people": len(article_people[(battery_id, family)]),
            }
        )
    by_article.sort(
        key=lambda r: (r["battery_name"], r["battery_id"], tempo.FAMILY_ORDER.index(r["stage"]))
    )
    return people, by_article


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
    """Today's four floor counts for «Огляд» — aggregates only, no names, no ids.

    Read through `GET /director/production-today` behind `view_all_logs`; it was
    the sessionless TV's until «M2-31».

    `assembled`, `welded`, `soldered` and `ready` are today's assembled,
    welded, soldered and tested_ok events, every pass (a rework weld is a weld
    the floor did).

    The first tile counted today's minted labels under the word «Зібрано» and
    was taken off the wall («П-0», 19.09.2026): a screen the whole shop reads
    must not show printed paper as output. It is back with «П-1» (20.09.2026)
    counting what it was always named for — packs scanned on a filled holder
    at the assembly table. For the first days after that deploy it reads below
    «Зварено», because the racks filled before it drain through welding
    without ever having been scanned at assembly. That is the truth about
    those racks, not a fault in the tile.
    """
    start, end = day_bounds(today_kyiv())
    by_stage = {
        stage: int(count)
        for stage, count in (
            await db.execute(
                select(StageEvent.stage, func.count())
                .where(
                    StageEvent.stage.in_(("assembled", "welded", "soldered", "tested_ok")),
                    StageEvent.scanned_at >= start,
                    StageEvent.scanned_at < end,
                )
                .group_by(StageEvent.stage)
            )
        ).all()
    }
    return {
        "assembled": by_stage.get("assembled", 0),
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


def _label_range(start_day: date, end_day: date) -> tuple[date, date, datetime, datetime]:
    """The Kyiv bounds of a label card's range, or a refusal naming the ceiling.

    Shared by the three reads below, so «Надруковано етикеток», «Викинуті» and
    «Стерті» cannot come to disagree about how far back one question reaches.
    """
    if end_day < start_day:
        start_day, end_day = end_day, start_day
    if (end_day - start_day).days + 1 > PRINTED_MAX_DAYS:
        raise ValueError(
            f"Проміжок довший за {PRINTED_MAX_DAYS} днів. "
            "Виберіть коротший проміжок або відкрийте два."
        )
    return start_day, end_day, day_bounds(start_day)[0], day_bounds(end_day)[1]


async def printed_labels(
    db: AsyncSession, start_day: date, end_day: date, mask: StealthMask = NO_MASK
) -> dict[str, Any]:
    """How many unit labels were printed over a range, and by whom, for what, when.

    «П-0», 19.09.2026. The floor board used to carry this count in its first
    column under the word «Зібрано», and the owner read it for what it said:
    thirteen assembled packs, where thirteen stickers had come off a printer.
    Printing is not assembly — a label is a blank until somebody puts it on a
    filled holder and scans it («П-1», 20.09.2026) — so the number lives here
    instead, off the board the shop floor reads, on the tab where tables and
    printers are managed.

    Three sources, because they answer three questions. `battery_units` is the
    labels themselves: every minted serial, split by article and by the person
    the table was bound to. `erased_labels` is all that is left of the ones
    erased for good, folded into `total` and both splits by `printed_at`
    («П-8»), so emptying the bin never rewrites how much paper a past day
    spent. `label_runs` is the presses of the button: who asked for how many,
    on which machine, from which screen — and `printed` against `requested`,
    so a run that half came out is visible as one.

    Beside `total` stand three figures that say what became of the paper.
    `unscanned`: labels still standing at stage `printed` — nobody has put
    them on a filled holder. `discarded`: labels in the bin, which a
    brigadier can hand back. `erased`: labels erased for good, gone from
    `battery_units` and counted here from the tombstone. `total` is the sum of
    the article split and does not move when one of the three does.

    A unit whose card has been deleted keeps its row (`battery_id` is RESTRICT,
    so it cannot be), and a unit minted while nobody held the table is counted
    in the totals and in the article split but belongs to nobody in the person
    split — the same rule an unattributed scan follows on the board. The
    people `mask` hides are ONE row of that split, «приховано» with no id and
    their labels added up («Ж-15c»): the paper is the plant's, and two nameless
    rows would say how many of them there are.
    """
    start_day, end_day, start, end = _label_range(start_day, end_day)
    in_range = (BatteryUnit.created_at >= start, BatteryUnit.created_at < end)
    erased_in_range = (ErasedLabel.printed_at >= start, ErasedLabel.printed_at < end)

    erased = int(
        (
            await db.execute(select(func.count()).select_from(ErasedLabel).where(*erased_in_range))
        ).scalar_one()
    )
    total = (
        int(
            (
                await db.execute(select(func.count()).select_from(BatteryUnit).where(*in_range))
            ).scalar_one()
        )
        + erased
    )
    by_state = {
        stage: int(count)
        for stage, count in (
            await db.execute(
                select(BatteryUnit.current_stage, func.count())
                .where(BatteryUnit.current_stage.in_(("printed", "discarded")), *in_range)
                .group_by(BatteryUnit.current_stage)
            )
        ).all()
    }

    battery_counts: dict[int, int] = {}
    battery_names: dict[int, str] = {}
    for battery_id, name, count in (
        await db.execute(
            select(BatteryUnit.battery_id, BatteryConfig.name, func.count())
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .where(*in_range)
            .group_by(BatteryUnit.battery_id, BatteryConfig.name)
        )
    ).all():
        battery_counts[int(battery_id)] = int(count)
        battery_names[int(battery_id)] = name
    for battery_id, name, count in (
        await db.execute(
            select(ErasedLabel.battery_id, ErasedLabel.battery_name, func.count())
            .where(*erased_in_range)
            .group_by(ErasedLabel.battery_id, ErasedLabel.battery_name)
        )
    ).all():
        battery_counts[int(battery_id)] = battery_counts.get(int(battery_id), 0) + int(count)
        battery_names.setdefault(int(battery_id), name)
    by_battery = [
        {"battery_id": battery_id, "battery_name": battery_names[battery_id], "count": count}
        for battery_id, count in sorted(
            battery_counts.items(), key=lambda row: (-row[1], battery_names[row[0]])
        )
    ]

    worker_counts: dict[int | None, int] = {}
    worker_names: dict[int | None, str] = {}
    for worker_id, full_name, count in (
        await db.execute(
            select(BatteryUnit.created_by_id, Worker.full_name, func.count())
            .join(Worker, Worker.id == BatteryUnit.created_by_id)
            .where(*in_range)
            .group_by(BatteryUnit.created_by_id, Worker.full_name)
        )
    ).all():
        shown_id, shown_name = mask.person(worker_id, full_name)
        worker_counts[shown_id] = worker_counts.get(shown_id, 0) + int(count)
        worker_names[shown_id] = shown_name or ""
    for worker_id, full_name, count in (
        await db.execute(
            select(
                ErasedLabel.printed_by_id,
                func.coalesce(Worker.full_name, ErasedLabel.printed_by_name),
                func.count(),
            )
            .outerjoin(Worker, Worker.id == ErasedLabel.printed_by_id)
            .where(ErasedLabel.printed_by_id.isnot(None), *erased_in_range)
            .group_by(
                ErasedLabel.printed_by_id,
                func.coalesce(Worker.full_name, ErasedLabel.printed_by_name),
            )
        )
    ).all():
        shown_id, shown_name = mask.person(worker_id, full_name)
        worker_counts[shown_id] = worker_counts.get(shown_id, 0) + int(count)
        worker_names.setdefault(shown_id, shown_name or "")
    by_worker = [
        {"worker_id": worker_id, "worker_name": worker_names[worker_id], "count": count}
        for worker_id, count in sorted(
            worker_counts.items(), key=lambda row: (-row[1], worker_names[row[0]])
        )
    ]
    # What is left over is what nobody was credited with: the table was free
    # at the mint. Named rather than hidden, so the two columns add up.
    unattributed = total - sum(worker_counts.values())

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
            "worker_id": mask.person(row.actor_worker_id, row.full_name)[0],
            # Null, never «картку видалено»: `actor_worker_id` is SET NULL,
            # so a deleted card and a table nobody held look the same here.
            # The card writes «нікому не зараховано» over both.
            "worker_name": mask.name(row.actor_worker_id, row.full_name),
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
        "unscanned": by_state.get("printed", 0),
        "discarded": by_state.get("discarded", 0),
        "erased": erased,
        "unattributed": unattributed,
        "runs_total": int(run_total),
        "requested_total": int(requested_total),
        "runs_shown": len(runs),
        "runs_limit": PRINTED_RUNS_LIMIT,
        "by_battery": by_battery,
        "by_worker": by_worker,
        "runs": runs,
    }


# How many rows the two bin cards draw. The totals beside them count every
# label in the range; this bounds only what is listed, and the card says so
# when it bites — the contract `PRINTED_RUNS_LIMIT` already has above.
LABEL_ROWS_LIMIT = 1000


async def discarded_labels(
    db: AsyncSession, start_day: date, end_day: date, mask: StealthMask = NO_MASK
) -> dict[str, Any]:
    """The bin: labels thrown away, sweep by sweep, over a range of discard days.

    The range is the day the label was thrown away, not the day it was
    printed: somebody opening «Викинуті» is looking for what was binned this
    week, whatever week it was printed in.

    Every label of one sweep carries the same `discarded_at` — that is what
    «Повернути все зі списання 14:32» keys on — so the rows come out grouped
    by it, newest sweep first, and each group names who emptied it.

    Whether a group may yet be erased for good is not answered here: the age
    rule and the two fences behind it (a label that was scanned, a label a
    half-finished run still owes paper for) live with the write that enforces
    them, in `production_service`, and this module imports nothing from there.
    """
    start_day, end_day, start, end = _label_range(start_day, end_day)
    in_range = (
        BatteryUnit.current_stage == "discarded",
        BatteryUnit.discarded_at >= start,
        BatteryUnit.discarded_at < end,
    )
    total = int(
        (
            await db.execute(select(func.count()).select_from(BatteryUnit).where(*in_range))
        ).scalar_one()
    )
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    shown = 0
    for row in (
        await db.execute(
            select(
                BatteryUnit.serial,
                BatteryUnit.battery_id,
                BatteryConfig.name,
                BatteryUnit.created_at,
                BatteryUnit.created_by_id,
                Worker.full_name,
                BatteryUnit.discarded_at,
                BatteryUnit.discarded_by_name,
            )
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .outerjoin(Worker, Worker.id == BatteryUnit.created_by_id)
            .where(*in_range)
            .order_by(BatteryUnit.discarded_at.desc(), BatteryUnit.serial)
            .limit(LABEL_ROWS_LIMIT)
        )
    ).all():
        key = (str(_iso(row.discarded_at)), row.discarded_by_name or "")
        group = groups.setdefault(
            key,
            {
                "discarded_at": _iso(row.discarded_at),
                "discarded_by_name": row.discarded_by_name,
                "count": 0,
                "labels": [],
            },
        )
        group["count"] += 1
        group["labels"].append(
            {
                "serial": row.serial,
                "battery_id": row.battery_id,
                "battery_name": row.name,
                "printed_at": _iso(row.created_at),
                "worker_id": mask.person(row.created_by_id, row.full_name)[0],
                # Null over both cases, as the runs list does: a card deleted
                # since and a table nobody held look the same from here, and
                # the card writes «нікому не зараховано» over the pair.
                "worker_name": mask.name(row.created_by_id, row.full_name),
            }
        )
        shown += 1
    return {
        "start": start_day.isoformat(),
        "end": end_day.isoformat(),
        "total": total,
        "shown": shown,
        "limit": LABEL_ROWS_LIMIT,
        "groups": list(groups.values()),
    }


async def erased_labels(
    db: AsyncSession, start_day: date, end_day: date, mask: StealthMask = NO_MASK
) -> dict[str, Any]:
    """«Стерті»: every label erased for good inside a range of erase days.

    All that survives an erase is the tombstone, and this is the one screen
    that reads it whole: the number, the article, the day it was printed and
    by whom, who threw it away and when, who erased it and when, and how many
    reprints went into the bin with it. That list is the reason «надруковано»
    for a past day keeps its figure — the number is still accounted for, row
    by row, even though the label itself is no longer in `battery_units`.

    The range is the day of the erase. Who printed the label is read live
    where the card still exists and from the text copy where it does not, so a
    person deleted next year does not turn into a blank in a past list.
    """
    start_day, end_day, start, end = _label_range(start_day, end_day)
    in_range = (ErasedLabel.erased_at >= start, ErasedLabel.erased_at < end)
    total = int(
        (
            await db.execute(select(func.count()).select_from(ErasedLabel).where(*in_range))
        ).scalar_one()
    )
    labels = [
        {
            "serial": row.serial,
            "battery_id": row.battery_id,
            "battery_name": row.battery_name,
            "printed_at": _iso(row.printed_at),
            "worker_id": mask.person(row.printed_by_id, row.worker_name)[0],
            "worker_name": mask.name(row.printed_by_id, row.worker_name),
            "discarded_at": _iso(row.discarded_at),
            "discarded_by_name": row.discarded_by_name,
            "erased_at": _iso(row.erased_at),
            "erased_by_name": row.erased_by_name,
            "reprints": row.reprints,
        }
        for row in (
            await db.execute(
                select(
                    ErasedLabel.serial,
                    ErasedLabel.battery_id,
                    ErasedLabel.battery_name,
                    ErasedLabel.printed_at,
                    ErasedLabel.printed_by_id,
                    func.coalesce(Worker.full_name, ErasedLabel.printed_by_name).label(
                        "worker_name"
                    ),
                    ErasedLabel.discarded_at,
                    ErasedLabel.discarded_by_name,
                    ErasedLabel.erased_at,
                    ErasedLabel.erased_by_name,
                    ErasedLabel.reprints,
                )
                .outerjoin(Worker, Worker.id == ErasedLabel.printed_by_id)
                .where(*in_range)
                .order_by(ErasedLabel.erased_at.desc(), ErasedLabel.serial)
                .limit(LABEL_ROWS_LIMIT)
            )
        ).all()
    ]
    return {
        "start": start_day.isoformat(),
        "end": end_day.isoformat(),
        "total": total,
        "shown": len(labels),
        "limit": LABEL_ROWS_LIMIT,
        "labels": labels,
    }


UNIT_STATES_LIMIT = 200


async def unit_states(db: AsyncSession, serials: list[str]) -> list[dict[str, Any]]:
    """What became of the serials a run just minted («П-1» D7, 20.09.2026).

    The list a station and a phone draw under «щойно надруковано» is not the
    list the browser remembers: a Chromium restart empties that, a second
    screen at the same table never had it, and the whole point of the card is
    to tell paper from packs. So it is asked of the database, by serial.

    `assembled_at` is the assembly scan of the unit's CURRENT pass, which is
    what the screen means by «зібрано»: a pack sent back for rework is a blank
    again until somebody scans it on its new pass, and the card must say so
    rather than show the first pass's time next to a stage that moved.

    A serial the caller names and the database does not hold is simply absent
    from the answer — it was erased for good («П-8»), and the screen draws
    the rest rather than refusing the whole list over one row.
    """
    wanted = [serial for serial in dict.fromkeys(serials) if serial][:UNIT_STATES_LIMIT]
    if not wanted:
        return []

    units = (
        await db.execute(
            select(
                BatteryUnit.id,
                BatteryUnit.serial,
                BatteryUnit.current_stage,
                BatteryUnit.rework_pass,
            ).where(BatteryUnit.serial.in_(wanted))
        )
    ).all()
    if not units:
        return []

    # Keyed by (unit, pass) and read back with the unit's CURRENT pass, so a
    # reworked pack's first assembly scan cannot be shown beside its new stage.
    assembled: dict[tuple[int, int], datetime] = {}
    for unit_id, pass_no, scanned_at in (
        await db.execute(
            select(StageEvent.unit_id, StageEvent.pass_no, func.max(StageEvent.scanned_at))
            .where(
                StageEvent.unit_id.in_([row[0] for row in units]),
                StageEvent.stage == "assembled",
            )
            .group_by(StageEvent.unit_id, StageEvent.pass_no)
        )
    ).all():
        assembled[(int(unit_id), int(pass_no))] = scanned_at

    by_serial = {
        serial: {
            "serial": serial,
            "current_stage": stage,
            "assembled_at": _iso(assembled.get((int(unit_id), int(rework_pass)))),
        }
        for unit_id, serial, stage, rework_pass in units
    }
    # In the order the caller asked, which is the order the labels came off the
    # printer: the person reads down the list and down the stack at once.
    return [by_serial[serial] for serial in wanted if serial in by_serial]


# =============================================================================
# The table's labels: paper in sight, the scanned folded, a search («ДР-6»)
# =============================================================================

# P-169 F1: more open labels than this and the newest are shown, with the
# total, so the pane says how many it left out.
TABLE_OPEN_LIMIT = 200
# P-169 F3: the history comes fifty at a time («Показати ще 50»). The screen
# asks for 50, 100, 150… and the server answers the whole growing list, so a
# refresh can never leave a gap between two pages. The ceiling bounds the
# read whatever a page asks for.
TABLE_HISTORY_PAGE = 50
TABLE_HISTORY_MAX = 500
# P-169 F4: the search answers from three digits, twenty rows at most.
LABEL_SEARCH_MIN_DIGITS = 3
LABEL_SEARCH_LIMIT = 20
# One opened row lists at most this many steps -- a label reprinted fifty
# times does not make a page of its own.
LABEL_STEPS_LIMIT = 20

# A label of a run that is paper, or may be: printed, in the printer's hands,
# or in it when a fault came. `queued` and `failed` never reached paper, and
# `dropped` was erased with its unit -- «Надрукувати решту» owns the first two,
# nobody the third, and «Передрукувати» on any of them would print a label
# that never came out once.
PAPER_ITEM_STATES: tuple[str, ...] = ("printed", "sent", "unconfirmed")
# «ДР-4»: a label nobody has said came out -- the panel's «Продовжити» leaves
# it for the table. Its row in the pane says so (`uncertain`), and its
# «Передрукувати» is the one press that settles it.
UNCONFIRMED_ITEM = "unconfirmed"

# Not a pack and not paper on a table: a label somebody threw in the bin.
_BINNED = "discarded"

SEARCH_DIGITS_REFUSAL = "Номер наклейки - від трьох до десяти цифр."


def _short_form(column: Any) -> Any:
    """The number as a person reads it, without its leading zeros («З-12»).

    The search matches what is printed under the QR, so «000» does not find
    every label of the plant through the zeros nobody sees.
    """
    return func.ltrim(column, "0")


def _paper_of(workplace_id: int) -> Any:
    """The labels this table printed FIRST: the run that minted them was its own.

    A single reprint is a run without labels of its own, so a label
    reprinted at welding stays the assembly table's -- «a reprint elsewhere
    changes nothing» (P-169 F1). A reprint run of «Вийшли не всі» («ДР-4»)
    does carry labels, the parent's own again: it is left out
    (`parent_run_id`), so a label stays under the run that minted it, once.
    Starts from `label_runs` by table, which `ix_label_runs_workplace_created`
    serves.
    """
    return (
        select(LabelRunItem.run_id, LabelRunItem.position, LabelRunItem.serial, LabelRunItem.state)
        .join(LabelRun, LabelRun.id == LabelRunItem.run_id)
        .where(
            LabelRun.workplace_id == workplace_id,
            LabelRun.parent_run_id.is_(None),
            LabelRunItem.state.in_(PAPER_ITEM_STATES),
        )
    )


async def _run_heads(db: AsyncSession, run_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Each run's head: when, what, for which order, and its paper counted («k із n»).

    `n` is the run's labels that reached paper; `k` those still at `printed`.
    Counted over the whole run, not over the rows the 200 cap kept, so a head
    never says fewer than the run holds.
    """
    if not run_ids:
        return {}
    heads: dict[int, dict[str, Any]] = {}
    for run_id, created_at, order_id, product in (
        await db.execute(
            select(LabelRun.id, LabelRun.created_at, LabelRun.order_id, BatteryConfig.name)
            .outerjoin(BatteryConfig, BatteryConfig.id == LabelRun.battery_id)
            .where(LabelRun.id.in_(run_ids))
        )
    ).all():
        heads[int(run_id)] = {
            "run_id": int(run_id),
            "printed_at": _iso(created_at),
            "product": product,
            "order_id": order_id,
            "paper": 0,
            "open": 0,
        }
    for run_id, paper, still_paper in (
        await db.execute(
            select(
                LabelRunItem.run_id,
                func.count(),
                func.count(BatteryUnit.id).filter(BatteryUnit.current_stage == "printed"),
            )
            .outerjoin(BatteryUnit, BatteryUnit.serial == LabelRunItem.serial)
            .where(
                LabelRunItem.run_id.in_(run_ids),
                LabelRunItem.state.in_(PAPER_ITEM_STATES),
            )
            .group_by(LabelRunItem.run_id)
        )
    ).all():
        if int(run_id) in heads:
            heads[int(run_id)]["paper"] = int(paper)
            heads[int(run_id)]["open"] = int(still_paper)
    return heads


async def _label_rows(
    db: AsyncSession, serials: list[str], workplace_id: int
) -> list[dict[str, Any]]:
    """One row per live label, in the order asked: where it stands and how it got there.

    `current_stage` and `assembled_at` are `unit_states`' own fields, so the
    screen words them with `unitRowState.ts` as every other row of a run.
    `printed_at` / `printed_table` name the run that minted the label; a label
    minted before «ДР-1» (26.11.2026) has no run of labels and is dated by
    its unit, with no table. `steps` are the scans and reprints in time order,
    each with the table it happened at -- what an opened row shows (F3).
    """
    if not serials:
        return []
    units = (
        await db.execute(
            select(
                BatteryUnit.id,
                BatteryUnit.serial,
                BatteryUnit.current_stage,
                BatteryUnit.rework_pass,
                BatteryUnit.created_at,
                BatteryConfig.name,
            )
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .where(BatteryUnit.serial.in_(serials))
        )
    ).all()
    if not units:
        return []
    unit_ids = [int(row[0]) for row in units]

    minted: dict[str, tuple[datetime, str | None, int | None]] = {}
    for serial, created_at, label_uk, workplace in (
        await db.execute(
            select(
                LabelRunItem.serial, LabelRun.created_at, Workplace.label_uk, LabelRun.workplace_id
            )
            .join(LabelRun, LabelRun.id == LabelRunItem.run_id)
            .outerjoin(Workplace, Workplace.id == LabelRun.workplace_id)
            .where(LabelRunItem.serial.in_(serials), LabelRun.parent_run_id.is_(None))
            .order_by(LabelRunItem.run_id)
        )
    ).all():
        # The first run that holds the number is the one that minted it.
        minted.setdefault(serial, (created_at, label_uk, workplace))

    assembled: dict[tuple[int, int], datetime] = {}
    steps: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for unit_id, stage, pass_no, scanned_at, label_uk in (
        await db.execute(
            select(
                StageEvent.unit_id,
                StageEvent.stage,
                StageEvent.pass_no,
                StageEvent.scanned_at,
                Workplace.label_uk,
            )
            .outerjoin(Workplace, Workplace.id == StageEvent.workplace_id)
            .where(StageEvent.unit_id.in_(unit_ids))
            .order_by(StageEvent.unit_id, StageEvent.scanned_at, StageEvent.id)
        )
    ).all():
        key = (int(unit_id), int(pass_no))
        if stage == "assembled":
            assembled[key] = max(assembled.get(key, scanned_at), scanned_at)
        if len(steps[int(unit_id)]) < LABEL_STEPS_LIMIT:
            steps[int(unit_id)].append({"stage": stage, "at": _iso(scanned_at), "table": label_uk})

    by_serial: dict[str, dict[str, Any]] = {}
    for unit_id, serial, stage, rework_pass, created_at, product in units:
        run = minted.get(serial)
        by_serial[serial] = {
            "serial": serial,
            "current_stage": stage,
            "assembled_at": _iso(assembled.get((int(unit_id), int(rework_pass)))),
            "product": product,
            "printed_at": _iso(run[0] if run is not None else created_at),
            "printed_table": run[1] if run is not None else None,
            "here": run is not None and run[2] == workplace_id,
            "steps": steps.get(int(unit_id), []),
        }
    return [by_serial[serial] for serial in serials if serial in by_serial]


async def table_labels(
    db: AsyncSession, workplace: Workplace, *, history: int = 0
) -> dict[str, Any]:
    """The «Передрукувати» pane of one table, read from the database (P-169 F1–F3).

    It used to be the page's memory of its last run: gone after a reload,
    absent on a second screen and the next morning, and a scanned label sat
    beside the paper with the same button. Now:

    - `open` -- the labels this table printed that nobody has scanned
      (`printed`), grouped by run, the newest run first and each run in
      print order; the newest `TABLE_OPEN_LIMIT` of them, with `total`.
      Each run names its labels nobody has said came out (`uncertain`,
      «ДР-4»), so the pane marks them.
      A binned or erased label is in neither list.
    - `scanned` -- how many of this table's labels moved past paper, wherever
      they were scanned.
    - `history` -- when asked (`history` > 0): the newest of those, `history`
      rows and whether more stand behind them.
    """
    paper = _paper_of(workplace.id).subquery()
    on_unit = BatteryUnit.serial == paper.c.serial

    open_rows = (
        await db.execute(
            select(paper.c.run_id, paper.c.serial, paper.c.state)
            .join(BatteryUnit, on_unit)
            .join(LabelRun, LabelRun.id == paper.c.run_id)
            .where(BatteryUnit.current_stage == "printed")
            .order_by(LabelRun.created_at.desc(), LabelRun.id.desc(), paper.c.position)
            .limit(TABLE_OPEN_LIMIT)
        )
    ).all()
    open_total = int(
        await db.scalar(
            select(func.count())
            .select_from(paper)
            .join(BatteryUnit, on_unit)
            .where(BatteryUnit.current_stage == "printed")
        )
        or 0
    )
    scanned = int(
        await db.scalar(
            select(func.count())
            .select_from(paper)
            .join(BatteryUnit, on_unit)
            .where(BatteryUnit.current_stage.notin_(("printed", _BINNED)))
        )
        or 0
    )

    order: list[int] = []
    serials_of: dict[int, list[str]] = defaultdict(list)
    uncertain_of: dict[int, list[str]] = defaultdict(list)
    for run_id, serial, state in open_rows:
        if int(run_id) not in serials_of:
            order.append(int(run_id))
        serials_of[int(run_id)].append(serial)
        if state == UNCONFIRMED_ITEM:
            uncertain_of[int(run_id)].append(serial)
    heads = await _run_heads(db, order)
    runs = [
        {**heads[run_id], "serials": serials_of[run_id], "uncertain": uncertain_of[run_id]}
        for run_id in order
        if run_id in heads
    ]

    answer: dict[str, Any] = {
        "open": {
            "runs": runs,
            "shown": len(open_rows),
            "total": open_total,
            "limit": TABLE_OPEN_LIMIT,
        },
        "scanned": scanned,
        "history": None,
    }
    wanted = max(0, min(history, TABLE_HISTORY_MAX))
    if wanted:
        rows = (
            await db.execute(
                select(paper.c.serial)
                .join(BatteryUnit, on_unit)
                .join(LabelRun, LabelRun.id == paper.c.run_id)
                .where(BatteryUnit.current_stage.notin_(("printed", _BINNED)))
                .order_by(LabelRun.created_at.desc(), LabelRun.id.desc(), paper.c.position.desc())
                .limit(wanted + 1)
            )
        ).all()
        serials = [row[0] for row in rows[:wanted]]
        answer["history"] = {
            "rows": await _label_rows(db, serials, workplace.id),
            "more": len(rows) > wanted,
        }
    return answer


def clean_search_digits(text: str) -> str:
    """The digits a person typed into «Номер наклейки», or the 422.

    Digits only, three to ten: fewer would answer half the plant, and the
    screen asks from three anyway. Spaces a phone keyboard adds are dropped.
    """
    digits = (text or "").replace(" ", "")
    if not digits.isascii() or not digits.isdigit():
        raise ValidationError(SEARCH_DIGITS_REFUSAL)
    if not LABEL_SEARCH_MIN_DIGITS <= len(digits) <= 10:
        raise ValidationError(SEARCH_DIGITS_REFUSAL)
    return digits


async def search_labels(db: AsyncSession, workplace: Workplace, digits: str) -> dict[str, Any]:
    """Every live label of the PLANT whose number holds these digits -- this table's first (F4).

    Any active table may reprint any live label («М-1»), so the search names
    any; the field is how a table names a label that no longer scans. Two
    bounded reads: this table's matches, then the rest of the plant up to
    `LABEL_SEARCH_LIMIT`, each in number order -- the shortest number, the
    one closest to what was typed, first. `LIKE '%digits%'` on the short form,
    measured on 200 000 invented labels (`docs/stations.md`).
    """
    pattern = f"%{digits}%"
    live = and_(
        _short_form(BatteryUnit.serial).like(pattern),
        BatteryUnit.current_stage != _BINNED,
    )
    paper_any = (
        select(LabelRunItem.serial)
        .join(LabelRun, LabelRun.id == LabelRunItem.run_id)
        .where(LabelRun.workplace_id == workplace.id, LabelRun.parent_run_id.is_(None))
        .subquery()
    )
    here = [
        row[0]
        for row in (
            await db.execute(
                select(BatteryUnit.serial)
                .join(paper_any, paper_any.c.serial == BatteryUnit.serial)
                .where(live)
                .order_by(BatteryUnit.serial)
                .limit(LABEL_SEARCH_LIMIT)
            )
        ).all()
    ]
    rest: list[str] = []
    if len(here) < LABEL_SEARCH_LIMIT:
        query = select(BatteryUnit.serial).where(live)
        if here:
            query = query.where(BatteryUnit.serial.notin_(here))
        rest = [
            row[0]
            for row in (
                await db.execute(
                    query.order_by(BatteryUnit.serial).limit(LABEL_SEARCH_LIMIT - len(here))
                )
            ).all()
        ]
    return {"digits": digits, "rows": await _label_rows(db, here + rest, workplace.id)}


# =============================================================================
# The racks by age, and one pack's history («П-2» with «О-8», 26.09.2026)
# =============================================================================

# The three buffers between zones. Racks carry no code («О-3»), and the pack
# moves one way — holders → welding → soldering → «ВТК» — so the rack a pack
# stands on IS its stage: `assembled` waits for the welder, `welded` for the
# solderer, `soldered` for the tester. `ready` and `defect` keep their own
# cards and are not racks in this sense.
RACK_STAGES: tuple[str, ...] = ("assembled", "welded", "soldered")

# The owner's own measure of too long on a rack, a week (19.09.2026):
# «может стоять на стеллаже неделю». A constant and not a setting — one
# number said once does not earn a migration; it moves the day somebody asks.
RACK_AGE_WARN_DAYS = 7

# A rack list longer than this is cut, and the answer says how many it held.
RACK_LIST_LIMIT = 500

UNIT_NOT_FOUND = "Виріб {serial} не знайдено - перевірте цифри на етикетці."


def _since(unit: Any = BatteryUnit) -> ColumnElement[datetime]:
    """When a unit got where it stands: its latest event, else the print moment.

    Every accepted scan writes an event, so the latest one is the move onto the
    current stage. A rework puts a pack back to `assembled` without an event of
    its own — the pack is not re-assembled — so its age then runs from the
    defect verdict that sent it back, which is when it came off the line.

    `unit` is the table or an alias of it: the presumption of what left
    (`_still_here`) ranks an alias inside a read of the table itself.
    """
    latest = (
        select(func.max(StageEvent.scanned_at))
        .where(StageEvent.unit_id == unit.id, StageEvent.stage != "reprint")
        .correlate(unit)
        .scalar_subquery()
    )
    return func.coalesce(latest, unit.created_at)


async def presumed_shipped(db: AsyncSession) -> Presumed:
    """The packs presumed gone on trucks (P-221, `core.shipped_presumption`).

    Every (order, article) with live shipments: the sum of their quantities,
    the order's own route and its packs by stage. A voided row is not summed,
    so its packs stand on the floor again with no write.
    """
    sums = (
        await db.execute(
            select(
                ProductionOrderShipment.order_id,
                ProductionOrderItem.battery_id,
                func.sum(ProductionOrderShipment.quantity),
            )
            .join(
                ProductionOrderItem,
                and_(
                    ProductionOrderItem.id == ProductionOrderShipment.item_id,
                    ProductionOrderItem.order_id == ProductionOrderShipment.order_id,
                ),
            )
            .where(ProductionOrderShipment.voided_at.is_(None))
            .group_by(ProductionOrderShipment.order_id, ProductionOrderItem.battery_id)
        )
    ).all()
    if not sums:
        return NOTHING_SHIPPED
    order_ids = sorted({int(order_id) for order_id, _, _ in sums})
    routes = {
        int(order_id): route_of_flags(dict(zip(ROUTE_COLUMNS, ticks, strict=True)))
        for order_id, *ticks in (
            await db.execute(
                select(
                    ProductionOrder.id,
                    *(getattr(ProductionOrder, name) for name in ROUTE_COLUMNS.values()),
                ).where(ProductionOrder.id.in_(order_ids))
            )
        ).all()
    }
    counts = await order_made.stage_counts(db, order_ids)
    return presume(
        Group(
            order_id=int(order_id),
            battery_id=int(battery_id),
            route=routes[int(order_id)],
            shipped=int(quantity or 0),
            counts=counts.get(int(order_id), {}).get(int(battery_id), {}),
        )
        for order_id, battery_id, quantity in sums
        if int(order_id) in routes
    )


def _still_here(shipped: Presumed) -> list[ColumnElement[bool]]:
    """WHERE clauses on `BatteryUnit` that leave out the packs presumed gone.

    A group whose every done pack left is dropped by its (order, article,
    stage) with no ranking. Only a partly shipped group is ranked, oldest
    first by `_since`, over an alias, so the subquery never correlates with
    the read it sits in. A pack without an order is always kept.
    """
    clauses: list[ColumnElement[bool]] = []
    if shipped.whole:
        clauses.append(
            or_(
                BatteryUnit.order_id.is_(None),
                tuple_(
                    BatteryUnit.order_id, BatteryUnit.battery_id, BatteryUnit.current_stage
                ).not_in(list(shipped.whole)),
            )
        )
    if shipped.oldest:
        limits = values(
            column("order_id", Integer),
            column("battery_id", Integer),
            column("stage", String),
            column("gone", Integer),
            name="presumed_gone",
        ).data(list(shipped.oldest))
        unit = aliased(BatteryUnit)
        ranked = (
            select(
                unit.id.label("id"),
                limits.c.gone,
                func.row_number()
                .over(
                    partition_by=(unit.order_id, unit.battery_id, unit.current_stage),
                    order_by=(_since(unit), unit.id),
                )
                .label("place"),
            )
            .select_from(unit)
            .join(
                limits,
                and_(
                    unit.order_id == limits.c.order_id,
                    unit.battery_id == limits.c.battery_id,
                    unit.current_stage == limits.c.stage,
                ),
            )
            .subquery()
        )
        clauses.append(
            BatteryUnit.id.not_in(select(ranked.c.id).where(ranked.c.place <= ranked.c.gone))
        )
    return clauses


async def rack_ages(
    db: AsyncSession, now: datetime | None = None, shipped: Presumed | None = None
) -> dict[tuple[int, str], dict[str, Any]]:
    """The oldest pack on each rack, per article, and how many stood past a week.

    Without the packs presumed gone on trucks (P-221); `shipped` is the
    caller's presumption when it has one, so the board's counts and ages are
    read off the same answer.
    """
    moment = now or now_kyiv()
    warn_before = moment - timedelta(days=RACK_AGE_WARN_DAYS)
    gone = shipped if shipped is not None else await presumed_shipped(db)
    since = _since().label("since")
    per_unit = (
        select(BatteryUnit.battery_id, BatteryUnit.current_stage, since)
        .where(BatteryUnit.current_stage.in_(RACK_STAGES), *_still_here(gone))
        .subquery()
    )
    ages: dict[tuple[int, str], dict[str, Any]] = {}
    for battery_id, stage, oldest, over_week in (
        await db.execute(
            select(
                per_unit.c.battery_id,
                per_unit.c.current_stage,
                func.min(per_unit.c.since),
                func.count().filter(per_unit.c.since <= warn_before),
            ).group_by(per_unit.c.battery_id, per_unit.c.current_stage)
        )
    ).all():
        ages[(int(battery_id), stage)] = {"oldest_at": _iso(oldest), "over_week": int(over_week)}
    return ages


async def rack_units(db: AsyncSession, stage: str, battery_id: int) -> dict[str, Any]:
    """The packs on one rack of one article, oldest first, each with who moved it there.

    Without the packs presumed gone on trucks (P-221), so `total` is the
    number in the board's cell.
    """
    since = _since().label("since")
    where = (
        BatteryUnit.current_stage == stage,
        BatteryUnit.battery_id == battery_id,
        *_still_here(await presumed_shipped(db)),
    )
    total = int(
        (await db.execute(select(func.count()).select_from(BatteryUnit).where(*where))).scalar_one()
    )
    units = (
        await db.execute(
            select(BatteryUnit.id, BatteryUnit.serial, BatteryUnit.rework_pass, since)
            .where(*where)
            .order_by(since, BatteryUnit.id)
            .limit(RACK_LIST_LIMIT)
        )
    ).all()
    name = (
        await db.execute(select(BatteryConfig.name).where(BatteryConfig.id == battery_id))
    ).scalar_one_or_none()

    last: dict[int, tuple[str | None, str | None]] = {}
    if units:
        for unit_id, full_name, code in (
            await db.execute(
                select(StageEvent.unit_id, Worker.full_name, Workplace.code)
                .outerjoin(Worker, Worker.id == StageEvent.worker_id)
                .outerjoin(Workplace, Workplace.id == StageEvent.workplace_id)
                .where(
                    StageEvent.unit_id.in_([u.id for u in units]),
                    StageEvent.stage != "reprint",
                )
                .order_by(StageEvent.unit_id, StageEvent.scanned_at.desc(), StageEvent.id.desc())
                .distinct(StageEvent.unit_id)
            )
        ).all():
            last[int(unit_id)] = (full_name, code)

    return {
        "stage": stage,
        "battery_id": battery_id,
        "battery_name": name,
        "total": total,
        "units": [
            {
                "serial": u.serial,
                "since": _iso(u.since),
                "rework_pass": u.rework_pass,
                "last_by_name": last.get(u.id, (None, None))[0],
                "last_workplace_code": last.get(u.id, (None, None))[1],
            }
            for u in units
        ],
    }


# =============================================================================
# Who held a table at a moment («СК-20», 30.10.2026)
# =============================================================================


async def binding_at(db: AsyncSession, workplace_id: int, at: datetime) -> Worker | None:
    """Whoever held this table at `at` -- the person a scan beeped then is credited to.

    The table's first interval read: every other read of `workplace_bindings`
    asks who holds a table NOW (`released_at IS NULL`). A row is closed and
    never rewritten, so the closed ones are the history: the binding in force
    at `at` is the one with `bound_at <= at` and either still open or released
    after `at`. A scan the station kept through an outage («СК-20») is paid to
    the person who stood there when it beeped, not to whoever sits there when
    the server returns. The two partial uniques allow one open row per table,
    and a release and the next bind never overlap, so at most one row
    matches; the latest `bound_at` wins should history ever say otherwise.
    None for a free table or a deleted card (`worker_id` SET NULL). «КЯ-13»
    reads the same intervals for the tempo.
    """
    worker_id = (
        await db.execute(
            select(WorkplaceBinding.worker_id)
            .where(
                WorkplaceBinding.workplace_id == workplace_id,
                WorkplaceBinding.bound_at <= at,
                or_(WorkplaceBinding.released_at.is_(None), WorkplaceBinding.released_at > at),
            )
            .order_by(WorkplaceBinding.bound_at.desc(), WorkplaceBinding.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if worker_id is None:
        return None
    return await db.get(Worker, worker_id)


# =============================================================================
# Whose production a reader may read («КЯ-16», 30.10.2026)
# =============================================================================

# What a pack's timeline calls a person outside the reader's reach: the step
# is the pack's and stays on it, the name and the id are another trade's.
OTHER_SECTION = "інша дільниця"


async def person_scope(db: AsyncSession, actor: Worker) -> set[int] | None:
    """The people whose production figures `actor` may read, or None for the whole plant.

    The rule («КЯ-16», P-4 ★ b): what the TV leaderboard shows -- names and
    counts -- is the floor's open scoreboard; everything it does not show (the
    norm %, the balance, the tempo, the defects a person made, the refused
    scans, the corrections) is the trade's own business. A LEAD_EVERYONE
    holder (the director, the shift lead, HR, the group leader) reads the
    plant: None. Anybody else reads the people `foreman_service.reaches` gives
    him -- his trade and its trainees, «усі інші» with LEAD_OUTSIDE_TRADES --
    and himself, as `reaches` always answers for the caller. A post that leads
    nobody is the holder alone: a set, never None.

    One helper for every read it narrows (`docs/auth.md` «Who reads whose
    production»), so the board, the period table, the charts, the refusals
    and a pack's timeline cannot come to disagree about one senior's people.
    The stealth mask (`core.stealth`) stays above it: a hidden person inside
    the scope is still «приховано» below the stealth gate.
    """
    # Imported here: foreman_service reaches production_service, which imports
    # this module.
    from services.foreman_service import print_reach_of

    reach, posts = await print_reach_of(db, actor)
    if reach.kind == "plant":
        return None
    scope = {actor.id}
    if posts:
        scope.update(
            (await db.execute(select(Worker.id).where(Worker.specialization.in_(sorted(posts)))))
            .scalars()
            .all()
        )
    return scope


async def scope_mask(db: AsyncSession, scope: set[int] | None) -> StealthMask:
    """The scrubber for free text a scoped reader reads: every name outside his people.

    A correction's reason and a refusal's station sentence are typed or built
    with a person in them («…о 10:14, {name}»), so narrowing the named fields
    alone would hand the reader the names those fields just hid. Every card
    outside the scope -- hidden or not, archived included; a deleted card
    leaves no name to match -- becomes «інша дільниця», longest name first,
    names of two characters and more only. Applied after the stealth mask,
    so a hidden person reads «приховано», never «інша дільниця».
    """
    if scope is None:
        return NO_MASK
    rows = (
        await db.execute(select(Worker.id, Worker.full_name).where(Worker.id.notin_(sorted(scope))))
    ).all()
    names = {(name or "").strip() for _, name in rows}
    return StealthMask(
        names=tuple(sorted((n for n in names if len(n) >= 2), key=len, reverse=True)),
        word=OTHER_SECTION,
    )


def in_scope(scope: set[int] | None, worker_id: int | None) -> bool:
    """Whether a row about `worker_id` is the reader's to read; None reads everybody."""
    return scope is None or (worker_id is not None and worker_id in scope)


def _within(
    scope: set[int] | None, worker_id: int | None, shown: tuple[int | None, str | None]
) -> tuple[int | None, str | None]:
    """(worker_id, name) after the stealth mask, narrowed to the reader's people.

    A person the mask already hid stays «приховано» -- the mask is above the
    scope -- and a row naming nobody stays as it is.
    """
    if worker_id is None or shown[0] is None or in_scope(scope, worker_id):
        return shown
    return None, OTHER_SECTION


async def unit_timeline(
    db: AsyncSession,
    serial: str,
    viewer: Worker | None = None,
    scope: set[int] | None = None,
) -> dict[str, Any]:
    """Everything the scan log knows about one pack, oldest first («Знайти виріб», «О-8»).

    Raises ValueError with the sentence for a serial that is not ten digits or
    that nobody ever printed. An erased label answers with its tombstone: the
    row is gone, the fact that it existed is not («П-8»).

    `article_changes` («КЯ-14») lists every «Змінити виріб» of the pack, oldest
    first: the article before and after (frozen names), the reason, who and
    when. `unit.battery_name` is the article the pack has now.

    Each event carries its `id` — what «Зарахувати іншому» names («КЯ-4») —
    and its `corrections`, oldest first: who it was credited to before, who
    since, by whom, when and why. `worker_name` is the person it counts for
    now.

    Stealth («КЯ-10»): for a reader below the stealth gate every hidden person
    -- the event's, a correction's from/to/by, who printed, binned or erased
    the label -- is «приховано» with no id, and their names are scrubbed out
    of a correction's reason, by the mask the refusal rows use
    (`core.stealth.stealth_mask`). `viewer=None` is the mask for everybody.

    Scope («КЯ-16»): `scope` is `person_scope` of the reader. Whose scan an
    event is, and whom a correction moved it from and to, read
    «інша дільниця» with no id outside it -- the steps stay, the pack is
    everybody's -- and so do their names inside a correction's reason
    (`scope_mask`, after the stealth mask). None (the default) is the whole
    plant. Who made a correction (`corrected_by_name`) is not narrowed: the
    corrector is an administrative actor, as who printed, binned or erased
    the label is, not a production figure of anybody's.
    """
    # «З-12»: the number is typed here, so the short form a person reads
    # («2808», «№ 2808») is padded back to the ten digits the row carries.
    serial = pad_serial(serial)
    mask = await stealth_mask(db, viewer)
    outside = await scope_mask(db, scope)

    unit = (
        await db.execute(
            select(BatteryUnit, BatteryConfig.name, BatteryConfig.display_name)
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .where(BatteryUnit.serial == serial)
        )
    ).first()
    if unit is None:
        erased = (
            await db.execute(select(ErasedLabel).where(ErasedLabel.serial == serial))
        ).scalar_one_or_none()
        if erased is None:
            raise ValueError(UNIT_NOT_FOUND.format(serial=serial_for_people(serial)))
        return {
            "unit": None,
            "erased": {
                "serial": erased.serial,
                "battery_name": erased.battery_name,
                "printed_at": _iso(erased.printed_at),
                "printed_by_name": mask.name(erased.printed_by_id, erased.printed_by_name),
                "discarded_at": _iso(erased.discarded_at),
                "discarded_by_name": mask.name(None, erased.discarded_by_name),
                "erased_at": _iso(erased.erased_at),
                "erased_by_name": mask.name(None, erased.erased_by_name),
                # «КЯ-8»: a test pack the programmer deleted is binned and
                # erased in one act; «Стерти назавжди» needs a week between.
                "deleted_whole": erased.discarded_at == erased.erased_at,
            },
            "events": [],
            "article_changes": [],
        }

    row, name, display_name = unit
    printed_by = None
    if row.created_by_id is not None:
        printed_by = (
            await db.execute(select(Worker.full_name).where(Worker.id == row.created_by_id))
        ).scalar_one_or_none()

    corrections: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for correction in (
        await db.execute(
            select(StageEventCorrection)
            .join(StageEvent, StageEvent.id == StageEventCorrection.event_id)
            .where(StageEvent.unit_id == row.id)
            .order_by(StageEventCorrection.corrected_at, StageEventCorrection.id)
        )
    ).scalars():
        corrections[correction.event_id].append(
            {
                "from_worker_name": _within(
                    scope,
                    correction.from_worker_id,
                    mask.person(correction.from_worker_id, correction.from_worker_name),
                )[1],
                "to_worker_name": _within(
                    scope,
                    correction.to_worker_id,
                    mask.person(correction.to_worker_id, correction.to_worker_name),
                )[1],
                "reason": outside.scrub(mask.scrub(correction.reason)),
                "corrected_at": _iso(correction.corrected_at),
                "corrected_by_name": mask.name(
                    correction.corrected_by_id, correction.corrected_by_name
                ),
            }
        )

    # «КЯ-14»: the pack moved to another article by hand, oldest first. Who
    # changed it is an administrative actor, as a correction's corrector is:
    # masked by stealth, not narrowed by the scope; names typed into the
    # reason are scrubbed by both.
    article_changes = [
        {
            "from_battery_name": change.from_battery_name,
            "to_battery_name": change.to_battery_name,
            "reason": outside.scrub(mask.scrub(change.reason)),
            "corrected_at": _iso(change.corrected_at),
            "corrected_by_name": mask.name(change.corrected_by_id, change.corrected_by_name),
        }
        for change in (
            await db.execute(
                select(UnitCorrection)
                .where(UnitCorrection.unit_id == row.id)
                .order_by(UnitCorrection.corrected_at, UnitCorrection.id)
            )
        ).scalars()
    ]

    events: list[dict[str, Any]] = []
    previous: datetime = row.created_at
    for event, full_name, code, label in (
        await db.execute(
            select(StageEvent, Worker.full_name, Workplace.code, Workplace.label_uk)
            .outerjoin(Worker, Worker.id == StageEvent.worker_id)
            .outerjoin(Workplace, Workplace.id == StageEvent.workplace_id)
            .where(StageEvent.unit_id == row.id)
            .order_by(StageEvent.scanned_at, StageEvent.id)
        )
    ).all():
        worker_id, worker_name = _within(
            scope, event.worker_id, mask.person(event.worker_id, full_name)
        )
        events.append(
            {
                "id": event.id,
                "stage": event.stage,
                "pass_no": event.pass_no,
                # «КЯ-10»: whom it counts for now, by id, so the recredit
                # picker («Зарахувати іншому») leaves out that very person.
                "worker_id": worker_id,
                "worker_name": worker_name,
                "workplace_code": code,
                # «КЯ-1»: the table's name, for «знайшов(ла) на столі …».
                "workplace_label": label,
                "scanned_at": _iso(event.scanned_at),
                "source": event.source,
                "defect_reason": event.defect_reason,
                "defect_stage": event.defect_stage,
                "delta_seconds": max(0, int((event.scanned_at - previous).total_seconds())),
                "corrections": corrections.get(event.id, []),
            }
        )
        previous = event.scanned_at

    return {
        "unit": {
            "serial": row.serial,
            "battery_id": row.battery_id,
            "battery_name": display_name or name,
            "current_stage": row.current_stage,
            "rework_pass": row.rework_pass,
            "defect_reason": row.defect_reason,
            "defect_stage": row.defect_stage,
            "printed_at": _iso(row.created_at),
            "printed_by_name": mask.name(row.created_by_id, printed_by),
            "discarded_at": _iso(row.discarded_at),
            "discarded_by_name": mask.name(None, row.discarded_by_name),
        },
        "erased": None,
        "events": events,
        "article_changes": article_changes,
    }


# =============================================================================
# Whose defect it is («П-5», 26.09.2026)
# =============================================================================

ProducerKey = tuple[int, int, str]


async def _producers(
    db: AsyncSession, wanted: list[ProducerKey]
) -> dict[ProducerKey, tuple[int | None, str | None]]:
    """Who did the work a defect names: (unit, the defect's pass, producer stage) → person.

    Welding and soldering match the SAME pass — a reworked pack is welded
    again, by whoever welded it the second time, and that person answers for
    a defect found after it. Assembly matches the latest assembly at or
    before the defect's pass: a rework never re-assembles a pack, so the
    first assembler still stands behind it. A work scan nobody was bound for
    names nobody, and so does a pack with no such scan.
    """
    keys = list(dict.fromkeys(wanted))
    if not keys:
        return {}
    events: dict[int, list[PackEvent]] = defaultdict(list)
    names: dict[int, str | None] = {}
    for event_id, unit_id, stage, pass_no, worker_id, scanned_at, full_name in (
        await db.execute(
            select(
                StageEvent.id,
                StageEvent.unit_id,
                StageEvent.stage,
                StageEvent.pass_no,
                StageEvent.worker_id,
                StageEvent.scanned_at,
                Worker.full_name,
            )
            .outerjoin(Worker, Worker.id == StageEvent.worker_id)
            .where(
                StageEvent.unit_id.in_({key[0] for key in keys}),
                StageEvent.stage.in_(("assembled", "welded", "soldered")),
            )
            .order_by(StageEvent.unit_id, StageEvent.scanned_at, StageEvent.id)
        )
    ).all():
        # The rule reads the steps only; the battery is not its business here.
        events[int(unit_id)].append(
            PackEvent(
                event_id=int(event_id),
                unit_id=int(unit_id),
                battery_id=0,
                stage=stage,
                pass_no=int(pass_no),
                worker_id=worker_id,
                specialization_code=None,
                scanned_at=scanned_at,
            )
        )
        names[int(event_id)] = full_name

    found: dict[ProducerKey, tuple[int | None, str | None]] = {}
    for unit_id, pass_no, stage in keys:
        # One rule for whose a defect is, shared with the net count («КЯ-3»).
        maker = charged_scan(events.get(unit_id, []), pass_no, stage)
        found[(unit_id, pass_no, stage)] = (
            (None, None) if maker is None else (maker.worker_id, names.get(maker.event_id))
        )
    return found


async def defects_made(db: AsyncSession, start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Every defect found in the window, each with who found it and who made it.

    A desk decision counts here, unlike on the scan counts: a foreman marking
    a pack defective at the panel still names a pack whose welder or solderer
    is on record. `made_by_id` is None when the tester named no production
    stage («ВТК») or when the work scan was credited to nobody.
    """
    finder = aliased(Worker)
    rows = (
        await db.execute(
            select(
                StageEvent.id,
                StageEvent.unit_id,
                StageEvent.pass_no,
                StageEvent.scanned_at,
                StageEvent.defect_reason,
                StageEvent.defect_stage,
                BatteryUnit.serial,
                BatteryConfig.name,
                finder.full_name,
            )
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .outerjoin(finder, finder.id == StageEvent.worker_id)
            .where(
                StageEvent.stage == "tested_defect",
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
            )
            .order_by(StageEvent.scanned_at, StageEvent.id)
        )
    ).all()
    wanted: list[ProducerKey] = []
    for row in rows:
        stage = producer_stage(row.defect_stage)
        if stage is not None:
            wanted.append((int(row.unit_id), int(row.pass_no), stage))
    people = await _producers(db, wanted)

    made: list[dict[str, Any]] = []
    for row in rows:
        stage = producer_stage(row.defect_stage)
        made_by_id, made_by_name = (
            people.get((int(row.unit_id), int(row.pass_no), stage), (None, None))
            if stage is not None
            else (None, None)
        )
        made.append(
            {
                "serial": row.serial,
                "battery_name": row.name,
                "defect_reason": row.defect_reason,
                "defect_stage": row.defect_stage,
                "pass_no": row.pass_no,
                "found_at": _iso(row.scanned_at),
                "found_by_name": row.full_name,
                "made_stage": stage,
                "made_by_id": made_by_id,
                "made_by_name": made_by_name,
            }
        )
    return made


async def defects_made_by(
    db: AsyncSession, worker_id: int, start: datetime, end: datetime
) -> list[dict[str, Any]]:
    """One person's own defects found in the window — the cabinet's «Брак»."""
    fields = (
        "serial",
        "battery_name",
        "defect_reason",
        "defect_stage",
        "pass_no",
        "found_at",
        "found_by_name",
    )
    return [
        {field: row[field] for field in fields}
        for row in await defects_made(db, start, end)
        if row["made_by_id"] == worker_id
    ]
