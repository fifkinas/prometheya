"""A password's date: `workers.password_set_at` («СК-52», P-187.2)

Revision ID: d3a7f1c9e254
Revises: c9f4e2a7b318
Create Date: 2026-12-11

The card says who can sign in, and «Пароль: задано 10.12.2026 о 14:05» is one
of its facts. Until now nothing kept a password's age: `password_hash` says
whether there is one, not since when. `core.passwords.store_password` stamps the
column, `drop_password` clears it, and the legacy rehash leaves it alone (the
password is the same).

**No backfill.** The passwords already set have no date anybody could honestly
write, so they stay NULL and the card reads them «Пароль: є». A date read out of
the action journal's text was the alternative, and it breaks on the first
reworded line.

**Repair, then constrain (invariant 10).** `ck_workers_password_stamp_needs_password`
refuses a date without a password. The column is new, so on the plant there is
nothing to repair; it is still adopted rather than created, because a nullable
column is the easiest thing in a plan to add by hand:

* the column is added only where it is missing, and made `timestamptz`;
* a date standing beside no password is cleared, counted in the deploy log;
* only then the CHECK.

The downgrade drops the constraint, then the column: every date is forgotten,
and no password goes with it.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d3a7f1c9e254"
down_revision: str | Sequence[str] | None = "c9f4e2a7b318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STAMP = "ck_workers_password_stamp_needs_password"


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS password_set_at TIMESTAMP WITH TIME ZONE"
    )
    # A column made by hand may hold a naive time or text; a naive time is read
    # as Kyiv's, said in the statement rather than left to the session's zone.
    kind = conn.exec_driver_sql(
        "SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
        "AND table_name = 'workers' AND column_name = 'password_set_at'"
    ).scalar()
    if kind != "timestamp with time zone":
        conn.exec_driver_sql(
            "ALTER TABLE workers ALTER COLUMN password_set_at TYPE TIMESTAMP WITH TIME ZONE "
            "USING (password_set_at::text)::timestamp AT TIME ZONE 'Europe/Kyiv'"
        )
    cleared = conn.exec_driver_sql(
        "UPDATE workers SET password_set_at = NULL "
        "WHERE password_set_at IS NOT NULL AND password_hash IS NULL"
    ).rowcount
    print(f"[МІГРАЦІЯ] Дат пароля без пароля очищено: {cleared}")
    conn.exec_driver_sql(f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {STAMP}")
    conn.exec_driver_sql(
        f"ALTER TABLE workers ADD CONSTRAINT {STAMP} "
        "CHECK (password_set_at IS NULL OR password_hash IS NOT NULL)"
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql(f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {STAMP}")
    conn.exec_driver_sql("ALTER TABLE workers DROP COLUMN IF EXISTS password_set_at")
