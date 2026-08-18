"""add workers stealth metadata: rating flag, deadline, reason and author

Revision ID: c4e8b7d3f2a6
Revises: b9d4e7a2c6f5
Create Date: 2026-08-18 13:00:00.000000

Stealth was three booleans and nothing else: no record of why a person was
hidden, who hid them, or when the hiding was supposed to end. In a plant where
a hidden worker disappears from every roster, timesheet and broadcast, that is
a change nobody can review afterwards -- the only evidence is a name that
stopped appearing.

Four of the five columns fix exactly that (`stealth_until`, `stealth_reason`,
`stealth_set_by_id`, `stealth_set_at`). The fifth, `is_hidden_from_rating`, is
a different axis the owner asked for in batch 10: keep somebody off the
shop-floor TV board while they stay perfectly visible everywhere else.

The repair is the interesting half. `ck_workers_stealth_reason` demands a
reason from every hidden row, and the rows already hidden in production have
none and never will -- nobody wrote down the reason because there was nowhere
to write it. They are backfilled with a truthful placeholder first, then the
constraint goes on (invariant 10).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4e8b7d3f2a6"
down_revision: str | None = "b9d4e7a2c6f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# What a stealth set before this migration gets as its reason. Ukrainian: it is
# shown on the worker card in «Стелс-відділ», where a director reads it.
LEGACY_REASON = "Причину не вказано — стелс увімкнено до впровадження обліку причин"


def upgrade() -> None:
    # IF NOT EXISTS throughout: the production schema has drifted from the
    # migration history before, and every one of these adds is idempotent.
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS is_hidden_from_rating BOOLEAN")
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS stealth_until DATE")
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS stealth_reason VARCHAR(300)")
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS stealth_set_by_id INTEGER")
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS stealth_set_at TIMESTAMPTZ")

    # Backfill before NOT NULL, and false is the truthful value: nobody was ever
    # kept off the TV board, because until now there was no way to ask for it.
    op.execute(
        "UPDATE workers SET is_hidden_from_rating = false WHERE is_hidden_from_rating IS NULL"
    )
    op.alter_column(
        "workers",
        "is_hidden_from_rating",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("false"),
        nullable=False,
    )

    # --- Repair, then constrain (invariant 10) -------------------------------

    # 1. Everyone already hidden needs a reason, or ck_workers_stealth_reason
    #    below refuses to be created and the backend will not start. The text
    #    says what is true -- the reason was never recorded -- rather than
    #    inventing one that reads like a decision somebody made.
    op.execute(
        sa.text(
            "UPDATE workers SET stealth_reason = :reason "
            "WHERE (is_hidden IS TRUE OR is_hidden_from_status IS TRUE) "
            "AND stealth_reason IS NULL"
        ).bindparams(reason=LEGACY_REASON)
    )

    # 2. An author pointing at a worker who no longer exists would fail the FK.
    #    This column is new, so on a clean history every value is NULL -- but a
    #    database this migration has already partly touched, or one restored
    #    from a hand-edited dump, is exactly the case invariant 10 exists for.
    op.execute(
        "UPDATE workers SET stealth_set_by_id = NULL "
        "WHERE stealth_set_by_id IS NOT NULL "
        "AND stealth_set_by_id NOT IN (SELECT id FROM workers)"
    )

    op.create_foreign_key(
        "fk_workers_stealth_set_by_id",
        "workers",
        "workers",
        ["stealth_set_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # show_in_status_when_hidden is deliberately not part of the condition: on
    # its own it means nothing, it only ever modifies is_hidden, which is here.
    op.create_check_constraint(
        "ck_workers_stealth_reason",
        "workers",
        "(is_hidden IS NOT TRUE AND is_hidden_from_status IS NOT TRUE) "
        "OR stealth_reason IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_workers_stealth_reason", "workers", type_="check")
    op.drop_constraint("fk_workers_stealth_set_by_id", "workers", type_="foreignkey")
    op.drop_column("workers", "stealth_set_at")
    op.drop_column("workers", "stealth_set_by_id")
    op.drop_column("workers", "stealth_reason")
    op.drop_column("workers", "stealth_until")
    op.drop_column("workers", "is_hidden_from_rating")
