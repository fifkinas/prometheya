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

**Intervals.** The seconds between two consecutive events inside a run: the
time the second pack took.

**The median, and why.** A lunch is one long gap among dozens of short ones, so
it moves the median by nothing — which is why the median is the tempo and not
the mean. A gap is a break when it exceeds
`max(BREAK_FACTOR × median, BREAK_MIN_SECONDS)`: a 20-minute pack and a
2-minute pack get different thresholds by themselves, and no number has been
measured on this plant yet. The owner chose the rule over a setting on
26.09.2026: a setting would be one value for every article, set before
anybody knows it. Revisit after a month of intervals.

Fewer than two intervals is no tempo at all — `None`, never 0.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from statistics import median
from typing import TypedDict

# A gap three times the person's own median is not a slow pack, it is a pause.
BREAK_FACTOR = 3

# ...and never less than ten minutes, so a 1-minute rhythm does not call every
# 4-minute hiccup (a jammed scanner, a word with the foreman) a break.
BREAK_MIN_SECONDS = 600

# Two intervals are the least a median can be read from without it being one
# pack's time dressed up as a rate.
MIN_INTERVALS = 2

FAMILY_OF_STAGE: dict[str, str] = {
    "assembled": "assembled",
    "welded": "welded",
    "soldered": "soldered",
    "tested_ok": "testing",
    "tested_defect": "testing",
}

# The line's order, for a tie between two families of one day.
FAMILY_ORDER: tuple[str, ...] = ("assembled", "welded", "soldered", "testing")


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
    """The time `event` took after the previous event of its run."""

    event: TempoEvent
    family: str
    seconds: float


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


def intervals(day_runs: list[list[TempoEvent]]) -> list[Interval]:
    """The seconds between consecutive events inside each run."""
    out: list[Interval] = []
    for run in day_runs:
        family = family_of(run[0])
        assert family is not None  # noqa: S101 — runs() keeps only events with a family
        for previous, event in pairwise(run):
            out.append(
                Interval(
                    event=event,
                    family=family,
                    seconds=(event.scanned_at - previous.scanned_at).total_seconds(),
                )
            )
    return out


def break_threshold(median_seconds: float) -> float:
    return max(BREAK_FACTOR * median_seconds, float(BREAK_MIN_SECONDS))


def summarise(seconds: list[float]) -> TempoSummary | None:
    """The median of a day's intervals and the breaks it cuts out; None under two."""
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


def by_family(events: list[TempoEvent]) -> dict[str, list[Interval]]:
    """One person's day: their intervals, split by stage family."""
    out: dict[str, list[Interval]] = {}
    for interval in intervals(runs(events)):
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


def person_tempo(events: list[TempoEvent]) -> dict[str, object] | None:
    """The board's and the cabinet's figure: the person's main family, summarised."""
    family = main_family(events)
    if family is None:
        return None
    summary = summarise([i.seconds for i in by_family(events).get(family, [])])
    if summary is None:
        return None
    return {"stage": family, **summary}


def marked_intervals(events: list[TempoEvent]) -> dict[int, tuple[float, bool]]:
    """Every timed event's interval and whether it closed a break, by `key`.

    The threshold is the person's own for that family; a family with fewer
    than two intervals marks no break, because it has no median to cut by.
    """
    out: dict[int, tuple[float, bool]] = {}
    for family_intervals in by_family(events).values():
        summary = summarise([i.seconds for i in family_intervals])
        for interval in family_intervals:
            is_break = summary is not None and interval.seconds > summary["threshold_seconds"]
            out[interval.event.key] = (interval.seconds, is_break)
    return out
