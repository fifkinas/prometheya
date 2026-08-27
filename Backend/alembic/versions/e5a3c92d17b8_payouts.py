"""payouts and paid_days: which working days have been settled

Revision ID: e5a3c92d17b8
Revises: c4d8b1f7a293
Create Date: 2026-08-27

The plant pays in cash and remembers in a notebook, so «за які дні вже заплатили»
had no answer two people agreed on (owner, 27.08.2026). The hours were never
missing — `attendances` has held them all along, and the post held on each day
too — so nothing is backfilled here and nothing is computed: the two
tables record the FACT of payment, and every day worked before this migration
starts life unpaid, which is the honest state rather than a guess.

`uq_paid_days_worker_date` is the whole feature in one line. A day is paid once;
two people pressing «Оплатити зараз» on the same person race into it and the
loser is told which day, by name.
"""

import sqlalchemy as sa

from alembic import op

revision = "e5a3c92d17b8"
down_revision = "c4d8b1f7a293"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = set(inspector.get_table_names())

    # IF NOT EXISTS all the way down, and re-entrant: a migration that half-ran
    # against a database somebody had already been repairing by hand has to be
    # able to run again (invariant 10, docs/database.md).
    if "payouts" not in tables:
        op.create_table(
            "payouts",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "worker_id",
                sa.Integer(),
                sa.ForeignKey("workers.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("worker_name", sa.String(120), nullable=False),
            sa.Column(
                "paid_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "paid_by_id",
                sa.Integer(),
                sa.ForeignKey("workers.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("paid_by_name", sa.String(120), nullable=True),
            sa.Column("rate_high", sa.Numeric(10, 2), nullable=False),
            sa.Column("rate_low", sa.Numeric(10, 2), nullable=False),
            sa.Column("total_amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("comment", sa.String(500), nullable=True),
            sa.CheckConstraint("total_amount >= 0", name="ck_payouts_total"),
            sa.CheckConstraint("rate_high > 0 AND rate_low > 0", name="ck_payouts_rates"),
        )
        op.create_index("ix_payouts_id", "payouts", ["id"])
        op.create_index("ix_payouts_paid_at", "payouts", ["paid_at"])
        op.create_index("ix_payouts_worker_paid", "payouts", ["worker_id", "paid_at"])

    if "paid_days" not in tables:
        op.create_table(
            "paid_days",
            sa.Column("id", sa.Integer(), primary_key=True),
            # CASCADE, unlike every other FK in this schema: a paid day without
            # its payout would make a day look settled with no receipt behind it.
            sa.Column(
                "payout_id",
                sa.Integer(),
                sa.ForeignKey("payouts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "worker_id",
                sa.Integer(),
                sa.ForeignKey("workers.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("work_date", sa.Date(), nullable=False),
            sa.Column("hours", sa.Numeric(5, 2), nullable=False),
            sa.Column("spec_code", sa.String(), nullable=False, server_default=""),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.UniqueConstraint("worker_id", "work_date", name="uq_paid_days_worker_date"),
            sa.CheckConstraint("hours > 0", name="ck_paid_days_hours"),
            sa.CheckConstraint("amount >= 0", name="ck_paid_days_amount"),
        )
        op.create_index("ix_paid_days_id", "paid_days", ["id"])
        # How the calendar reads it: one person, one month.
        op.create_index("ix_paid_days_worker_date", "paid_days", ["worker_id", "work_date"])
        # How the panel grid reads it: every payment in a month, all people.
        op.create_index("ix_paid_days_date", "paid_days", ["work_date"])
        op.create_index("ix_paid_days_payout", "paid_days", ["payout_id"])

    print("[МІГРАЦІЯ] Таблиці оплат готові: payouts, paid_days")


def downgrade() -> None:
    # paid_days first: it holds the FK into payouts.
    op.drop_table("paid_days")
    op.drop_table("payouts")
