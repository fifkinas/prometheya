"""add attendance_resets tombstones

Revision ID: c8f3a6d1e9b5
Revises: b2c7e4a9d6f1
Create Date: 2026-08-14

«Скинути явку»: deleting Attendance rows alone cannot work, because
get_or_create_shift re-inserts the present-9h default on every panel open and
the shift submit re-inserts the foreman's auto-self row. The tombstone row
suppresses both until a live foreman deliberately marks the person again.

A brand-new table needs no repair step — there is no existing data to
contradict its constraints.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8f3a6d1e9b5"
down_revision: str | None = "b2c7e4a9d6f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "attendance_resets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("reset_by_name", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True
        ),
    )
    op.create_index("ix_attendance_resets_id", "attendance_resets", ["id"])
    # Doubles as the consult index (WHERE worker_id = ? AND work_date = ?).
    op.create_unique_constraint(
        "uq_attendance_resets_worker_date", "attendance_resets", ["worker_id", "work_date"]
    )


def downgrade() -> None:
    op.drop_table("attendance_resets")
