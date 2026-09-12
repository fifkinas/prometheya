"""Who wants to hear what: `worker_notification_prefs`

Revision ID: e9a2b4d6f691
Revises: d8f1a3c5e580
Create Date: 2026-09-11

Batch «К», item «К-N17» (owner, 11.09.2026). Every notification this plant
sends goes to whoever holds the right that makes them eligible, and to nobody
else -- which is correct about permission and silent about preference. A
foreman who wants the shift notices but not the draft reminders has no way to
say so, so the loud ones get muted at the phone and the important ones go with
them.

One row per person, keyed by `worker_id` and cascading with the card:

| column | meaning |
|---|---|
| `mode` | 'all', 'important' or 'off' -- the coarse switch |
| `muted_kinds` | the codes this person turned off one by one |
| `updated_at` | when they last changed it |

`mode` and a list, rather than a row per kind: the three-way switch is what
somebody reaches for first, and the per-kind list is the fine adjustment on top
of it. No row at all means «all» and nothing muted, which is exactly what every
account has today -- so this migration changes not one message.

The catalogue of kinds lives in `core/notification_kinds.py` and NOT in a CHECK
on `muted_kinds`: the never-mutable set (2FA, a password change, the answer to
your own request, a shift closed for you) is enforced where the preference is
written and read, because it is a rule about eligibility and importance rather
than about the shape of a row, and a code retired next year must not make an
existing row unwritable.

`ck_worker_notification_prefs_mode` is the one named rule here; its sentence is
in CONSTRAINT_MESSAGES.

**Repair, then constrain (invariant 10).** A three-column table is easy to
start by hand from the plan, so a hand-made one is adopted:

* a row for nobody -- an empty `worker_id`, or one naming a card that is gone
  -- is deleted before the foreign key can refuse the whole deploy;
* a second row for the same person is deleted, keeping the one saved last:
  without a primary key psql will take any number of them, and the service
  reads one;
* `mode` typed as the words a person here says is read as the code it means
  (MODE_WORDS below); an empty or unreadable one becomes 'all', which is what
  that account was already getting;
* `muted_kinds` arrives as a list however it was written -- a real array, a
  comma-separated string, or nothing at all, which becomes the empty list;
* only then the key, the foreign key, NOT NULL, the defaults and the CHECK.

The downgrade drops the table, and with it every mute: one release back
everybody hears everything they are eligible for again, which is where this
plant was before today. That is louder, never quieter -- nothing about a
rollback can silence a message somebody needs.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 11 September 2026 forever, and an import reproduces whatever the
other file says next year.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e9a2b4d6f691"
down_revision: str | None = "d8f1a3c5e580"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "worker_notification_prefs"
MODE = "ck_worker_notification_prefs_mode"
MODE_SQL = "mode IN ('all', 'important', 'off')"
FOREIGN_KEY = "fk_worker_notification_prefs_worker_id"
DEFAULT_MODE = "all"

# What a person typing into psql would have written, and the code it means.
MODE_WORDS = {
    "all": "all",
    "усі": "all",
    "всі": "all",
    "important": "important",
    "лише важливі": "important",
    "важливі": "important",
    "off": "off",
    "вимкнено": "off",
    "вимкнути": "off",
}


def _table_exists(conn) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{TABLE}') IS NOT NULL").scalar())


def _column_type(conn, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": TABLE, "c": column},
    ).scalar()


def repair(conn) -> None:
    """Everything before the key and the CHECK, on a table whose columns exist.

    Separate from upgrade() so tests/test_k_schema.py can run it against rows
    the constraints would refuse.
    """
    nobody = conn.exec_driver_sql(
        f"DELETE FROM {TABLE} p WHERE p.worker_id IS NULL "
        "OR NOT EXISTS (SELECT 1 FROM workers w WHERE w.id = p.worker_id)"
    ).rowcount
    if nobody:
        print(
            f"[МІГРАЦІЯ] {TABLE}: видалено налаштувань, які не належать нікому: {nobody} "
            "— картки такого працівника в базі немає"
        )

    twice = conn.exec_driver_sql(
        f"DELETE FROM {TABLE} t WHERE t.ctid <> "
        f"(SELECT u.ctid FROM {TABLE} u WHERE u.worker_id = t.worker_id "
        "ORDER BY u.updated_at DESC NULLS LAST, u.ctid DESC LIMIT 1)"
    ).rowcount
    if twice:
        print(
            f"[МІГРАЦІЯ] {TABLE}: у декого було по кілька рядків — залишено останній "
            f"збережений, видалено: {twice}"
        )

    rows = conn.exec_driver_sql(f"SELECT worker_id, mode FROM {TABLE}").fetchall()
    for worker_id, raw in rows:
        code = MODE_WORDS.get(str(raw).strip().lower()) if raw is not None else None
        if code is None:
            # No mode at all is the same answer as a mode nobody can read: an
            # empty one must NOT be left alone here, or the NOT NULL below
            # stops the deploy on it.
            code = DEFAULT_MODE
            shown = "порожньо" if raw is None else f"«{raw}»"
            print(
                f"[МІГРАЦІЯ] {TABLE}.mode: {shown} — невідомий режим сповіщень "
                f"(працівник {worker_id}), записано «усі»"
            )
        elif code == raw:
            continue
        conn.execute(
            sa.text(f"UPDATE {TABLE} SET mode = :m WHERE worker_id = :w"),
            {"m": code, "w": worker_id},
        )

    empty = conn.exec_driver_sql(
        f"UPDATE {TABLE} SET muted_kinds = '{{}}' WHERE muted_kinds IS NULL"
    ).rowcount
    if empty:
        print(f"[МІГРАЦІЯ] {TABLE}.muted_kinds: порожній список замість невизначеного: {empty}")


def upgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn):
        op.create_table(
            TABLE,
            sa.Column(
                "worker_id",
                sa.Integer(),
                sa.ForeignKey("workers.id", ondelete="CASCADE", name=FOREIGN_KEY),
                primary_key=True,
            ),
            sa.Column(
                "mode",
                sa.String(16),
                nullable=False,
                server_default=sa.text(f"'{DEFAULT_MODE}'"),
            ),
            sa.Column(
                "muted_kinds",
                sa.ARRAY(sa.Text()),
                nullable=False,
                server_default=sa.text("'{}'"),
            ),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.CheckConstraint(MODE_SQL, name=MODE),
        )
        print(
            "[МІГРАЦІЯ] Кожен може обрати, які сповіщення отримувати; поки ніхто нічого "
            "не міняв — надходять усі, як і досі"
        )
        return

    print(f"[МІГРАЦІЯ] Таблиця {TABLE} уже є — приводимо її до канону")
    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS worker_id INTEGER")
    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS mode VARCHAR(16)")
    if _column_type(conn, "mode") != "character varying":
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLE} ALTER COLUMN mode TYPE VARCHAR(16) "
            "USING left(trim(mode::text), 16)"
        )
    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS muted_kinds TEXT[]")
    if _column_type(conn, "muted_kinds") != "ARRAY":
        # Most likely a comma-separated string, which is how a list is typed
        # into psql by somebody who has not met an array column before.
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLE} ALTER COLUMN muted_kinds TYPE TEXT[] USING CASE "
            "WHEN muted_kinds IS NULL OR trim(muted_kinds::text) = '' THEN '{}'::text[] "
            "ELSE string_to_array(replace(trim(muted_kinds::text), ' ', ''), ',') END"
        )
    conn.exec_driver_sql(
        f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE "
        "DEFAULT now()"
    )

    repair(conn)

    op.alter_column(
        TABLE, "mode", existing_type=sa.String(16), nullable=False, server_default=DEFAULT_MODE
    )
    op.alter_column(
        TABLE,
        "muted_kinds",
        existing_type=sa.ARRAY(sa.Text()),
        nullable=False,
        server_default=sa.text("'{}'"),
    )
    op.alter_column(TABLE, "worker_id", existing_type=sa.Integer(), nullable=False)

    keys = {
        row[0]
        for row in conn.execute(
            sa.text(
                f"SELECT conname FROM pg_constraint WHERE conrelid = 'public.{TABLE}'::regclass"
            )
        ).fetchall()
    }
    if f"pk_{TABLE}" not in keys and f"{TABLE}_pkey" not in keys:
        op.create_primary_key(f"{TABLE}_pkey", TABLE, ["worker_id"])
    if FOREIGN_KEY not in keys:
        op.create_foreign_key(
            FOREIGN_KEY, TABLE, "workers", ["worker_id"], ["id"], ondelete="CASCADE"
        )
    if MODE in keys:
        print(f"[МІГРАЦІЯ] Обмеження {MODE} вже стоїть")
    else:
        op.create_check_constraint(MODE, TABLE, MODE_SQL)


def downgrade() -> None:
    # The table is the only place a mute lives, so one release back everybody
    # hears everything they are eligible for again -- louder, never quieter.
    op.drop_table(TABLE)
