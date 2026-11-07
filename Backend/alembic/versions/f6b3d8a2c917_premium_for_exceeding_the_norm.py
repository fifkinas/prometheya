"""The premium for exceeding the norm: its settings and its receipts («ПР-1», «ПР-4», P-85)

Revision ID: f6b3d8a2c917
Revises: bb9d82922acd
Create Date: 2026-11-07

`payroll_settings` gains the two numbers of the premium: `premium_coefficient`
(1,30, CHECK 1.00..3.00) and `premium_from` (NULL = off). **The migration
leaves `premium_from` NULL**, so the deploy moves no money: the service
computes nothing payable until the owner sets «Премія діє з». The threshold
`piece_bonus_threshold` stays (relabelled «Премія від»); `piece_bonus_enabled`,
the retired piece bonus's switch that nothing read, is dropped («ПР-4»).

Two tables: `premium_payouts` — one premium handed over, with the period, the
exact Σ Δ rounded once, the coefficient and the percent frozen, and a void that
is a status with its reason; `premium_paid_days` — a line per settled day with
its percent, hours, rate and Δ, `void` mirrored from the receipt, and the
partial unique index `uq_premium_paid_days_worker_day_live` (a day is paid by
one live premium). Every key is named.

**Repair, then constrain** (invariant 10). A column added by hand before the
migration is adopted: a coefficient that is NULL takes 1,30 and one out of
range is clamped into 1.00..3.00, each counted; a `premium_from` somebody
typed is cleared and counted — a deploy may not switch money on. The
threshold, which now decides a premium, is clamped into 100..200 and counted
before its CHECK is created again under its own name (a hand-dropped CHECK is
the only way a value outside it can exist).

The downgrade forgets every premium receipt and says how many, drops the two
columns and gives `piece_bonus_enabled` back, false.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f6b3d8a2c917"
down_revision: str | None = "bb9d82922acd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETTINGS = "payroll_settings"
PAYOUTS = "premium_payouts"
DAYS = "premium_paid_days"

CK_COEFFICIENT = "ck_payroll_settings_premium_coefficient"
CK_THRESHOLD = "ck_payroll_settings_bonus_threshold"

COEFFICIENT_DEFAULT = "1.30"
COEFFICIENT_LOW = "1.00"
COEFFICIENT_HIGH = "3.00"
THRESHOLD_LOW = 100
THRESHOLD_HIGH = 200

FK_PAYOUT_WORKER = "fk_premium_payouts_worker"
FK_PAYOUT_PAID_BY = "fk_premium_payouts_paid_by"
FK_PAYOUT_VOIDED_BY = "fk_premium_payouts_voided_by"
CK_PAYOUT_DATES = "ck_premium_payouts_dates"
CK_PAYOUT_AMOUNT = "ck_premium_payouts_amount"
CK_PAYOUT_COEFFICIENT = "ck_premium_payouts_coefficient"
CK_PAYOUT_DAYS = "ck_premium_payouts_days"
CK_PAYOUT_VOID = "ck_premium_payouts_void"
IX_PAYOUT_WORKER_PAID = "ix_premium_payouts_worker_paid"
IX_PAYOUT_PAID_AT = "ix_premium_payouts_paid_at"

FK_DAY_PAYOUT = "fk_premium_paid_days_payout"
FK_DAY_WORKER = "fk_premium_paid_days_worker"
CK_DAY_HOURS = "ck_premium_paid_days_hours"
CK_DAY_RATE = "ck_premium_paid_days_rate"
UQ_DAY_LIVE = "uq_premium_paid_days_worker_day_live"
IX_DAY_PAYOUT = "ix_premium_paid_days_payout"


def _columns(bind) -> set[str]:
    return {
        row[0]
        for row in bind.execute(
            sa.text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :table"
            ),
            {"table": SETTINGS},
        )
    }


def upgrade() -> None:
    bind = op.get_bind()
    columns = _columns(bind)

    # The coefficient: adopted if somebody added it by hand, repaired, then
    # constrained.
    if "premium_coefficient" not in columns:
        op.add_column(
            SETTINGS,
            sa.Column(
                "premium_coefficient",
                sa.Numeric(4, 2),
                server_default=sa.text(COEFFICIENT_DEFAULT),
                nullable=False,
            ),
        )
        coefficient_filled = coefficient_clamped = 0
    else:
        op.execute(f"ALTER TABLE {SETTINGS} DROP CONSTRAINT IF EXISTS {CK_COEFFICIENT}")
        op.execute(f"ALTER TABLE {SETTINGS} ALTER COLUMN premium_coefficient TYPE NUMERIC(4, 2)")
        coefficient_filled = bind.execute(
            sa.text(
                f"UPDATE {SETTINGS} SET premium_coefficient = {COEFFICIENT_DEFAULT} "
                "WHERE premium_coefficient IS NULL"
            )
        ).rowcount
        coefficient_clamped = bind.execute(
            sa.text(
                f"UPDATE {SETTINGS} SET premium_coefficient = LEAST(GREATEST("
                f"premium_coefficient, {COEFFICIENT_LOW}), {COEFFICIENT_HIGH}) "
                f"WHERE premium_coefficient NOT BETWEEN {COEFFICIENT_LOW} AND {COEFFICIENT_HIGH}"
            )
        ).rowcount
        op.execute(
            f"ALTER TABLE {SETTINGS} ALTER COLUMN premium_coefficient "
            f"SET DEFAULT {COEFFICIENT_DEFAULT}"
        )
        op.execute(f"ALTER TABLE {SETTINGS} ALTER COLUMN premium_coefficient SET NOT NULL")
    op.create_check_constraint(
        CK_COEFFICIENT,
        SETTINGS,
        f"premium_coefficient BETWEEN {COEFFICIENT_LOW} AND {COEFFICIENT_HIGH}",
    )

    # The switch: NULL whatever was there. A deploy never turns money on.
    if "premium_from" not in columns:
        op.add_column(SETTINGS, sa.Column("premium_from", sa.Date(), nullable=True))
        switch_cleared = 0
    else:
        op.execute(f"ALTER TABLE {SETTINGS} ALTER COLUMN premium_from TYPE DATE")
        switch_cleared = bind.execute(
            sa.text(f"UPDATE {SETTINGS} SET premium_from = NULL WHERE premium_from IS NOT NULL")
        ).rowcount

    # The threshold now decides money: clamped into its range, then its CHECK
    # comes back under its own name.
    op.execute(f"ALTER TABLE {SETTINGS} DROP CONSTRAINT IF EXISTS {CK_THRESHOLD}")
    threshold_clamped = bind.execute(
        sa.text(
            f"UPDATE {SETTINGS} SET piece_bonus_threshold = LEAST(GREATEST("
            f"piece_bonus_threshold, {THRESHOLD_LOW}), {THRESHOLD_HIGH}) "
            f"WHERE piece_bonus_threshold NOT BETWEEN {THRESHOLD_LOW} AND {THRESHOLD_HIGH}"
        )
    ).rowcount
    op.create_check_constraint(
        CK_THRESHOLD,
        SETTINGS,
        f"piece_bonus_threshold BETWEEN {THRESHOLD_LOW} AND {THRESHOLD_HIGH}",
    )

    # «ПР-4»: the retired piece bonus's switch, read by nothing.
    switch_was_on = 0
    if "piece_bonus_enabled" in columns:
        switch_was_on = bind.execute(
            sa.text(f"SELECT count(*) FROM {SETTINGS} WHERE piece_bonus_enabled")
        ).scalar_one()
        op.drop_column(SETTINGS, "piece_bonus_enabled")

    op.create_table(
        PAYOUTS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name=FK_PAYOUT_WORKER, ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("date_from", sa.Date(), nullable=False),
        sa.Column("date_to", sa.Date(), nullable=False),
        sa.Column("base_amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("coefficient", sa.Numeric(4, 2), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("percent", sa.Numeric(6, 1), nullable=False),
        sa.Column("days_count", sa.Integer(), nullable=False),
        sa.Column(
            "paid_by_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name=FK_PAYOUT_PAID_BY, ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "paid_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "voided_by_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name=FK_PAYOUT_VOIDED_BY, ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("void_reason", sa.String(length=200), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.CheckConstraint("date_to >= date_from", name=CK_PAYOUT_DATES),
        sa.CheckConstraint("amount >= 0", name=CK_PAYOUT_AMOUNT),
        sa.CheckConstraint(
            f"coefficient BETWEEN {COEFFICIENT_LOW} AND {COEFFICIENT_HIGH}",
            name=CK_PAYOUT_COEFFICIENT,
        ),
        sa.CheckConstraint("days_count > 0", name=CK_PAYOUT_DAYS),
        sa.CheckConstraint(
            "(voided_at IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND void_reason IS NOT NULL "
            "AND char_length(btrim(void_reason)) >= 3)",
            name=CK_PAYOUT_VOID,
        ),
    )
    op.create_index(IX_PAYOUT_WORKER_PAID, PAYOUTS, ["worker_id", "paid_at"])
    op.create_index(IX_PAYOUT_PAID_AT, PAYOUTS, ["paid_at"])

    op.create_table(
        DAYS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "payout_id",
            sa.Integer(),
            sa.ForeignKey(f"{PAYOUTS}.id", name=FK_DAY_PAYOUT, ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name=FK_DAY_WORKER, ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("percent", sa.Numeric(6, 1), nullable=True),
        sa.Column("hours", sa.Numeric(6, 2), nullable=False),
        sa.Column("rate_amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("delta_amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("void", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint("hours >= 0", name=CK_DAY_HOURS),
        sa.CheckConstraint("rate_amount > 0", name=CK_DAY_RATE),
    )
    op.create_index(
        UQ_DAY_LIVE,
        DAYS,
        ["worker_id", "day"],
        unique=True,
        postgresql_where=sa.text("NOT void"),
    )
    op.create_index(IX_DAY_PAYOUT, DAYS, ["payout_id"])
    print(
        "[МІГРАЦІЯ] Премія за перевиконання норми: коефіцієнт 1,30, «Премія діє з» не задано; "
        f"коефіцієнтів заповнено {coefficient_filled}, виправлено {coefficient_clamped}; "
        f"дат премії скинуто {switch_cleared}; порогів виправлено {threshold_clamped}; "
        f"вимикач штучної премії прибрано (було ввімкнено {switch_was_on}); "
        "таблиці квитанцій створено"
    )


def downgrade() -> None:
    bind = op.get_bind()
    payouts = bind.execute(sa.text(f"SELECT count(*) FROM {PAYOUTS}")).scalar_one()
    days = bind.execute(sa.text(f"SELECT count(*) FROM {DAYS}")).scalar_one()
    op.drop_index(IX_DAY_PAYOUT, table_name=DAYS)
    op.drop_index(UQ_DAY_LIVE, table_name=DAYS)
    op.drop_table(DAYS)
    op.drop_index(IX_PAYOUT_PAID_AT, table_name=PAYOUTS)
    op.drop_index(IX_PAYOUT_WORKER_PAID, table_name=PAYOUTS)
    op.drop_table(PAYOUTS)
    op.drop_constraint(CK_COEFFICIENT, SETTINGS, type_="check")
    op.drop_column(SETTINGS, "premium_from")
    op.drop_column(SETTINGS, "premium_coefficient")
    op.add_column(
        SETTINGS,
        sa.Column(
            "piece_bonus_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    print(
        f"[МІГРАЦІЯ] Премія за перевиконання норми: забуто квитанцій {payouts}, днів {days}; "
        "коефіцієнт і дату премії прибрано; вимикач штучної премії повернуто вимкненим"
    )
