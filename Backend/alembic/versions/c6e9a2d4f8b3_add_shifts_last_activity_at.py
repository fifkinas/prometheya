"""add shifts.last_activity_at

Revision ID: c6e9a2d4f8b3
Revises: a8d3f6c1e5b7
Create Date: 2026-08-13 15:30:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c6e9a2d4f8b3"
down_revision: str | None = "a8d3f6c1e5b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nullable on purpose: NULL means "no tablet edit recorded yet", which is
    # exactly what every pre-existing shift should say. No backfill -- copying
    # submitted_at into it would claim activity that never happened.
    op.execute(
        "ALTER TABLE shifts ADD COLUMN IF NOT EXISTS last_activity_at TIMESTAMP WITH TIME ZONE"
    )


def downgrade() -> None:
    op.drop_column("shifts", "last_activity_at")
