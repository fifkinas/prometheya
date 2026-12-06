"""What one pack of a battery card takes off the shelf («Ж-10», P-184 E2).

The ONE reader of a card's needs. Three callers ask it — the order form's stock
answer (`order_stock`), the write-off by scan (`scan_write_off.write_off_unit`)
and the foreman book's charge (`foreman_service._consumption_for_output`) — and
nothing else reads `battery_specs` for a need (`tests/test_card_needs.py` holds
that by grep).

A card's needs are its stored lines (`battery_specs`, typed on «Комплектуючі»)
plus one line nobody types: when the card names a cell (`cell_code`), the cell
model is linked to a warehouse material (`battery_cells.material_id`) and the
card has both S and P, the cells line «that material × S·P». It is derived at
read and never stored — a stored copy would need three writers kept in step
(the link, the article, the components editor) and would go stale after any of
them. A stored line naming the same material wins: the warehouse typed its own
number for it.

`derived_only` is the honest caveat the order form needs: a card whose needs
are the cells line alone has had only its cells checked, not the rest of what
goes into it (E5).

Quantities are `Decimal` all the way (invariant 5); S·P is an exact integer.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import BatteryCell, BatteryConfig, BatterySpec


@dataclass
class CardNeeds:
    """One card's needs: (material id, per pack), stored lines first."""

    lines: list[tuple[int, Decimal]] = field(default_factory=list)
    # The cells line was added from the article, not typed («Ж-10»).
    derived_material_id: int | None = None
    # Nothing was typed; the cells line is all there is.
    derived_only: bool = False


def cells_line(
    series: int | None, parallel: int | None, cell_material_id: int | None
) -> tuple[int, Decimal] | None:
    """The derived cells line, or None when the card cannot have one.

    Both S and P are needed — a card with no parts has no article to count
    from — and the cell has to be linked to a shelf.
    """
    if cell_material_id is None or not series or not parallel:
        return None
    return cell_material_id, Decimal(series * parallel)


async def needs_for(db: AsyncSession, battery_ids: Iterable[int]) -> dict[int, CardNeeds]:
    """battery id → its needs. A card with neither kind of line is absent.

    Two queries whatever the number of cards: the stored lines, and each card's
    article with its cell's material (`outerjoin` — a card with no cell, or a
    cell nobody linked, is a card with stored lines only).
    """
    ids = set(battery_ids)
    if not ids:
        return {}
    stored: dict[int, list[tuple[int, Decimal]]] = {}
    rows = await db.execute(
        select(BatterySpec.battery_id, BatterySpec.material_id, BatterySpec.quantity_per_unit)
        .where(BatterySpec.battery_id.in_(ids), BatterySpec.material_id.is_not(None))
        .order_by(BatterySpec.battery_id, BatterySpec.id)
    )
    for battery_id, material_id, per_unit in rows.all():
        stored.setdefault(battery_id, []).append((material_id, Decimal(per_unit)))

    articles = await db.execute(
        select(
            BatteryConfig.id,
            BatteryConfig.cells_series,
            BatteryConfig.cells_parallel,
            BatteryCell.material_id,
        )
        .outerjoin(BatteryCell, BatteryCell.code == BatteryConfig.cell_code)
        .where(BatteryConfig.id.in_(ids))
    )
    out: dict[int, CardNeeds] = {}
    for battery_id, series, parallel, cell_material_id in articles.all():
        lines = list(stored.get(battery_id, []))
        derived = cells_line(series, parallel, cell_material_id)
        needs = CardNeeds(lines=lines)
        if derived is not None and all(m != derived[0] for m, _ in lines):
            needs.derived_only = not needs.lines
            needs.lines.append(derived)
            needs.derived_material_id = derived[0]
        if needs.lines:
            out[battery_id] = needs
    return out
