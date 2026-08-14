"""add workers.is_hidden_from_status

Revision ID: a8d3f6c1e5b7
Revises: f4a7c2e9b3d1
Create Date: 2026-08-13 11:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a8d3f6c1e5b7"
down_revision: str | None = "f4a7c2e9b3d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS + backfill-before-NOT-NULL: same defensive pattern as
    # is_elite/is_hidden. Nobody is stealth-level-1 until a director flips it,
    # so false is the truthful backfill.
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS is_hidden_from_status BOOLEAN")
    op.execute(
        "UPDATE workers SET is_hidden_from_status = false WHERE is_hidden_from_status IS NULL"
    )
    op.alter_column(
        "workers",
        "is_hidden_from_status",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("false"),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("workers", "is_hidden_from_status")
