"""The table PIN: a person takes a station with a payroll number and 4-6 digits

Revision ID: e7b3c9d5a216
Revises: c6e2a8d4f175
Create Date: 2026-09-11

Batch «З», item «З-5b». Two columns on `workers`: `station_pin_hash`, the
bcrypt hash of the digits, and `station_pin_set_at`, when they were set. Both
or neither -- `ck_workers_station_pin_pair` -- because a date without a hash
says a person has a PIN they cannot use, and the screens read the date as the
answer to «is there a PIN at all».

**Repair, then constrain (invariant 10).** The plan was readable before the
deploy, and two nullable columns are the easiest thing in it to add by hand, so
they are adopted rather than created:

* each column is added only where it is missing;
* a hash that is not a bcrypt string is cleared first. The login checks
  nothing else, so such a value never worked -- and a hand-made one is most
  likely the digits themselves, which must not stay in the table. Each row is
  named by id and payroll number in the deploy log, never by its value;
* the hash is narrowed to VARCHAR(128) and the date made `timestamptz` (a
  naive hand-typed time is read as Kyiv's, the container's own zone);
* a date without a hash is cleared -- the plan's `SET station_pin_set_at = NULL
  WHERE station_pin_hash IS NULL`;
* a hash without a date keeps the hash and is stamped with the deploy's own
  time: the digits still work, and «set no later than today» is the one true
  thing that can be said about when. Clearing it instead would lock a person
  out of a table over a missing timestamp;
* only then the CHECK.

The downgrade drops both columns, and with them every PIN: after coming back
up, each person sets theirs again. The `worker_sessions` rows a PIN opened stay
-- they are ordinary sessions and expire on their own.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 11 September 2026 forever, and an import reproduces whatever the
other file says next year.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7b3c9d5a216"
down_revision: str | None = "c6e2a8d4f175"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PAIR = "ck_workers_station_pin_pair"

# A bcrypt string as core/passwords.py writes and reads it: $2a$, $2b$ or $2y$,
# a two-digit cost, then 53 characters of salt and digest.
BCRYPT_PATTERN = r"^\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}$"


def _column(conn, name: str) -> tuple[str, int | None] | None:
    row = conn.execute(
        sa.text(
            "SELECT data_type, character_maximum_length FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'workers' AND column_name = :c"
        ),
        {"c": name},
    ).first()
    return (row[0], row[1]) if row is not None else None


def _named(rows) -> str:
    """«#12 (№101)» per row. Never the value -- it may be somebody's digits."""
    return ", ".join(f"#{row_id} (№{code or '—'})" for row_id, code in rows)


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS station_pin_hash VARCHAR(128)"
    )
    conn.exec_driver_sql(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS station_pin_set_at TIMESTAMP WITH TIME ZONE"
    )

    # Cast to text so a column somebody made INTEGER -- the digits typed in as
    # a number -- is read the same way as a text one.
    cleared = conn.execute(
        sa.text(
            "UPDATE workers SET station_pin_hash = NULL "
            "WHERE station_pin_hash IS NOT NULL AND station_pin_hash::text !~ :pattern "
            "RETURNING id, unique_code"
        ),
        {"pattern": BCRYPT_PATTERN},
    ).fetchall()
    if cleared:
        print(
            "[МІГРАЦІЯ] workers.station_pin_hash: значення не є хешем bcrypt, стерто "
            f"({len(cleared)}): {_named(cleared)}. Ці люди задають пароль для столу заново."
        )

    hash_type = _column(conn, "station_pin_hash")
    if hash_type != ("character varying", 128):
        conn.exec_driver_sql(
            "ALTER TABLE workers ALTER COLUMN station_pin_hash TYPE VARCHAR(128) "
            "USING station_pin_hash::varchar(128)"
        )
    date_type = _column(conn, "station_pin_set_at")
    if date_type is not None and date_type[0] == "timestamp without time zone":
        conn.exec_driver_sql(
            "ALTER TABLE workers ALTER COLUMN station_pin_set_at TYPE TIMESTAMP WITH TIME ZONE "
            "USING station_pin_set_at AT TIME ZONE 'Europe/Kyiv'"
        )
    elif date_type is not None and date_type[0] != "timestamp with time zone":
        conn.exec_driver_sql(
            "ALTER TABLE workers ALTER COLUMN station_pin_set_at TYPE TIMESTAMP WITH TIME ZONE "
            "USING station_pin_set_at::text::timestamptz"
        )

    undone = conn.execute(
        sa.text(
            "UPDATE workers SET station_pin_set_at = NULL "
            "WHERE station_pin_hash IS NULL AND station_pin_set_at IS NOT NULL "
            "RETURNING id, unique_code"
        )
    ).fetchall()
    if undone:
        print(
            "[МІГРАЦІЯ] workers.station_pin_set_at: дату без пароля для столу стерто "
            f"({len(undone)}): {_named(undone)}"
        )
    undated = conn.execute(
        sa.text(
            "UPDATE workers SET station_pin_set_at = now() "
            "WHERE station_pin_hash IS NOT NULL AND station_pin_set_at IS NULL "
            "RETURNING id, unique_code"
        )
    ).fetchall()
    if undated:
        print(
            "[МІГРАЦІЯ] workers.station_pin_set_at: пароль для столу без дати, "
            f"проставлено дату розгортання ({len(undated)}): {_named(undated)}"
        )

    present = {
        row[0]
        for row in conn.execute(
            sa.text("SELECT conname FROM pg_constraint WHERE conrelid = 'public.workers'::regclass")
        ).fetchall()
    }
    if PAIR in present:
        print(f"[МІГРАЦІЯ] Обмеження {PAIR} вже стоїть")
    else:
        conn.exec_driver_sql(
            f"ALTER TABLE workers ADD CONSTRAINT {PAIR} "
            "CHECK ((station_pin_hash IS NULL) = (station_pin_set_at IS NULL))"
        )


def downgrade() -> None:
    op.execute(f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {PAIR}")
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS station_pin_set_at")
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS station_pin_hash")
