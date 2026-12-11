"""The assistant looks on the internet when asked to («ПМ-2b», P-195.4, P-195.5)

Revision ID: e8c4a2f7d193
Revises: d3a7f1c9e254
Create Date: 2026-12-11

The engineering assistant gets «Де шукати»: a question is asked «У панелі» or
«В інтернеті», and an answer of the second kind runs the API's web search,
behind its own switch, a plant-wide daily cap, and the pages it cites.

  * `assistant_settings`: `web_search_enabled` (false: it ships off),
    `web_searches_per_day` (30, 1..500), `price_per_thousand_searches` (NULL).
  * `assistant_usage_days.web_searches` (0): the cap is checked against it.
  * `assistant_messages`: `source` of a question ('panel' | 'web', NULL for
    every answer and every question asked before this), `web_searches` of an
    answer (0), `sources` (JSONB, one to eight `{title, url}`, NULL).
  * `ck_assistant_messages_error` takes a third code, `web_off`: the service
    refused the search because the organisation has it disabled.

**Repair, then constrain (invariant 10).** The columns are new, so on the plant
there is nothing to repair; they are still adopted rather than created, because
a column is the easiest thing in a plan to add by hand:

  * each column is added only where it is missing, and made its type (a
    `sources` column of plain JSON is converted; one of any other type is made
    anew, said in the deploy log);
  * a NULL count or switch takes its default, a negative count is 0, a cap
    outside 1..500 is 30, a price that is not above zero is NULL, a source that
    is not one of the two (or stands on an answer) is NULL, a `sources` value
    that is not a list of one to eight is NULL, an error code outside the three
    is `unavailable` (the general failure) -- each counted in the deploy log;
  * only then the defaults, NOT NULL and the CHECKs.

**The downgrade** turns every `web_off` answer into `unavailable` first,
counted, so the two-code CHECK it restores holds; then drops the CHECKs and the
columns. The searches counted and the pages cited go with them.

No SQL here is built from anything but the constants below (`docs/database.md`
rule 4).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e8c4a2f7d193"
down_revision: str | Sequence[str] | None = "d3a7f1c9e254"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETTINGS = "assistant_settings"
DAYS = "assistant_usage_days"
MESSAGES = "assistant_messages"

ERROR = "ck_assistant_messages_error"
SOURCE = "ck_assistant_messages_source"
MESSAGE_SEARCHES = "ck_assistant_messages_web_searches"
SOURCES = "ck_assistant_messages_sources"
DAY_SEARCHES = "ck_assistant_usage_days_web_searches"
CAP = "ck_assistant_settings_web_searches"
PRICE = "ck_assistant_settings_search_price"

ERROR_CHECK = "error_code IS NULL OR error_code IN ('no_key', 'unavailable', 'web_off')"
ERROR_CHECK_BEFORE = "error_code IS NULL OR error_code IN ('no_key', 'unavailable')"
SOURCE_CHECK = "source IS NULL OR (role = 'user' AND source IN ('panel', 'web'))"
SOURCES_CHECK = (
    "sources IS NULL OR CASE WHEN jsonb_typeof(sources) = 'array' "
    "THEN jsonb_array_length(sources) BETWEEN 1 AND 8 ELSE false END"
)
CAP_CHECK = "web_searches_per_day BETWEEN 1 AND 500"
PRICE_CHECK = "price_per_thousand_searches IS NULL OR price_per_thousand_searches > 0"

# Each CHECK as the statements that drop it and add it again: built here from
# the constants, so no statement below interpolates anything.
CHECKS = (
    (SETTINGS, CAP, CAP_CHECK),
    (SETTINGS, PRICE, PRICE_CHECK),
    (DAYS, DAY_SEARCHES, "web_searches >= 0"),
    (MESSAGES, MESSAGE_SEARCHES, "web_searches >= 0"),
    (MESSAGES, SOURCE, SOURCE_CHECK),
    (MESSAGES, SOURCES, SOURCES_CHECK),
    (MESSAGES, ERROR, ERROR_CHECK),
)
DROP_CHECK = {
    name: f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}" for table, name, _ in CHECKS
}
ADD_CHECK = {
    name: f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check})"
    for table, name, check in CHECKS
}
ADD_ERROR_BEFORE = f"ALTER TABLE {MESSAGES} ADD CONSTRAINT {ERROR} CHECK ({ERROR_CHECK_BEFORE})"
# A hand-made count of another type: digits are kept, anything else is NULL
# and repaired below.
RETYPE_INTEGER = {
    (table, column): (
        f"ALTER TABLE {table} ALTER COLUMN {column} TYPE INTEGER USING "
        f"CASE WHEN {column}::text ~ '^-?[0-9]{{1,9}}$' THEN {column}::text::integer END"
    )
    for table, column in (
        (SETTINGS, "web_searches_per_day"),
        (DAYS, "web_searches"),
        (MESSAGES, "web_searches"),
    )
}

COLUMN_TYPE = (
    "SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
    "AND table_name = :table AND column_name = :column"
)


def _type_of(conn, table: str, column: str) -> str | None:
    import sqlalchemy as sa

    return conn.execute(sa.text(COLUMN_TYPE), {"table": table, "column": column}).scalar()


def _count(conn, sql: str) -> int:
    return int(conn.exec_driver_sql(sql).rowcount or 0)


def upgrade() -> None:
    conn = op.get_bind()

    # --- the columns, adopted where somebody made them by hand ---------------
    conn.exec_driver_sql(
        f"ALTER TABLE {SETTINGS} ADD COLUMN IF NOT EXISTS web_search_enabled BOOLEAN"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {SETTINGS} ADD COLUMN IF NOT EXISTS web_searches_per_day INTEGER"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {SETTINGS} ADD COLUMN IF NOT EXISTS price_per_thousand_searches "
        "NUMERIC(12, 4)"
    )
    conn.exec_driver_sql(f"ALTER TABLE {DAYS} ADD COLUMN IF NOT EXISTS web_searches INTEGER")
    conn.exec_driver_sql(f"ALTER TABLE {MESSAGES} ADD COLUMN IF NOT EXISTS source VARCHAR(10)")
    conn.exec_driver_sql(f"ALTER TABLE {MESSAGES} ADD COLUMN IF NOT EXISTS web_searches INTEGER")
    conn.exec_driver_sql(f"ALTER TABLE {MESSAGES} ADD COLUMN IF NOT EXISTS sources JSONB")

    # A hand-made column of another type: text that reads as the value is
    # kept, anything else becomes NULL and is repaired below.
    if _type_of(conn, SETTINGS, "web_search_enabled") != "boolean":
        conn.exec_driver_sql(
            f"ALTER TABLE {SETTINGS} ALTER COLUMN web_search_enabled TYPE BOOLEAN USING "
            "CASE WHEN lower(web_search_enabled::text) IN ('true', 't', '1', 'yes') THEN true "
            "WHEN lower(web_search_enabled::text) IN ('false', 'f', '0', 'no') THEN false END"
        )
    for (table, column), retype in RETYPE_INTEGER.items():
        if _type_of(conn, table, column) != "integer":
            conn.exec_driver_sql(retype)
    if _type_of(conn, SETTINGS, "price_per_thousand_searches") != "numeric":
        conn.exec_driver_sql(
            f"ALTER TABLE {SETTINGS} ALTER COLUMN price_per_thousand_searches TYPE NUMERIC(12, 4) "
            "USING CASE WHEN price_per_thousand_searches::text ~ '^[0-9]+([.][0-9]+)?$' "
            "THEN price_per_thousand_searches::text::numeric END"
        )
    if _type_of(conn, MESSAGES, "source") != "character varying":
        conn.exec_driver_sql(
            f"ALTER TABLE {MESSAGES} ALTER COLUMN source TYPE VARCHAR(10) "
            "USING left(source::text, 10)"
        )
    sources_type = _type_of(conn, MESSAGES, "sources")
    if sources_type == "json":
        conn.exec_driver_sql(
            f"ALTER TABLE {MESSAGES} ALTER COLUMN sources TYPE JSONB USING sources::jsonb"
        )
    elif sources_type != "jsonb":
        # Text that may not parse: the cited pages are a convenience under an
        # old answer, and the column is made anew rather than guessed at.
        conn.exec_driver_sql(f"ALTER TABLE {MESSAGES} DROP COLUMN sources")
        conn.exec_driver_sql(f"ALTER TABLE {MESSAGES} ADD COLUMN sources JSONB")
        print("[МІГРАЦІЯ] Джерела відповідей не JSON: колонку створено заново")

    # --- repair ---------------------------------------------------------------
    switches = _count(
        conn, f"UPDATE {SETTINGS} SET web_search_enabled = false WHERE web_search_enabled IS NULL"
    )
    caps = _count(
        conn,
        f"UPDATE {SETTINGS} SET web_searches_per_day = 30 "
        "WHERE web_searches_per_day IS NULL OR web_searches_per_day NOT BETWEEN 1 AND 500",
    )
    prices = _count(
        conn,
        f"UPDATE {SETTINGS} SET price_per_thousand_searches = NULL "
        "WHERE price_per_thousand_searches <= 0",
    )
    print(
        f"[МІГРАЦІЯ] Налаштування пошуку асистента виправлено: перемикач {switches}, "
        f"ліміт {caps}, ціна {prices}"
    )
    days = _count(
        conn,
        f"UPDATE {DAYS} SET web_searches = 0 WHERE web_searches IS NULL OR web_searches < 0",
    )
    counted = _count(
        conn,
        f"UPDATE {MESSAGES} SET web_searches = 0 WHERE web_searches IS NULL OR web_searches < 0",
    )
    print(f"[МІГРАЦІЯ] Лічильників пошуку виправлено: днів {days}, відповідей {counted}")
    sources = _count(
        conn,
        f"UPDATE {MESSAGES} SET source = NULL WHERE source IS NOT NULL "
        "AND (role <> 'user' OR source NOT IN ('panel', 'web'))",
    )
    pages = _count(
        conn,
        f"UPDATE {MESSAGES} SET sources = NULL WHERE sources IS NOT NULL AND NOT "
        "CASE WHEN jsonb_typeof(sources) = 'array' "
        "THEN jsonb_array_length(sources) BETWEEN 1 AND 8 ELSE false END",
    )
    errors = _count(
        conn,
        f"UPDATE {MESSAGES} SET error_code = 'unavailable' WHERE error_code IS NOT NULL "
        "AND error_code NOT IN ('no_key', 'unavailable', 'web_off')",
    )
    print(
        f"[МІГРАЦІЯ] Повідомлень асистента виправлено: «Де шукати» {sources}, "
        f"джерела {pages}, коди помилок {errors}"
    )

    # --- constrain ------------------------------------------------------------
    conn.exec_driver_sql(
        f"ALTER TABLE {SETTINGS} ALTER COLUMN web_search_enabled SET DEFAULT false, "
        "ALTER COLUMN web_search_enabled SET NOT NULL, "
        "ALTER COLUMN web_searches_per_day SET DEFAULT 30, "
        "ALTER COLUMN web_searches_per_day SET NOT NULL"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {DAYS} ALTER COLUMN web_searches SET DEFAULT 0, "
        "ALTER COLUMN web_searches SET NOT NULL"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {MESSAGES} ALTER COLUMN web_searches SET DEFAULT 0, "
        "ALTER COLUMN web_searches SET NOT NULL"
    )
    for _table, name, _check in CHECKS:
        conn.exec_driver_sql(DROP_CHECK[name])
        conn.exec_driver_sql(ADD_CHECK[name])


def downgrade() -> None:
    conn = op.get_bind()
    turned = _count(
        conn,
        f"UPDATE {MESSAGES} SET error_code = 'unavailable' WHERE error_code = 'web_off'",
    )
    print(f"[МІГРАЦІЯ] Відповідей «пошук вимкнено» записано як недоступні: {turned}")
    for _table, name, _check in CHECKS:
        conn.exec_driver_sql(DROP_CHECK[name])
    conn.exec_driver_sql(ADD_ERROR_BEFORE)
    conn.exec_driver_sql(
        f"ALTER TABLE {SETTINGS} DROP COLUMN IF EXISTS web_search_enabled, "
        "DROP COLUMN IF EXISTS web_searches_per_day, "
        "DROP COLUMN IF EXISTS price_per_thousand_searches"
    )
    conn.exec_driver_sql(f"ALTER TABLE {DAYS} DROP COLUMN IF EXISTS web_searches")
    conn.exec_driver_sql(
        f"ALTER TABLE {MESSAGES} DROP COLUMN IF EXISTS source, "
        "DROP COLUMN IF EXISTS web_searches, DROP COLUMN IF EXISTS sources"
    )
