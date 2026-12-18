"""Productivity over a period, per person and per stage («У-3», «У-3b», 02.10.2026).

The owner: «продуктивность каждого человека — в пайке, в сварке, везде», and
«выбирать конкретного человека… потому что люди могут менять свои профессии».
So the unit is a person × a stage family, never a person × a post:
a man who welded in September and solders in October reads as two rows of one
card.

Read only, from the scan log. Per row: the packs, the days with a scan, packs
a day, the median tempo of the range (`core.tempo`, each day timed on its own
and the person's breaks of that day left out), and for welding and soldering
the norm fraction summed over the days (`norms_service.day_norms`, the plant's
own rule). Assembly and «ВТК» carry no norm: only welding and soldering have
one («У-5b», 13.11.2026, the owner's word), so their norm fraction is «—».

The packs are net («КЯ-3», `core/credit.py`): a pack's first scan of a stage
and the redo of a stage a defect named are +1, a pass-through is 0, and a
defect of the person's own work is −1 on the day it was found — so a range
can hold a debit for work done before it. The days and the tempo stay the
scans' own: they say when the person stood at the table.

A desk decision (the panel's «Позначити брак») is not a scan and counts
nowhere here, the rule of `services/production_reads`.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core import tempo
from core.credit import CreditLine
from core.errors import NotFoundError, ValidationError
from core.schemas import post_label
from core.timeutils import start_of_day_kyiv, to_kyiv
from database.models import BatteryUnit, StageEvent, Worker
from services import credit_reads, norms_service
from services.production_reads import defects_made_by
from services.production_service import MAX_RANGE_DAYS, RANGE_TOO_LONG
from services.spec_order import spec_priority_map, worker_sort_key

WORK_STAGES = ("assembled", "welded", "soldered", "tested_ok", "tested_defect")

# The credited task of each family. All four count packs; only welding and
# soldering carry a norm («У-5b», 13.11.2026), so an assembly or a testing task
# block has `percent: None` and adds no norm fraction below.
NORM_TASK_OF_FAMILY = {
    "assembled": "assembly",
    "welded": "welding",
    "soldered": "soldering",
    "testing": "testing",
}

FAMILY_OF_TASK = {task: family for family, task in NORM_TASK_OF_FAMILY.items()}

FAMILY_WORDS = {
    "assembled": "Збирання",
    "welded": "Зварювання",
    "soldered": "Паяння",
    "testing": "ВТК",
}


# The card that does not exist, and the card a reader may not read (M2-21a): one
# sentence, so the answer never says which.
PERSON_NOT_FOUND = "Людину не знайдено - можливо, картку видалено"


def bounded(start: date, end: date) -> tuple[date, date]:
    """The range ordered and held to `MAX_RANGE_DAYS`, the sentence of «Р-21»."""
    if end < start:
        start, end = end, start
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise ValidationError(RANGE_TOO_LONG.format(days=MAX_RANGE_DAYS))
    return start, end


class _Tally:
    """One person's range: the scans cut into days for the tempo, the credit lines for the packs."""

    def __init__(self) -> None:
        self.packs: dict[str, int] = defaultdict(int)
        self.scanned: dict[str, int] = defaultdict(int)
        self.days: dict[str, set[date]] = defaultdict(set)
        self.by_day: dict[date, list[tempo.TempoEvent]] = defaultdict(list)
        self.day_packs: dict[date, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        # «КЯ-11»: the range's deducted breaks, taken off a gap before a pile shares it.
        self.breaks: list[tempo.Span] = []

    def add(self, event: tempo.TempoEvent, family: str) -> None:
        day = to_kyiv(event.scanned_at).date()
        self.scanned[family] += 1
        self.days[family].add(day)
        self.by_day[day].append(event)

    def credit(self, line: CreditLine) -> None:
        """One +1 or −1 of `core/credit.py`, on the day it lands."""
        family = FAMILY_OF_TASK[line.task]
        day = to_kyiv(line.at).date()
        self.packs[family] += line.delta
        self.days[family].add(day)
        self.day_packs[day][family] += line.delta

    def medians(self) -> dict[str, dict[str, Any] | None]:
        """Each family's tempo over the range, breaks of each day left out first."""
        seconds: dict[str, list[float]] = defaultdict(list)
        for events in self.by_day.values():
            for family, family_intervals in tempo.by_family(events, self.breaks).items():
                for interval in tempo.without_breaks(family_intervals):
                    seconds[family].append(interval.seconds)
        out: dict[str, dict[str, Any] | None] = {}
        for family in self.days:
            summary = tempo.summarise(seconds.get(family, []))
            out[family] = (
                None
                if summary is None
                else {"median_seconds": summary["median_seconds"], "n": summary["n"]}
            )
        return out


async def _tallies(
    db: AsyncSession,
    start: date,
    end: date,
    worker_id: int | None = None,
    order_id: int | None = None,
) -> dict[int, _Tally]:
    query = (
        select(
            StageEvent.id,
            StageEvent.worker_id,
            StageEvent.stage,
            StageEvent.workplace_id,
            StageEvent.scanned_at,
            StageEvent.source,
            BatteryUnit.battery_id,
        )
        .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
        .where(
            StageEvent.stage.in_(WORK_STAGES),
            StageEvent.scanned_at >= start_of_day_kyiv(start),
            StageEvent.scanned_at < start_of_day_kyiv(end + timedelta(days=1)),
            StageEvent.worker_id.isnot(None),
        )
    )
    if worker_id is not None:
        query = query.where(StageEvent.worker_id == worker_id)
    if order_id is not None:
        query = query.where(BatteryUnit.order_id == order_id)
    tallies: dict[int, _Tally] = defaultdict(_Tally)
    window = (start_of_day_kyiv(start), start_of_day_kyiv(end + timedelta(days=1)))
    for line in await credit_reads.window_lines(
        db, *window, None if worker_id is None else [worker_id], order_id
    ):
        tallies[line.worker_id].credit(line)
    for row in (await db.execute(query)).all():
        event = tempo.TempoEvent(
            key=row.id,
            stage=row.stage,
            workplace_id=row.workplace_id,
            scanned_at=row.scanned_at,
            source=row.source,
            battery_id=row.battery_id,
        )
        family = tempo.family_of(event)
        if family is not None:
            tallies[row.worker_id].add(event, family)
    if tallies:
        breaks = await norms_service.break_spans(db, start, end)
        for tally in tallies.values():
            tally.breaks = breaks
    return tallies


async def _norm_days(db: AsyncSession, tallies: dict[int, _Tally]) -> dict[int, dict[str, float]]:
    """worker → family → Σ norm fraction over their days, every family with a norm."""
    days: set[date] = set()
    for tally in tallies.values():
        for family in NORM_TASK_OF_FAMILY:
            days |= tally.days.get(family, set())
    out: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    ids = list(tallies)
    for day in sorted(days):
        for worker_id, norm_day in (await norms_service.day_norms(db, day, ids)).items():
            for task in norm_day["tasks"]:
                if task["percent"] is None:
                    continue
                family = next(f for f, t in NORM_TASK_OF_FAMILY.items() if t == task["task"])
                out[worker_id][family] += task["percent"] / 100.0
    return out


def _rows(tally: _Tally, norm_days: dict[str, float] | None) -> list[dict[str, Any]]:
    medians = tally.medians()
    rows = []
    for family in tempo.FAMILY_ORDER:
        # A stage the person scanned, or was credited or charged at.
        if not tally.days.get(family):
            continue
        packs = tally.packs.get(family, 0)
        days = len(tally.days[family])
        norm = None if norm_days is None else norm_days.get(family)
        rows.append(
            {
                "stage": family,
                "packs": packs,
                "days": days,
                "packs_a_day": round(packs / days, 1),
                "tempo": medians.get(family),
                # The days' fractions summed: 12,4 is twelve and a bit days of
                # norm in the range; None where the stage has no norm.
                "norm_days": None if norm is None else round(norm, 2),
            }
        )
    return rows


async def people(
    db: AsyncSession, start: date, end: date, order_id: int | None = None
) -> list[dict[str, Any]]:
    """Everybody who scanned in the range, in the plant's own order of people.

    With `order_id` it is «Хто робив» on the order page: the packs of that
    order only, and no norm -- a norm is a day's whole work, not one order's.
    """
    start, end = bounded(start, end)
    tallies = await _tallies(db, start, end, order_id=order_id)
    if not tallies:
        return []
    norms = None if order_id is not None else await _norm_days(db, tallies)
    workers = {
        w.id: w
        for w in (await db.execute(select(Worker).where(Worker.id.in_(list(tallies)))))
        .scalars()
        .all()
    }
    ranks = await spec_priority_map(db)
    out = []
    for worker in sorted(workers.values(), key=lambda w: worker_sort_key(ranks, w)):
        out.append(
            {
                "worker_id": worker.id,
                "full_name": worker.full_name,
                "post_label": post_label(worker.specialization) or None,
                "stages": _rows(tallies[worker.id], None if norms is None else norms[worker.id]),
            }
        )
    return out


async def person(db: AsyncSession, worker_id: int, start: date, end: date) -> dict[str, Any]:
    """One person's card: every trade of the range, then the days, then the defects they made."""
    start, end = bounded(start, end)
    worker = (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one_or_none()
    if worker is None:
        raise NotFoundError(PERSON_NOT_FOUND)
    tallies = await _tallies(db, start, end, worker_id=worker_id)
    tally = tallies.get(worker_id, _Tally())
    norms = (await _norm_days(db, {worker_id: tally})).get(worker_id, {}) if tallies else {}
    defects = await defects_made_by(
        db, worker_id, start_of_day_kyiv(start), start_of_day_kyiv(end + timedelta(days=1))
    )
    return {
        "worker_id": worker.id,
        "full_name": worker.full_name,
        "post_label": post_label(worker.specialization) or None,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "stages": _rows(tally, norms),
        # A day without a scan is absent, not a row of zeros.
        "days": [
            {"date": day.isoformat(), "packs": dict(tally.day_packs[day])}
            for day in sorted(tally.day_packs)
        ],
        "defects_made": len(defects),
    }


def per_hour(median_seconds: float) -> float | int:
    """Packs an hour of work at the median, as the panel prints it («У-3b»).

    Whole from ten up, one decimal below ten: «200», «7.5». A median under a
    second counts as one, so two scans in the same second never divide by zero.
    """
    value = 3600 / max(median_seconds, 1)
    return round(value) if value >= 10 else round(value, 1)


def sheet_rows(rows: list[dict[str, Any]]) -> tuple[list[str], list[list[Any]]]:
    """The «За період» table as a sheet: one line a person × a stage."""
    headers = [
        "Працівник",
        "Посада",
        "Етап",
        "Виробів",
        "Днів",
        "Виробів на день",
        "За годину роботи, шт",
        "Норм-днів",
    ]
    lines: list[list[Any]] = []
    for row in rows:
        for stage in row["stages"]:
            tempo_of = stage["tempo"]
            lines.append(
                [
                    row["full_name"],
                    row["post_label"] or "",
                    FAMILY_WORDS[stage["stage"]],
                    stage["packs"],
                    stage["days"],
                    stage["packs_a_day"],
                    "" if tempo_of is None else per_hour(tempo_of["median_seconds"]),
                    "" if stage["norm_days"] is None else stage["norm_days"],
                ]
            )
    return headers, lines


def person_sheet_rows(card: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    """One person's days as a sheet: a row a day, a column a stage."""
    headers = ["Дата", *(FAMILY_WORDS[f] for f in tempo.FAMILY_ORDER)]
    lines = [
        [
            date.fromisoformat(day["date"]).strftime("%d.%m.%Y"),
            *(day["packs"].get(f, 0) for f in tempo.FAMILY_ORDER),
        ]
        for day in card["days"]
    ]
    return headers, lines
