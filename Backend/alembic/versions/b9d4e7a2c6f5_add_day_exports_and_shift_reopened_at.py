"""add day_exports and shifts.reopened_at

Revision ID: b9d4e7a2c6f5
Revises: a7e2c9f4d6b1
Create Date: 2026-08-18 10:00:00.000000

An exported day used to be final: every write path refused it and even
reopen_shift refused, so a mistake noticed after 17:40 could only be fixed by
hand in the database. Corrections now go through the application instead --
unlock the day, fix it, ship a NEW file to Drive next to the old one.

Two things make that possible. `shifts.reopened_at` marks a shift that came
back out of `exported`, so the hourly catch-up leaves the date alone until
somebody asks for the re-export. `day_exports` records what has already been
shipped for a date, which is where the next revision number comes from.

The backfill matters more than the table: without a revision 1 for every
already-exported date, the first correction of 17.08.2026 would call itself
revision 1, generate the very same file name and drop a duplicate on Drive.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b9d4e7a2c6f5"
down_revision: str | None = "a7e2c9f4d6b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS: the production schema has drifted from the migration
    # history before, and a nullable column needs no backfill to be correct.
    op.execute("ALTER TABLE shifts ADD COLUMN IF NOT EXISTS reopened_at TIMESTAMPTZ")

    op.create_table(
        "day_exports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("file_name", sa.String(), nullable=True),
        sa.Column("drive_link", sa.String(), nullable=True),
        sa.Column("drive_file_id", sa.String(), nullable=True),
        sa.Column("worklog_file_name", sa.String(), nullable=True),
        sa.Column("worklog_link", sa.String(), nullable=True),
        sa.Column("worklog_file_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_day_exports_id", "day_exports", ["id"])
    op.create_index("ix_day_exports_work_date", "day_exports", ["work_date"])

    # Repair before constrain (invariant 10). The rows below are invented by
    # this migration and cannot collide, but the constraints go on after them
    # regardless -- the order is the point, not this table's luck.
    #
    # Only the global report's name is reconstructed: it is a pure function of
    # the date and the export produces it unconditionally. The worklog file
    # exists only on dates that had output, and the links and file ids went out
    # in a Telegram message and were kept nowhere -- there is nothing to
    # recover them from. A revision 1 with no file id simply skips the
    # "mark the previous file superseded" step.
    #
    # created_at is the date's 17:40 Kyiv slot rather than now(): these exports
    # happened on their own day, and stamping them with the deploy time would
    # make the history in the director panel read as if every past report had
    # been shipped this morning.
    op.execute(
        """
        INSERT INTO day_exports (work_date, revision, file_name, created_at)
        SELECT DISTINCT s.date,
               1,
               'Глобальний_Звіт_' || to_char(s.date, 'YYYY-MM-DD') || '.xlsx',
               (s.date + TIME '17:40') AT TIME ZONE 'Europe/Kyiv'
        FROM shifts s
        WHERE s.status = 'exported'
        """
    )

    op.create_unique_constraint(
        "uq_day_exports_date_revision", "day_exports", ["work_date", "revision"]
    )
    op.create_check_constraint("ck_day_exports_revision_positive", "day_exports", "revision >= 1")


def downgrade() -> None:
    op.drop_table("day_exports")
    op.drop_column("shifts", "reopened_at")
