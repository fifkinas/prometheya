"""worker_requests — the «Оплата» tab's three buttons

Revision ID: c2d7f4b8e163
Revises: b5d8e2c1a794
Create Date: 2026-09-03

The worker cabinet gains an «Оплата» tab (owner, 03.09.2026 — reversing the
25.08.2026 decision that kept money off the phone), and its three buttons
land here: request a payout, request a raise, dispute a day. A row is a
worklist entry for the office, not a transaction — resolving it moves no
money and corrects no day, it records what was asked and what was answered.

`kind` and `status` are English codes per the program's global rule; the
worker's own words ride in `message` verbatim, whatever language they are.

The partial uniques are the feature's manners: one open request per kind per
person, one open dispute per day, so the second tap of an impatient thumb is
refused by name (CONSTRAINT_MESSAGES) instead of opening a second row for
the office to answer twice.

A brand-new table needs no repair step — there is no existing data to
contradict its constraints, and since prestart.sh replaced create_all() no
running plant can have grown this table by other means.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2d7f4b8e163"
down_revision: str | None = "b5d8e2c1a794"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "worker_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        # SET NULL with the name beside it, like the payouts: the ask
        # happened, and the office's answer stays readable after the card is
        # gone.
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("worker_name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        # The disputed day; only a dispute has one — see the CHECK below.
        sa.Column("work_date", sa.Date(), nullable=True),
        sa.Column("message", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=10), server_default="open", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by_name", sa.String(length=120), nullable=True),
        sa.Column("resolution_comment", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            "kind IN ('payout', 'raise', 'dispute')",
            name="ck_worker_requests_kind",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'resolved', 'declined')",
            name="ck_worker_requests_status",
        ),
        # A dispute names its day; the other kinds must not.
        sa.CheckConstraint(
            "(kind = 'dispute') = (work_date IS NOT NULL)",
            name="ck_worker_requests_dispute_date",
        ),
        # Open means unsigned, closed means signed and stamped — a half-closed
        # row is an ask nobody can tell was answered (invariant 9).
        sa.CheckConstraint(
            "(status = 'open' AND resolved_at IS NULL AND resolved_by_name IS NULL) "
            "OR (status <> 'open' AND resolved_at IS NOT NULL "
            "    AND resolved_by_name IS NOT NULL)",
            name="ck_worker_requests_resolved",
        ),
    )
    op.create_index("ix_worker_requests_id", "worker_requests", ["id"])
    op.create_index(
        "uq_worker_requests_open_kind",
        "worker_requests",
        ["worker_id", "kind"],
        unique=True,
        postgresql_where=sa.text("status = 'open' AND kind <> 'dispute'"),
    )
    op.create_index(
        "uq_worker_requests_open_dispute",
        "worker_requests",
        ["worker_id", "work_date"],
        unique=True,
        postgresql_where=sa.text("status = 'open' AND kind = 'dispute'"),
    )
    # The cabinet reads one person's asks newest-first.
    op.create_index(
        "ix_worker_requests_worker_created",
        "worker_requests",
        ["worker_id", "created_at"],
    )
    # The office reads the open worklist, oldest first; partial because the
    # closed majority has no business in it.
    op.create_index(
        "ix_worker_requests_open",
        "worker_requests",
        ["created_at"],
        postgresql_where=sa.text("status = 'open'"),
    )


def downgrade() -> None:
    op.drop_table("worker_requests")
