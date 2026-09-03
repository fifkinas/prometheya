"""worker_journal — the dossier's per-person «Журнал»

Revision ID: b5d8e2c1a794
Revises: a6e3d9c2b571
Create Date: 2026-09-03

The dossier's journal tab used to filter the plant-wide action journal by name
on the client: five hundred rows of everything, searched for a surname, with
«Іваненко» catching every line that mentioned any «Іваненко» anywhere in it.
This table is keyed by the person instead. Every write lands beside the
AdminActionLog line in the same transaction (`services/worker_journal.record`)
— a copy, never a move, because this table forgets at sixty days
(`purge_worker_journal`, the owner's retention rule of 03.09.2026) and the
plant-wide journal does not.

The same rule changes `attendance_history`'s contract — it now ages out on the
same clock — but that is a runtime decision (the purge job), not a schema one:
no DDL here touches it. The decision is recorded on its model and in
docs/database.md.

A brand-new table needs no repair step — there is no existing data to
contradict its constraints, and since prestart.sh replaced create_all() no
running plant can have grown this table by other means.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b5d8e2c1a794"
down_revision: str | None = "a6e3d9c2b571"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "worker_journal",
        sa.Column("id", sa.Integer(), primary_key=True),
        # SET NULL, like attendance_history beside it: deleting the card must
        # not erase the record of what management did — the sixty-day purge is
        # the only eraser this table has.
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        # Denormalized: the entry must keep naming its actor after the
        # account is gone.
        sa.Column("actor_name", sa.String(), nullable=False),
        # English code (the program's global rule: enum-like values in the
        # database are English); the Ukrainian label is the frontend's.
        sa.Column("action_type", sa.String(length=20), nullable=False),
        # The finished Ukrainian sentence, composed at write time.
        sa.Column("details", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        # A closed vocabulary because the tab renders a Ukrainian label per
        # code; 'other' is the honest catch-all (invariant 9 — the rule lives
        # in the schema, and its Ukrainian sentence in CONSTRAINT_MESSAGES).
        sa.CheckConstraint(
            "action_type IN ('registration', 'post', 'rights', 'archive', "
            "'payout', 'profile', 'other')",
            name="ck_worker_journal_action",
        ),
    )
    op.create_index("ix_worker_journal_id", "worker_journal", ["id"])
    # The tab reads one worker's entries newest-first; the purge reads the
    # other end of the same index.
    op.create_index(
        "ix_worker_journal_worker_created",
        "worker_journal",
        ["worker_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("worker_journal")
