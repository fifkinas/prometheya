"""How far an order is, and when it will be ready («У-3», «У-3a», 02.10.2026).

Pure: no database, no clock. The caller reads the scan log once for the
window and hands over what it found; this module turns it into the bar under
an order and the date beside it.

**The bar.** Four work stages, equal quarters (`STAGE_WEIGHTS`) until the
medians say what each stage costs: a 1 500-pack order with 400 packs welded
would read 0 % for two days on a ready-only bar. The words beside it are the
ready count, so both truths show. Spoiled packs (`defect`, `scrapped`,
`discarded`) sit outside the bar and are named beside it.

**The date** («У-3a» — the owner:
«сколько варится, паяется конкретная батарея, и всё время обновляться»).
For each stage `s` and article `a`:

- `t(s, a)` — the standard time: the median interval of that article at that
  stage over the window, everybody's intervals with each person's own breaks
  left out (the rule of `core.tempo`). Under `ETA_MIN_INTERVALS` it falls back
  to the stage's median over every article, and the basis says so; a stage
  with no interval at all has no number.
- `out(s)` — what the stage turns out a working day in the same unit:
  `Σ_a scans_s(a) × t(s, a)` over the window ÷ the days the stage worked (a
  day it did not work is not a slow day).
- `work(k, s)` — the order's packs not yet past `s` (unprinted ones too) ×
  their standard times.
- `ahead(k, s)` — the same over the orders in work before it, in the order the
  station picker shows them: due date first, no date last, then placement.
- `days(k) = max_s (ahead + work) / out` over the stages the order still
  needs; the slowest is named the bottleneck.

With one article and one order it is the remaining packs ÷ packs a day.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median
from typing import Any

from core.route import FULL_ROUTE, Route

# The four work stages in the line's order, as `core.tempo` names their
# families: `testing` is both verdicts.
STAGES: tuple[str, ...] = ("assembled", "welded", "soldered", "testing")

# A unit's current stage → how many of the four it has passed. `defect` has
# passed none on purpose: it is back on somebody's bench before it ships.
PASSED: dict[str, int] = {
    "printed": 0,
    "assembled": 1,
    "welded": 2,
    "soldered": 3,
    "ready": 4,
}

# A route stage (`core.route`) → the name this module gives the same stage.
ROUTE_STAGE: dict[str, str] = {
    "assembled": "assembled",
    "welded": "welded",
    "soldered": "soldered",
    "ready": "testing",
}

# Equal quarters until the medians say what each stage costs -- with all four
# stages scanned; `Route.pack_share` says it for any route («ЗВ-0a»).
STAGE_WEIGHTS: dict[str, float] = {
    "assembled": 0.25,
    "welded": 0.5,
    "soldered": 0.75,
    "ready": 1.0,
}

# A week of work is what «за темпом тижня» means; Sundays do not count.
ETA_WINDOW_DAYS = 7

# Under twenty intervals an article's median is a few packs dressed up as a
# rate; the stage's median over every article stands in for it.
ETA_MIN_INTERVALS = 20

# The plant has a shift start since «ТГ-1» (`production_settings.shift_start`)
# but no shift length, so a working day is eight hours for the words «3 дні 4 год».
ETA_HOURS_A_DAY = 8

# The plant works Monday to Saturday.
SUNDAY = 6


def passed(counts: dict[str, int]) -> dict[str, int]:
    """Packs of one row that are past each stage, cumulative: a ready pack was welded too."""
    out = dict.fromkeys(STAGES, 0)
    for stage, n in counts.items():
        for index in range(PASSED.get(stage, 0)):
            out[STAGES[index]] += n
    return out


def remaining(quantity: int, counts: dict[str, int]) -> dict[str, int]:
    """Packs of one row not yet past each stage -- the unprinted ones included."""
    done = passed(counts)
    return {stage: max(0, quantity - done[stage]) for stage in STAGES}


def route_stages(route: Route) -> tuple[str, ...]:
    """The ticked stages in this module's names -- the stages the date is walked over."""
    return tuple(ROUTE_STAGE[stage] for stage in route.stages)


def weighted_percent(rows: list[tuple[int, dict[str, int]]], route: Route = FULL_ROUTE) -> float:
    """The bar: Σ share of each pack's stage over Σ ordered, each row capped at its quantity.

    Capped per row, because spares printed over an order are packs too, and a
    row cannot be more than done. The share is the ticked stages a pack has
    passed over the ticked stages («ЗВ-0a»); all four ticked is `STAGE_WEIGHTS`.
    """
    total = sum(quantity for quantity, _ in rows)
    if total <= 0:
        return 0.0
    done = 0.0
    for quantity, counts in rows:
        weighted = sum(route.pack_share(stage) * n for stage, n in counts.items())
        done += min(float(quantity), weighted)
    return round(100.0 * done / total, 1)


@dataclass
class Window:
    """What the scan log said over the window, ready for the formula.

    `article_seconds[(stage, battery_id)]` -- every non-break interval of that
    article at that stage; `stage_seconds[stage]` -- the same over every
    article; `scans[(stage, battery_id)]` -- the scans; `days_worked[stage]` --
    the days with at least one scan at that stage.
    """

    article_seconds: dict[tuple[str, int], list[float]] = field(default_factory=dict)
    stage_seconds: dict[str, list[float]] = field(default_factory=dict)
    scans: dict[tuple[str, int], int] = field(default_factory=dict)
    days_worked: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "article_seconds": [[s, b, v] for (s, b), v in self.article_seconds.items()],
            "stage_seconds": self.stage_seconds,
            "scans": [[s, b, n] for (s, b), n in self.scans.items()],
            "days_worked": self.days_worked,
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Window:
        return cls(
            article_seconds={(s, int(b)): list(v) for s, b, v in raw["article_seconds"]},
            stage_seconds={s: list(v) for s, v in raw["stage_seconds"].items()},
            scans={(s, int(b)): int(n) for s, b, n in raw["scans"]},
            days_worked={s: int(n) for s, n in raw["days_worked"].items()},
        )


@dataclass(frozen=True)
class StandardTime:
    seconds: float
    # False: fewer than `ETA_MIN_INTERVALS` of this article, the stage's median stands in.
    measured: bool


def standard_time(window: Window, stage: str, battery_id: int) -> StandardTime | None:
    """`t(s, a)`: the article's own median, the stage's under twenty intervals, else nothing."""
    own = window.article_seconds.get((stage, battery_id), [])
    if len(own) >= ETA_MIN_INTERVALS:
        return StandardTime(float(median(own)), measured=True)
    every = window.stage_seconds.get(stage, [])
    if not every:
        return None
    return StandardTime(float(median(every)), measured=False)


def stage_output(window: Window, stage: str) -> float | None:
    """`out(s)`: seconds of standard work the stage turns out a working day."""
    days = window.days_worked.get(stage, 0)
    if days <= 0:
        return None
    total = 0.0
    for (s, battery_id), n in window.scans.items():
        if s != stage:
            continue
        t = standard_time(window, stage, battery_id)
        if t is None:
            return None
        total += n * t.seconds
    return total / days if total > 0 else None


def packs_a_day(window: Window, stage: str) -> float | None:
    """Scans a working day at the stage, every article -- the figure a foreman says aloud."""
    days = window.days_worked.get(stage, 0)
    if days <= 0:
        return None
    scans = sum(n for (s, _), n in window.scans.items() if s == stage)
    return round(scans / days, 1)


@dataclass(frozen=True)
class Row:
    """One row of an order as the formula needs it."""

    battery_id: int
    quantity: int
    counts: dict[str, int]


def order_work(
    window: Window, rows: list[Row], stages: tuple[str, ...] = STAGES
) -> tuple[dict[str, float], dict[str, int], str | None]:
    """`work(k, s)` for every stage the order still needs, its packs left, and
    the first such stage that has no standard time (then no date can be said).

    Only the ticked `stages` («ЗВ-0a»): an unscanned stage has no tempo to
    wait for and no packs to count."""
    work: dict[str, float] = {}
    left: dict[str, int] = {}
    unknown: str | None = None
    for stage in stages:
        packs = 0
        seconds = 0.0
        for row in rows:
            n = remaining(row.quantity, row.counts)[stage]
            if n <= 0:
                continue
            packs += n
            t = standard_time(window, stage, row.battery_id)
            if t is None:
                unknown = unknown or stage
                continue
            seconds += n * t.seconds
        if packs > 0:
            left[stage] = packs
            work[stage] = seconds
    return work, left, unknown


def working_day_after(today: date, days: float) -> date:
    """The working day the work ends on, counting today as the first when it is one.

    `ceil(days)` working days: 0,2 of a day ends today, 3,5 ends on the fourth
    working day. Sundays are skipped.
    """
    needed = max(1, math.ceil(days))
    day = today
    while day.weekday() == SUNDAY:
        day += timedelta(days=1)
    counted = 1
    while counted < needed:
        day += timedelta(days=1)
        if day.weekday() != SUNDAY:
            counted += 1
    return day


def window_days(today: date) -> list[date]:
    """The last `ETA_WINDOW_DAYS` working days, today included when it is one."""
    out: list[date] = []
    day = today
    while len(out) < ETA_WINDOW_DAYS:
        if day.weekday() != SUNDAY:
            out.append(day)
        day -= timedelta(days=1)
    return out


@dataclass(frozen=True)
class QueuedOrder:
    """An order in work, in the queue's order, with its rows."""

    order_id: int
    rows: list[Row]


def estimate_queue(
    window: Window, queue: list[QueuedOrder], today: date, route: Route = FULL_ROUTE
) -> dict[int, dict[str, Any]]:
    """Every order's answer, walking the queue once: what stands before an
    order is the work of the orders already walked.

    An answer is one of three shapes: `done` (every pack is past the last
    ticked stage, «ВТК» on the full route), `unknown` with the stage that has
    no tempo yet, or the date with its basis. `ahead` is the ids of the orders
    before it -- the screen names them «№ 11». Rates, the slowest stage and
    «done» are over the route's ticked stages only («ЗВ-0a»).
    """
    stages = route_stages(route)
    outputs = {stage: stage_output(window, stage) for stage in stages}
    rates = {stage: packs_a_day(window, stage) for stage in stages}
    ahead_seconds = dict.fromkeys(stages, 0.0)
    ahead_ids: list[int] = []
    answers: dict[int, dict[str, Any]] = {}
    for order in queue:
        work, left, unknown = order_work(window, order.rows, stages)
        articles = _article_times(window, order.rows)
        if not left:
            answers[order.order_id] = {"state": "done", "articles": articles}
            # «ЗВ-0a»: the stage «done» means when it is not «ВТК» -- the
            # full route's answer keeps its shape.
            if stages[-1] != STAGES[-1]:
                answers[order.order_id]["last"] = stages[-1]
        else:
            if unknown is None:
                unknown = next((s for s in left if outputs[s] is None), None)
            if unknown is not None:
                answers[order.order_id] = {
                    "state": "unknown",
                    "unknown_stage": unknown,
                    "articles": articles,
                    "ahead": list(ahead_ids),
                }
            else:
                walked: list[dict[str, Any]] = []
                slowest_days, slowest_stage = -1.0, stages[0]
                for stage in stages:
                    if stage not in left:
                        continue
                    output = outputs[stage]
                    assert output is not None  # noqa: S101 — unknown above catches None
                    days = (ahead_seconds[stage] + work[stage]) / output
                    # Strictly greater: of two equal stages the earlier one is
                    # named, because it is the one the packs reach first.
                    if days > slowest_days:
                        slowest_days, slowest_stage = days, stage
                    walked.append(
                        {
                            "stage": stage,
                            "packs_left": left[stage],
                            "work_seconds": round(work[stage]),
                            "ahead_seconds": round(ahead_seconds[stage]),
                            "output_seconds_a_day": round(output),
                            "packs_a_day": rates[stage],
                            "days": round(days, 2),
                        }
                    )
                days = round(slowest_days, 2)
                answers[order.order_id] = {
                    "state": "estimate",
                    "days": days,
                    "hours": round(days * ETA_HOURS_A_DAY, 1),
                    "at": working_day_after(today, days).isoformat(),
                    "bottleneck": slowest_stage,
                    "stages": walked,
                    "articles": articles,
                    "ahead": list(ahead_ids),
                }
        for stage, seconds in work.items():
            ahead_seconds[stage] += seconds
        if left:
            ahead_ids.append(order.order_id)
    return answers


def _article_times(window: Window, rows: list[Row]) -> list[dict[str, Any]]:
    """Each row's standard minutes per stage -- «збирання 1,8 хв · зварювання 2,3»."""
    out = []
    for row in rows:
        stages: dict[str, dict[str, Any] | None] = {}
        for stage in STAGES:
            t = standard_time(window, stage, row.battery_id)
            stages[stage] = (
                None if t is None else {"minutes": round(t.seconds / 60, 1), "measured": t.measured}
            )
        out.append({"battery_id": row.battery_id, "stages": stages})
    return out
