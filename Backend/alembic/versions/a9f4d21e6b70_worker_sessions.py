"""Signed-in devices become rows, so one of them can be signed out

Revision ID: a9f4d21e6b70
Revises: e5b2c8a41f36
Create Date: 2026-08-26

The only revocation this system had was `workers.token_version`: bump it and
every cookie the person holds dies at once, on the tablet, on the phone and in
the panel. That is right for a demotion and useless for the thing the owner
asked for on 26.08.2026: a list of «устройства на которых человек заходил»,
and the ability to end one of them.

Nothing to repair: the table is new and every column is either NOT NULL with a
server default or nullable on purpose. What this migration mostly is, is a
promise about the cookies that already exist.

**Deploy day signs nobody out.** Every cookie in the plant right now was minted
without a `sid` claim, and there is no row here for any of them. `verify_token`
returns `sid=None` for those and `get_current_user` governs them by
`token_version` exactly as before. They simply do not appear in anybody's
device list — there is nothing honest to say about a device nobody recorded —
and they age out on their own: twelve hours for a worker, a week for a manager.
By this time next week the table describes the whole plant.

The reverse leg drops the table. That loses the record of which devices were
signed in, which is a real loss and is why it is spelled out here: downgrading
past this revision does not sign anyone out (their cookies are governed by
`token_version`, which is untouched), but the list starts empty again.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a9f4d21e6b70"
down_revision: str | None = "e5b2c8a41f36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "worker_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("worker_id", sa.Integer(), nullable=False),
        sa.Column("jti", sa.String(length=32), nullable=False),
        sa.Column("device_label", sa.String(length=80), nullable=False),
        sa.Column("user_agent", sa.String(length=400), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=120), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        # CASCADE, unlike every other FK to workers in this schema. A session
        # is not a fact about the plant's history the way a shift or a print
        # is -- it is a live credential, and a deleted person's credentials
        # have no reason to outlive them.
        sa.ForeignKeyConstraint(
            ["worker_id"], ["workers.id"], name="fk_worker_sessions_worker_id", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("jti", name="uq_worker_sessions_jti"),
    )
    op.create_index("ix_worker_sessions_id", "worker_sessions", ["id"])
    # The two reads there are: «this person's devices, newest first» and «the
    # row this cookie names», the second of which runs on every authenticated
    # request and must not be a scan.
    op.create_index(
        "ix_worker_sessions_worker_id", "worker_sessions", ["worker_id", "last_seen_at"]
    )
    op.create_index("ix_worker_sessions_jti", "worker_sessions", ["jti"])


def downgrade() -> None:
    op.drop_index("ix_worker_sessions_jti", table_name="worker_sessions")
    op.drop_index("ix_worker_sessions_worker_id", table_name="worker_sessions")
    op.drop_index("ix_worker_sessions_id", table_name="worker_sessions")
    op.drop_table("worker_sessions")
