"""«ЗВ-5»: the scanned stages move onto each order, `production_orders.scan_*`

Revision ID: b8f4d2e6a917
Revises: a4e7c2b9d153
Create Date: 2026-12-06

Plan P-183, block «ЗВ-5». «Етапи зі сканером» were one plant-wide row
(`production_settings.scan_*`, «ЗВ-0a»); two customers want two routes, so
every order now carries its own five ticks and the plant row stays only as
the source of this back-fill (row «ЗВ-5c» drops it later).

- `production_orders` gains `scan_assembly`, `scan_welding`, `scan_soldering`,
  `scan_testing` (default true) and `scan_packing` (default false), boolean
  NOT NULL, and `ck_production_orders_route_not_empty` (at least one ticked).

**Repair, then constrain** (invariant 10). The columns are added nullable with
`IF NOT EXISTS`, so a database where somebody added them by hand is adopted,
and the back-fill runs only on a row whose five ticks are all NULL:

- a `placed` or `cancelled` order takes the plant's ticks of this moment --
  the route it has been scanned by so far;
- a `shipped` order takes every stage up to its `shipped_stage`, NULL read as
  «ВТК» -- exactly how `Route.through` read it before this revision, so a
  shipped order reads the same after the deploy;
- any tick still NULL (a half-filled hand-made row) takes its column default;
- a row with all five unticked takes the plant's ticks.

Each repair is counted before the CHECK is created. With no settings row the
plant's ticks are the defaults. The downgrade drops the CHECK and the five
columns and counts the orders whose own route it forgets.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8f4d2e6a917"
down_revision: str | Sequence[str] | None = "a4e7c2b9d153"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORDERS = "production_orders"
SETTINGS = "production_settings"
CK_ROUTE = "ck_production_orders_route_not_empty"

# Column → its default, in the line's order (`core.route.KINDS`).
DEFAULTS: dict[str, bool] = {
    "scan_assembly": True,
    "scan_welding": True,
    "scan_soldering": True,
    "scan_testing": True,
    "scan_packing": False,
}
COLUMNS = list(DEFAULTS)
# The stages a shipped order has passed when it shipped by `shipped_stage`
# (NULL reads `ready`): a column is ticked when its stage ranks at or below.
THROUGH: dict[str, tuple[str, ...]] = {
    "scan_assembly": ("assembled", "welded", "soldered", "ready", "packed"),
    "scan_welding": ("welded", "soldered", "ready", "packed"),
    "scan_soldering": ("soldered", "ready", "packed"),
    "scan_testing": ("ready", "packed"),
    "scan_packing": ("packed",),
}


def _sql_bool(value: bool) -> str:
    return "true" if value else "false"


# Every clause is built once, here, from the literal tables above: SQL a
# migration builds with an f-string interpolates constants only
# (`tests/test_sql_surface.py`, «M2-20l»).
ROUTE_SQL = " OR ".join(COLUMNS)
ALL_NULL_SQL = " AND ".join(f"{column} IS NULL" for column in COLUMNS)
ANY_NULL_SQL = " OR ".join(f"{column} IS NULL" for column in COLUMNS)
ADD_SQL = ", ".join(f"ADD COLUMN IF NOT EXISTS {column} BOOLEAN" for column in COLUMNS)
# The plant's ticks are values read from a row: they are bound, never written in.
PLANT_SET_SQL = ", ".join(f"{column} = :{column}" for column in COLUMNS)
THROUGH_SET_SQL = ", ".join(
    f"{column} = COALESCE(shipped_stage, 'ready') IN ({', '.join(repr(stage) for stage in stages)})"
    for column, stages in THROUGH.items()
)
FILL_SET_SQL = ", ".join(
    f"{column} = COALESCE({column}, {_sql_bool(default)})" for column, default in DEFAULTS.items()
)
TIGHTEN_SQL = ", ".join(
    f"ALTER COLUMN {column} SET DEFAULT {_sql_bool(default)}, ALTER COLUMN {column} SET NOT NULL"
    for column, default in DEFAULTS.items()
)
DEFAULT_ROUTE_SQL = " AND ".join(
    f"{column} = {_sql_bool(default)}" for column, default in DEFAULTS.items()
)


def _plant_ticks(bind: sa.engine.Connection) -> dict[str, bool]:
    """The plant's route of this moment; the defaults without a settings row."""
    row = (
        bind.execute(sa.text(f"SELECT {', '.join(COLUMNS)} FROM {SETTINGS} WHERE id = 1"))
        .mappings()
        .first()
    )
    if row is None:
        return dict(DEFAULTS)
    ticks = {column: bool(row[column]) for column in COLUMNS}
    return ticks if any(ticks.values()) else dict(DEFAULTS)


def upgrade() -> None:
    bind = op.get_bind()
    op.execute(f"ALTER TABLE {ORDERS} {ADD_SQL}")
    op.execute(f"ALTER TABLE {ORDERS} DROP CONSTRAINT IF EXISTS {CK_ROUTE}")

    plant = _plant_ticks(bind)
    from_plant = bind.execute(
        sa.text(
            f"UPDATE {ORDERS} SET {PLANT_SET_SQL} "
            f"WHERE status IN ('placed', 'cancelled') AND {ALL_NULL_SQL}"
        ),
        plant,
    ).rowcount

    from_shipped = bind.execute(
        sa.text(
            f"UPDATE {ORDERS} SET {THROUGH_SET_SQL} WHERE status = 'shipped' AND {ALL_NULL_SQL}"
        )
    ).rowcount

    filled = bind.execute(
        sa.text(f"UPDATE {ORDERS} SET {FILL_SET_SQL} WHERE {ANY_NULL_SQL}")
    ).rowcount

    emptied = bind.execute(
        sa.text(f"UPDATE {ORDERS} SET {PLANT_SET_SQL} WHERE NOT ({ROUTE_SQL})"), plant
    ).rowcount

    op.execute(f"ALTER TABLE {ORDERS} {TIGHTEN_SQL}")
    op.create_check_constraint(CK_ROUTE, ORDERS, ROUTE_SQL)
    print(
        "[MIGRATION] production_orders.scan_*: "
        f"{from_plant} placed/cancelled orders took the plant's route, "
        f"{from_shipped} shipped orders took the stages up to their shipped stage, "
        f"{filled} orders had empty ticks filled with the defaults, "
        f"{emptied} orders with no ticked stage took the plant's route"
    )


def downgrade() -> None:
    bind = op.get_bind()
    forgotten = (
        bind.execute(
            sa.text(f"SELECT count(*) FROM {ORDERS} WHERE NOT ({DEFAULT_ROUTE_SQL})")
        ).scalar()
        or 0
    )
    op.drop_constraint(CK_ROUTE, ORDERS, type_="check")
    for column in COLUMNS:
        op.drop_column(ORDERS, column)
    print(
        "[MIGRATION] production_orders.scan_* dropped; "
        f"{forgotten} orders with a route other than the four work stages forgot it"
    )
