"""A single-row correction is a kind of history too

Revision ID: b6d3f8c04e17
Revises: a3f6b2e70c94
Create Date: 2026-08-22

«Історія змін явки» in the dossier is keyed by worker and reads
attendance_history alone. Three of the four things management can do to a day
wrote there — the day-wide override, the per-person reset, the whole-day reset.
The fourth, rewriting ONE foreman's mark, wrote only attendance_audit, which is
keyed by attendance_id, dies with the row it describes, and is rendered
nowhere. So the most ordinary correction of all was invisible on the exact
screen a director opens to ask who changed this person's day.

The service now writes the row; this widens the CHECK so the database will
accept it. `action` is a closed vocabulary on purpose (the dossier renders by
it), so «override» has to be added here rather than assumed.

Repair before constraint, as always. Widening a CHECK cannot invalidate a row
that already satisfies the narrower one, so on any plant that has been running
this build the repair finds nothing. It is here for the plant where somebody
dropped the constraint to get an INSERT through: without it the ADD CONSTRAINT
below fails and takes the whole deploy with it, which is exactly the failure
mode invariant 10 exists to prevent. Unknown values become «override» — the
narrowest claim in the vocabulary, «хтось переписав відмітку», rather than
«override_all», which would assert an edit across every foreman's shift that
may never have happened.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b6d3f8c04e17"
down_revision: str | None = "a3f6b2e70c94"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "ck_attendance_history_action"
ACTIONS = ("override", "override_all", "reset", "reset_day")
OLD_ACTIONS = ("override_all", "reset", "reset_day")


def _reapply(allowed: tuple[str, ...]) -> None:
    values = ", ".join(f"'{action}'" for action in allowed)
    op.execute(f"ALTER TABLE attendance_history DROP CONSTRAINT IF EXISTS {CONSTRAINT}")
    op.execute(
        f"ALTER TABLE attendance_history ADD CONSTRAINT {CONSTRAINT} CHECK (action IN ({values}))"
    )


def upgrade() -> None:
    repaired = (
        op.get_bind()
        .execute(
            sa.text(
                "UPDATE attendance_history SET action = 'override' WHERE action NOT IN :allowed"
            ).bindparams(sa.bindparam("allowed", ACTIONS, expanding=True))
        )
        .rowcount
    )
    print(f"[МІГРАЦІЯ] Записів історії явки з невідомою дією: {repaired}")
    _reapply(ACTIONS)


def downgrade() -> None:
    # The rows written since the upgrade would fail the narrower CHECK, and a
    # downgrade that cannot complete is not a way back. They become the widest
    # thing the old vocabulary can say about them.
    op.execute("UPDATE attendance_history SET action = 'override_all' WHERE action = 'override'")
    _reapply(OLD_ACTIONS)
