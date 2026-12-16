"""Which packs a shipment took off the floor, presumed (P-221, 16.12.2026).

The owner: «Зараз на ділянках» is what the plant has now, and a shipped pack
must leave it. A truck is a COUNT per order article (`production_order_shipments`);
no pack is named on it, so which packs left is not known. The floor's readers
presume it, one rule for all three (the board's counts, the racks' ages and the
list behind a rack cell):

- for each (order, article) with live shipments, N is the sum of their live
  quantities;
- the N packs are taken from the packs the order's own route calls done
  (`Route.is_done`), the furthest stage first (`packed`, `ready`, `soldered`,
  `welded`, `assembled`), never below the route's last ticked stage;
- inside a stage the oldest go first: what stood longest left first. The
  ranking by age is the reader's (SQL); this module says only how many.

Nothing is stored and no unit is marked as sent: a voided shipment drops out
of N and its packs are back on the floor by themselves. A pack without an
order is never touched.

Pure: no database, no clock. `services/production_reads.py` reads the rows and
applies the answer.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from core.route import Route

# The furthest stage first: the order a shipment takes packs off the floor in.
TAKE_ORDER: tuple[str, ...] = ("packed", "ready", "soldered", "welded", "assembled")

# (order id, battery id, stage)
GroupKey = tuple[int, int, str]


def taken(route: Route, shipped: int, counts: Mapping[str, int]) -> dict[str, int]:
    """stage → packs presumed gone, for one (order, article).

    `counts` is the article's packs on this order by current stage. Only the
    stages the route calls done give packs, the furthest first; a shipment
    larger than what stands there takes what there is and no more.
    """
    left = max(0, shipped)
    out: dict[str, int] = {}
    for stage in TAKE_ORDER:
        if left == 0 or not route.is_done(stage):
            # TAKE_ORDER falls in rank, so the first stage that is not done
            # ends the walk: nothing below it is done either.
            break
        n = min(left, max(0, counts.get(stage, 0)))
        if n > 0:
            out[stage] = n
            left -= n
    return out


@dataclass(frozen=True)
class Group:
    """One (order, article) with live shipments, as the reader found it."""

    order_id: int
    battery_id: int
    route: Route
    shipped: int
    counts: Mapping[str, int]


@dataclass(frozen=True)
class Presumed:
    """What the floor's readers leave out.

    `whole` -- (order, article, stage) groups every pack of which is presumed
    gone: excluded with no ranking. `oldest` -- groups only part of which is
    gone, with how many: the reader drops that many of the oldest. `by_stage`
    -- (article, stage) → packs gone, what the board's counts subtract.
    """

    whole: tuple[GroupKey, ...] = ()
    oldest: tuple[tuple[int, int, str, int], ...] = ()
    by_stage: Mapping[tuple[int, str], int] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not self.whole and not self.oldest


NOTHING_SHIPPED = Presumed()


def presume(groups: Iterable[Group]) -> Presumed:
    """The packs presumed gone for every (order, article) with live shipments."""
    whole: list[GroupKey] = []
    oldest: list[tuple[int, int, str, int]] = []
    by_stage: dict[tuple[int, str], int] = defaultdict(int)
    for group in groups:
        for stage, n in taken(group.route, group.shipped, group.counts).items():
            by_stage[(group.battery_id, stage)] += n
            if n >= group.counts.get(stage, 0):
                whole.append((group.order_id, group.battery_id, stage))
            else:
                oldest.append((group.order_id, group.battery_id, stage, n))
    return Presumed(
        whole=tuple(sorted(whole)), oldest=tuple(sorted(oldest)), by_stage=dict(by_stage)
    )
