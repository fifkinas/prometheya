"""The percent norm: how much of a day's norm a person made, and which units were above it.

The owner's rule (K7, 03.09.2026): a person may touch several articles in one
day, so the day is not measured in pieces but in norms. Each article's count is
divided by that article's norm for the task, the shares are summed, and 100 %
is one full norm. Up to the threshold (105 % by default) is still «норма»;
every unit made past it earns the per-battery, per-post premium from
`battery_role_bonuses`. Welding and soldering keep separate norms, so every
figure here is one task's figure — a person who welded and soldered on the
same day has two percentages, never a blend of both.

**Mixed articles with a missing norm** (plan, 11.09.2026). An article without a
norm for the task is excluded from the percentage rather than guessed at, and
its units are reported beside it as «без норми: N шт.». If no article the
person touched has a norm, there is no percentage at all — the screen says
«норму не задано», never 0 %, because 0 % would say the person did nothing.
Only units of articles with a norm can be over the norm, so only those can
earn a premium.

**A missing welding norm is None, never 1.** `battery_configs.norm_weld` is
NULL until somebody enters a measured figure, and reading NULL as 1 would turn
forty welded units into 4000 %. A norm at or below zero is treated the same
way: it is a card nobody finished, not a divisor.

What this module cannot see: `battery_configs.norm` (the soldering norm) reads
1 on the live cards because that is what the form shipped with, not because
anybody timed a shift (the `norm_weld` comment in `database/models.py`). A
soldering percentage over such a card is arithmetic on a placeholder. Telling
a placeholder from a measurement is the card's job; this module takes the norm
it is given.

**The over-norm units are the chronological tail.** The day is walked in scan
order and each unit adds `100 / norm` of its own article; a unit is over the
norm when the running percentage *after* it is strictly above the threshold.
So exactly 105 % is still the norm, the unit that crosses it is the first
premium unit, and which article that unit happens to be decides its rate —
not which article was «mostly» made that day.

**Exact arithmetic.** Every share is a `Fraction`; only the displayed
percentage is rounded, once, to one decimal, half away from zero. A float
running sum would misplace the threshold: sixty-three units of an article with
a norm of 60 are exactly 105 %, and the float sum of 63 × (100 / 60) is
105.00000000000009 — a premium for a unit that was still the norm.

The tail is decided on the exact figure, not the displayed one, so a day
whose exact total lies in (105, 105.05) reads «105.0» on screen and still has
a unit over the norm (eight units at a norm of 9 and five at a norm of 31 are
105.018 %). A screen must show the over-norm count it is given, never infer
it from the rounded percentage.

**Payroll stays hourly** (owner, 03.09.2026). The premium in kopecks is
computed and shown in reconciliation; it is not paid until
`payroll_settings.piece_bonus_enabled` is switched on, and the owner switches
it only after the pilot's two books agree. The threshold itself is
`payroll_settings.piece_bonus_threshold`, a number the owner picks from the
pilot's data. Neither lives here: this module does no I/O and reads no
settings, so the service passes both in.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from math import ceil, floor
from typing import Literal, TypedDict

Task = Literal["assembly", "welding", "soldering", "testing"]


def _usable(norm: int | None) -> int | None:
    """A norm that can divide, or None — zero and below are an unfinished card."""
    if norm is None or norm <= 0:
        return None
    return norm


def norm_for(
    task: Task,
    norm: int | None,
    norm_weld: int | None,
    norm_assemble: int | None = None,
    norm_test: int | None = None,
) -> int | None:
    """The battery card's norm for one task, or None when the card has none.

    Welding reads `norm_weld`, soldering reads `norm` (the column that predates
    the split and was always the soldering one), assembly `norm_assemble` and
    testing `norm_test` («У-5a», 02.10.2026). A task code outside the four is
    refused: guessing a column for it would price a trade by another's norm.
    """
    if task == "welding":
        value = norm_weld
    elif task == "soldering":
        value = norm
    elif task == "assembly":
        value = norm_assemble
    elif task == "testing":
        value = norm_test
    else:
        raise ValueError(f"no norm is kept for task {task!r}")
    return _usable(value)


def _round_one_decimal(value: Fraction) -> float:
    """Round half away from zero to one decimal, the way a figure is rounded by hand."""
    tenths = value * 10
    whole = floor(abs(tenths) + Fraction(1, 2))
    return float(Fraction(whole if tenths >= 0 else -whole, 10))


def percent_of_norm(
    counts: Mapping[int, int], norms: Mapping[int, int | None]
) -> tuple[float | None, int]:
    """The day's percentage over the articles that have a norm, and the units of those that do not.

    `counts` is units per battery id for one person, one task, one day; `norms`
    is that task's norm per battery id (an id absent from `norms` has none).
    Returns `(percent, without_norm)`: percent is Σ(count / norm) × 100 over the
    articles with a norm, rounded to one decimal, or None when no article in
    `counts` has one; `without_norm` is the units that were left out.
    """
    total = Fraction(0)
    any_norm = False
    without_norm = 0
    for battery_id, count in counts.items():
        norm = _usable(norms.get(battery_id))
        if norm is None:
            without_norm += count
            continue
        any_norm = True
        total += Fraction(count, norm)
    if not any_norm:
        return None, without_norm
    return _round_one_decimal(total * 100), without_norm


@dataclass(frozen=True, slots=True)
class UnitTick:
    """One unit a person finished at one task, as the norm walk sees it.

    `specialization_code` is the post snapshot taken at scan time (a promotion
    must not reprice last month); `norm` is the card's norm for this task,
    already resolved through `norm_for`.
    """

    battery_id: int
    specialization_code: str | None
    scanned_at: datetime
    norm: int | None


def over_norm_units(
    units: Sequence[UnitTick], threshold: int, debits: Sequence[UnitTick] = ()
) -> list[UnitTick]:
    """The units made after the running percentage passed `threshold`, in scan order.

    Units without a norm add nothing and are never over. Units scanned at the
    same moment keep the order they were given in (the sort is stable), and
    that order decides which article's unit, and so which rate, lands in the
    tail — the caller hands them over in a deterministic order (scan time,
    then event id).

    `debits` are the day's defects charged to the person («КЯ-3»,
    `core/credit.py`), each taken off its own article's share before the walk
    starts: the premium tail is what stands above the threshold once the
    faulty packs are out, so a day's premium follows its net count, and the
    walk never pays a unit the same day took back.
    """
    limit = Fraction(threshold)
    running = Fraction(0)
    for debit in debits:
        debit_norm = _usable(debit.norm)
        if debit_norm is not None:
            running -= Fraction(100, debit_norm)
    over: list[UnitTick] = []
    for unit in sorted(units, key=lambda tick: tick.scanned_at):
        norm = _usable(unit.norm)
        if norm is None:
            continue
        running += Fraction(100, norm)
        if running > limit:
            over.append(unit)
    return over


def bonus_kopecks(over: Sequence[UnitTick], rate_by: Mapping[tuple[int, str], int]) -> int:
    """The premium for the over-norm units, in kopecks.

    `rate_by` is `battery_role_bonuses` keyed by `(battery_id,
    specialization_code)`. A unit whose post has no rate on that battery, or
    that was scanned with no post on record, earns nothing: no row is «no
    premium», which is what the table's own CHECK says a zero would mean.
    """
    total = 0
    for unit in over:
        if unit.specialization_code is None:
            continue
        total += rate_by.get((unit.battery_id, unit.specialization_code), 0)
    return total


# The soldering column's placeholder. `norm` shipped as 1 on every card the
# form made before anybody timed a shift; a clock over it would promise the
# norm after a single pack. The percentage above keeps reading 1 as the value
# it is — the clock alone says «норму не задано» instead of inventing a time.
PLACEHOLDER_SOLDERING_NORM = 1


def clock_norm(task: Task, norm: int | None) -> int | None:
    """The norm the clock counts down from, or None — the placeholder included."""
    usable = _usable(norm)
    if task == "soldering" and usable == PLACEHOLDER_SOLDERING_NORM:
        return None
    return usable


@dataclass(frozen=True, slots=True)
class ClockScan:
    """One counted unit of the day as the clock sees it (the norm through `norm_for`)."""

    task: Task
    battery_id: int
    battery_name: str
    scanned_at: datetime
    norm: int | None


class ClockSegment(TypedDict):
    task: Task
    battery_id: int
    battery_name: str
    start: datetime
    end: datetime
    packs: int
    fraction: float | None


class NormClock(TypedDict):
    task: Task
    battery_id: int
    battery_name: str
    norm: int | None
    packs_left: int | None
    seconds_left: int | None
    tempo_seconds: float | None
    packs_to_premium: int | None
    segments: list[ClockSegment]


def _segments(ordered: Sequence[ClockScan]) -> list[ClockSegment]:
    """Consecutive units of one article at one task; a return to an earlier article opens a new one."""
    out: list[ClockSegment] = []
    for scan in ordered:
        last = out[-1] if out else None
        if last is not None and (last["task"], last["battery_id"]) == (scan.task, scan.battery_id):
            last["end"] = scan.scanned_at
            last["packs"] += 1
            continue
        out.append(
            {
                "task": scan.task,
                "battery_id": scan.battery_id,
                "battery_name": scan.battery_name,
                "start": scan.scanned_at,
                "end": scan.scanned_at,
                "packs": 1,
                "fraction": None,
            }
        )
    norm_of = {(s.task, s.battery_id): s.norm for s in ordered}
    for segment in out:
        norm = clock_norm(segment["task"], norm_of[(segment["task"], segment["battery_id"])])
        if norm is not None:
            segment["fraction"] = round(segment["packs"] / norm, 2)
    return out


def norm_clock(
    scans: Sequence[ClockScan],
    median_seconds: float | None,
    threshold: int,
    debits: Sequence[ClockScan] = (),
) -> NormClock | None:
    """«Сколько ещё до нормы» for the task the person is on now («У-5», 02.10.2026).

    The current task and article are those of the last unit of the day. The
    day already made at that task is Σ 1 / norm over its units — the mixed-day
    rule of `percent_of_norm`, unit by unit — so half a day of one article and
    an afternoon of another add up as fractions of each one's norm, and what
    is left is counted in units of the article in hand: `packs_left =
    ceil((1 − done) × norm)`. The time is those units at the person's own
    median between scans today (`core.tempo`), None under two intervals —
    a clock with no tempo says so instead of guessing one.

    Between 100 % and the threshold `packs_to_premium` is the units until the
    first one the premium walk counts (strictly above the threshold, as
    `over_norm_units` decides it). Nothing here is money: the caller attaches
    the premium the task block already priced.

    `debits` («КЯ-3») are the day's defects charged to the person; those of
    the task in hand come off `done`, so the clock counts down from the net
    day the percentage reads. They draw no segment — a segment is time spent
    at the table, and a debit is not.
    """
    if not scans:
        return None
    ordered = sorted(scans, key=lambda scan: scan.scanned_at)
    current = ordered[-1]
    task = current.task
    done = Fraction(0)
    for scan in ordered:
        if scan.task != task:
            continue
        norm = clock_norm(task, scan.norm)
        if norm is not None:
            done += Fraction(1, norm)
    for debit in debits:
        if debit.task != task:
            continue
        norm = clock_norm(task, debit.norm)
        if norm is not None:
            done -= Fraction(1, norm)
    norm = clock_norm(task, current.norm)
    packs_left: int | None = None
    seconds_left: int | None = None
    packs_to_premium: int | None = None
    if norm is not None:
        packs_left = ceil(max(Fraction(0), 1 - done) * norm)
        if median_seconds is not None:
            seconds_left = round(packs_left * median_seconds)
        limit = Fraction(threshold, 100)
        if 1 <= done <= limit:
            packs_to_premium = floor((limit - done) * norm) + 1
    return {
        "task": task,
        "battery_id": current.battery_id,
        "battery_name": current.battery_name,
        "norm": norm,
        "packs_left": packs_left,
        "seconds_left": seconds_left,
        "tempo_seconds": median_seconds,
        "packs_to_premium": packs_to_premium,
        "segments": _segments(ordered),
    }
