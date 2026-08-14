"""add workers.is_elite

Revision ID: 10be568a105c
Revises: c9d5e7f3a8b2
Create Date: 2026-08-13 09:01:12.064606

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "10be568a105c"
down_revision: str | None = "c9d5e7f3a8b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS + backfill-before-NOT-NULL: same defensive pattern as
    # password_hash/is_hidden — production drifted from the models before
    # alembic existed, so assume nothing.
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS is_elite BOOLEAN")
    op.execute("UPDATE workers SET is_elite = false WHERE is_elite IS NULL")
    op.alter_column(
        "workers",
        "is_elite",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("false"),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("workers", "is_elite")
