"""add attendances.comment — the foreman's note on a mark

Revision ID: e7c4b1d9f6a2
Revises: d5a8c2e7f4b9
Create Date: 2026-08-14

A nullable column on an existing table: no repair step needed, existing rows
simply have no note yet.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7c4b1d9f6a2"
down_revision: str | None = "d5a8c2e7f4b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("attendances", sa.Column("comment", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("attendances", "comment")
