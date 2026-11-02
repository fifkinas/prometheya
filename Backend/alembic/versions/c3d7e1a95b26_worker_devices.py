"""A worker signs in from a known phone («СК-30», P-58, M2-21 F1)

Revision ID: c3d7e1a95b26
Revises: f6a2c9e4b718
Create Date: 2026-11-02

After «СК-24» a worker's identity rests on a phone number and a live code, and
the code proves a screen, not a person. `worker_devices` is the person half:
one row per person per phone, trusted on first use or by somebody who can
vouch (`services/worker_devices.py`).

`worker_sessions.device_id` says which phone a session was opened from, because
forgetting a device has to end its sessions and the 2 h belt on the contacts
and the PIN has to know where a session came from.

**Nothing to repair and no backfill** (invariant 10): the table is new, the
column arrives empty, and no phone holds the cookie yet -- the first login
after the deploy is every person's first use.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3d7e1a95b26"
down_revision: str | None = "f6a2c9e4b718"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "worker_devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=80), nullable=False),
        sa.Column("place", sa.String(length=200), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("trusted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trusted_by", sa.String(length=24), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=120), nullable=True),
        sa.CheckConstraint(
            "(trusted_at IS NULL) = (trusted_by IS NULL)",
            name="ck_worker_devices_trusted_pair",
        ),
        sa.CheckConstraint(
            "trusted_by IS NULL OR trusted_by ~ '^(first|telegram|device|chief:[0-9]+)$'",
            name="ck_worker_devices_trusted_by",
        ),
        sa.CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name="ck_worker_devices_revoked_pair",
        ),
    )
    op.create_index("ix_worker_devices_id", "worker_devices", ["id"])
    op.create_index(
        "uq_worker_devices_token_hash",
        "worker_devices",
        ["token_hash"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "uq_worker_devices_one_first",
        "worker_devices",
        ["worker_id"],
        unique=True,
        postgresql_where=sa.text("trusted_by = 'first' AND revoked_at IS NULL"),
    )
    op.create_index("ix_worker_devices_worker_id", "worker_devices", ["worker_id", "revoked_at"])
    op.create_index(
        "ix_worker_devices_pending",
        "worker_devices",
        ["last_seen_at"],
        postgresql_where=sa.text("trusted_at IS NULL AND revoked_at IS NULL"),
    )

    op.add_column(
        "worker_sessions",
        sa.Column(
            "device_id",
            sa.Integer(),
            sa.ForeignKey("worker_devices.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_worker_sessions_device_id",
        "worker_sessions",
        ["device_id"],
        postgresql_where=sa.text("device_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_worker_sessions_device_id", table_name="worker_sessions")
    op.drop_column("worker_sessions", "device_id")
    op.drop_table("worker_devices")
