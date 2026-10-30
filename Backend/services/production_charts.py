"""«Графіки»: the scanned floor over a period, every series the panel draws («КЯ-6», 25.10.2026).

The owner asked for every figure the system can show and compute, drawn:
«добавь графики, вообще всё, что можно отображать и высчитывать». One read
answers the whole tab, so the six cards agree about the period they show.

Read-only, bounded by the panel's `MAX_RANGE_DAYS` («Р-21»'s sentence), and
aggregated in SQL wherever the series is a count (invariant 20: no rows into
pandas). Two series need the scans themselves and read them bounded by the
same range: the norm (`norms_service.day_norms`, the plant's one rule, a day
at a time) and the tempo (`core.tempo`, which cuts a person's breaks out of a
day before anything is pooled). The series:

* `output_by_day` — assembled, welded, soldered and `tested_ok` per Kyiv day,
  every scan at a table (the people board's rule: a desk decision is not a
  scan), every day of the range present so the axis has no holes.
* `norm_by_person_by_day` — each scanning person's day percent
  (`norms_service.day_percent`) for every day they have one; the eight with the
  most counted scans in the range are flagged `top` (the lines), the rest are
  the table under them. People in the plant's order (invariant 28); output
  chooses who is drawn, never the order.
* `defects_by_reason` — defects found in the range by the tester's reason;
  NULL is the defect recorded without one.
* `defects_by_producer` — the same defects charged by «П-5»'s rule
  (`production_reads.defects_made`); `unattributed` counts the ones that name
  nobody.
* `refusals_by_day` — the refused scans per day and class. **Read from the
  seven-day Redis counters of «СК-2» (`scan_refusals.read`)**: the table that
  keeps every refusal is «КЯ-2»'s, built beside this one, and the follow-up
  «КЯ-6b» switches this series to it. Until then the series is the seven
  days the counters keep, whatever the period, and a Redis that does not
  answer is `available: false`, never zeros.
* `tempo_by_article_by_week` — the median seconds a pack took per article and
  stage family per ISO week (Monday's date), every person's breaks of each day
  cut first; two intervals at least, as everywhere.
* `reworks_by_week` — packs sent round again: each (pack, pass > 1) counted
  once, in the week its first scan of that pass happened.

A named series leaves out people in stealth (`is_hidden`, `.isnot(True)`):
stealth hides a person from every list. The totals — output, reasons,
reworks — still count their scans, because the packs were made.

The two named series are the trade's own business («КЯ-16»,
`production_reads.person_scope`): a reader who does not lead the whole plant
reads them for his own people only, and the eight lines are the eight of
his. Everything else on the tab is the plant's for everybody.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from statistics import median
from typing import Any

from sqlalchemy import Date, cast, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from core import tempo
from core.schemas import post_label
from core.timeutils import KYIV_TZ, to_kyiv, today_kyiv
from database.models import BatteryConfig, BatteryUnit, StageEvent, Worker, Workplace
from services import norms_service, scan_refusals
from services.norms_service import day_bounds, day_percent
from services.production_reads import _AT_A_TABLE, defects_made, in_scope
from services.productivity import bounded
from services.spec_order import spec_priority_map, worker_sort_key

OUTPUT_STAGES: tuple[str, ...] = ("assembled", "welded", "soldered", "tested_ok")
WORK_STAGES: tuple[str, ...] = (*OUTPUT_STAGES, "tested_defect")

# The lines of the norm chart: past eight a line chart is a tangle, and the
# categorical palette has eight slots. Everybody else is in the table.
TOP_PEOPLE = 8

# The counters keep a week («СК-2»).
REFUSAL_DAYS = scan_refusals.KEEP_SECONDS // 86_400


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _kyiv_day() -> Any:
    """`scanned_at` as its Kyiv calendar day, in SQL."""
    return cast(func.timezone(KYIV_TZ.key, StageEvent.scanned_at), Date)


async def _output_by_day(
    db: AsyncSession, start: date, end: date
) -> tuple[list[dict[str, Any]], dict[int, int]]:
    """Per day the four stages, and per person the counted scans of the range."""
    first, _ = day_bounds(start)
    _, last = day_bounds(end)
    day = _kyiv_day()
    by_day: dict[date, dict[str, int]] = {
        d: dict.fromkeys(OUTPUT_STAGES, 0) for d in _days(start, end)
    }
    for scan_day, stage, count in (
        await db.execute(
            select(day, StageEvent.stage, func.count())
            .where(
                StageEvent.stage.in_(OUTPUT_STAGES),
                StageEvent.scanned_at >= first,
                StageEvent.scanned_at < last,
                _AT_A_TABLE,
            )
            .group_by(day, StageEvent.stage)
        )
    ).all():
        if scan_day in by_day:
            by_day[scan_day][stage] = int(count)
    per_person: dict[int, int] = {}
    for worker_id, count in (
        await db.execute(
            select(StageEvent.worker_id, func.count())
            .where(
                StageEvent.stage.in_(WORK_STAGES),
                StageEvent.scanned_at >= first,
                StageEvent.scanned_at < last,
                StageEvent.worker_id.isnot(None),
                _AT_A_TABLE,
            )
            .group_by(StageEvent.worker_id)
        )
    ).all():
        per_person[int(worker_id)] = int(count)
    rows = [{"date": d.isoformat(), **counts} for d, counts in sorted(by_day.items())]
    return rows, per_person


async def _norm_by_person(
    db: AsyncSession,
    start: date,
    end: date,
    output: dict[int, int],
    scope: set[int] | None = None,
) -> list[dict[str, Any]]:
    """Every scanning person's day percent, a day at a time, by the plant's own rule."""
    first, _ = day_bounds(start)
    _, last = day_bounds(end)
    day = _kyiv_day()
    scan_days = (
        (
            await db.execute(
                select(day)
                .where(
                    StageEvent.stage.in_(tuple(norms_service.STAGE_TASK)),
                    StageEvent.scanned_at >= first,
                    StageEvent.scanned_at < last,
                    StageEvent.worker_id.isnot(None),
                )
                .group_by(day)
            )
        )
        .scalars()
        .all()
    )
    percents: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for scan_day in sorted(scan_days):
        for worker_id, norm_day in (await norms_service.day_norms(db, scan_day)).items():
            if norm_day["source"] != "scans":
                continue
            percent, _ = day_percent(norm_day)
            if percent is not None:
                percents[worker_id].append(
                    {"date": scan_day.isoformat(), "percent": round(percent, 1)}
                )
    if not percents:
        return []
    workers = (
        (
            await db.execute(
                select(Worker).where(Worker.id.in_(list(percents)), Worker.is_hidden.isnot(True))
            )
        )
        .scalars()
        .all()
    )
    workers = [worker for worker in workers if in_scope(scope, worker.id)]
    top = set(
        sorted(
            (worker.id for worker in workers),
            key=lambda wid: (-output.get(wid, 0), wid),
        )[:TOP_PEOPLE]
    )
    ranks = await spec_priority_map(db)
    return [
        {
            "worker_id": worker.id,
            "full_name": worker.full_name,
            "post_label": post_label(worker.specialization) or None,
            "output": output.get(worker.id, 0),
            "top": worker.id in top,
            "days": percents[worker.id],
        }
        for worker in sorted(workers, key=lambda w: worker_sort_key(ranks, w))
    ]


async def _defects(
    db: AsyncSession, start: date, end: date, scope: set[int] | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    first, _ = day_bounds(start)
    _, last = day_bounds(end)
    by_reason = [
        {"reason": reason, "count": int(count)}
        for reason, count in (
            await db.execute(
                select(StageEvent.defect_reason, func.count())
                .where(
                    StageEvent.stage == "tested_defect",
                    StageEvent.scanned_at >= first,
                    StageEvent.scanned_at < last,
                )
                .group_by(StageEvent.defect_reason)
            )
        ).all()
    ]
    by_reason.sort(key=lambda row: (-row["count"], row["reason"] or ""))

    counts: dict[int, int] = defaultdict(int)
    names: dict[int, str] = {}
    unattributed = 0
    for defect in await defects_made(db, first, last):
        if defect["made_by_id"] is None:
            unattributed += 1
            continue
        worker_id = int(defect["made_by_id"])
        counts[worker_id] += 1
        names[worker_id] = defect["made_by_name"] or ""
    visible: set[int] = set()
    if counts:
        visible = set(
            (
                await db.execute(
                    select(Worker.id).where(
                        Worker.id.in_(list(counts)), Worker.is_hidden.isnot(True)
                    )
                )
            )
            .scalars()
            .all()
        )
    producers: list[dict[str, Any]] = [
        {"worker_id": worker_id, "full_name": names[worker_id], "count": count}
        for worker_id, count in counts.items()
        if worker_id in visible and in_scope(scope, worker_id)
    ]
    producers.sort(key=lambda row: (-row["count"], row["full_name"], row["worker_id"]))
    return by_reason, {"people": producers, "unattributed": unattributed}


async def _refusals(db: AsyncSession, today: date) -> dict[str, Any]:
    """The last seven days of the «СК-2» counters, summed over every table, per class."""
    first = today - timedelta(days=REFUSAL_DAYS - 1)
    codes = (await db.execute(select(Workplace.code))).scalars().all()
    days: list[dict[str, Any]] = []
    for day in _days(first, today):
        counts = await scan_refusals.read(codes, day)
        if any(not entry["available"] for entry in counts.values()):
            return {
                "available": False,
                "start": first.isoformat(),
                "end": today.isoformat(),
                "days": [],
            }
        by_reason: dict[str, int] = defaultdict(int)
        for entry in counts.values():
            for reason, n in entry["by_reason"].items():
                by_reason[reason] += n
        days.append(
            {
                "date": day.isoformat(),
                "total": sum(by_reason.values()),
                "by_reason": dict(by_reason),
            }
        )
    return {"available": True, "start": first.isoformat(), "end": today.isoformat(), "days": days}


async def _tempo_by_week(db: AsyncSession, start: date, end: date) -> list[dict[str, Any]]:
    """Per article × family × ISO week, the median of everybody's intervals, breaks cut first."""
    first, _ = day_bounds(start)
    _, last = day_bounds(end)
    per_day: dict[tuple[int, date], list[tempo.TempoEvent]] = defaultdict(list)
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
                StageEvent.scanned_at >= first,
                StageEvent.scanned_at < last,
                StageEvent.worker_id.isnot(None),
            )
        )
    ).all():
        names[row.battery_id] = row.name
        per_day[(row.worker_id, to_kyiv(row.scanned_at).date())].append(
            tempo.TempoEvent(
                key=row.id,
                stage=row.stage,
                workplace_id=row.workplace_id,
                scanned_at=row.scanned_at,
                source=row.source,
                battery_id=row.battery_id,
            )
        )
    seconds: dict[tuple[int, str], dict[date, list[float]]] = defaultdict(lambda: defaultdict(list))
    for (_, day), events in per_day.items():
        week = _monday(day)
        for family, family_intervals in tempo.by_family(events).items():
            summary = tempo.summarise([i.seconds for i in family_intervals])
            for interval in family_intervals:
                if summary is not None and interval.seconds > summary["threshold_seconds"]:
                    continue
                battery_id = interval.event.battery_id
                assert battery_id is not None  # noqa: S101 — every event above carries one
                seconds[(battery_id, family)][week].append(interval.seconds)
    series: list[dict[str, Any]] = []
    for (battery_id, family), weeks in seconds.items():
        points = [
            {"week": week.isoformat(), "median_seconds": float(median(values)), "n": len(values)}
            for week, values in sorted(weeks.items())
            if len(values) >= tempo.MIN_INTERVALS
        ]
        if points:
            series.append(
                {
                    "battery_id": battery_id,
                    "battery_name": names[battery_id],
                    "stage": family,
                    "n": sum(point["n"] for point in points),
                    "points": points,
                }
            )
    series.sort(
        key=lambda s: (s["battery_name"], s["battery_id"], tempo.FAMILY_ORDER.index(s["stage"]))
    )
    return series


async def _reworks_by_week(db: AsyncSession, start: date, end: date) -> list[dict[str, Any]]:
    """Each (pack, pass > 1) once, in the week of its first scan, every week of the range."""
    first, _ = day_bounds(start)
    _, last = day_bounds(end)
    earlier = aliased(StageEvent)
    passes = (
        select(
            StageEvent.unit_id,
            StageEvent.pass_no,
            func.min(StageEvent.scanned_at).label("opened_at"),
        )
        .where(
            StageEvent.pass_no > 1,
            StageEvent.stage.in_(WORK_STAGES),
            StageEvent.scanned_at >= first,
            StageEvent.scanned_at < last,
            # A pass opened before the range belongs to the week it opened in.
            ~exists().where(
                earlier.unit_id == StageEvent.unit_id,
                earlier.pass_no == StageEvent.pass_no,
                earlier.scanned_at < first,
            ),
        )
        .group_by(StageEvent.unit_id, StageEvent.pass_no)
        .subquery()
    )
    week = cast(func.date_trunc("week", func.timezone(KYIV_TZ.key, passes.c.opened_at)), Date)
    counts = {
        monday: int(count)
        for monday, count in (await db.execute(select(week, func.count()).group_by(week))).all()
    }
    weeks = sorted({_monday(day) for day in _days(start, end)})
    return [{"week": monday.isoformat(), "count": counts.get(monday, 0)} for monday in weeks]


async def charts(
    db: AsyncSession, start: date, end: date, scope: set[int] | None = None
) -> dict[str, Any]:
    """Every series of «Графіки» for `[start, end]`, Kyiv days, both ends included.

    `scope` narrows the two named series to the reader's people («КЯ-16»).
    """
    start, end = bounded(start, end)
    output, per_person = await _output_by_day(db, start, end)
    by_reason, by_producer = await _defects(db, start, end, scope)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "output_by_day": output,
        "norm_by_person_by_day": await _norm_by_person(db, start, end, per_person, scope),
        "defects_by_reason": by_reason,
        "defects_by_producer": by_producer,
        "refusals_by_day": await _refusals(db, today_kyiv()),
        "tempo_by_article_by_week": await _tempo_by_week(db, start, end),
        "reworks_by_week": await _reworks_by_week(db, start, end),
    }
