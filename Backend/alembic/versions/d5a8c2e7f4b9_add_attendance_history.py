"""add attendance_history — the dossier's durable «Історія змін явки»

Revision ID: d5a8c2e7f4b9
Revises: c8f3a6d1e9b5
Create Date: 2026-08-14

AttendanceAudit is keyed by attendance_id, so it CASCADE-dies with the row it
audits and names no worker once the row is gone. This table is keyed by
worker and survives deletions of the marks, the shift, the worker and the
actor alike — the dossier can always say who rewrote whose day.

A brand-new table needs no repair step — there is no existing data to
contradict its constraints.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d5a8c2e7f4b9"
down_revision: str | None = "c8f3a6d1e9b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "attendance_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("actor_name", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("details", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True
        ),
    )
    op.create_index("ix_attendance_history_id", "attendance_history", ["id"])
    # The dossier reads one worker's entries newest-first.
    op.create_index(
        "ix_attendance_history_worker_created",
        "attendance_history",
        ["worker_id", "created_at"],
    )
    op.create_check_constraint(
        "ck_attendance_history_action",
        "attendance_history",
        "action IN ('override_all', 'reset', 'reset_day')",
    )


def downgrade() -> None:
    op.drop_table("attendance_history")
