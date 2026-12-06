"""How far an order is, and when it will be ready («У-3», «У-3a», 02.10.2026).

Pure: no database, no clock. The caller reads the scan log once for the
window and hands over what it found; this module turns it into the bar under
an order and the date beside it.

**The bar.** Four work stages, equal quarters (`STAGE_WEIGHTS`) until the
medians say what each stage costs: a 1 500-pack order with 400 packs welded
would read 0 % for two days on a ready-only bar. The words beside it are the
ready count, so both truths show. Spoiled packs (`defect`, `scrapped`,
`discarded`) sit outside the bar and are named beside it. Since «ЗВ-2a» the
bar is one segment per stage (`stage_bar`), and the percent is the mean of the
ticked stages' capped shares -- the same number read off the same geometry.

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
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from statistics import median
from typing import Any

from core.route import FULL_ROUTE, Route

# The stages in the line's order, as `core.tempo` names the four work
# families (`testing` is both verdicts), then packing («ЗВ-3»), which the
# tempo never times: the queue estimate times it here (`order_reads`).
STAGES: tuple[str, ...] = ("assembled", "welded", "soldered", "testing", "packed")

# The four stages every answer has always carried. A wire field keyed by stage
# stays on these, so a tab still running yesterday's bundle (an exhaustive
# zod record) keeps parsing; packing travels in fields of its own.
WORK_STAGES: tuple[str, ...] = STAGES[:4]

# A unit's current stage → how many of the stages it has passed. `defect` has
# passed none on purpose: it is back on somebody's bench before it ships.
PASSED: dict[str, int] = {
    "printed": 0,
    "assembled": 1,
    "welded": 2,
    "soldered": 3,
    "ready": 4,
    "packed": 5,
}

# A route stage (`core.route`) → the name this module gives the same stage.
ROUTE_STAGE: dict[str, str] = {
    "assembled": "assembled",
    "welded": "welded",
    "soldered": "soldered",
    "ready": "testing",
    "packed": "packed",
}

# The last stage of today's four: «done» says which stage it means only when
# the route ends elsewhere, so the full route's answer keeps its shape.
FULL_LAST = "testing"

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
    """The order's «Виконано N %»: the mean of the ticked stages' capped shares («ЗВ-2a»).

    One rule, one place: it is `StageBar.percent` over the rows' bars. Each
    stage is capped per row at the ordered quantity (spares printed over an
    order are packs too, and a row cannot be more than done at any stage).
    Under the full route and without over-printing it is the old quarter rule
    (`STAGE_WEIGHTS`) number for number; an over-printed row reads lower by
    design -- 100 ordered, 50 ready + 60 soldered: 87,5 %, not 95 %.
    """
    total = StageBar.empty(route)
    for quantity, counts in rows:
        total = total + stage_bar(passed(counts), quantity, route)
    return total.percent


@dataclass(frozen=True)
class StageBar:
    """The bar of one row, or of several summed: packs per ticked stage, capped.

    `capped[s]` is `min(passed_s, quantity)` per row (summed over the rows of
    an order), keyed by the route's stage names (`ready` is «ВТК»), in the
    line's order. Everything the page draws is read off it -- the segments sum
    exactly to the quantity, so the screen does no arithmetic of its own.
    """

    quantity: int
    stages: tuple[str, ...]
    capped: dict[str, int]
    # «ЗВ-3»: the packed packs inside `done`, ticked or not -- the bar's
    # neutral packing part. On a route ending at packing it is `done` itself.
    packed: int = 0

    @classmethod
    def empty(cls, route: Route) -> StageBar:
        return cls(0, route.stages, dict.fromkeys(route.stages, 0))

    def __add__(self, other: StageBar) -> StageBar:
        if self.stages != other.stages:
            raise ValueError("bars over two routes cannot be summed")
        return StageBar(
            self.quantity + other.quantity,
            self.stages,
            {s: self.capped[s] + other.capped[s] for s in self.stages},
            self.packed + other.packed,
        )

    @property
    def done(self) -> int:
        """Packs at or past the last ticked stage."""
        return self.capped[self.stages[-1]]

    @property
    def idle(self) -> int:
        """Packs before the first ticked stage -- «Не розпочато»."""
        return self.quantity - self.capped[self.stages[0]]

    def waiting(self) -> list[dict[str, Any]]:
        """One segment per ticked boundary, most finished first: the packs past
        `stage` and not past `next` -- «чекають {next} N»."""
        out = []
        for i in range(len(self.stages) - 2, -1, -1):
            here, nxt = self.stages[i], self.stages[i + 1]
            out.append({"stage": here, "next": nxt, "packs": self.capped[here] - self.capped[nxt]})
        return out

    @property
    def stage_percent(self) -> dict[str, float]:
        """Each ticked stage's capped share of the quantity, in percent."""
        if self.quantity <= 0:
            return dict.fromkeys(self.stages, 0.0)
        return {s: round(100.0 * self.capped[s] / self.quantity, 1) for s in self.stages}

    @property
    def percent(self) -> float:
        """The mean of the ticked stages' capped shares -- «Виконано N %»."""
        if self.quantity <= 0:
            return 0.0
        share = sum(self.capped.values()) / (len(self.stages) * self.quantity)
        return round(100.0 * share, 1)

    def view(self) -> dict[str, Any]:
        """The geometry as the screens read it: done, the waiting segments, idle, the counts."""
        return {
            "quantity": self.quantity,
            "done": self.done,
            "waiting": self.waiting(),
            "idle": self.idle,
            "passed": dict(self.capped),
            "packed": self.packed,
        }


def stage_bar(
    passed_by_stage: dict[str, int], quantity: int, route: Route = FULL_ROUTE
) -> StageBar:
    """The bar of one row from its cumulative `passed` (this module's stage names).

    Each ticked stage is capped at the ordered quantity, `c_s = min(passed_s,
    quantity)`. The segments are `done` (at or past `route.last`), one per
    ticked boundary (past one ticked stage, not past the next), and `idle`
    (before the first) -- they sum exactly to the quantity. `passed` is
    cumulative by construction; a later stage is still held under an earlier
    one, so no segment is ever negative whatever the input.

    `packed` («ЗВ-3») is the packed packs held under `done`: the packing part
    is drawn only when there is one -- packing ticked, or a pack packed while
    unticked -- and on a route ending at packing it is all of `done`.
    """
    quantity = max(0, int(quantity))
    capped: dict[str, int] = {}
    ceiling = quantity
    for stage in route.stages:
        n = max(0, min(int(passed_by_stage.get(ROUTE_STAGE[stage], 0)), ceiling))
        capped[stage] = n
        ceiling = n
    done = capped[route.stages[-1]]
    packed = max(0, min(int(passed_by_stage.get("packed", 0)), done))
    return StageBar(quantity, route.stages, capped, packed)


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
    """An order in work, in the queue's order, with its rows.

    `due_date` and `seq` are its place in that order («У-9b»): the term, then
    the rank of its placement among the orders (`placed_at`, then id) -- what
    a draft is set among, and what «pushed past its own term» is measured by.
    The walk itself reads neither: the list's order is the queue.

    `route` is the order's own «Етапи зі сканером» («ЗВ-5», P-183): the
    stages it adds work to, its bottleneck and its «done» are over these.
    """

    order_id: int
    rows: list[Row]
    due_date: date | None = None
    seq: int = 0
    route: Route = FULL_ROUTE


def estimate_queue(
    window: Window, queue: list[QueuedOrder], today: date
) -> dict[int, dict[str, Any]]:
    """Every order's answer, walking the queue once: what stands before an
    order is the work of the orders already walked.

    An answer is one of three shapes: `done` (every pack is past the last
    ticked stage, «ВТК» on the full route), `unknown` with the stage that has
    no tempo yet, or the date with its basis. `ahead` is the ids of the orders
    before it -- the screen names them «№ 11».

    Each order has its own route («ЗВ-5», P-183): the rates and the work
    waiting ahead are kept for every stage of the line, an order adds work
    only on its own ticked stages, and its slowest stage and «done» are read
    over those -- an order that skips «Паяння» waits for nobody there.
    """
    outputs = {stage: stage_output(window, stage) for stage in STAGES}
    rates = {stage: packs_a_day(window, stage) for stage in STAGES}
    ahead_seconds = dict.fromkeys(STAGES, 0.0)
    ahead_ids: list[int] = []
    answers: dict[int, dict[str, Any]] = {}
    for order in queue:
        stages = route_stages(order.route)
        work, left, unknown = order_work(window, order.rows, stages)
        articles = _article_times(window, order.rows, stages)
        if not left:
            answers[order.order_id] = {"state": "done", "articles": articles}
            # «ЗВ-0a»: the stage «done» means when it is not «ВТК» -- the
            # full route's answer keeps its shape.
            if stages[-1] != FULL_LAST:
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


def _article_times(
    window: Window, rows: list[Row], route: tuple[str, ...] = WORK_STAGES
) -> list[dict[str, Any]]:
    """Each row's standard minutes per stage -- «збирання 1,8 хв · зварювання 2,3».

    Always the four work stages, as before; packing («ЗВ-3») joins them only
    while it is ticked, so an untouched setting changes no answer's shape."""
    named = WORK_STAGES + (("packed",) if "packed" in route else ())
    out = []
    for row in rows:
        stages: dict[str, dict[str, Any] | None] = {}
        for stage in named:
            t = standard_time(window, stage, row.battery_id)
            stages[stage] = (
                None if t is None else {"minutes": round(t.seconds / 60, 1), "measured": t.measured}
            )
        out.append({"battery_id": row.battery_id, "stages": stages})
    return out


# ── The draft among the placed orders («У-9b», P-167 D3) ─────────────────────
#
# The form asks, before the press, when the plant would finish the order as
# typed, which orders stand before it, and whom it would push past their own
# term. The same walk as the placed orders' (`estimate_queue`), so the screen
# before the press and the order page after it cannot disagree.

# A draft has no id yet; nothing stored is ever numbered 0.
DRAFT_ID = 0


def _place_key(order: QueuedOrder) -> tuple[bool, date, int]:
    # The queue's own order: a term first, earliest first; no term last; then
    # the placement. `date.min` only fills the slot of an undated order, which
    # the first element already sorts last.
    return (order.due_date is None, order.due_date or date.min, order.seq)


def draft_place(queue: list[QueuedOrder], draft: QueuedOrder) -> int:
    """Where the draft stands in `queue` (which is in the queue's order, the draft not in it).

    After every order whose term is not later than its own -- a new draft is
    the newest placement, so it follows the orders of the same term; an order
    being corrected keeps its own placement rank among them. No term: after
    every order with one."""
    key = _place_key(draft)
    return sum(1 for order in queue if _place_key(order) < key)


def with_draft(queue: list[QueuedOrder], draft: QueuedOrder) -> list[QueuedOrder]:
    """The queue with the draft in its place; an order of the same id is MOVED, never doubled."""
    rest = [order for order in queue if order.order_id != draft.order_id]
    place = draft_place(rest, draft)
    return [*rest[:place], draft, *rest[place:]]


def _late(answer: dict[str, Any] | None, due: date) -> bool:
    return (
        answer is not None
        and answer.get("state") == "estimate"
        and date.fromisoformat(answer["at"]) > due
    )


def pushed_late(
    queue: list[QueuedOrder],
    before: dict[int, dict[str, Any]],
    after: dict[int, dict[str, Any]],
    draft_id: int = DRAFT_ID,
) -> list[dict[str, Any]]:
    """The orders the draft pushes past their own term, in the queue's order.

    Only the ones it pushes: an order already past its term without the draft
    is not blamed on it, an order without a term is never late, and the draft
    (or the order being corrected) is not its own victim."""
    out: list[dict[str, Any]] = []
    for order in queue:
        if order.order_id == draft_id or order.due_date is None:
            continue
        answer = after.get(order.order_id)
        if _late(answer, order.due_date) and not _late(before.get(order.order_id), order.due_date):
            assert answer is not None  # noqa: S101 — _late is false for None
            out.append(
                {"id": order.order_id, "at": answer["at"], "due_date": order.due_date.isoformat()}
            )
    return out


def earliest_clean_due(
    window: Window,
    queue: list[QueuedOrder],
    draft: QueuedOrder,
    today: date,
) -> date | None:
    """The earliest term at which the draft is ready in time and pushes nobody past theirs.

    `queue` is the queue without the draft, in the queue's order (an order
    being corrected stands in it as it is stored); `draft.due_date` is not
    read -- every term is tried by the place it would give. One candidate a
    place among the orders with a term, earliest first: at place k the term is
    the draft's own date there, raised to the first day that still puts it
    after order k − 1; the candidate holds when that day keeps it before order
    k and nobody's date crosses their term. The date at a place only grows
    with k, so the first candidate that holds is the earliest. The place after
    every order with a term always holds (nobody with a term stands after
    it), so the answer is None only when the draft has no date at all
    (`unknown`, or every pack already done). At most n + 1 walks with the
    draft plus one without, for a queue of n."""
    rest = [order for order in queue if order.order_id != draft.order_id]
    before = estimate_queue(window, queue, today)
    dated = [order for order in rest if order.due_date is not None]
    for place in range(len(dated) + 1):
        trial = [*rest[:place], draft, *rest[place:]]
        answer = estimate_queue(window, trial, today)
        own = answer[draft.order_id]
        if own.get("state") != "estimate":
            return None
        term = date.fromisoformat(own["at"])
        if place:
            previous = dated[place - 1]
            assert previous.due_date is not None  # noqa: S101 — `dated` holds dated orders only
            # Equal terms keep the placement order: a draft placed after the
            # previous order may share its term, one placed before it may not.
            floor = previous.due_date + timedelta(days=0 if previous.seq < draft.seq else 1)
            term = max(term, floor)
        if draft_place(rest, replace(draft, due_date=term)) != place:
            continue
        if pushed_late(rest, before, answer, draft.order_id):
            continue
        return term
    return None
