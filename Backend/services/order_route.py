"""«Етапи зі сканером» of one order («ЗВ-5», plan P-183).

The owner, 06.12.2026: two customers want two routes -- one wants every pack
through «ВТК», another takes them after «Збірка» -- so the ticks moved from the
plant-wide `production_settings.scan_*` row (dropped by «ЗВ-5c») onto each
order. Every question «which stages does this pack need?» is answered here, from the order the pack
belongs to:

- `order_route(order)` -- the order's five ticks as a `core.route.Route`, for
  every order, shipped ones included. `shipped_stage` stays a stamp written
  at close; nothing deciding reads it.
- `unit_route(db, unit)` -- the route a scan of this pack is judged by: its
  order's ticks, read by primary key in the caller's transaction, or the whole
  line (`FULL_ROUTE`: the four work stages, «Пакування» not required) for a
  pack without an order (P-183 S4).
- `route_values(route)` -- the five columns to write.

`core.route` stays pure and unchanged: this module only maps rows onto it.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.route import FULL_ROUTE, KINDS, Route
from database.models import BatteryUnit, ProductionOrder

# Kind → the order's column, in the line's order.
ROUTE_COLUMNS: dict[str, str] = {kind: f"scan_{kind}" for kind in KINDS}
# What an unset tick reads as: the column defaults (four work stages on).
DEFAULT_TICKS: dict[str, bool] = FULL_ROUTE.flags()


def route_of_flags(flags: dict[str, Any]) -> Route:
    """A route from the five ticks; a missing or NULL tick reads as its default.

    An all-unticked set cannot be stored (`ck_production_orders_route_not_empty`);
    met anyway -- an object built by hand -- it reads as the whole line rather
    than failing a read.
    """
    ticks = {
        kind: DEFAULT_TICKS[kind] if flags.get(kind) is None else bool(flags[kind])
        for kind in KINDS
    }
    return Route.from_flags(ticks) if any(ticks.values()) else FULL_ROUTE


def order_route(order: Any) -> Route:
    """The route an order is read by: its own five ticks."""
    return route_of_flags(
        {kind: getattr(order, column, None) for kind, column in ROUTE_COLUMNS.items()}
    )


def route_values(route: Route) -> dict[str, bool]:
    """The five columns of `production_orders` for this route."""
    flags = route.flags()
    return {column: flags[kind] for kind, column in ROUTE_COLUMNS.items()}


async def unit_route(db: AsyncSession, unit: BatteryUnit) -> Route:
    """The route a scan of `unit` is judged by: its order's ticks, or the whole line.

    Five booleans by primary key in the caller's transaction, so the route a
    scan is judged by is the one stored at that moment. A pack without an order
    -- or one whose order is gone -- follows the whole line (P-183 S4).
    """
    if unit.order_id is None:
        return FULL_ROUTE
    row = (
        (
            await db.execute(
                select(
                    *(getattr(ProductionOrder, column) for column in ROUTE_COLUMNS.values())
                ).where(ProductionOrder.id == unit.order_id)
            )
        )
        .tuples()
        .first()
    )
    if row is None:
        return FULL_ROUTE
    return route_of_flags(dict(zip(KINDS, row, strict=True)))
