"""add attendances.is_auto_self

Revision ID: f4a7c2e9b3d1
Revises: e2b8f4a6c1d9
Create Date: 2026-08-13 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f4a7c2e9b3d1"
down_revision: str | None = "e2b8f4a6c1d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS + backfill-before-NOT-NULL: same defensive pattern as
    # is_elite — production drifted from the models before alembic existed,
    # so assume nothing. Every existing row was written by a person's hand
    # (the auto-self path does not exist before this revision), so false is
    # the truthful backfill, not a guess.
    op.execute("ALTER TABLE attendances ADD COLUMN IF NOT EXISTS is_auto_self BOOLEAN")
    op.execute("UPDATE attendances SET is_auto_self = false WHERE is_auto_self IS NULL")
    op.alter_column(
        "attendances",
        "is_auto_self",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("false"),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("attendances", "is_auto_self")
