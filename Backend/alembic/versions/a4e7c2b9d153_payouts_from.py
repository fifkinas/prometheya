"""«БХ-5»: the date payouts are recorded from, `payroll_settings.payouts_from`

Revision ID: a4e7c2b9d153
Revises: f2c7a9d4e851
Create Date: 2026-12-05

Plan P-131, the amendment of 05.12.2026, block «БХ-5». The plant pays cash
outside the system: four receipts for two people in the whole database, so the
rule «a worked day with no receipt line is debt» printed millions of debt on
«Оплати» and told nearly every worker «Борг заводу перед вами». A day is now
`owed` only when it was worked on or after this date; with the date empty no
screen counts a debt at all.

One column, nullable `DATE`, no default. **The migration leaves it NULL**, so
the deploy shows no debt anywhere until somebody names the date on «Оплати»
(`PUT /director/payments/settings`). Invariant 10 has nothing to repair: the
column is new, every value is legal, and there is no constraint, so no
`CONSTRAINT_MESSAGES` line. The downgrade forgets the date and says which one
it was.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a4e7c2b9d153"
down_revision: str | Sequence[str] | None = "f2c7a9d4e851"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "payroll_settings"
COLUMN = "payouts_from"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.Date(), nullable=True))
    print(f"[MIGRATION] {TABLE}.{COLUMN} added, empty: no debt is counted until a date is set")


def downgrade() -> None:
    named = op.get_bind().execute(sa.text(f"SELECT {COLUMN} FROM {TABLE} WHERE id = 1")).scalar()
    op.drop_column(TABLE, COLUMN)
    print(f"[MIGRATION] {TABLE}.{COLUMN} dropped; the date forgotten: {named or 'none'}")
