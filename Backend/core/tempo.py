"""The tempo of a day's scans, read from the median («П-6», owner 26.09.2026).

Pure: no database, no clock. The caller hands over one person's events of one
day in time order and gets back how long a pack took them and which gaps were
breaks.

**Runs.** A person's day is cut into runs of consecutive events of one stage
family at one table. `tested_ok` and `tested_defect` are one family, testing —
both verdicts are what a tester's hands did. A change of table or of family
starts a new run, so the walk from the welding bench to the soldering one is
never timed as a weld. A reprint is a label, not work, and a desk decision is
not a scan (the rules of `services/production_reads`); both are skipped.

**Batches** («КЯ-11», the owner on 29.10.2026:
«когда люди паяют они могут там по 7 батарей паять за раз»). A solderer who solders seven packs and then scans the
pile gives six gaps of a few seconds and one gap of seven packs' work; timed
scan by scan, the median was the scanner's cadence and every real work gap
read as a break. So inside a run, consecutive events less than
`BATCH_GAP_SECONDS` apart are one batch of k units: no stage's real per-unit
time on this plant is under a minute (a gap of a whole minute may still be a
pack), and a scanner walks a pile at 3–5 s a label. A run's first batch stays untimed, as a run's first scan always was —
the plant has no shift-hours setting to time it from.

**Intervals.** The gap before a batch — from the previous batch's last scan to
this batch's first — less the plant's deducted breaks that fall inside it
(`work_breaks`, «ХК-7»; the caller passes them as aware `(start, end)` spans),
divided by k: each of the batch's k units took that long. One scan is a batch
of one, so a day scanned pack by pack reads exactly as before. A gap that lies
wholly inside one scheduled break keeps its seconds: two scans in the middle
of lunch are somebody working through it, not zero seconds a pack.

**The median, and why.** A lunch is one long gap among dozens of short ones, so
it moves the median by nothing — which is why the median is the tempo and not
the mean. It is read over the per-unit intervals. A gap is a break when its
per-unit value exceeds `max(BREAK_FACTOR × median, BREAK_MIN_SECONDS)`: a
20-minute pack and a 2-minute pack get different thresholds by themselves, and
60 minutes before seven packs is work (514 s a pack) where 60 minutes before
one pack against a 300 s median is a break. A batch is one break at most — it
is marked on the batch's first event. The owner chose the rule over a setting
on 26.09.2026: a setting would be one value for every article, set before
anybody knows it. Revisit both constants after a month of intervals.

Fewer than two intervals is no tempo at all — `None`, never 0; `n` counts the
units timed, not the scans.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from statistics import median
from typing import NamedTuple, TypedDict

# A gap three times the person's own median is not a slow pack, it is a pause.
BREAK_FACTOR = 3

# ...and never less than ten minutes, so a 1-minute rhythm does not call every
# 4-minute hiccup (a jammed scanner, a word with the foreman) a break.
BREAK_MIN_SECONDS = 600

# Two intervals are the least a median can be read from without it being one
# pack's time dressed up as a rate.
MIN_INTERVALS = 2

# Two scans of one run closer than this are one pile walked by the scanner,
# not two packs made («КЯ-11»).
BATCH_GAP_SECONDS = 60

FAMILY_OF_STAGE: dict[str, str] = {
    "assembled": "assembled",
    "welded": "welded",
    "soldered": "soldered",
    "tested_ok": "testing",
    "tested_defect": "testing",
}

# The line's order, for a tie between two families of one day.
FAMILY_ORDER: tuple[str, ...] = ("assembled", "welded", "soldered", "testing")

# A deducted break of the plant's day, as two aware datetimes.
Span = tuple[datetime, datetime]


@dataclass(frozen=True)
class TempoEvent:
    """One scan as the tempo sees it: `key` is the caller's own id for it."""

    key: int
    stage: str
    workplace_id: int | None
    scanned_at: datetime
    source: str
    battery_id: int | None = None


@dataclass(frozen=True)
class Interval:
    """The time `event` took after the previous batch of its run.

    Every event of a batch of k carries the same per-unit seconds;
    `opens_batch` is the batch's first event, the one a break is marked on.
    """

    event: TempoEvent
    family: str
    seconds: float
    batch_size: int = 1
    opens_batch: bool = True


class Mark(NamedTuple):
    """A timed event as a person's day lists it; `batch_size` on a batch's first event only."""

    seconds: float
    is_break: bool
    batch_size: int | None


class TempoSummary(TypedDict):
    n: int
    median_seconds: float
    threshold_seconds: float
    active_seconds: float
    break_seconds: float
    breaks: int


def family_of(event: TempoEvent) -> str | None:
    """The event's stage family, or None for what the tempo skips."""
    family = FAMILY_OF_STAGE.get(event.stage)
    if family is None:
        return None
    # A desk decision: the panel's «Позначити брак», no table, not a scan.
    if event.source == "manual" and event.workplace_id is None:
        return None
    # A defect found at a work table («КЯ-1»): a pack put aside, not a pack
    # tested -- nobody's testing work, so nothing to time and nothing to count.
    if event.source == "found":
        return None
    return family


def runs(events: list[TempoEvent]) -> list[list[TempoEvent]]:
    """Consecutive events of one family at one table, in time order."""
    ordered = sorted(
        (e for e in events if family_of(e) is not None), key=lambda e: (e.scanned_at, e.key)
    )
    out: list[list[TempoEvent]] = []
    for event in ordered:
        last = out[-1][-1] if out else None
        if (
            last is not None
            and family_of(last) == family_of(event)
            and last.workplace_id == event.workplace_id
        ):
            out[-1].append(event)
        else:
            out.append([event])
    return out


def batches(run: list[TempoEvent]) -> list[list[TempoEvent]]:
    """A run cut wherever two consecutive events are `BATCH_GAP_SECONDS` or more apart."""
    out: list[list[TempoEvent]] = []
    for event in run:
        if out and (event.scanned_at - out[-1][-1].scanned_at).total_seconds() < (
            BATCH_GAP_SECONDS
        ):
            out[-1].append(event)
        else:
            out.append([event])
    return out


def worked_seconds(since: datetime, until: datetime, breaks: Sequence[Span] = ()) -> float:
    """The seconds of `[since, until]` less the deducted breaks that fall inside it.

    `breaks` are disjoint (`presence.merged_spans`). A gap wholly inside a
    scheduled break keeps all its seconds — see the module docstring.
    """
    gap = (until - since).total_seconds()
    taken = sum(
        max(0.0, (min(until, end) - max(since, start)).total_seconds()) for start, end in breaks
    )
    return gap if taken >= gap else gap - taken


def table_runs(events: list[TempoEvent]) -> list[list[TempoEvent]]:
    """Consecutive events at one table, in time order, whatever their stage.

    For a caller that times one stage the tempo itself never reads -- the
    order date's packing («ЗВ-3», `order_reads`) -- and hands over that
    stage's events alone. `FAMILY_OF_STAGE` stays the four work families, so
    packing never reaches a board, a chart, productivity or the norm clock.
    """
    out: list[list[TempoEvent]] = []
    for event in sorted(events, key=lambda e: (e.scanned_at, e.key)):
        if out and out[-1][-1].workplace_id == event.workplace_id:
            out[-1].append(event)
        else:
            out.append([event])
    return out


def intervals(
    day_runs: list[list[TempoEvent]], breaks: Sequence[Span] = (), family: str | None = None
) -> list[Interval]:
    """Each run's batches after its first, every unit of a batch at the per-unit seconds.

    `family` names the runs of `table_runs`; without it each run's own family
    is read (`runs` keeps only events that have one).
    """
    out: list[Interval] = []
    for run in day_runs:
        named = family or family_of(run[0])
        assert named is not None  # noqa: S101 — runs() keeps only events with a family
        for previous, batch in pairwise(batches(run)):
            worked = worked_seconds(previous[-1].scanned_at, batch[0].scanned_at, breaks)
            per_unit = worked / len(batch)
            for index, event in enumerate(batch):
                out.append(
                    Interval(
                        event=event,
                        family=named,
                        seconds=per_unit,
                        batch_size=len(batch),
                        opens_batch=index == 0,
                    )
                )
    return out


def break_threshold(median_seconds: float) -> float:
    return max(BREAK_FACTOR * median_seconds, float(BREAK_MIN_SECONDS))


def summarise(seconds: Sequence[float]) -> TempoSummary | None:
    """The median of plain intervals and the breaks it cuts out; None under two.

    Every value here is its own break; a person's day goes through
    `summarise_intervals`, which counts a batch's break once.
    """
    if len(seconds) < MIN_INTERVALS:
        return None
    mid = float(median(seconds))
    threshold = break_threshold(mid)
    gaps = [s for s in seconds if s > threshold]
    return {
        "n": len(seconds),
        "median_seconds": mid,
        "threshold_seconds": threshold,
        "active_seconds": sum(seconds) - sum(gaps),
        "break_seconds": sum(gaps),
        "breaks": len(gaps),
    }


def summarise_intervals(items: Sequence[Interval]) -> TempoSummary | None:
    """`summarise` over a day's per-unit intervals, one break per batch rather than per unit."""
    summary = summarise([i.seconds for i in items])
    if summary is None:
        return None
    threshold = summary["threshold_seconds"]
    summary["breaks"] = sum(1 for i in items if i.opens_batch and i.seconds > threshold)
    return summary


def without_breaks(items: Sequence[Interval]) -> list[Interval]:
    """One person's day of one family with its breaks cut out — what a pooled median reads."""
    summary = summarise_intervals(items)
    if summary is None:
        return list(items)
    return [i for i in items if i.seconds <= summary["threshold_seconds"]]


def by_family(events: list[TempoEvent], breaks: Sequence[Span] = ()) -> dict[str, list[Interval]]:
    """One person's day: their intervals, split by stage family."""
    out: dict[str, list[Interval]] = {}
    for interval in intervals(runs(events), breaks):
        out.setdefault(interval.family, []).append(interval)
    return out


def main_family(events: list[TempoEvent]) -> str | None:
    """The family with the most events that day; the line's order breaks a tie."""
    counts: dict[str, int] = {}
    for event in events:
        family = family_of(event)
        if family is not None:
            counts[family] = counts.get(family, 0) + 1
    if not counts:
        return None
    return max(counts, key=lambda f: (counts[f], -FAMILY_ORDER.index(f)))


def person_tempo(events: list[TempoEvent], breaks: Sequence[Span] = ()) -> dict[str, object] | None:
    """The board's and the cabinet's figure: the person's main family, summarised."""
    family = main_family(events)
    if family is None:
        return None
    summary = summarise_intervals(by_family(events, breaks).get(family, []))
    if summary is None:
        return None
    return {"stage": family, **summary}


def marked_intervals(events: list[TempoEvent], breaks: Sequence[Span] = ()) -> dict[int, Mark]:
    """Every timed event's per-unit interval and whether it closed a break, by `key`.

    The threshold is the person's own for that family; a family with fewer
    than two intervals marks no break, because it has no median to cut by.
    A batch is marked on its first event only — one «перерва» before the
    pile, not seven — and that event carries the batch's size.
    """
    out: dict[int, Mark] = {}
    for family_intervals in by_family(events, breaks).values():
        summary = summarise_intervals(family_intervals)
        for interval in family_intervals:
            is_break = (
                summary is not None
                and interval.opens_batch
                and interval.seconds > summary["threshold_seconds"]
            )
            out[interval.event.key] = Mark(
                interval.seconds, is_break, interval.batch_size if interval.opens_batch else None
            )
    return out


def batch_sizes(events: list[TempoEvent]) -> list[int]:
    """The day's piles of two or more in time order, a run's first included: «пачками по 7, 5»."""
    piles = [(batch[0].scanned_at, len(batch)) for run in runs(events) for batch in batches(run)]
    return [size for _, size in sorted(piles, key=lambda pile: pile[0]) if size > 1]


def batch_heads(events: list[TempoEvent]) -> dict[int, int]:
    """Every event of a pile of two or more, by `key`, mapped to the key of the pile's first.

    «КЯ-15»: the day's timeline draws a pile as one bracket, a run's first
    pile included — which `Mark.batch_size` does not carry, because that pile
    is untimed. The same `runs` and `batches` cut it, so the drawing and the
    tempo never disagree about where a pile begins.
    """
    out: dict[int, int] = {}
    for run in runs(events):
        for batch in batches(run):
            if len(batch) > 1:
                for event in batch:
                    out[event.key] = batch[0].key
    return out
