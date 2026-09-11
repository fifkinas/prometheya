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
from math import floor
from typing import Literal

Task = Literal["welding", "soldering"]


def _usable(norm: int | None) -> int | None:
    """A norm that can divide, or None — zero and below are an unfinished card."""
    if norm is None or norm <= 0:
        return None
    return norm


def norm_for(task: Task, norm: int | None, norm_weld: int | None) -> int | None:
    """The battery card's norm for one task, or None when the card has none.

    Welding reads `norm_weld`, soldering reads `norm` (the column that predates
    the split and was always the soldering one). A task code outside the two is
    refused: guessing a column for it would price a trade by another's norm.
    """
    if task == "welding":
        value = norm_weld
    elif task == "soldering":
        value = norm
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


def over_norm_units(units: Sequence[UnitTick], threshold: int) -> list[UnitTick]:
    """The units made after the running percentage passed `threshold`, in scan order.

    Units without a norm add nothing and are never over. Units scanned at the
    same moment keep the order they were given in (the sort is stable), and
    that order decides which article's unit, and so which rate, lands in the
    tail — the caller hands them over in a deterministic order (scan time,
    then event id).
    """
    limit = Fraction(threshold)
    running = Fraction(0)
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
