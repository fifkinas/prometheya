"""How an order of batteries becomes a stack of box labels.

One line of arithmetic, in its own module because it is the line everybody in
the shop will check against the pallet: «100 батарей по 9 у коробці» is eleven
full boxes and one box holding a single battery, and the twelfth label has to
say «У коробці: 1 шт» rather than «У коробці: 9 шт». A label that lies about
what is inside the box is worse than no label, because it is believed.

**No numbering.** Not an oversight — «там нуберация не надо» (owner, 19.08.2026).
Numbering boxes means the labels stop being interchangeable: reprint one and the
sequence has a hole, print the pallet twice and there are two box 3s.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BoxRun:
    """`labels` identical stickers, each saying this many batteries are inside."""

    units: int
    labels: int


def box_runs(total_units: int, units_per_box: int) -> list[BoxRun]:
    """Split an order into the runs of identical labels it needs.

    Runs rather than a flat list because identical labels are printed with one
    bitmap and a copy count: a hundred labels sent as a hundred bitmaps is a
    couple of megabytes down a USB line for a job the printer repeats itself.

    100 at 9 to a box gives [BoxRun(9, 11), BoxRun(1, 1)] — twelve labels.
    99 at 9 gives [BoxRun(9, 11)] and no remainder label at all.
    5 at 9 gives [BoxRun(5, 1)]: one box, not full, and the label says so.
    """
    if total_units < 1:
        raise ValueError("total_units must be at least 1")
    if units_per_box < 1:
        raise ValueError("units_per_box must be at least 1")

    full, remainder = divmod(total_units, units_per_box)
    runs = []
    if full:
        runs.append(BoxRun(units=units_per_box, labels=full))
    if remainder:
        runs.append(BoxRun(units=remainder, labels=1))
    return runs


def total_labels(runs: list[BoxRun]) -> int:
    """How many stickers will come off the roll. What the form shows before printing."""
    return sum(run.labels for run in runs)
