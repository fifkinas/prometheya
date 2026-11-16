"""The door from home: a worker reads his own pay and output by a password («СК-45»)

Revision ID: a4d8f2c6e913
Revises: e3c9a5d1f742
Create Date: 2026-11-16

The owner, 14.11.2026: a worker should see what he earned and what he made
from home, not only at a table. Designed on P-125 (D1-D9), answered on P-151
(A1: a home session lives 90 days from its birth and is never renewed).

- **`workers.home_password_hash`, `home_password_set_at`,
  `home_password_chat_id`** -- the bcrypt of the home password, when it was
  set, and the Telegram chat that was bound at that moment. All three or none
  (`ck_workers_home_password_whole`): a hash without its chat would open a
  door whose confirmation goes nowhere, and a date without a hash tells the
  profile «увімкнено» about a password that does not exist.
- **`workers.tg_bound_at`** -- when `tg_chat_id` last became a chat. The
  door needs the home password to be no older than it: a chat that was
  cleared and bound again (a private chat's id is the person's own, so the
  same id comes back after a lost phone) still ends every older session and
  the old password. NULL -- bound before this column -- passes; values are
  never repaired, because a wrong one only shuts a door.
- **`home_sessions`** -- one row per phone signed in from home. A row is the
  session: the cookie carries its `jti`, and a cookie without a live row is
  refused. `expires_at > created_at` and «a revoked row names why» are CHECKs.
- **`auth_settings`** -- one row (`id = 1`), the plant's switch
  `home_login_enabled`, default **false**: the deploy opens nothing.

**Repair, then constrain (invariant 10).** The plan was readable before the
deploy, and three nullable columns are the easiest thing in it to add by
hand, so they are adopted rather than created:

* each column is added only where it is missing;
* a hash that is not a bcrypt string clears the whole triple -- nothing
  checks it but bcrypt, so it never worked, and a hand-made value is most
  likely the password itself, which must not stay in the table;
* any triple left incomplete is cleared whole. A password without its chat
  cannot be confirmed (D3), and its chat cannot be guessed; the person sets
  the password again at the plant. Rows are named by id and payroll number in
  the deploy log, never by value;
* only then the CHECK.

The two tables are adopted the same way when they already exist; the switch's
row is written by `ON CONFLICT DO NOTHING` (invariant 8), so a switch somebody
turned on by hand stays on.

The downgrade drops both tables and the four columns: every home password
and every home session goes, and the door is shut. Nothing on the floor reads
them.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 16 November 2026 forever.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4d8f2c6e913"
down_revision: str | None = "e3c9a5d1f742"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WHOLE = "ck_workers_home_password_whole"
SESSIONS = "home_sessions"
SETTINGS = "auth_settings"
CK_EXPIRES = "ck_home_sessions_expires_after_birth"
CK_REASON = "ck_home_sessions_revoked_reason"
UQ_JTI = "uq_home_sessions_jti"
FK_WORKER = "fk_home_sessions_worker_id"
IX_WORKER = "ix_home_sessions_worker_id"
CK_SINGLETON = "ck_auth_settings_singleton"

# A bcrypt string as core/passwords.py writes and reads it: $2a$, $2b$ or $2y$,
# a two-digit cost, then 53 characters of salt and digest.
BCRYPT_PATTERN = r"^\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}$"


def _named(rows) -> str:
    """«#12 (№101)» per row. Never the value -- it may be somebody's password."""
    return ", ".join(f"#{row_id} (№{code or '—'})" for row_id, code in rows)


def _constraints(conn, table: str) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            sa.text("SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:t)"),
            {"t": f"public.{table}"},
        ).fetchall()
    }


def _exists(conn, table: str) -> bool:
    return bool(
        conn.execute(
            sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{table}"}
        ).scalar()
    )


def _as_timestamptz(conn, column: str, from_naive: str, from_other: str) -> None:
    """A hand-typed naive time is read as Kyiv's; any other type goes through text.

    Both statements are spelled out by the caller, so no SQL is built from a name.
    """
    date_type = conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name = 'workers' AND column_name = :column"
        ),
        {"column": column},
    ).scalar()
    if date_type == "timestamp without time zone":
        conn.exec_driver_sql(from_naive)
    elif date_type != "timestamp with time zone":
        conn.exec_driver_sql(from_other)


def _workers_columns(conn) -> None:
    conn.exec_driver_sql(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS home_password_hash VARCHAR(128)"
    )
    conn.exec_driver_sql(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS home_password_set_at TIMESTAMP WITH TIME ZONE"
    )
    conn.exec_driver_sql(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS home_password_chat_id VARCHAR"
    )
    conn.exec_driver_sql(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS tg_bound_at TIMESTAMP WITH TIME ZONE"
    )

    cleared = conn.execute(
        sa.text(
            "UPDATE workers SET home_password_hash = NULL, home_password_set_at = NULL, "
            "home_password_chat_id = NULL "
            "WHERE home_password_hash IS NOT NULL AND home_password_hash::text !~ :pattern "
            "RETURNING id, unique_code"
        ),
        {"pattern": BCRYPT_PATTERN},
    ).fetchall()
    if cleared:
        print(
            "[МІГРАЦІЯ] workers.home_password_hash: значення не є хешем bcrypt, пароль "
            f"для входу з дому стерто ({len(cleared)}): {_named(cleared)}"
        )

    # Types before the completeness test: a hand-typed naive time is read as
    # Kyiv's, a hash column of another width is narrowed.
    conn.exec_driver_sql(
        "ALTER TABLE workers ALTER COLUMN home_password_hash TYPE VARCHAR(128) "
        "USING home_password_hash::varchar(128)"
    )
    _as_timestamptz(
        conn,
        "home_password_set_at",
        "ALTER TABLE workers ALTER COLUMN home_password_set_at TYPE "
        "TIMESTAMP WITH TIME ZONE USING home_password_set_at AT TIME ZONE 'Europe/Kyiv'",
        "ALTER TABLE workers ALTER COLUMN home_password_set_at TYPE "
        "TIMESTAMP WITH TIME ZONE USING home_password_set_at::text::timestamptz",
    )
    _as_timestamptz(
        conn,
        "tg_bound_at",
        "ALTER TABLE workers ALTER COLUMN tg_bound_at TYPE "
        "TIMESTAMP WITH TIME ZONE USING tg_bound_at AT TIME ZONE 'Europe/Kyiv'",
        "ALTER TABLE workers ALTER COLUMN tg_bound_at TYPE "
        "TIMESTAMP WITH TIME ZONE USING tg_bound_at::text::timestamptz",
    )
    conn.exec_driver_sql(
        "ALTER TABLE workers ALTER COLUMN home_password_chat_id TYPE VARCHAR "
        "USING home_password_chat_id::varchar"
    )

    partial = conn.execute(
        sa.text(
            "UPDATE workers SET home_password_hash = NULL, home_password_set_at = NULL, "
            "home_password_chat_id = NULL "
            "WHERE NOT ((home_password_hash IS NULL) = (home_password_set_at IS NULL) "
            "AND (home_password_hash IS NULL) = (home_password_chat_id IS NULL)) "
            "RETURNING id, unique_code"
        )
    ).fetchall()
    if partial:
        print(
            "[МІГРАЦІЯ] workers: пароль для входу з дому збережено неповно, стерто "
            f"({len(partial)}): {_named(partial)}. Ці люди задають його заново на заводі."
        )

    if WHOLE in _constraints(conn, "workers"):
        print(f"[МІГРАЦІЯ] Обмеження {WHOLE} вже стоїть")
    else:
        conn.exec_driver_sql(
            f"ALTER TABLE workers ADD CONSTRAINT {WHOLE} CHECK ("
            "(home_password_hash IS NULL) = (home_password_set_at IS NULL) "
            "AND (home_password_hash IS NULL) = (home_password_chat_id IS NULL))"
        )


def _sessions_table(conn) -> None:
    if _exists(conn, SESSIONS):
        print(f"[МІГРАЦІЯ] Таблиця {SESSIONS} вже є")
        # A hand-made table's rows were never issued by this code: no cookie
        # can name them, so they are deleted rather than repaired.
        dropped = conn.exec_driver_sql(f"DELETE FROM {SESSIONS}").rowcount
        if dropped:
            print(f"[МІГРАЦІЯ] {SESSIONS}: прибрано записів, які не видавав сервер: {dropped}")
        conn.exec_driver_sql(f"DROP TABLE {SESSIONS}")
    op.create_table(
        SESSIONS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", ondelete="CASCADE", name=FK_WORKER),
            nullable=False,
        ),
        sa.Column("jti", sa.String(length=32), nullable=False),
        sa.Column("device_label", sa.String(length=80), nullable=False),
        sa.Column("user_agent", sa.String(length=400), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=120), nullable=True),
        sa.CheckConstraint("expires_at > created_at", name=CK_EXPIRES),
        sa.CheckConstraint("revoked_at IS NULL OR revoked_reason IS NOT NULL", name=CK_REASON),
        sa.UniqueConstraint("jti", name=UQ_JTI),
    )
    op.create_index(IX_WORKER, SESSIONS, ["worker_id", "created_at"])
    print(f"[МІГРАЦІЯ] Таблиця входів з дому готова: {SESSIONS}")


def _settings_table(conn) -> None:
    if _exists(conn, SETTINGS):
        print(f"[МІГРАЦІЯ] Таблиця {SETTINGS} вже є")
        conn.exec_driver_sql(
            f"ALTER TABLE {SETTINGS} ADD COLUMN IF NOT EXISTS home_login_enabled BOOLEAN"
        )
        conn.exec_driver_sql(
            f"ALTER TABLE {SETTINGS} ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE"
        )
        conn.exec_driver_sql(
            f"ALTER TABLE {SETTINGS} ADD COLUMN IF NOT EXISTS updated_by VARCHAR(200)"
        )
        # The first row by id is the one the application would have read.
        extra = conn.exec_driver_sql(f"DELETE FROM {SETTINGS} WHERE id <> 1").rowcount
        if extra:
            print(f"[МІГРАЦІЯ] {SETTINGS}: прибрано зайві записи: {extra}")
        unset = conn.exec_driver_sql(
            f"UPDATE {SETTINGS} SET home_login_enabled = false WHERE home_login_enabled IS NULL"
        ).rowcount
        if unset:
            print(f"[МІГРАЦІЯ] {SETTINGS}: вхід з дому без значення вимкнено: {unset}")
        conn.exec_driver_sql(
            f"ALTER TABLE {SETTINGS} ALTER COLUMN home_login_enabled SET DEFAULT false"
        )
        conn.exec_driver_sql(f"ALTER TABLE {SETTINGS} ALTER COLUMN home_login_enabled SET NOT NULL")
        if CK_SINGLETON not in _constraints(conn, SETTINGS):
            op.create_check_constraint(CK_SINGLETON, SETTINGS, "id = 1")
    else:
        op.create_table(
            SETTINGS,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "home_login_enabled",
                sa.Boolean(),
                server_default=sa.text("false"),
                nullable=False,
            ),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_by", sa.String(length=200), nullable=True),
            sa.CheckConstraint("id = 1", name=CK_SINGLETON),
        )
        print(f"[МІГРАЦІЯ] Таблиця налаштувань входу готова: {SETTINGS}")

    conn.exec_driver_sql(
        f"INSERT INTO {SETTINGS} (id, home_login_enabled) VALUES (1, false) "
        "ON CONFLICT (id) DO NOTHING"
    )
    enabled = conn.exec_driver_sql(
        f"SELECT home_login_enabled FROM {SETTINGS} WHERE id = 1"
    ).scalar()
    print(
        "[МІГРАЦІЯ] Вхід з дому для працівників: "
        + ("увімкнено (так стояло до розгортання)" if enabled else "вимкнено")
    )


def upgrade() -> None:
    conn = op.get_bind()
    _workers_columns(conn)
    _sessions_table(conn)
    _settings_table(conn)


def downgrade() -> None:
    op.execute(f"DROP TABLE IF EXISTS {SETTINGS}")
    op.execute(f"DROP TABLE IF EXISTS {SESSIONS}")
    op.execute(f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {WHOLE}")
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS home_password_chat_id")
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS home_password_set_at")
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS home_password_hash")
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS tg_bound_at")
