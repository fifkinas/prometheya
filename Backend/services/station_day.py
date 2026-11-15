"""The station screen's four reads of «Р-27», pass 1 (07.11.2026).

The owner's notes on the approved picture: the percent of the norm for the day
is the worker's main figure, the pieces still owed beside it; the break and
how long until it on the strip; the assembly table's last print job as a row
of tiles that fill as its labels are scanned. Each is one block of
`station_view`, read on the same 30-second poll — never a route of its own,
so a hundred tablets do not poll twice.

- `day_block`: the person's day across every task (`norms_service.day_percent`,
  the board's bar), the runs of one task and one article in scan order (the
  clock's segments), and what is still owed in units of the article in hand.
- `next_break`: the first break in force today whose end is still ahead.
- `last_batch`: the table's last label run today, its labels matched against
  the «Зібрано» scans and the refusals since it was printed.
- `cells_from`: the cell maker of the article in hand.

Nothing here is money: the station is a shared screen («Т-1»).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from fractions import Fraction
from math import ceil
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.norms import NORM_TASKS, percent_of_norm
from core.timeutils import KYIV_TZ, start_of_day_kyiv, to_kyiv
from database.models import (
    BatteryCell,
    BatteryConfig,
    BatteryUnit,
    CellManufacturer,
    LabelRun,
    ScanRefusal,
    StageEvent,
    Workplace,
)
from services import norms_service, presence, unit_labels

# Every value `battery_units.current_stage` may hold (`ck_battery_units_stage`).
# The batch read names them all so the created_at range rides
# `ix_battery_units_stage_created` (invariant 20) instead of a full scan.
UNIT_STAGES: tuple[str, ...] = (
    "printed",
    "assembled",
    "welded",
    "soldered",
    "ready",
    "packed",
    "defect",
    "scrapped",
    "discarded",
)

# How many of today's runs at one table the batch read looks back over. A
# «Надрукувати решту» is a run of its own with no units of its own, so the
# newest run is not always the one whose labels are on the bench.
RUNS_LOOKED_AT = 5

# The longest a run's labels can take before its row is written: the units are
# stamped before the printer starts, the run after it stops.
RUN_WINDOW = timedelta(seconds=unit_labels.RUN_BUDGET_SECONDS + 60)


def _hm(moment: datetime) -> str:
    return to_kyiv(moment).strftime("%H:%M")


def _norms_by_pair(norm_day: norms_service.NormDay) -> dict[tuple[str, int], int | None]:
    return {
        (task["task"], article["battery_id"]): article["norm"]
        for task in norm_day["tasks"]
        for article in task["articles"]
    }


def _usable(norm: int | None) -> int | None:
    return norm if norm is not None and norm > 0 else None


def day_block(norm_day: norms_service.NormDay) -> dict[str, Any]:
    """The seated person's day: the percent, the runs, the remainder.

    `percent` is the board's day percent over every task (None with no norm in
    any pair). A run is the clock's segment — consecutive units of one article
    at one task — and its percent is count ÷ that article's norm for that task
    (the «КЯ» mixed-article rule, one pair at a time). `remaining` counts what
    the whole day still owes in units of the CURRENT run's article:
    ceil((1 − share) × its norm), from the exact share, so the figure never
    disagrees with the percent by a rounding. None at or over 100 %, and when
    the article in hand has no norm (`norm_missing` -- welding and soldering
    only; an assembly or a testing run carries no norm to miss, «У-5b»).
    """
    percent, _ = norms_service.day_percent(norm_day)
    share = norms_service.day_share(norm_day)
    norms = _norms_by_pair(norm_day)
    clock = norm_day["clock"]
    segments: list[dict[str, Any]] = list(clock["segments"]) if clock else []

    runs: list[dict[str, Any]] = []
    for index, segment in enumerate(segments):
        norm = norms.get((segment["task"], segment["battery_id"]))
        last = index == len(segments) - 1
        runs.append(
            {
                "from": _hm(datetime.fromisoformat(segment["start"])),
                "to": None if last else _hm(datetime.fromisoformat(segment["end"])),
                "task": segment["task"],
                "article": segment["battery_name"],
                "battery_id": segment["battery_id"],
                "count": int(segment["packs"]),
                "percent": percent_of_norm({0: int(segment["packs"])}, {0: norm})[0],
            }
        )

    current = segments[-1] if segments else None
    norm_now = _usable(norms.get((current["task"], current["battery_id"]))) if current else None
    remaining: dict[str, Any] | None = None
    # «Норму не задано» is a card that could carry a norm and does not. At an
    # assembly or a testing table no norm is kept at all («У-5b»), so nothing is
    # missing: the screen shows the count only.
    norm_missing = current is not None and norm_now is None and current["task"] in NORM_TASKS
    done: int | None = None
    if current is not None and norm_now is not None and share is not None:
        done = int(share * norm_now)
        if share < 1:
            left = Fraction(1) - share
            remaining = {
                "count": ceil(left * norm_now),
                "article": current["battery_name"],
                "percent_left": round(100 - (percent or 0.0), 1),
            }
    return {
        "percent": percent,
        "runs": runs,
        "remaining": remaining,
        "norm_missing": norm_missing,
        # The bar under the figures: the day in units of the article in hand.
        "norm": norm_now,
        "done": done,
        "article": current["battery_name"] if current else None,
        "tempo_seconds": clock["tempo_seconds"] if clock else None,
    }


def next_break_of(rules: list[presence.BreakRule], now: datetime) -> dict[str, Any] | None:
    """The first break in force today whose end is after now, or None.

    Overlapping rows are one break (`presence.merged_spans`), named after the
    first row that opens it. `minutes_left` is to its start, or to its end
    while `now` is inside it -- rounded up, so «0 хв» is never said of a break
    still a few seconds away.
    """
    local = now.astimezone(KYIV_TZ)
    day = local.date()
    spans = presence.merged_spans(rules, day, deducted_only=False)
    names: dict[object, str] = {}
    for rule in sorted(rules, key=lambda r: r.starts):
        if rule.in_force(day):
            names.setdefault(rule.starts, rule.name)
    clock = local.time().replace(tzinfo=None)
    for starts, ends in spans:
        if ends <= clock:
            continue
        inside = starts <= clock
        target = datetime.combine(day, ends if inside else starts, tzinfo=KYIV_TZ)
        seconds = (target - local).total_seconds()
        return {
            "name": names.get(starts, ""),
            "starts": starts.strftime("%H:%M"),
            "ends": ends.strftime("%H:%M"),
            "minutes_left": max(0, ceil(seconds / 60)),
            "now": inside,
        }
    return None


async def next_break(db: AsyncSession, now: datetime) -> dict[str, Any] | None:
    """`next_break_of` over the `work_breaks` rows."""
    return next_break_of(await presence.load_breaks(db), now)


async def _run_units(db: AsyncSession, run: LabelRun) -> list[tuple[int, str]] | None:
    """The units a run minted, as (id, serial) in serial order, or None.

    A unit carries no table and no run. What ties them is the mint itself: one
    run stamps all its units with one `created_at` and one maker, minutes at
    most before its row is written. The group of exactly `requested` units
    with the newest stamp in that window is the run's; a remainder run
    («Надрукувати решту») mints none and finds none.
    """
    rows = (
        await db.execute(
            select(BatteryUnit.id, BatteryUnit.serial, BatteryUnit.created_at)
            .where(
                BatteryUnit.current_stage.in_(UNIT_STAGES),
                BatteryUnit.created_at >= run.created_at - RUN_WINDOW,
                BatteryUnit.created_at <= run.created_at,
                BatteryUnit.created_by_id.is_(None)
                if run.actor_worker_id is None
                else BatteryUnit.created_by_id == run.actor_worker_id,
            )
            .order_by(BatteryUnit.created_at.desc(), BatteryUnit.serial)
        )
    ).all()
    groups: dict[datetime, list[tuple[int, str]]] = {}
    for unit_id, serial, created_at in rows:
        groups.setdefault(created_at, []).append((unit_id, serial))
    for stamp in sorted(groups, reverse=True):
        if len(groups[stamp]) == run.requested:
            return groups[stamp]
    return None


async def last_batch(db: AsyncSession, workplace: Workplace) -> dict[str, Any] | None:
    """The assembly table's last label run today, label by label, or None.

    `labels` are in scan order — the scanned and the refused first, by the
    moment of their first answer, then the waiting by serial. A label scanned
    «Зібрано» anywhere is scanned (a pack carried to the next bench is not
    waiting); one refused at this table since the print and never accepted is
    refused. None for any table but assembly, and for one that printed
    nothing today.
    """
    if workplace.station_kind != "assembly":
        return None
    runs = (
        (
            await db.execute(
                select(LabelRun)
                .where(
                    LabelRun.created_at >= start_of_day_kyiv(),
                    LabelRun.workplace_id == workplace.id,
                    LabelRun.label_kind == unit_labels.UNIT_QR_KIND,
                )
                .order_by(LabelRun.created_at.desc(), LabelRun.id.desc())
                .limit(RUNS_LOOKED_AT)
            )
        )
        .scalars()
        .all()
    )
    for run in runs:
        units = await _run_units(db, run)
        if units is not None:
            return await _batch_of(db, workplace, run, units)
    return None


async def _batch_of(
    db: AsyncSession, workplace: Workplace, run: LabelRun, units: list[tuple[int, str]]
) -> dict[str, Any]:
    ids = [unit_id for unit_id, _ in units]
    printed_at = min(
        (
            await db.execute(
                select(func.min(BatteryUnit.created_at)).where(BatteryUnit.id.in_(ids))
            )
        ).scalar_one(),
        run.created_at,
    )
    scanned = dict(
        (
            await db.execute(
                select(StageEvent.unit_id, func.min(StageEvent.scanned_at))
                .where(StageEvent.unit_id.in_(ids), StageEvent.stage == "assembled")
                .group_by(StageEvent.unit_id)
            )
        )
        .tuples()
        .all()
    )
    refused = dict(
        (
            await db.execute(
                select(ScanRefusal.unit_id, func.min(ScanRefusal.at))
                .where(
                    ScanRefusal.unit_id.in_(ids),
                    ScanRefusal.at >= printed_at,
                    ScanRefusal.workplace_id == workplace.id,
                )
                .group_by(ScanRefusal.unit_id)
            )
        )
        .tuples()
        .all()
    )
    answered: list[tuple[datetime, str, str]] = []
    waiting: list[str] = []
    for unit_id, serial in units:
        if unit_id in scanned:
            answered.append((scanned[unit_id], serial, "scanned"))
        elif unit_id in refused:
            answered.append((refused[unit_id], serial, "refused"))
        else:
            waiting.append(serial)
    answered.sort()
    labels = [{"serial": serial, "state": state} for _, serial, state in answered]
    labels += [{"serial": serial, "state": "waiting"} for serial in waiting]
    count_scanned = sum(1 for label in labels if label["state"] == "scanned")
    count_refused = sum(1 for label in labels if label["state"] == "refused")
    return {
        "printed": len(labels),
        "scanned": count_scanned,
        "refused": count_refused,
        "waiting": len(waiting),
        "printed_at": _hm(run.created_at),
        "labels": labels,
    }


async def article_in_hand(
    db: AsyncSession, workplace: Workplace, day: dict[str, Any] | None, fallback: int | None
) -> int | None:
    """The battery the table is on: the seated person's current run, the table's last
    scan today, or the caller's fallback (the table's last article, the plant's current)."""
    if day and day["runs"]:
        return int(day["runs"][-1]["battery_id"])
    last = (
        await db.execute(
            select(BatteryUnit.battery_id)
            .join(StageEvent, StageEvent.unit_id == BatteryUnit.id)
            .where(
                StageEvent.workplace_id == workplace.id,
                StageEvent.scanned_at >= start_of_day_kyiv(),
            )
            .order_by(StageEvent.scanned_at.desc(), StageEvent.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return int(last) if last is not None else fallback


async def cells_from(db: AsyncSession, battery_id: int | None) -> str | None:
    """The cell maker's name for one article, or None when the card does not say.

    `outerjoin` both ways: a card whose cell or maker is missing still answers.
    """
    if battery_id is None:
        return None
    name = (
        await db.execute(
            select(CellManufacturer.name)
            .select_from(BatteryConfig)
            .outerjoin(BatteryCell, BatteryCell.code == BatteryConfig.cell_code)
            .outerjoin(CellManufacturer, CellManufacturer.code == BatteryCell.manufacturer_code)
            .where(BatteryConfig.id == battery_id)
        )
    ).scalar_one_or_none()
    return str(name) if name else None
