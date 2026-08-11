"""add password_hash, is_hidden not null

Revision ID: 7cb62549afdc
Revises: c5e4c87f84ab
Create Date: 2026-08-06 23:20:32.782405

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7cb62549afdc"
down_revision: str | None = "c5e4c87f84ab"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Management password (bcrypt). Stays empty for workers — they only ever
    # sign in by scanning the tablet's QR code.
    #
    # IF NOT EXISTS on purpose: the production schema was built by create_all()
    # and has drifted from the models over the years, so a column may already
    # be there. A bare ADD COLUMN aborts the whole deployment in that case.
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS password_hash VARCHAR")

    # IMPORTANT: backfill the existing NULLs first, otherwise SET NOT NULL
    # fails on the production database — is_hidden was added after the table,
    # so older rows have no value. Those NULLs are exactly what hid the
    # foremen from the director's panel (`NULL = false` is NULL in SQL,
    # not TRUE).
    op.execute("UPDATE workers SET is_hidden = false WHERE is_hidden IS NULL")

    op.alter_column(
        "workers",
        "is_hidden",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("false"),
        nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "workers",
        "is_hidden",
        existing_type=sa.BOOLEAN(),
        server_default=None,
        nullable=True,
    )
    op.drop_column("workers", "password_hash")
