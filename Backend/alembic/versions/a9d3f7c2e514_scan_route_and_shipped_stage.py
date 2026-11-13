"""«Етапи зі сканером»: the scanned stages and the stage an order shipped by («ЗВ-0a»)

Revision ID: a9d3f7c2e514
Revises: c2e8a4f6b913
Create Date: 2026-11-13

- `production_settings` gains `scan_assembly`, `scan_welding`,
  `scan_soldering`, `scan_testing` -- boolean NOT NULL, server default true,
  so the plant wakes up on today's route -- and
  `ck_production_settings_route_not_empty` (at least one is ticked).
- `production_orders` gains `shipped_stage` -- the last ticked stage at the
  moment of the shipment, so a shipped order keeps reading whole after the
  route moves -- with `ck_production_orders_shipped_stage` on the four stage
  names. NULL reads as `ready`: nothing is back-filled.

**Repair, then constrain** (invariant 10). The columns are added with
`IF NOT EXISTS`, so a database where somebody added them by hand is adopted:
a NULL tick becomes true and the column is made NOT NULL with its default, a
settings row with every stage unticked gets all four back, and a
`shipped_stage` outside the four names is cleared (read as «ВТК» then); each
is counted before its CHECK is created.

The downgrade drops both CHECKs and the five columns, and counts the shipped
orders whose stage it forgets.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a9d3f7c2e514"
down_revision: str | None = "c2e8a4f6b913"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETTINGS = "production_settings"
ORDERS = "production_orders"

SCAN_COLUMNS = ["scan_assembly", "scan_welding", "scan_soldering", "scan_testing"]
ROUTE_SQL = " OR ".join(SCAN_COLUMNS)
ALL_TICKED_SQL = ", ".join(f"{column} = true" for column in SCAN_COLUMNS)
ADD_SCAN_SQL = ", ".join(
    f"ADD COLUMN IF NOT EXISTS {column} BOOLEAN NOT NULL DEFAULT true" for column in SCAN_COLUMNS
)
# A column somebody added by hand may be nullable and default-less.
FILL_SCAN_SQL = ", ".join(f"{column} = COALESCE({column}, true)" for column in SCAN_COLUMNS)
NULL_SCAN_SQL = " OR ".join(f"{column} IS NULL" for column in SCAN_COLUMNS)
TIGHTEN_SCAN_SQL = ", ".join(
    f"ALTER COLUMN {column} SET DEFAULT true, ALTER COLUMN {column} SET NOT NULL"
    for column in SCAN_COLUMNS
)
CK_ROUTE = "ck_production_settings_route_not_empty"

SHIPPED_STAGE = "shipped_stage"
STAGES = ["assembled", "welded", "soldered", "ready"]
STAGES_SQL = ", ".join(f"'{stage}'" for stage in STAGES)
CK_SHIPPED_STAGE = "ck_production_orders_shipped_stage"


def upgrade() -> None:
    bind = op.get_bind()
    op.execute(f"ALTER TABLE {SETTINGS} {ADD_SCAN_SQL}")
    op.execute(f"ALTER TABLE {SETTINGS} DROP CONSTRAINT IF EXISTS {CK_ROUTE}")
    filled = bind.execute(
        sa.text(f"UPDATE {SETTINGS} SET {FILL_SCAN_SQL} WHERE {NULL_SCAN_SQL}")
    ).rowcount
    op.execute(f"ALTER TABLE {SETTINGS} {TIGHTEN_SCAN_SQL}")
    emptied = bind.execute(
        sa.text(f"UPDATE {SETTINGS} SET {ALL_TICKED_SQL} WHERE NOT ({ROUTE_SQL})")
    ).rowcount
    op.create_check_constraint(CK_ROUTE, SETTINGS, ROUTE_SQL)

    op.execute(f"ALTER TABLE {ORDERS} ADD COLUMN IF NOT EXISTS {SHIPPED_STAGE} TEXT")
    op.execute(f"ALTER TABLE {ORDERS} DROP CONSTRAINT IF EXISTS {CK_SHIPPED_STAGE}")
    cleared = bind.execute(
        sa.text(
            f"UPDATE {ORDERS} SET {SHIPPED_STAGE} = NULL "
            f"WHERE {SHIPPED_STAGE} IS NOT NULL AND {SHIPPED_STAGE} NOT IN ({STAGES_SQL})"
        )
    ).rowcount
    op.create_check_constraint(
        CK_SHIPPED_STAGE,
        ORDERS,
        f"{SHIPPED_STAGE} IS NULL OR {SHIPPED_STAGE} IN ({STAGES_SQL})",
    )
    print(
        "[МІГРАЦІЯ] Етапи зі сканером: "
        f"порожніх позначок заповнено {filled}, "
        f"порожніх наборів етапів відновлено {emptied}, "
        f"невідомих етапів відвантаження очищено {cleared}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    forgotten = (
        bind.execute(
            sa.text(f"SELECT count(*) FROM {ORDERS} WHERE {SHIPPED_STAGE} IS NOT NULL")
        ).scalar()
        or 0
    )
    op.drop_constraint(CK_SHIPPED_STAGE, ORDERS, type_="check")
    op.drop_column(ORDERS, SHIPPED_STAGE)
    op.drop_constraint(CK_ROUTE, SETTINGS, type_="check")
    for column in SCAN_COLUMNS:
        op.drop_column(SETTINGS, column)
    print(f"[МІГРАЦІЯ] Етапи зі сканером прибрано: забуто етапів відвантаження {forgotten}")
