"""«Скинути баланс з дати…»: the norm balance resets as dated rows («КЯ-12»)

Revision ID: f3a9c6e2d814
Revises: e2b7c4f9a531
Create Date: 2026-10-30

The owner, 29.10.2026:
«нужно будет добавить возможность убрать, очистить, сбросить баланс».
The norm balance («КЯ-5») is Σ (day percent − 100) over the
unpaid counted days; until now only a payout closed it.

  * **`norm_balance_resets`** -- one row per reset: the person
    (`fk_norm_balance_resets_worker`, SET NULL, as `paid_days.worker_id`),
    `reset_from` (the first day that counts again), the reason
    (`ck_norm_balance_resets_reason`, at least three characters after trimming),
    who did it (`fk_norm_balance_resets_by`, SET NULL, with `by_name` frozen) and
    when (`at`, TIMESTAMPTZ). `reset_from` is tomorrow in Kyiv at the latest
    (`ck_norm_balance_resets_from`). Indexed by person, then time: every read
    takes each person's latest row.

A reset is never edited and never deleted: a wrong one is undone by a newer
reset with an earlier date.

**No repair.** The table is new; nothing existing can violate it.

**The downgrade** counts the resets it forgets, then drops the table; the
balances read as they did before «КЯ-12».

Every value is spelled out rather than imported from `core.*`; no SQL here is
built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3a9c6e2d814"
down_revision: str | None = "e2b7c4f9a531"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "norm_balance_resets"
INDEX = "ix_norm_balance_resets_worker_at"
REASON_CHECK = "char_length(btrim(reason)) >= 3"
FROM_CHECK = "reset_from <= (timezone('Europe/Kyiv', at))::date + 1"
COUNT_RESETS = f"SELECT count(*) FROM {TABLE}"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_norm_balance_resets_worker", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reset_from", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column(
            "by_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_norm_balance_resets_by", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("by_name", sa.String(120), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(REASON_CHECK, name="ck_norm_balance_resets_reason"),
        sa.CheckConstraint(FROM_CHECK, name="ck_norm_balance_resets_from"),
    )
    op.create_index(INDEX, TABLE, ["worker_id", "at"])
    print("[МІГРАЦІЯ] Таблицю скидань балансу норми створено; рядків: 0")


def downgrade() -> None:
    conn = op.get_bind()
    resets = int(conn.execute(sa.text(COUNT_RESETS)).scalar_one())
    print(f"[МІГРАЦІЯ] Буде втрачено скидань балансу норми: {resets}")
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_table(TABLE)
