"""The foreman's roster for today: output, the norm's hour, and where each person is («Р-27» pass 2).

Three lines under a name on «Явка», read in one request for the whole roster
(`GET /foreman/shift/current/day`) rather than one per row:

* **«сьогодні зварено 38 шт»** — the person's main task today and its credited
  count, straight from `norms_service.day_norms` (the credit rule of «КЯ-3»,
  the same figure the phone's «Сьогодні» card and the people board read). The
  main task is the one with the most credited units; the line's order breaks a
  tie, as `core.tempo.main_family` does for scans.
* **«за темпом норма о 15:10 · з поправкою на вечір ≈ 15:40»** — the first
  hour is the norm clock's own `finish_at` (`core.norms.norm_clock` at the
  person's median between scans today), never recomputed here. The second is
  that remaining time with the part after 14:00 Kyiv stretched by the person's
  **evening ratio**: over their last ten working days with scans, the median of
  each day's (median interval after 14:00 ÷ median interval before 14:00),
  breaks excluded. Until ten such days exist the ratio is 1,15, and
  `ratio_days` says how many days backed it. Only the part of the remaining
  time that falls after 14:00 is stretched: the ratio measures how the
  afternoon compares with the morning, and stretching morning minutes by it
  would count the slowdown where it does not happen.
* **the table and the mark** — the open table binding (label and since when)
  and today's attendance mark (when, and whether the person marked it
  themselves), so the sub-line can say
  «Зварка 1_0 з 07:50 · власна відмітка о 07:52»
  without a second request.

The ratio depends only on days before today, so it is computed once per Kyiv
day per person and kept in a module cache: the roster is refetched every
minute on every foreman tablet, and the ten days behind it do not change.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, time, timedelta
from statistics import median
from typing import Any, TypedDict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core import tempo
from core.norms import Task
from core.timeutils import KYIV_TZ, start_of_day_kyiv
from database.models import (
    Attendance,
    BatteryUnit,
    Shift,
    StageEvent,
    Workplace,
    WorkplaceBinding,
)
from services import norms_service
from services.norms_service import NormDay

# The hour the afternoon starts, Kyiv time.
EVENING_FROM = time(14, 0)
# The working days a person's ratio is the median of.
RATIO_DAYS = 10
# The ratio until those ten days exist: a plant-wide guess of how much slower
# an afternoon is, replaced by the person's own figure once it is measured.
DEFAULT_RATIO = 1.15
# How far back the ten days are looked for. Four weeks hold ten working days
# for anybody who scans most days; a person who scans less waits on 1,15.
LOOKBACK_DAYS = 28
# A side of the day (before or after 14:00) with fewer timed units than this
# says nothing about that side.
MIN_SIDE = 2


class TodayOutput(TypedDict):
    task: Task
    count: int


class Forecast(TypedDict):
    at_tempo: str
    with_evening: str
    ratio_days: int


class Ratio(TypedDict):
    ratio: float
    days: int


# (Kyiv day, worker id) → {family: Ratio}. A day's entries are dropped the
# first time a later day is asked for, so the cache holds one day at most.
_RATIO_CACHE: dict[tuple[date, int], dict[str, Ratio]] = {}


def main_output(norm_day: Mapping[str, Any]) -> TodayOutput | None:
    """The task with the most credited units today and that count; None with nothing credited."""
    best: TodayOutput | None = None
    for block in norm_day.get("tasks", []):
        count = sum(int(article["count"]) for article in block["articles"])
        if count > 0 and (best is None or count > best["count"]):
            best = {"task": block["task"], "count": count}
    return best


def kyiv_clock(moment: datetime) -> str:
    """«15:10» — an aware moment as the Kyiv wall clock reads it."""
    return moment.astimezone(KYIV_TZ).strftime("%H:%M")


def day_ratio(items: Sequence[tempo.Interval]) -> float | None:
    """One day's afternoon against its morning, for one family; None when a side is missing.

    The day's breaks are cut first (`tempo.without_breaks`): a lunch is not a
    slow afternoon. An interval belongs to the side its closing scan is on.
    """
    worked = tempo.without_breaks(items)
    before = [
        i.seconds for i in worked if i.event.scanned_at.astimezone(KYIV_TZ).time() < EVENING_FROM
    ]
    after = [
        i.seconds for i in worked if i.event.scanned_at.astimezone(KYIV_TZ).time() >= EVENING_FROM
    ]
    if len(before) < MIN_SIDE or len(after) < MIN_SIDE:
        return None
    morning = float(median(before))
    if morning <= 0:
        return None
    return float(median(after)) / morning


def evening_ratio(day_ratios: Sequence[float]) -> Ratio:
    """The median of the newest ten days' ratios, or 1,15 while fewer than ten exist.

    `day_ratios` is newest first; `days` is how many of them back the answer.
    """
    newest = list(day_ratios[:RATIO_DAYS])
    if len(newest) < RATIO_DAYS:
        return {"ratio": DEFAULT_RATIO, "days": len(newest)}
    return {"ratio": float(median(newest)), "days": RATIO_DAYS}


def ratios_by_family(
    events: Iterable[tempo.TempoEvent], breaks: Sequence[tempo.Span]
) -> dict[str, Ratio]:
    """One person's past scans → their evening ratio for every family they worked in."""
    by_day: dict[date, list[tempo.TempoEvent]] = defaultdict(list)
    for event in events:
        by_day[event.scanned_at.astimezone(KYIV_TZ).date()].append(event)
    per_family: dict[str, list[float]] = defaultdict(list)
    for day in sorted(by_day, reverse=True):
        for family, items in tempo.by_family(by_day[day], breaks).items():
            ratio = day_ratio(items)
            if ratio is not None:
                per_family[family].append(ratio)
    return {family: evening_ratio(values) for family, values in per_family.items()}


def with_evening(now: datetime, seconds_left: float, ratio: float) -> datetime:
    """The hour the norm closes when the time left after 14:00 runs `ratio` times slower."""
    local_now = now.astimezone(KYIV_TZ)
    evening = datetime.combine(local_now.date(), EVENING_FROM, tzinfo=KYIV_TZ)
    morning_left = max(0.0, (evening - local_now).total_seconds())
    before = min(seconds_left, morning_left)
    after = seconds_left - before
    return local_now + timedelta(seconds=before + after * ratio)


def forecast_of(clock: Mapping[str, Any] | None, now: datetime, ratio: Ratio) -> Forecast | None:
    """The two hours of the forecast line, or None when the clock has nothing to say.

    None with no clock (no norm, nothing scanned), with no tempo yet, and once
    the norm is done.
    """
    if not clock or clock.get("norm") is None:
        return None
    seconds_left = clock.get("seconds_left")
    finish_at = clock.get("finish_at")
    if seconds_left is None or finish_at is None or (clock.get("packs_left") or 0) <= 0:
        return None
    return {
        "at_tempo": kyiv_clock(datetime.fromisoformat(finish_at)),
        "with_evening": kyiv_clock(with_evening(now, float(seconds_left), ratio["ratio"])),
        "ratio_days": ratio["days"],
    }


async def _past_events(
    db: AsyncSession, worker_ids: list[int], today: date
) -> dict[int, list[tempo.TempoEvent]]:
    """Every counted scan of the roster in the lookback window, one query, by person."""
    since = start_of_day_kyiv(today - timedelta(days=LOOKBACK_DAYS))
    until = start_of_day_kyiv(today)
    stmt = (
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
        # (worker_id, scanned_at) is `ix_stage_events_worker_scanned`.
        .where(
            StageEvent.worker_id.in_(worker_ids),
            StageEvent.scanned_at >= since,
            StageEvent.scanned_at < until,
            StageEvent.stage.in_(tuple(norms_service.STAGE_TASK)),
            StageEvent.source != "found",
        )
        .order_by(StageEvent.worker_id, StageEvent.scanned_at, StageEvent.id)
    )
    out: dict[int, list[tempo.TempoEvent]] = defaultdict(list)
    for event_id, worker_id, stage, scanned_at, workplace_id, source, battery_id in (
        await db.execute(stmt)
    ).all():
        out[worker_id].append(
            tempo.TempoEvent(event_id, stage, workplace_id, scanned_at, source, battery_id)
        )
    return out


async def evening_ratios(
    db: AsyncSession, worker_ids: list[int], today: date
) -> dict[int, dict[str, Ratio]]:
    """Each person's ratio per family, from the cache or from one query for the rest."""
    for key in [key for key in _RATIO_CACHE if key[0] != today]:
        del _RATIO_CACHE[key]
    missing = [wid for wid in worker_ids if (today, wid) not in _RATIO_CACHE]
    if missing:
        events = await _past_events(db, missing, today)
        breaks = await norms_service.break_spans(
            db, today - timedelta(days=LOOKBACK_DAYS), today - timedelta(days=1)
        )

        def compute() -> dict[int, dict[str, Ratio]]:
            return {wid: ratios_by_family(events.get(wid, []), breaks) for wid in missing}

        # Medians over four weeks of a whole roster's scans: CPU, off the loop.
        computed = await asyncio.to_thread(compute)
        for wid, ratios in computed.items():
            _RATIO_CACHE[(today, wid)] = ratios
    return {wid: _RATIO_CACHE.get((today, wid), {}) for wid in worker_ids}


async def _open_tables(db: AsyncSession, worker_ids: list[int]) -> dict[int, dict[str, str]]:
    """The table each person stands at now, with the moment they took it."""
    stmt = (
        select(WorkplaceBinding.worker_id, Workplace.label_uk, WorkplaceBinding.bound_at)
        .join(Workplace, Workplace.id == WorkplaceBinding.workplace_id)
        .where(
            WorkplaceBinding.worker_id.in_(worker_ids),
            WorkplaceBinding.released_at.is_(None),
        )
    )
    return {
        worker_id: {"label": label, "since": bound_at.isoformat()}
        for worker_id, label, bound_at in (await db.execute(stmt)).all()
        if worker_id is not None
    }


async def _today_marks(
    db: AsyncSession, worker_ids: list[int], today: date
) -> dict[int, dict[str, Any]]:
    """Today's newest mark of each person across the day's shifts: when, and by whom."""
    stmt = (
        select(Attendance.worker_id, Attendance.marked_at, Attendance.edited_by_id)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(Shift.date == today, Attendance.worker_id.in_(worker_ids))
    )
    out: dict[int, dict[str, Any]] = {}
    for worker_id, marked_at, edited_by_id in (await db.execute(stmt)).all():
        if worker_id is None:
            continue
        seen = out.get(worker_id)
        if seen is not None and (marked_at is None or (seen["at"] or "") >= marked_at.isoformat()):
            continue
        out[worker_id] = {
            "at": marked_at.isoformat() if marked_at else None,
            "self": edited_by_id == worker_id,
        }
    return out


async def day_rows(
    db: AsyncSession, worker_ids: list[int], now: datetime
) -> list[tuple[dict[str, Any], NormDay | None]]:
    """Each person's roster row for today, beside the `NormDay` it was read from.

    The roster keeps the rows; the person card («Р-27» pass 3) also reads the
    clock and the credited tasks off the second half, so the two screens say
    one day with one read rather than two.
    """
    today = now.astimezone(KYIV_TZ).date()
    ids = list(dict.fromkeys(worker_ids))
    if not ids:
        return []
    norms = await norms_service.day_norms(db, today, ids, now)
    ratios = await evening_ratios(db, ids, today)
    tables = await _open_tables(db, ids)
    marks = await _today_marks(db, ids, today)
    rows: list[tuple[dict[str, Any], NormDay | None]] = []
    for wid in ids:
        norm_day = norms.get(wid)
        clock = norm_day["clock"] if norm_day else None
        family = norms_service.FAMILY_OF_TASK.get(clock["task"]) if clock else None
        ratio = ratios.get(wid, {}).get(family or "", {"ratio": DEFAULT_RATIO, "days": 0})
        row = {
            "worker_id": wid,
            "today_output": main_output(norm_day) if norm_day else None,
            "forecast": forecast_of(clock, now, ratio),
            "table": tables.get(wid),
            "mark": marks.get(wid),
        }
        rows.append((row, norm_day))
    return rows


async def roster_day(db: AsyncSession, worker_ids: list[int], now: datetime) -> dict[str, Any]:
    """`GET /foreman/shift/current/day`: every roster person's line data for today."""
    today = now.astimezone(KYIV_TZ).date()
    rows = await day_rows(db, worker_ids, now)
    return {"date": today.isoformat(), "workers": [row for row, _ in rows]}
