"""«ДР-7»: how many labels a run by order offers first.

Revision ID: c5e1a7d93f42
Revises: 8fce5dea8225
Create Date: 2026-11-28

Plan P-176 D5 (28.11.2026). The confirm card of a run by order opened with the
order's whole remainder held to 200, the ceiling: an order with thousands left
offered 200 labels at once. This adds the
plant-wide number the field opens with: `production_settings.
label_run_default_quantity`, NOT NULL DEFAULT 10, and the named check
`ck_production_settings_label_run_default_quantity` (BETWEEN 1 AND 200, the
same 200 the mint refuses a run above).

Invariant 10 has nothing to repair: the column is new, and every row gets the
default the check accepts. The downgrade forgets a number somebody may have
chosen, and says which.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c5e1a7d93f42"
down_revision: str | Sequence[str] | None = "8fce5dea8225"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "production_settings"
COLUMN = "label_run_default_quantity"
CK = "ck_production_settings_label_run_default_quantity"


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(COLUMN, sa.Integer(), server_default=sa.text("10"), nullable=False),
    )
    op.create_check_constraint(CK, TABLE, f"{COLUMN} BETWEEN 1 AND 200")
    print("[МІГРАЦІЯ] Кількість етикеток спочатку: колонку додано, 10")


def downgrade() -> None:
    row = op.get_bind().execute(sa.text(f"SELECT {COLUMN} FROM {TABLE}")).first()
    op.drop_constraint(CK, TABLE, type_="check")
    op.drop_column(TABLE, COLUMN)
    print(f"[МІГРАЦІЯ] Кількість етикеток спочатку: забуто значення {row}")
