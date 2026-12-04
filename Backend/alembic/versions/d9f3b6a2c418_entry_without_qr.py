"""«СК-48», «СК-49»: the person's switch «Вхід без QR-коду».

Revision ID: d9f3b6a2c418
Revises: c5e1a7d93f42
Create Date: 2026-12-04

Plan P-179 with amendment 1 (04.12.2026). One column, `workers.entry_without_qr`,
BOOLEAN NOT NULL DEFAULT false, the shape of `must_change_password`. On a
password post it lets the keeper open the partner's road for a plant account
(the hour and the six digits); on a floor post it is the person's own permit for
«Вхід з дому» while the plant's switch is off. The rule: `docs/auth.md`
«Вхід без QR-коду».

Invariant 10 has nothing to repair: the column is new, and the server default
fills every row with false, which is today's behaviour for everybody. No named
constraint, so no `CONSTRAINT_MESSAGES` line: a NOT NULL boolean refuses nothing
a person can send. The downgrade forgets every switch that was on, and says how
many.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d9f3b6a2c418"
down_revision: str | Sequence[str] | None = "c5e1a7d93f42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "workers"
COLUMN = "entry_without_qr"


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(COLUMN, sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    print("[MIGRATION] workers.entry_without_qr added, false for every row")


def downgrade() -> None:
    switched = (
        op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE {COLUMN}")).scalar_one()
    )
    op.drop_column(TABLE, COLUMN)
    print(f"[MIGRATION] workers.entry_without_qr dropped; switches forgotten: {switched}")
