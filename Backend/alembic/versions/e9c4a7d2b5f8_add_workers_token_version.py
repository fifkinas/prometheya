"""add workers.token_version

Revision ID: e9c4a7d2b5f8
Revises: d7f2c5e8a9b4
Create Date: 2026-08-13

Session revocation: the JWT gains {"ver": token_version} and a mismatch is a
401. Backfilled to 0, which is exactly what a legacy token without "ver"
decodes to — nobody is logged out by the deploy itself; the first role change
bumps the counter and kills only that person's sessions.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e9c4a7d2b5f8"
down_revision: str | None = "d7f2c5e8a9b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS + backfill-before-NOT-NULL: the same defensive pattern as
    # is_elite/is_hidden_from_status.
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS token_version INTEGER")
    op.execute("UPDATE workers SET token_version = 0 WHERE token_version IS NULL")
    op.alter_column(
        "workers",
        "token_version",
        existing_type=sa.INTEGER(),
        server_default=sa.text("0"),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("workers", "token_version")
