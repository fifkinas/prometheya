"""Each attendance mark remembers the post the person held that day

Revision ID: e5c9d7a2b148
Revises: d4b2f6c1a935
Create Date: 2026-08-26

Payroll prices a day at the post's rate, and until now the post came from the
live `workers.specialization` — the value as it stands when the report button
is pressed. Promote somebody on the 15th and the first fourteen days of the
month were repriced at the new post's rate (audit 26.08.2026, H-2). A
promotion is not retroactive, and neither is a demotion.

`attendances.spec_code` is the record: every write path stamps the mark with
the post held at that moment, and the salary report prices each day by its own
stamp. The backfill copies the current post onto every historic row — exactly
the figure the old report produced for them, so no already-issued payslip
changes by this migration alone.

Nullable, and the report falls back to the live post when the stamp is NULL:
a row written by some path this change missed must price the old way rather
than fall out of payroll.

The reverse leg drops the column and with it the history of who held what
when — after a downgrade the report prices from the live dictionary again.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5c9d7a2b148"
down_revision: str | None = "d4b2f6c1a935"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("attendances", sa.Column("spec_code", sa.String(), nullable=True))
    # Repair in the same migration (invariant 10): historic marks get the post
    # the person holds now, which is what the report used to price them at.
    filled = op.get_bind().execute(
        sa.text(
            "UPDATE attendances SET spec_code = w.specialization "
            "FROM workers w "
            "WHERE attendances.worker_id = w.id AND w.specialization IS NOT NULL"
        )
    )
    print(f"[МІГРАЦІЯ] Проставлено посаду на {filled.rowcount} історичних відмітках")


def downgrade() -> None:
    op.drop_column("attendances", "spec_code")
