"""The stealth reason stops being mandatory

Revision ID: a4e7c2b9f513
Revises: d2f9a4c1e7b6
Create Date: 2026-08-19

`ck_workers_stealth_reason` (added in c4e8b7d3f2a6) refused any row where
is_hidden or is_hidden_from_status was on and stealth_reason was NULL. The
owner's decision in batch 13: «причина в стелсе НЕ ДОЛЖНА БЫТЬ ОБЯЗАТЕЛЬНОЙ».

Hiding somebody is usually urgent, and the paperwork was buying nothing the
system did not already have: AdminActionLog records who hid whom and when,
and stealth_set_by_id / stealth_set_at put the same two facts on the card.
A required field only ever bought a second attempt with a word typed into it.

The column stays `String(300)` and stays nullable — this is a rule leaving the
schema, not a shape changing. NULL already reads as «причину не вказано»
everywhere, because that is what a stealth set before c4e8b7d3f2a6 looks like.

The downgrade is the half that needs care. Re-adding the constraint on a
database where the rule has been off for a while would fail on the rows the
rule was dropped for, and the failure would come from CREATE CONSTRAINT — long
after the decision that caused it, and unable to explain itself. So it repairs
first, with the same wording c4e8b7d3f2a6 used for the same situation, and
that placeholder is the honest one: the reason genuinely was never recorded.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4e7c2b9f513"
down_revision: str | None = "d2f9a4c1e7b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Word for word from c4e8b7d3f2a6: on a database that has gone up and down
# again, the same absence must not read as two different decisions.
LEGACY_REASON = "Причину не вказано (до впровадження журналу стелсу)"


def upgrade() -> None:
    # IF EXISTS, not a bare DROP: a database restored from a dump taken before
    # c4e8b7d3f2a6, or one an earlier attempt already got this far on, must not
    # stop the backend from starting over a constraint that is already gone.
    op.execute("ALTER TABLE workers DROP CONSTRAINT IF EXISTS ck_workers_stealth_reason")


def downgrade() -> None:
    # Repair, then constrain (invariant 10) -- and here the repair is not
    # theoretical: everybody hidden while the rule was off is a row that fails.
    op.execute(
        sa.text(
            "UPDATE workers SET stealth_reason = :reason "
            "WHERE (is_hidden IS TRUE OR is_hidden_from_status IS TRUE) "
            "AND stealth_reason IS NULL"
        ).bindparams(reason=LEGACY_REASON)
    )
    # show_in_status_when_hidden is deliberately not part of the condition: on
    # its own it means nothing, it only ever modifies is_hidden, which is here.
    op.create_check_constraint(
        "ck_workers_stealth_reason",
        "workers",
        "(is_hidden IS NOT TRUE AND is_hidden_from_status IS NOT TRUE) "
        "OR stealth_reason IS NOT NULL",
    )
