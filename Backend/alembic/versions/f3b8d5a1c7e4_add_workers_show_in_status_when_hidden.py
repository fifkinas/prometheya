"""add workers.show_in_status_when_hidden

Revision ID: f3b8d5a1c7e4
Revises: e7c4b1d9f6a2
Create Date: 2026-08-14 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3b8d5a1c7e4"
down_revision: str | None = "e7c4b1d9f6a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Stealth level 3 = is_hidden plus this flag: hidden everywhere level 2
    # already hides, EXCEPT the «Статуси бригадирів» board. IF NOT EXISTS +
    # backfill-before-NOT-NULL: same defensive pattern as is_hidden_from_status.
    # Nobody is stealth-level-3 until a director flips it, so false is the
    # truthful backfill.
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS show_in_status_when_hidden BOOLEAN")
    op.execute(
        "UPDATE workers SET show_in_status_when_hidden = false "
        "WHERE show_in_status_when_hidden IS NULL"
    )
    op.alter_column(
        "workers",
        "show_in_status_when_hidden",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("false"),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("workers", "show_in_status_when_hidden")
