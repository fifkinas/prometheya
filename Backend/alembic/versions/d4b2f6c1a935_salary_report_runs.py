"""The payroll workbook records what it was priced with

Revision ID: d4b2f6c1a935
Revises: c3a8f1e7d420
Create Date: 2026-08-26

Three numbers decide every figure in «Зарплата», and none of them was written
down anywhere (audit 26.08.2026, H-2):

* the high hourly rate and the low one, typed into a modal — and persisted in
  the *browser*, so two directors on two machines had two different pairs;
* the set of posts flagged «Висока ставка» in the dictionary at that moment,
  read live at generation time.

So flipping the flag on a post today silently changed what last month's payroll
would print, and two copies of the same period could differ with nothing on
either sheet to say why. This table is the record: one row per generated
workbook, holding the period, the two rates, the high-rate set as it stood, who
pressed the button, and the totals that came out.

It does not store the sheet. Re-running a period with the same three inputs
reproduces it from `attendances`, which is where the hours have always lived.

The reverse leg drops the table, which loses the archive of runs. Nothing else
depends on it: the workbook is generated the same way with or without this row
being written.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4b2f6c1a935"
down_revision: str | None = "c3a8f1e7d420"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "salary_report_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column(
            "generated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("generated_by_id", sa.Integer(), nullable=True),
        sa.Column("generated_by_name", sa.String(length=120), nullable=True),
        sa.Column("rate_high", sa.Numeric(10, 2), nullable=False),
        sa.Column("rate_low", sa.Numeric(10, 2), nullable=False),
        sa.Column("high_rate_codes", sa.String(), server_default="", nullable=False),
        sa.Column("row_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_hours", sa.Numeric(10, 2), nullable=False),
        sa.Column("total_salary", sa.Numeric(12, 2), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        # SET NULL like every other historical FK to workers here: the run
        # happened whether or not the person who ran it is still employed, and
        # `generated_by_name` is what keeps the answer readable afterwards.
        sa.ForeignKeyConstraint(
            ["generated_by_id"],
            ["workers.id"],
            name="fk_salary_report_runs_generated_by_id",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_salary_report_runs_id", "salary_report_runs", ["id"])
    # The one read there is: «the last N runs, newest first».
    op.create_index("ix_salary_report_runs_generated_at", "salary_report_runs", ["generated_at"])


def downgrade() -> None:
    op.drop_index("ix_salary_report_runs_generated_at", table_name="salary_report_runs")
    op.drop_index("ix_salary_report_runs_id", table_name="salary_report_runs")
    op.drop_table("salary_report_runs")
