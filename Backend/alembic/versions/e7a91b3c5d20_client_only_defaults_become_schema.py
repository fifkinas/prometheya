"""Client-only defaults become schema: NOT NULL + server_default

Revision ID: e7a91b3c5d20
Revises: d3f1a70c9e42
Create Date: 2026-08-10

Four columns carried `default=` in the model and nothing in the database, so
any writer that bypassed the ORM default left a NULL that no filter ever saw
(ledger A-7):

* `work_logs.is_defect` — a NULL row counted in NEITHER bucket of the weekly
  defect report until fa76f3a taught the query about NULLs; the schema now
  makes the workaround unnecessary for new rows.
* `work_logs.time_period` — a NULL phase fell out of every per-phase view.
* `battery_configs.is_active` — the foreman list filters `.is_(True)`, so a
  NULL battery was invisible AND unmanageable. Backfilled to false, not true:
  those batteries have been invisible to foremen all along, and the archive is
  where the director can see and re-activate them — backfilling true would
  silently put them back on every tablet.
* `production_orders.status` — NULL escaped `WHERE status = 'active'`.

Repair-then-constrain in one migration (docs/database.md): every backfill
reports how many rows it touched, into the deploy log.
"""

import sqlalchemy as sa

from alembic import op

revision = "e7a91b3c5d20"
down_revision = "d3f1a70c9e42"
branch_labels = None
depends_on = None


def _repair(table: str, column: str, sql_value: str) -> None:
    result = op.get_bind().execute(
        sa.text(f"UPDATE {table} SET {column} = {sql_value} WHERE {column} IS NULL")
    )
    print(f"  [repair] {table}.{column}: {result.rowcount} NULL row(s) -> {sql_value}")


def upgrade() -> None:
    _repair("work_logs", "is_defect", "false")
    op.alter_column(
        "work_logs",
        "is_defect",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    )

    _repair("work_logs", "time_period", "'MORNING'")
    op.alter_column(
        "work_logs",
        "time_period",
        existing_type=sa.String(),
        nullable=False,
        server_default="MORNING",
    )

    _repair("battery_configs", "is_active", "false")
    op.alter_column(
        "battery_configs",
        "is_active",
        existing_type=sa.Boolean(),
        nullable=False,
        # New rows default to visible — that is what the model always meant.
        server_default=sa.text("true"),
    )

    _repair("production_orders", "status", "'active'")
    op.alter_column(
        "production_orders",
        "status",
        existing_type=sa.String(),
        nullable=False,
        server_default="active",
    )


def downgrade() -> None:
    op.alter_column(
        "production_orders", "status", existing_type=sa.String(), nullable=True, server_default=None
    )
    op.alter_column(
        "battery_configs",
        "is_active",
        existing_type=sa.Boolean(),
        nullable=True,
        server_default=None,
    )
    op.alter_column(
        "work_logs", "time_period", existing_type=sa.String(), nullable=True, server_default=None
    )
    op.alter_column(
        "work_logs", "is_defect", existing_type=sa.Boolean(), nullable=True, server_default=None
    )
