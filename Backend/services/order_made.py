"""How much of an order is made — the one definition («У-2», moved here by «У-8»).

Nothing here writes, and nothing is stored: «made» is read from
`battery_units.order_id`, the one place the floor writes to. Four readers
share it — the order page, the refusal to cut a quantity below what is made,
the station picker's «залишилось» («У-4») and, since «У-8» (16.11.2026), the
mint itself, which refuses a run over what an order still needs.

It lives apart from `order_reads` because `order_reads` imports
`production_service`, and the mint in `production_service` needs the same
count: a module both can import keeps one definition instead of two copies.
"""

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import BatteryUnit

# Stages a pack is not «made» in: a discarded label never became a pack, a
# scrapped one is gone, and one at «Брак» is waiting to be reworked or thrown
# out -- counting it would let a quantity be cut below what will ship, and
# since «У-8» it is what lets a written-off pack be printed again by order.
LIVE_EXCLUDED = frozenset({"discarded", "scrapped", "defect"})


def live(counts: dict[str, int]) -> int:
    """Packs of one article on one order that exist and are not spoiled."""
    return sum(n for stage, n in counts.items() if stage not in LIVE_EXCLUDED)


async def stage_counts(
    db: AsyncSession, order_ids: list[int]
) -> dict[int, dict[int, dict[str, int]]]:
    """order id → battery id → stage → packs, in one query for any number of orders."""
    out: dict[int, dict[int, dict[str, int]]] = defaultdict(lambda: defaultdict(dict))
    if not order_ids:
        return out
    rows = await db.execute(
        select(
            BatteryUnit.order_id,
            BatteryUnit.battery_id,
            BatteryUnit.current_stage,
            func.count(),
        )
        .where(BatteryUnit.order_id.in_(order_ids))
        .group_by(BatteryUnit.order_id, BatteryUnit.battery_id, BatteryUnit.current_stage)
    )
    for order_id, battery_id, stage, n in rows.all():
        out[order_id][battery_id][stage] = int(n)
    return out


async def live_units(db: AsyncSession, order_id: int) -> dict[int, int]:
    """battery id → packs made on this order (every stage but the spoiled ones)."""
    counts = (await stage_counts(db, [order_id])).get(order_id, {})
    return {battery_id: live(stages) for battery_id, stages in counts.items()}


async def made_of(db: AsyncSession, order_id: int, battery_id: int) -> int:
    """Packs made of one article on one order — the pair the mint checks («У-8»)."""
    return (await live_units(db, order_id)).get(battery_id, 0)
