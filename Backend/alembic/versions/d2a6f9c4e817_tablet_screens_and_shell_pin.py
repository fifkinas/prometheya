"""The tablets' screens by a plan on the site, and the shell's service PIN («Т-13a», «Т-14»)

Revision ID: d2a6f9c4e817
Revises: f1c7a3e9b258
Create Date: 2026-11-17

The owner, 16.11.2026: every tablet turns on at 7 and off at 19, and the
hours are set from the site. Designed on P-143 (D1), P-143a and P-154 D5.

- **`tablet_screen_settings`** -- one row (`id = 1`): `by_schedule`, `on_at`
  (07:00), `off_at` (19:00), `weekdays` (a bitmask, bit 0 = Monday; Mon-Sat =
  63), the manual `override` ('on' | 'off') with its `override_until`, and who
  changed it last. Named CHECKs: the singleton; `on_at < off_at` (the plant has
  no night shift -- the day one appears the rule is redesigned, not bent); the
  two words of `override`; `override_until` only beside an `override`;
  `weekdays` within 0-127.
- **`station_tablets.screen_on`** -- what the last beat said about the screen,
  NULL when the page cannot tell; **`dark_beat_at`** -- the last beat that said
  `screen_on: false` (P-143a: a page under Fully proves by itself that it lives
  in the dark).
- **`tablet_shell_settings`** -- one row (`id = 1`), the shell's service PIN as
  its record only: `pin_salt` (16 bytes), `pin_hash` (32 bytes of
  PBKDF2-HMAC-SHA256), `pin_iterations`, `pin_set_at`, `pin_set_by_id`. The four
  of the record are all there or none (`ck_tablet_shell_settings_pin_whole`,
  with the two lengths the shell decodes); the rounds within the shell's bounds
  600 000 ... 2 000 000. `pin_set_by_id` is outside «all or none»: its key is
  ON DELETE SET NULL, and a person removed must not make the record invalid.
  Never read by the screens' routes.

**Repair, then constrain (invariant 10).** The plan was readable before the
deploy, so each table and column is adopted where somebody made it by hand:
`id` becomes an integer under a primary key (a row with no number or a second
copy goes); a plan column of another type is replaced empty, a naive moment
read as Kyiv's; extra rows beyond `id = 1` go; hours that are not a working day, an override
that is not one of the two words, an end without an override and days outside
the mask fall back to the defaults, each counted; a PIN record that is
incomplete, of the wrong lengths or rounds is cleared whole -- the shell
could not check it anyway, and the owner types the PIN again. A naive
`dark_beat_at` is read as Kyiv time. Only then the CHECKs.

The downgrade drops both tables and the two columns: the screens follow
Fully's own clock again and the offline door has no PIN to open with.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 17 November 2026 forever.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d2a6f9c4e817"
down_revision: str | None = "f1c7a3e9b258"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCREENS = "tablet_screen_settings"
SHELL = "tablet_shell_settings"
TABLETS = "station_tablets"

CK_SCREENS_SINGLETON = "ck_tablet_screen_settings_singleton"
CK_SCREENS_HOURS = "ck_tablet_screen_settings_hours"
CK_SCREENS_OVERRIDE = "ck_tablet_screen_settings_override"
CK_SCREENS_UNTIL = "ck_tablet_screen_settings_until"
CK_SCREENS_WEEKDAYS = "ck_tablet_screen_settings_weekdays"
FK_SCREENS_BY = "fk_tablet_screen_settings_updated_by"
CK_SHELL_SINGLETON = "ck_tablet_shell_settings_singleton"
CK_SHELL_WHOLE = "ck_tablet_shell_settings_pin_whole"
CK_SHELL_ROUNDS = "ck_tablet_shell_settings_pin_rounds"
FK_SHELL_BY = "fk_tablet_shell_settings_pin_set_by"

HOURS_RULE = "on_at < off_at"
OVERRIDE_RULE = "override IS NULL OR override IN ('on', 'off')"
UNTIL_RULE = "override_until IS NULL OR override IS NOT NULL"
WEEKDAYS_RULE = "weekdays BETWEEN 0 AND 127"
WHOLE_RULE = (
    "(pin_salt IS NULL AND pin_hash IS NULL AND pin_iterations IS NULL AND pin_set_at IS NULL) "
    "OR (pin_salt IS NOT NULL AND pin_hash IS NOT NULL AND pin_iterations IS NOT NULL "
    "AND pin_set_at IS NOT NULL AND octet_length(pin_salt) >= 16 "
    "AND octet_length(pin_hash) = 32)"
)
ROUNDS_RULE = "pin_iterations IS NULL OR pin_iterations BETWEEN 600000 AND 2000000"

# A hand-made table is adopted column by column; a column already there is left
# for the repairs below to set right.
SCREENS_ADD_COLUMNS = (
    f"ALTER TABLE {SCREENS} ADD COLUMN IF NOT EXISTS by_schedule BOOLEAN",
    f"ALTER TABLE {SCREENS} ADD COLUMN IF NOT EXISTS on_at TIME WITHOUT TIME ZONE",
    f"ALTER TABLE {SCREENS} ADD COLUMN IF NOT EXISTS off_at TIME WITHOUT TIME ZONE",
    f"ALTER TABLE {SCREENS} ADD COLUMN IF NOT EXISTS weekdays SMALLINT",
    f"ALTER TABLE {SCREENS} ADD COLUMN IF NOT EXISTS override VARCHAR(3)",
    f"ALTER TABLE {SCREENS} ADD COLUMN IF NOT EXISTS override_until TIMESTAMP WITH TIME ZONE",
    f"ALTER TABLE {SCREENS} ADD COLUMN IF NOT EXISTS updated_by_id INTEGER",
    f"ALTER TABLE {SCREENS} ADD COLUMN IF NOT EXISTS updated_by_name VARCHAR(120)",
    f"ALTER TABLE {SCREENS} ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE",
)
SHELL_ADD_COLUMNS = (
    f"ALTER TABLE {SHELL} ADD COLUMN IF NOT EXISTS pin_salt BYTEA",
    f"ALTER TABLE {SHELL} ADD COLUMN IF NOT EXISTS pin_hash BYTEA",
    f"ALTER TABLE {SHELL} ADD COLUMN IF NOT EXISTS pin_iterations INTEGER",
    f"ALTER TABLE {SHELL} ADD COLUMN IF NOT EXISTS pin_set_at TIMESTAMP WITH TIME ZONE",
    f"ALTER TABLE {SHELL} ADD COLUMN IF NOT EXISTS pin_set_by_id INTEGER",
)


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


def _column_type(conn, table: str, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name = :table AND column_name = :column"
        ),
        {"table": table, "column": column},
    ).scalar()


def _count(conn, statement: str) -> int:
    return conn.exec_driver_sql(statement).rowcount or 0


# The plan's columns as `information_schema` names their types, and how each is made.
SCREENS_TYPES = (
    ("by_schedule", "boolean", "BOOLEAN"),
    ("on_at", "time without time zone", "TIME WITHOUT TIME ZONE"),
    ("off_at", "time without time zone", "TIME WITHOUT TIME ZONE"),
    ("weekdays", "smallint", "SMALLINT"),
    ("override", "character varying", "VARCHAR(3)"),
    ("override_until", "timestamp with time zone", "TIMESTAMP WITH TIME ZONE"),
    ("updated_by_id", "integer", "INTEGER"),
    ("updated_by_name", "character varying", "VARCHAR(120)"),
    ("updated_at", "timestamp with time zone", "TIMESTAMP WITH TIME ZONE"),
)


def _screens_types(conn) -> None:
    """A hand-made column of another type: a naive moment is read as Kyiv's; anything
    else is replaced empty, and the repairs below give it its default."""
    for column, kind, ddl in SCREENS_TYPES:
        found = _column_type(conn, SCREENS, column)
        if found == kind:
            continue
        if found == "timestamp without time zone" and kind == "timestamp with time zone":
            conn.exec_driver_sql(
                f"ALTER TABLE {SCREENS} ALTER COLUMN {column} TYPE TIMESTAMP WITH TIME ZONE "
                f"USING {column} AT TIME ZONE 'Europe/Kyiv'"
            )
            print(f"[МІГРАЦІЯ] {SCREENS}.{column}: час без поясу прочитано як київський")
            continue
        conn.exec_driver_sql(f"ALTER TABLE {SCREENS} DROP COLUMN {column}")
        conn.exec_driver_sql(f"ALTER TABLE {SCREENS} ADD COLUMN {column} {ddl}")
        print(f"[МІГРАЦІЯ] {SCREENS}.{column}: стовпчик іншого типу замінено")


def _adopt_key(conn, table: str) -> None:
    """The one row is `id = 1` under a primary key, however the table was made by hand.

    An `id` of another type keeps the rows whose value reads as a number; a row
    with no number, or a second copy of a number, goes before the key is added.
    """
    id_type = _column_type(conn, table, "id")
    if id_type is None:
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN id INTEGER")
        conn.exec_driver_sql(
            f"UPDATE {table} SET id = 1 WHERE ctid = (SELECT min(ctid) FROM {table})"
        )
        print(f"[МІГРАЦІЯ] {table}.id: стовпчик додано")
    elif id_type != "integer":
        conn.exec_driver_sql(
            f"ALTER TABLE {table} ALTER COLUMN id TYPE INTEGER USING "
            "CASE WHEN id::text ~ '^[0-9]{1,9}$' THEN id::text::integer END"
        )
        print(f"[МІГРАЦІЯ] {table}.id: тип виправлено на INTEGER")
    gone = _count(conn, f"DELETE FROM {table} WHERE id IS NULL OR id <> 1")
    twins = _count(
        conn,
        f"DELETE FROM {table} a USING {table} b WHERE a.id = b.id AND a.ctid > b.ctid",
    )
    if gone or twins:
        print(f"[МІГРАЦІЯ] {table}: прибрано зайві записи: {gone + twins}")
    key = conn.execute(
        sa.text(
            "SELECT c.conname, array_agg(a.attname::text) FROM pg_constraint c "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey) "
            "WHERE c.conrelid = to_regclass(:t) AND c.contype = 'p' GROUP BY c.conname"
        ),
        {"t": f"public.{table}"},
    ).first()
    if key is not None and list(key[1]) == ["id"]:
        return
    if key is not None:
        conn.exec_driver_sql(f'ALTER TABLE {table} DROP CONSTRAINT "{key[0]}"')
    conn.exec_driver_sql(f"ALTER TABLE {table} ADD PRIMARY KEY (id)")
    print(f"[МІГРАЦІЯ] {table}: первинний ключ додано")


def _tablet_columns(conn) -> None:
    screen_type = _column_type(conn, TABLETS, "screen_on")
    if screen_type is None:
        conn.exec_driver_sql(f"ALTER TABLE {TABLETS} ADD COLUMN screen_on BOOLEAN")
    elif screen_type != "boolean":
        # Anything but a plain yes is «not known»: a wrong «off» would hide a
        # tablet from the watch, a missing value hides nothing.
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLETS} ALTER COLUMN screen_on TYPE BOOLEAN USING "
            "CASE WHEN lower(screen_on::text) IN ('true', 't', '1', 'on', 'yes') THEN true "
            "WHEN lower(screen_on::text) IN ('false', 'f', '0', 'off', 'no') THEN false END"
        )
        print(f"[МІГРАЦІЯ] {TABLETS}.screen_on: тип виправлено на BOOLEAN")
    dark_type = _column_type(conn, TABLETS, "dark_beat_at")
    if dark_type is None:
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLETS} ADD COLUMN dark_beat_at TIMESTAMP WITH TIME ZONE"
        )
    elif dark_type == "timestamp without time zone":
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLETS} ALTER COLUMN dark_beat_at TYPE TIMESTAMP WITH TIME ZONE "
            "USING dark_beat_at AT TIME ZONE 'Europe/Kyiv'"
        )
        print(f"[МІГРАЦІЯ] {TABLETS}.dark_beat_at: час без поясу прочитано як київський")
    elif dark_type != "timestamp with time zone":
        conn.exec_driver_sql(f"ALTER TABLE {TABLETS} DROP COLUMN dark_beat_at")
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLETS} ADD COLUMN dark_beat_at TIMESTAMP WITH TIME ZONE"
        )
        print(f"[МІГРАЦІЯ] {TABLETS}.dark_beat_at: стовпчик іншого типу замінено")


def _screens_table(conn) -> None:
    if _exists(conn, SCREENS):
        print(f"[МІГРАЦІЯ] Таблиця {SCREENS} вже є")
        for statement in SCREENS_ADD_COLUMNS:
            conn.exec_driver_sql(statement)
        _screens_types(conn)
        _adopt_key(conn, SCREENS)
        hours = _count(
            conn,
            f"UPDATE {SCREENS} SET on_at = '07:00', off_at = '19:00' "
            "WHERE on_at IS NULL OR off_at IS NULL OR NOT (on_at < off_at)",
        )
        override = _count(
            conn,
            f"UPDATE {SCREENS} SET override = NULL, override_until = NULL "
            "WHERE override IS NOT NULL AND override NOT IN ('on', 'off')",
        )
        until = _count(
            conn,
            f"UPDATE {SCREENS} SET override_until = NULL "
            "WHERE override_until IS NOT NULL AND override IS NULL",
        )
        weekdays = _count(
            conn,
            f"UPDATE {SCREENS} SET weekdays = 63 "
            "WHERE weekdays IS NULL OR weekdays NOT BETWEEN 0 AND 127",
        )
        schedule = _count(
            conn, f"UPDATE {SCREENS} SET by_schedule = true WHERE by_schedule IS NULL"
        )
        stranger = _count(
            conn,
            f"UPDATE {SCREENS} SET updated_by_id = NULL WHERE updated_by_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.id = updated_by_id)",
        )
        print(
            f"[МІГРАЦІЯ] {SCREENS}: години за замовчуванням {hours}; ручне слово прибрано "
            f"{override}; кінець без ручного прибрано {until}; дні за замовчуванням "
            f"{weekdays}; розклад увімкнено {schedule}; невідомого автора прибрано {stranger}"
        )
        conn.exec_driver_sql(f"ALTER TABLE {SCREENS} ALTER COLUMN by_schedule SET DEFAULT true")
        conn.exec_driver_sql(f"ALTER TABLE {SCREENS} ALTER COLUMN by_schedule SET NOT NULL")
        conn.exec_driver_sql(f"ALTER TABLE {SCREENS} ALTER COLUMN on_at SET DEFAULT '07:00'")
        conn.exec_driver_sql(f"ALTER TABLE {SCREENS} ALTER COLUMN on_at SET NOT NULL")
        conn.exec_driver_sql(f"ALTER TABLE {SCREENS} ALTER COLUMN off_at SET DEFAULT '19:00'")
        conn.exec_driver_sql(f"ALTER TABLE {SCREENS} ALTER COLUMN off_at SET NOT NULL")
        conn.exec_driver_sql(f"ALTER TABLE {SCREENS} ALTER COLUMN weekdays SET DEFAULT 63")
        conn.exec_driver_sql(f"ALTER TABLE {SCREENS} ALTER COLUMN weekdays SET NOT NULL")
        present = _constraints(conn, SCREENS)
        for name, rule in (
            (CK_SCREENS_SINGLETON, "id = 1"),
            (CK_SCREENS_HOURS, HOURS_RULE),
            (CK_SCREENS_OVERRIDE, OVERRIDE_RULE),
            (CK_SCREENS_UNTIL, UNTIL_RULE),
            (CK_SCREENS_WEEKDAYS, WEEKDAYS_RULE),
        ):
            if name not in present:
                op.create_check_constraint(name, SCREENS, rule)
        if FK_SCREENS_BY not in present:
            op.create_foreign_key(
                FK_SCREENS_BY, SCREENS, "workers", ["updated_by_id"], ["id"], ondelete="SET NULL"
            )
    else:
        op.create_table(
            SCREENS,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("by_schedule", sa.Boolean(), server_default=sa.text("true"), nullable=False),
            sa.Column("on_at", sa.Time(), server_default=sa.text("'07:00'"), nullable=False),
            sa.Column("off_at", sa.Time(), server_default=sa.text("'19:00'"), nullable=False),
            sa.Column("weekdays", sa.SmallInteger(), server_default=sa.text("63"), nullable=False),
            sa.Column("override", sa.String(length=3), nullable=True),
            sa.Column("override_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "updated_by_id",
                sa.Integer(),
                sa.ForeignKey("workers.id", name=FK_SCREENS_BY, ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("updated_by_name", sa.String(length=120), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint("id = 1", name=CK_SCREENS_SINGLETON),
            sa.CheckConstraint(HOURS_RULE, name=CK_SCREENS_HOURS),
            sa.CheckConstraint(OVERRIDE_RULE, name=CK_SCREENS_OVERRIDE),
            sa.CheckConstraint(UNTIL_RULE, name=CK_SCREENS_UNTIL),
            sa.CheckConstraint(WEEKDAYS_RULE, name=CK_SCREENS_WEEKDAYS),
        )
        print(f"[МІГРАЦІЯ] Таблиця розкладу екранів готова: {SCREENS}")
    conn.exec_driver_sql(f"INSERT INTO {SCREENS} (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
    row = conn.exec_driver_sql(
        f"SELECT to_char(on_at, 'HH24:MI'), to_char(off_at, 'HH24:MI'), weekdays, by_schedule "
        f"FROM {SCREENS} WHERE id = 1"
    ).one()
    print(
        f"[МІГРАЦІЯ] Екрани планшетів: {row[0]}–{row[1]}, дні {row[2]}, "
        + ("за розкладом" if row[3] else "розклад вимкнено")
    )


def _shell_table(conn) -> None:
    if _exists(conn, SHELL):
        print(f"[МІГРАЦІЯ] Таблиця {SHELL} вже є")
        for statement in SHELL_ADD_COLUMNS:
            conn.exec_driver_sql(statement)
        _adopt_key(conn, SHELL)
        # A record of the wrong kind cannot be checked by the shell at all. Its
        # columns are cleared before their types are fixed, so nothing is cast.
        wrong = 0
        for column, kind in (
            ("pin_salt", "bytea"),
            ("pin_hash", "bytea"),
            ("pin_iterations", "integer"),
            ("pin_set_at", "timestamp with time zone"),
        ):
            if _column_type(conn, SHELL, column) != kind:
                wrong += 1
        if wrong:
            conn.exec_driver_sql(f"DELETE FROM {SHELL}")
            for statement in (
                f"ALTER TABLE {SHELL} DROP COLUMN pin_salt",
                f"ALTER TABLE {SHELL} DROP COLUMN pin_hash",
                f"ALTER TABLE {SHELL} DROP COLUMN pin_iterations",
                f"ALTER TABLE {SHELL} DROP COLUMN pin_set_at",
                f"ALTER TABLE {SHELL} ADD COLUMN pin_salt BYTEA",
                f"ALTER TABLE {SHELL} ADD COLUMN pin_hash BYTEA",
                f"ALTER TABLE {SHELL} ADD COLUMN pin_iterations INTEGER",
                f"ALTER TABLE {SHELL} ADD COLUMN pin_set_at TIMESTAMP WITH TIME ZONE",
            ):
                conn.exec_driver_sql(statement)
            print(f"[МІГРАЦІЯ] {SHELL}: запис PIN іншого типу стерто ({wrong} стовпчиків)")
        cleared = _count(
            conn,
            f"UPDATE {SHELL} SET pin_salt = NULL, pin_hash = NULL, pin_iterations = NULL, "
            f"pin_set_at = NULL, pin_set_by_id = NULL WHERE NOT ({WHOLE_RULE}) "
            f"OR NOT ({ROUNDS_RULE})",
        )
        stranger = _count(
            conn,
            f"UPDATE {SHELL} SET pin_set_by_id = NULL WHERE pin_set_by_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.id = pin_set_by_id)",
        )
        print(
            f"[МІГРАЦІЯ] {SHELL}: неповний чи хибний запис PIN стерто ({cleared}); "
            f"невідомого автора прибрано {stranger}"
        )
        present = _constraints(conn, SHELL)
        for name, rule in (
            (CK_SHELL_SINGLETON, "id = 1"),
            (CK_SHELL_WHOLE, WHOLE_RULE),
            (CK_SHELL_ROUNDS, ROUNDS_RULE),
        ):
            if name not in present:
                op.create_check_constraint(name, SHELL, rule)
        if FK_SHELL_BY not in present:
            op.create_foreign_key(
                FK_SHELL_BY, SHELL, "workers", ["pin_set_by_id"], ["id"], ondelete="SET NULL"
            )
    else:
        op.create_table(
            SHELL,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("pin_salt", sa.LargeBinary(), nullable=True),
            sa.Column("pin_hash", sa.LargeBinary(), nullable=True),
            sa.Column("pin_iterations", sa.Integer(), nullable=True),
            sa.Column("pin_set_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "pin_set_by_id",
                sa.Integer(),
                sa.ForeignKey("workers.id", name=FK_SHELL_BY, ondelete="SET NULL"),
                nullable=True,
            ),
            sa.CheckConstraint("id = 1", name=CK_SHELL_SINGLETON),
            sa.CheckConstraint(WHOLE_RULE, name=CK_SHELL_WHOLE),
            sa.CheckConstraint(ROUNDS_RULE, name=CK_SHELL_ROUNDS),
        )
        print(f"[МІГРАЦІЯ] Таблиця сервісного PIN планшетів готова: {SHELL}")
    conn.exec_driver_sql(f"INSERT INTO {SHELL} (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
    has_pin = conn.exec_driver_sql(
        f"SELECT pin_hash IS NOT NULL FROM {SHELL} WHERE id = 1"
    ).scalar()
    print(
        "[МІГРАЦІЯ] Сервісний PIN планшетів: "
        + ("встановлено (так стояло до розгортання)" if has_pin else "не встановлено")
    )


def upgrade() -> None:
    conn = op.get_bind()
    _tablet_columns(conn)
    _screens_table(conn)
    _shell_table(conn)


def downgrade() -> None:
    op.execute(f"DROP TABLE IF EXISTS {SHELL}")
    op.execute(f"DROP TABLE IF EXISTS {SCREENS}")
    op.execute(f"ALTER TABLE {TABLETS} DROP COLUMN IF EXISTS dark_beat_at")
    op.execute(f"ALTER TABLE {TABLETS} DROP COLUMN IF EXISTS screen_on")
