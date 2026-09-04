"""An hour to invent the first password, instead of forever

Revision ID: d1a8c5f2b703
Revises: a4e9c1d7b528
Create Date: 2026-09-04

`/auth/set-first-password` asked one question about state and none about time.
«No hash, no pin, and a bundle that signs in with a password» is true the
morning somebody is promoted and it is still true six months later, so anybody
who knew the phone number of a management account that had never been used
could set its password on any day they liked. docs/auth.md claimed the window
«closes the first time the person signs in»; that sentence was written down and
never implemented.

So the window becomes a column. NULL is SHUT, and four events open it for an
hour: a bundle change, a post change onto a password bundle, a registration
straight onto one, and a password reset.

The backfill is the dangerous line here, and it is dangerous in the direction
of locking people out rather than letting anybody in. A bare ADD COLUMN leaves
every existing row NULL, which shuts the door on the people who are
legitimately mid-promotion this morning and have not typed their password yet —
they would meet «час минув» at a door nobody had told them about. Those rows get
a 24-hour grace: long enough to cover a promotion made yesterday afternoon,
short enough that it is not the old hole under another name. Every name it
stamps is printed, because the set is small and knowable and somebody has to be
able to read the deploy log afterwards and check it.

Notes on the SQL:

- `now()`, not `now_kyiv()`. This is raw SQL against a timestamptz, which is an
  absolute instant; the session's zone decides only how it is rendered.
- `r.long_session IS TRUE`, not `= true` — invariant 4. A legacy NULL must read
  as «no», and `= true` would drop the row from the UPDATE either way, but the
  next person to copy this line into a WHERE that means the opposite would not
  be so lucky.
- `archived_at IS NULL`, because `identify_contact` already folds an archived
  row into the stranger's answer. Stamping one would open a window on a door
  that is bolted anyway.

Nothing is constrained here, so there is no repair-then-constrain step to get
wrong — but `scripts/check_migration_repairs.py` gains a scenario anyway, since
the backfill's join is exactly the kind of thing that silently covers nobody.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d1a8c5f2b703"
down_revision: str | None = "b9e2f4a71c53"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS for the reason c1f7b4e3d902 and e7a4d1c9b380 both give: the
    # production schema was built by create_all() and has drifted since.
    op.execute(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS "
        "first_password_open_until TIMESTAMP WITH TIME ZONE"
    )

    granted = (
        op.get_bind()
        .execute(
            sa.text(
                "UPDATE workers w "
                "SET first_password_open_until = now() + interval '24 hours' "
                "FROM roles r "
                "WHERE r.code = w.system_role "
                "  AND r.long_session IS TRUE "
                "  AND w.password_hash IS NULL "
                "  AND w.pin_code IS NULL "
                "  AND w.archived_at IS NULL "
                "RETURNING w.unique_code, w.full_name"
            )
        )
        .fetchall()
    )
    for code, name in granted:
        print(f"[МІГРАЦІЯ] Вікно першого пароля відкрито на 24 год: {name} (№{code})")
    print(f"[МІГРАЦІЯ] Облікових записів із відкритим вікном: {len(granted)}")


def downgrade() -> None:
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS first_password_open_until")
