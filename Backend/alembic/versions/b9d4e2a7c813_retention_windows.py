"""How long the plant keeps each kind of record, as a choice per kind: `retention_windows`

Revision ID: b9d4e2a7c813
Revises: e6b2c9f4a713
Create Date: 2026-10-16

Item «Ш-5» (the owner's words of 16.10.2026: a finer setting per kind of data,
the card for «Керівник зміни», «Директор», «Програміст» only, and
«никогда не удалять» a value a person can pick). One row per kind somebody chose:

  * `kind` VARCHAR(32), the key -- the registry's code (`exported_shifts`,
    `attendance_history`, `worker_journal`, `cosmetic_journal`, `sessions`,
    `absent_devices`); no CHECK on it, a kind the registry no longer knows is
    ignored by the code and named in its log;
  * `days` INTEGER NULL -- **NULL is «назавжди»**; one CHECK,
    `ck_retention_windows_days`, 1-3650 or NULL (the per-kind floors are the
    registry's, refused by the service in the kind's own words);
  * `changed_at`, `changed_by_id` -- who chose it and when; `changed_by_id` NULL
    is «з міграції».

**No row is the kind's default.** The four business kinds default to forever
and get no row: nothing business is deleted after the deploy until somebody
chooses a window (the owner's answer of 16.10.2026 ≈ 12:30). The two technical
kinds are seeded with what the code ran on that morning: `sessions` from
`retention_settings.session_history_days`, `absent_devices` = 30 (the constant
`device_admin.DEVICE_FORGET_DAYS`). A database built from the models, with no
`retention_settings`, seeds `sessions` = 30.

**`retention_settings` is dropped here** -- the «next migration bundle» «Ш-1»
named for its three unread columns is this one.

**Repair, then constrain (invariant 10).** A `retention_windows` somebody made by
hand is adopted, never refused:

  * a row with no kind, or a kind longer than 32 characters, cannot be any kind
    and goes; a kind held twice is kept once (the first row);
  * a `days` that is not a whole number, or lies outside 1-3650, is EMPTIED to
    NULL with a line naming the kind and the value -- emptied, never clamped:
    the direction nothing is lost in is «назавжди»;
  * a business kind's row is emptied too: the code never read this table before
    this revision, so no person chose that window on the site, and the owner's
    rule is that nothing business is deleted until somebody does;
  * the two technical rows take the values the code ran on, whatever the hand
    table said -- the deploy changes nothing;
  * a `changed_by_id` naming nobody is emptied; then NOT NULL, the key, the
    foreign key and the CHECK.

**The downgrade recreates `retention_settings` as a4c6e8f1d257 made it** -- four
columns, five CHECKs -- with `session_history_days` from the `sessions` row
(clamped into 7-365; «назавжди» becomes 365, the longest the old card allowed,
and 30 when there is no row), the three business columns 60 / 60 / 30 (unread
one release back, as since «Ш-1»), and names every choice that goes with the
table.

Every value is spelled out rather than imported from `core.*` or `services.*`:
a migration has to reproduce 16 October 2026 forever. Every SQL string
interpolates constants only (M2-20l), so `test_sql_surface.py` needs no entry.
The work is done by `apply(conn)` and `revert(conn)` over a plain connection,
so `tests/test_sh_schema.py` runs the same code the deploy runs, inside its own
rolled-back transaction.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b9d4e2a7c813"
down_revision: str | None = "e6b2c9f4a713"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "retention_windows"
OLD = "retention_settings"
CK_DAYS = "ck_retention_windows_days"
PK = "retention_windows_pkey"
FK_ACTOR = "retention_windows_changed_by_id_fkey"
DAYS_CHECK = "days IS NULL OR days BETWEEN 1 AND 3650"

# The registry as it stood on 16.10.2026, spelled out.
BUSINESS_KINDS = ("exported_shifts", "attendance_history", "worker_journal", "cosmetic_journal")
SESSIONS = "sessions"
ABSENT_DEVICES = "absent_devices"
SESSIONS_FALLBACK = 30
DEVICES_SEED = 30

# A whole number typed as text, the only text a `days` can be read from.
WHOLE_NUMBER = r"^\s*-?[0-9]{1,9}\s*$"

CREATE_TABLE = f"""
CREATE TABLE {TABLE} (
    kind VARCHAR(32) NOT NULL,
    days INTEGER NULL,
    changed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    changed_by_id INTEGER NULL,
    CONSTRAINT {PK} PRIMARY KEY (kind),
    CONSTRAINT {FK_ACTOR} FOREIGN KEY (changed_by_id) REFERENCES workers (id) ON DELETE SET NULL,
    CONSTRAINT {CK_DAYS} CHECK ({DAYS_CHECK})
)
"""

ADD_COLUMNS = (
    f"ALTER TABLE {TABLE} "
    "ADD COLUMN IF NOT EXISTS kind TEXT, "
    "ADD COLUMN IF NOT EXISTS days INTEGER, "
    "ADD COLUMN IF NOT EXISTS changed_at TIMESTAMP WITH TIME ZONE DEFAULT now(), "
    "ADD COLUMN IF NOT EXISTS changed_by_id INTEGER"
)
DROP_CHECK = f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CK_DAYS}"

COLUMN_TYPE = (
    "SELECT data_type FROM information_schema.columns "
    "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
)
TABLE_EXISTS = "SELECT to_regclass(:t) IS NOT NULL"

# `days` held as something other than an integer: name what cannot be read,
# then convert -- what is not a whole number becomes NULL.
UNREADABLE_DAYS = (
    f"SELECT kind, CAST(days AS text) FROM {TABLE} "
    "WHERE days IS NOT NULL AND CAST(days AS text) !~ :rule"
)
DAYS_TO_INTEGER = (
    f"ALTER TABLE {TABLE} ALTER COLUMN days TYPE INTEGER USING CASE "
    "WHEN CAST(days AS text) ~ '^[[:space:]]*-?[0-9]{1,9}[[:space:]]*$' "
    "THEN trim(CAST(days AS text))::integer END"
)
ACTOR_TO_INTEGER = (
    f"ALTER TABLE {TABLE} ALTER COLUMN changed_by_id TYPE INTEGER USING CASE "
    "WHEN CAST(changed_by_id AS text) ~ '^[[:space:]]*[0-9]{1,9}[[:space:]]*$' "
    "THEN trim(CAST(changed_by_id AS text))::integer END"
)
STAMP_FROM_TIMESTAMP = (
    f"ALTER TABLE {TABLE} ALTER COLUMN changed_at TYPE TIMESTAMP WITH TIME ZONE "
    "USING CAST(changed_at AS timestamp with time zone)"
)
STAMP_UNREADABLE = (
    f"ALTER TABLE {TABLE} ALTER COLUMN changed_at TYPE TIMESTAMP WITH TIME ZONE USING NULL"
)
KIND_TO_TEXT = f"ALTER TABLE {TABLE} ALTER COLUMN kind TYPE TEXT USING CAST(kind AS text)"

NO_KIND = f"DELETE FROM {TABLE} WHERE kind IS NULL OR trim(kind) = '' OR length(kind) > 32"
TRIM_KIND = f"UPDATE {TABLE} SET kind = trim(kind) WHERE kind <> trim(kind)"
# Before the trim, comparing trimmed: an UPDATE moves a row's ctid, and «the
# first row» has to mean the order the hand table was written in.
TWIN_KINDS = (
    f"DELETE FROM {TABLE} t USING {TABLE} keep "
    "WHERE trim(t.kind) = trim(keep.kind) AND keep.ctid < t.ctid"
)
OUT_OF_RANGE = (
    f"WITH found AS (SELECT ctid AS row_id, kind, days AS was FROM {TABLE} "
    "WHERE days IS NOT NULL AND days NOT BETWEEN 1 AND 3650) "
    f"UPDATE {TABLE} t SET days = NULL FROM found WHERE t.ctid = found.row_id "
    "RETURNING found.kind, found.was"
)
BUSINESS_CHOSEN_BY_HAND = (
    f"WITH found AS (SELECT ctid AS row_id, kind, days AS was FROM {TABLE} "
    "WHERE days IS NOT NULL AND kind = ANY(:kinds)) "
    f"UPDATE {TABLE} t SET days = NULL FROM found WHERE t.ctid = found.row_id "
    "RETURNING found.kind, found.was"
)
ACTOR_NAMING_NOBODY = (
    f"UPDATE {TABLE} t SET changed_by_id = NULL WHERE changed_by_id IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.id = t.changed_by_id)"
)
EMPTY_STAMP = f"UPDATE {TABLE} SET changed_at = now() WHERE changed_at IS NULL"
CONSTRAIN = (
    f"ALTER TABLE {TABLE} "
    "ALTER COLUMN kind TYPE VARCHAR(32), "
    "ALTER COLUMN kind SET NOT NULL, "
    "ALTER COLUMN changed_at SET DEFAULT now(), "
    "ALTER COLUMN changed_at SET NOT NULL"
)
# A key somebody put on another column (an `id SERIAL`, say) is replaced: the
# kind is what every read and every upsert finds a row by.
PRIMARY_KEY = (
    "SELECT c.conname, array_agg(a.attname::text ORDER BY a.attname) FROM pg_constraint c "
    "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
    "WHERE c.conrelid = to_regclass(:t) AND c.contype = 'p' GROUP BY c.conname"
)
# The name is whatever the hand table's author got, so the block reads it from
# the catalogue itself: nothing fetched is ever interpolated into SQL (M2-20l).
DROP_PRIMARY_KEY = f"""
DO $$
DECLARE found text;
BEGIN
    SELECT conname INTO found FROM pg_constraint
        WHERE conrelid = 'public.{TABLE}'::regclass AND contype = 'p';
    IF found IS NOT NULL THEN
        EXECUTE 'ALTER TABLE {TABLE} DROP CONSTRAINT ' || quote_ident(found);
    END IF;
END $$
"""
ADD_PRIMARY_KEY = f"ALTER TABLE {TABLE} ADD CONSTRAINT {PK} PRIMARY KEY (kind)"
HAS_ACTOR_KEY = (
    "SELECT count(*) FROM pg_constraint c "
    "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
    "WHERE c.conrelid = to_regclass(:t) AND c.contype = 'f' AND a.attname = 'changed_by_id'"
)
ADD_ACTOR_KEY = (
    f"ALTER TABLE {TABLE} ADD CONSTRAINT {FK_ACTOR} FOREIGN KEY (changed_by_id) "
    "REFERENCES workers (id) ON DELETE SET NULL"
)
ADD_CHECK = f"ALTER TABLE {TABLE} ADD CONSTRAINT {CK_DAYS} CHECK ({DAYS_CHECK})"

OLD_SESSION_DAYS = f"SELECT session_history_days FROM {OLD} WHERE id = 1"
TECHNICAL_ROW = (
    f"INSERT INTO {TABLE} (kind, days, changed_at, changed_by_id) "
    "VALUES (:kind, :days, now(), NULL) "
    "ON CONFLICT (kind) DO UPDATE SET days = EXCLUDED.days, changed_at = now(), "
    "changed_by_id = NULL"
)
WAS_THERE = f"SELECT days FROM {TABLE} WHERE kind = :kind"
DROP_OLD = f"DROP TABLE IF EXISTS {OLD}"

# The downgrade: `retention_settings` exactly as a4c6e8f1d257 made it.
CREATE_OLD = f"""
CREATE TABLE {OLD} (
    id INTEGER NOT NULL PRIMARY KEY,
    shift_days INTEGER NOT NULL DEFAULT 60,
    worker_journal_days INTEGER NOT NULL DEFAULT 60,
    cosmetic_journal_days INTEGER NOT NULL DEFAULT 30,
    session_history_days INTEGER NOT NULL DEFAULT 30,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    CONSTRAINT ck_retention_settings_singleton CHECK (id = 1),
    CONSTRAINT ck_retention_settings_shift_days CHECK (shift_days BETWEEN 30 AND 3650),
    CONSTRAINT ck_retention_settings_worker_journal_days
        CHECK (worker_journal_days BETWEEN 30 AND 3650),
    CONSTRAINT ck_retention_settings_cosmetic_journal_days
        CHECK (cosmetic_journal_days BETWEEN 7 AND 3650),
    CONSTRAINT ck_retention_settings_session_history_days
        CHECK (session_history_days BETWEEN 7 AND 365)
)
"""
OLD_ROW = (
    f"INSERT INTO {OLD} (id, shift_days, worker_journal_days, cosmetic_journal_days, "
    "session_history_days) VALUES (1, 60, 60, 30, :sessions)"
)
CHOICES = f"SELECT kind, days FROM {TABLE} ORDER BY kind"
DROP_NEW = f"DROP TABLE IF EXISTS {TABLE}"

OLD_FLOOR = 7
OLD_CEILING = 365


def _exists(conn, table: str) -> bool:
    return bool(conn.execute(sa.text(TABLE_EXISTS), {"t": f"public.{table}"}).scalar())


def _column_type(conn, column: str) -> str | None:
    return conn.execute(sa.text(COLUMN_TYPE), {"t": TABLE, "c": column}).scalar()


def _days_words(days: int | None) -> str:
    return "назавжди" if days is None else f"{days} дн."


# ==============================================================================
# upgrade
# ==============================================================================


def adopt(conn) -> None:
    """A hand-made `retention_windows` brought to the canon: columns, values, constraints."""
    print(f"[МІГРАЦІЯ] Таблиця {TABLE} уже є — приводимо її до канону")
    conn.exec_driver_sql(DROP_CHECK)
    conn.exec_driver_sql(ADD_COLUMNS)

    if _column_type(conn, "kind") not in ("text", "character varying"):
        conn.exec_driver_sql(KIND_TO_TEXT)
    gone = conn.exec_driver_sql(NO_KIND).rowcount
    if gone:
        print(f"[МІГРАЦІЯ] {TABLE}: рядків без виду записів видалено: {gone}")
    twins = conn.exec_driver_sql(TWIN_KINDS).rowcount
    if twins:
        print(f"[МІГРАЦІЯ] {TABLE}: повторів одного виду видалено (залишено перший): {twins}")
    conn.exec_driver_sql(TRIM_KIND)

    if _column_type(conn, "days") != "integer":
        for kind, value in conn.execute(sa.text(UNREADABLE_DAYS), {"rule": WHOLE_NUMBER}):
            print(f"[МІГРАЦІЯ] {TABLE}.{kind}: «{value}» не є числом днів — записано «назавжди»")
        conn.exec_driver_sql(DAYS_TO_INTEGER)
    for kind, was in conn.exec_driver_sql(OUT_OF_RANGE):
        print(f"[МІГРАЦІЯ] {TABLE}.{kind}: {was} поза межами 1–3650 днів — записано «назавжди»")
    for kind, was in conn.execute(
        sa.text(BUSINESS_CHOSEN_BY_HAND), {"kinds": list(BUSINESS_KINDS)}
    ):
        print(
            f"[МІГРАЦІЯ] {TABLE}.{kind}: {was} дн. записано не на сайті — ділові записи "
            "зберігаються назавжди, поки вікно не вибере людина: записано «назавжди»"
        )

    if _column_type(conn, "changed_by_id") != "integer":
        conn.exec_driver_sql(ACTOR_TO_INTEGER)
    nobody = conn.exec_driver_sql(ACTOR_NAMING_NOBODY).rowcount
    if nobody:
        print(f"[МІГРАЦІЯ] {TABLE}: посилань на неіснуючих людей очищено: {nobody}")

    stamp = _column_type(conn, "changed_at")
    if stamp in ("timestamp without time zone", "date"):
        conn.exec_driver_sql(STAMP_FROM_TIMESTAMP)
    elif stamp != "timestamp with time zone":
        conn.exec_driver_sql(STAMP_UNREADABLE)
    conn.exec_driver_sql(EMPTY_STAMP)

    conn.exec_driver_sql(CONSTRAIN)
    key = conn.execute(sa.text(PRIMARY_KEY), {"t": f"public.{TABLE}"}).first()
    if key is not None and list(key[1]) != ["kind"]:
        conn.exec_driver_sql(DROP_PRIMARY_KEY)
        print(f"[МІГРАЦІЯ] {TABLE}: ключ таблиці перенесено на вид записів")
        key = None
    if key is None:
        conn.exec_driver_sql(ADD_PRIMARY_KEY)
    if not conn.execute(sa.text(HAS_ACTOR_KEY), {"t": f"public.{TABLE}"}).scalar():
        conn.exec_driver_sql(ADD_ACTOR_KEY)
    conn.exec_driver_sql(ADD_CHECK)


def _carried_session_days(conn) -> int:
    """`retention_settings.session_history_days`, or 30 where there is none to read."""
    if not _exists(conn, OLD):
        print(
            f"[МІГРАЦІЯ] Таблиці {OLD} немає — історія сеансів зберігатиметься "
            f"{SESSIONS_FALLBACK} днів, як за замовчуванням"
        )
        return SESSIONS_FALLBACK
    days = conn.exec_driver_sql(OLD_SESSION_DAYS).scalar()
    if days is None:
        print(
            f"[МІГРАЦІЯ] У {OLD} немає рядка — історія сеансів зберігатиметься "
            f"{SESSIONS_FALLBACK} днів, як за замовчуванням"
        )
        return SESSIONS_FALLBACK
    return int(days)


def _technical_row(conn, kind: str, days: int) -> None:
    was = conn.execute(sa.text(WAS_THERE), {"kind": kind}).first()
    conn.execute(sa.text(TECHNICAL_ROW), {"kind": kind, "days": days})
    if was is not None and was[0] != days:
        print(
            f"[МІГРАЦІЯ] {TABLE}.{kind}: {_days_words(was[0])} замінено на {days} дн. — "
            "те, що діяло досі"
        )


def apply(conn) -> None:
    """The whole upgrade, on a plain connection (the test runs it too)."""
    if _exists(conn, TABLE):
        adopt(conn)
    else:
        conn.exec_driver_sql(CREATE_TABLE)

    sessions = _carried_session_days(conn)
    _technical_row(conn, SESSIONS, sessions)
    _technical_row(conn, ABSENT_DEVICES, DEVICES_SEED)
    conn.exec_driver_sql(DROP_OLD)
    print(
        "[МІГРАЦІЯ] Вікна зберігання — окремо для кожного виду записів: ділові записи "
        f"зберігаються назавжди, історія сеансів {sessions} дн., зниклі пристрої "
        f"{DEVICES_SEED} дн. — те саме, що діяло досі; таблицю {OLD} видалено"
    )


def upgrade() -> None:
    apply(op.get_bind())


# ==============================================================================
# downgrade
# ==============================================================================


def _old_session_days(choices: dict[str, int | None]) -> int:
    if SESSIONS not in choices:
        return SESSIONS_FALLBACK
    days = choices[SESSIONS]
    if days is None:
        print(
            f"[МІГРАЦІЯ] Історія сеансів «назавжди» не вміщується у {OLD} — записано "
            f"{OLD_CEILING} дн., найдовше, що там можна"
        )
        return OLD_CEILING
    kept = min(max(days, OLD_FLOOR), OLD_CEILING)
    if kept != days:
        print(
            f"[МІГРАЦІЯ] Історія сеансів {days} дн. поза межами {OLD_FLOOR}–{OLD_CEILING} — "
            f"записано {kept} дн."
        )
    return kept


def revert(conn) -> None:
    """The whole downgrade, on a plain connection (the test runs it too)."""
    choices: dict[str, int | None] = {}
    if _exists(conn, TABLE):
        choices = {row[0]: row[1] for row in conn.exec_driver_sql(CHOICES)}
    sessions = _old_session_days(choices)

    conn.exec_driver_sql(DROP_OLD)
    conn.exec_driver_sql(CREATE_OLD)
    conn.execute(sa.text(OLD_ROW), {"sessions": sessions})

    # One release back the business kinds are kept for all time («Ш-1») and
    # absent devices are forgotten at the constant 30 days: every other
    # choice goes with the table, and each is named.
    for kind, days in choices.items():
        if kind == SESSIONS or (kind == ABSENT_DEVICES and days == DEVICES_SEED):
            continue
        print(f"[МІГРАЦІЯ] Буде втрачено вікно «{kind}»: {_days_words(days)}")
    conn.exec_driver_sql(DROP_NEW)
    print(f"[МІГРАЦІЯ] {OLD} відновлено: історія сеансів {sessions} дн.")


def downgrade() -> None:
    revert(op.get_bind())
