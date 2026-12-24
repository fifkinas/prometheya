"""The person a line of the action journal is about («Ж-15c»)

Revision ID: c3e8a5d1f794
Revises: b9d5f3a1c7e2
Create Date: 2026-12-24

A reader below the stealth gate gets no line of the plant-wide journal about a
hidden person. The journal kept only words, so the one way to know whom a line
is about was to look for the name in them. One column:

  * **`admin_action_logs.subject_worker_id`** -- the person the line is about,
    NULL where it is about nobody or about several
    (`fk_admin_action_logs_subject_worker`, ON DELETE SET NULL: the line outlives the
    card). New lines carry it; the rule is `core/stealth.py`.

**No backfill and no repair.** The column is new and arrives NULL. A line
written before it is recognised by the full name in its words, in the query;
guessing an id out of text here would write a guess into a record that nothing
corrects. **No index**: the journal is read newest first on
`ix_admin_action_logs_timestamp`, and the column only takes lines out of that
walk.

**The downgrade** counts the lines that forget their person and drops the
column. The words stay whole.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c3e8a5d1f794"
down_revision: str | Sequence[str] | None = "b9d5f3a1c7e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOURNAL = "admin_action_logs"
SUBJECT = "subject_worker_id"


def upgrade() -> None:
    op.add_column(
        JOURNAL,
        sa.Column(
            SUBJECT,
            sa.Integer(),
            sa.ForeignKey(
                "workers.id", name="fk_admin_action_logs_subject_worker", ondelete="SET NULL"
            ),
            nullable=True,
        ),
    )
    lines = op.get_bind().execute(sa.text("SELECT count(*) FROM admin_action_logs")).scalar_one()
    print(f"[МІГРАЦІЯ] {JOURNAL}.{SUBJECT} додано; давніх записів без особи: {lines}")


def downgrade() -> None:
    named = (
        op.get_bind()
        .execute(
            sa.text("SELECT count(*) FROM admin_action_logs WHERE subject_worker_id IS NOT NULL")
        )
        .scalar_one()
    )
    print(f"[МІГРАЦІЯ] Записів журналу, що забудуть, про кого вони: {named}")
    op.drop_column(JOURNAL, SUBJECT)
