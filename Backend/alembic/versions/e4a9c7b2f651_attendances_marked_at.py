"""When a person was marked, not when the statement was handed in

Revision ID: e4a9c7b2f651
Revises: d8b3f1c6a742
Create Date: 2026-08-20

The owner asked the HR calendar to say who marked each person **and when**
(19.08.2026). «Who» the board already knew. «When» it did not: `attendances`
had no time column at all, so the board answered with `shifts.submitted_at` —
the moment a whole statement was handed in. That is one value shared by every
row in it, and NULL while the shift is still a draft. It is a fact about the
shift, not about the person.

`marked_at` is nullable and stays nullable. The backfill takes the best thing
the shift can honestly say — its submission time, or its last autosave for a
draft — and leaves the rest NULL. A shift that has neither has nothing to tell
us, and a stamp invented for it would read on screen as a precise fact.

**Order matters in the two ALTERs below.** Since PostgreSQL 11, ADD COLUMN with
a DEFAULT fills every existing row with it — which here would stamp the plant's
entire attendance history with the moment of the deploy. So the column is added
bare, backfilled, and only then given the default that covers future inserts.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4a9c7b2f651"
down_revision: str | None = "d8b3f1c6a742"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()

    # Bare, on purpose — see the note in the docstring about ADD COLUMN with a
    # DEFAULT rewriting history.
    op.execute("ALTER TABLE attendances ADD COLUMN IF NOT EXISTS marked_at TIMESTAMPTZ")

    filled = bind.execute(
        sa.text(
            "UPDATE attendances a "
            "SET marked_at = COALESCE(s.submitted_at, s.last_activity_at) "
            "FROM shifts s "
            "WHERE s.id = a.shift_id "
            "  AND a.marked_at IS NULL "
            "  AND COALESCE(s.submitted_at, s.last_activity_at) IS NOT NULL"
        )
    ).rowcount

    unknown = bind.execute(
        sa.text("SELECT count(*) FROM attendances WHERE marked_at IS NULL")
    ).scalar_one()

    # Only now, so it applies to rows written from here on and to nothing that
    # already existed.
    op.execute("ALTER TABLE attendances ALTER COLUMN marked_at SET DEFAULT now()")

    print(f"[МІГРАЦІЯ] attendances.marked_at: відновлено зі зміни — {filled}")
    print(f"[МІГРАЦІЯ] attendances.marked_at: час невідомий, залишено порожнім — {unknown}")


def downgrade() -> None:
    op.execute("ALTER TABLE attendances DROP COLUMN IF EXISTS marked_at")
