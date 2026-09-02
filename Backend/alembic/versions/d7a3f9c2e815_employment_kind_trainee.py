"""«Стажер» as a third employment kind

Revision ID: d7a3f9c2e815
Revises: b8e2d4a7c951
Create Date: 2026-08-29

Asked for by the owner on 29.08.2026: the office carries new hires as
«стажер» on paper before deciding between «офіційно» and «неофіційно», and
the HR panel should remind them to re-file once the trial days are worked.
The reminder is computed, not stored (services/admin_incomplete.py); this
migration only widens the vocabulary the column accepts.

This is the PAPER status, deliberately independent of the trainee posts
(`specializations.is_trainee`): the post decides what the person does on the
floor and what they graduate into, the paper status records how the office
carries them meanwhile. The two routinely disagree — somebody can solder
unsupervised and still be a paper trainee for a week — so nothing here links
them.

The CHECK is dropped and re-created rather than altered, per a3d7f1c9e582:
re-creating is the only way to be sure the rule in the database is the rule
written here, not something narrower or wider somebody typed by hand. The
repair step is kept for the same reason it existed there — the constraint
this migration re-creates must survive a database whose rows drifted while
the constraint was hand-dropped — even though a database that HAS the old
CHECK cannot hold a value the new, wider one refuses.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d7a3f9c2e815"
down_revision: str | None = "b8e2d4a7c951"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_NAME = "ck_workers_employment_kind"


def upgrade() -> None:
    bind = op.get_bind()

    # --- repair, then constrain (invariant 10) -------------------------------
    # Anything outside the new vocabulary becomes NULL: an unreadable value is
    # «не вказано» said badly, and «До заповнення» is where it gets said
    # properly. On a healthy database the old, narrower CHECK makes this a
    # no-op; it is here for the database where that CHECK was dropped by hand.
    repaired = bind.execute(
        sa.text(
            "UPDATE workers SET employment_kind = NULL "
            "WHERE employment_kind IS NOT NULL "
            "AND employment_kind NOT IN ('official', 'unofficial', 'trainee')"
        )
    ).rowcount
    if repaired:
        print(f"[МІГРАЦІЯ] Незрозумілих значень оформлення очищено: {repaired}")

    op.execute(f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {CHECK_NAME}")
    op.create_check_constraint(
        CHECK_NAME,
        "workers",
        "employment_kind IS NULL OR employment_kind IN ('official', 'unofficial', 'trainee')",
    )


def downgrade() -> None:
    # The two-value CHECK cannot be re-created over rows that say 'trainee',
    # so those become NULL first — «не вказано», to be re-filed by the office.
    # Losing the distinction is the honest cost of downgrading a vocabulary.
    bind = op.get_bind()
    cleared = bind.execute(
        sa.text("UPDATE workers SET employment_kind = NULL WHERE employment_kind = 'trainee'")
    ).rowcount
    if cleared:
        print(f"[МІГРАЦІЯ] Оформлення «стажер» очищено (стало «не вказано»): {cleared}")

    op.execute(f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {CHECK_NAME}")
    op.create_check_constraint(
        CHECK_NAME,
        "workers",
        "employment_kind IS NULL OR employment_kind IN ('official', 'unofficial')",
    )
