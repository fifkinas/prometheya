"""The assistant's three presets, its models with their prices, the money of each answer («ПМ-3», P-214)

Revision ID: c3d8f1a6b294
Revises: a9c4e7b2d815
Create Date: 2026-12-17

The composer's «Модель» and «Рівень роздумів» give way to three presets
(«Повсякденні задачі», «Інженерні рішення», «Найскладніші задачі»), each a
model family and a level; the family is resolved to a model id when a
question is asked (A1). The models live in a table, so a newer one needs no
migration (A4), and every answer stores its own price from the usage the
service reported (A3). The month has a limit in dollars (A5).

  * `assistant_models`: one row per model id, its family, the name a person
    reads, four prices per million tokens (input, output, cache write, cache
    read), `is_current` with ONE current model per family (a partial unique
    index), when the service released it, the last trial of the daily check
    and who changed the row last. Seeded with today's three models, current,
    at the prices of the `claude-api` skill's model table (cached
    2026-11-03): Sonnet 5.5 2 / 10 / 2,50 / 0,10; Opus 5.5 4 / 20 / 5 / 0,20;
    Fable 5.2 8 / 40 / 10 / 0,20.
  * `ck_assistant_settings_model` and `ck_assistant_settings_public_models`
    go back to the shape of a model id: the list of ids is the table's now.
    The columns `model`, `public_models`, `public_max_effort`,
    `price_per_million`, `monthly_token_budget` and
    `price_per_thousand_searches` stay until the next migration: the deploy
    swap runs the old code on the new schema, and it still writes them.
  * `assistant_messages.preset` (VARCHAR(12), NULL): the preset an answer
    was asked with; `assistant_messages.cost_usd` (NUMERIC(12, 6), NULL): its
    price, written once when it is answered, so a later price change never
    rewrites an old answer.
  * `assistant_usage_days.cost_usd` (NUMERIC(14, 6), NOT NULL, 0): the day's
    money, which outlives the purge of conversations; the month's limit is
    read from it.
  * `assistant_settings.monthly_usd_limit` (NUMERIC(10, 2), 60),
    `hardest_per_day` (INTEGER, 10) and `warned_month` (DATE, NULL): the
    month's limit in dollars, «Найскладніших задач за день» per person, and
    the month whose 80 % notice has gone, so it goes once.

**Repair, then constrain (invariant 10).** The columns are new; each is
adopted where somebody made it by hand, and then filled from what the rows
already say, each count in the deploy log:

  * a preset on a question, or one outside the three, is NULL; an answer of
    before «ПМ-3» whose pair is exactly a preset's (Sonnet 5.5 «Високий»,
    Opus 5.5 «Дуже високий», Fable 5.2 «Максимальний») is given that preset,
    so the composer's price lines start from the plant's real answers;
  * a cost on a question or below zero is NULL; a finished answer made with
    one of the seeded models is priced from its stored tokens at the seeded
    prices plus $0,01 a search, and each day's money is the sum of the
    answers finished that Kyiv day, so the month's limit counts the answers
    made before the deploy;
  * a day's money below zero, a limit or a daily count out of range is the
    default;
  * only then the defaults, NOT NULL and the CHECKs.

**The downgrade** drops the table and the new columns, and restores the
CHECKs of «ПМ-2e»: a card model outside those three is Sonnet 5.5 and the
list «Моделі для всіх» keeps only the three, each counted in the log.

No SQL here is built from anything but the constants below (`docs/database.md`
rule 4).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c3d8f1a6b294"
down_revision: str | Sequence[str] | None = "a9c4e7b2d815"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETTINGS = "assistant_settings"
MESSAGES = "assistant_messages"
DAYS = "assistant_usage_days"
MODELS = "assistant_models"

MODEL = "ck_assistant_settings_model"
PUBLIC_MODELS = "ck_assistant_settings_public_models"
PRESET = "ck_assistant_messages_preset"
COST = "ck_assistant_messages_cost"
DAY_COST = "ck_assistant_usage_days_cost"
USD_LIMIT = "ck_assistant_settings_usd_limit"
HARDEST = "ck_assistant_settings_hardest"
PRESET_INDEX = "ix_assistant_messages_preset"

MODEL_ID = "'^claude-[a-z0-9.-]{1,60}$'"
# A list of model ids, joined by commas: empty, or ids each of the shape above.
MODEL_LIST = "'^(claude-[a-z0-9.-]{1,60}(,claude-[a-z0-9.-]{1,60})*)?$'"
FAMILIES = "'sonnet', 'opus', 'fable'"
PRESETS = "'everyday', 'engineering', 'hardest'"
SEARCH_PRICE = "0.01"

# «ПМ-2e»'s lists, frozen here for the downgrade.
DEFAULT_MODEL = "'claude-sonnet-5-5'"
OLD_MODELS = "'claude-sonnet-5-5', 'claude-opus-5-5', 'claude-fable-5-2'"
OLD_MODELS_ARRAY = "ARRAY['claude-sonnet-5-5', 'claude-opus-5-5', 'claude-fable-5-2']::varchar[]"

MODEL_CHECK = f"model ~ {MODEL_ID}"
PUBLIC_MODELS_CHECK = f"array_to_string(public_models, ',') ~ {MODEL_LIST}"
PRESET_CHECK = f"preset IS NULL OR (role = 'assistant' AND preset IN ({PRESETS}))"
COST_CHECK = "cost_usd IS NULL OR (role = 'assistant' AND cost_usd >= 0)"
DAY_COST_CHECK = "cost_usd >= 0"
USD_LIMIT_CHECK = "monthly_usd_limit BETWEEN 1 AND 100000"
HARDEST_CHECK = "hardest_per_day BETWEEN 1 AND 1000"
OLD_MODEL_CHECK = f"model IN ({OLD_MODELS})"
OLD_PUBLIC_MODELS_CHECK = f"public_models <@ {OLD_MODELS_ARRAY}"

CHECKS = (
    (SETTINGS, MODEL, MODEL_CHECK),
    (SETTINGS, PUBLIC_MODELS, PUBLIC_MODELS_CHECK),
    (MESSAGES, PRESET, PRESET_CHECK),
    (MESSAGES, COST, COST_CHECK),
    (DAYS, DAY_COST, DAY_COST_CHECK),
    (SETTINGS, USD_LIMIT, USD_LIMIT_CHECK),
    (SETTINGS, HARDEST, HARDEST_CHECK),
)
DROP_CHECK = {
    name: f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}" for table, name, _ in CHECKS
}
ADD_CHECK = {
    name: f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check})"
    for table, name, check in CHECKS
}
RESTORE_OLD = (
    f"ALTER TABLE {SETTINGS} ADD CONSTRAINT {MODEL} CHECK ({OLD_MODEL_CHECK})",
    f"ALTER TABLE {SETTINGS} ADD CONSTRAINT {PUBLIC_MODELS} CHECK ({OLD_PUBLIC_MODELS_CHECK})",
)

CREATE_MODELS = f"""
CREATE TABLE {MODELS} (
    id VARCHAR(80) NOT NULL,
    family VARCHAR(10) NOT NULL,
    name VARCHAR(60) NOT NULL,
    price_input NUMERIC(10, 4),
    price_output NUMERIC(10, 4),
    price_cache_write NUMERIC(10, 4),
    price_cache_read NUMERIC(10, 4),
    is_current BOOLEAN DEFAULT false NOT NULL,
    released_at TIMESTAMP WITH TIME ZONE,
    trial_at TIMESTAMP WITH TIME ZONE,
    trial_error VARCHAR(400),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE,
    updated_by VARCHAR(120),
    PRIMARY KEY (id),
    CONSTRAINT ck_assistant_models_id CHECK (id ~ {MODEL_ID}),
    CONSTRAINT ck_assistant_models_family CHECK (family IN ({FAMILIES})),
    CONSTRAINT ck_assistant_models_name CHECK (length(btrim(name)) > 0),
    CONSTRAINT ck_assistant_models_prices CHECK (
        (price_input IS NULL AND price_output IS NULL
         AND price_cache_write IS NULL AND price_cache_read IS NULL)
        OR (price_input > 0 AND price_output > 0
            AND price_cache_write >= 0 AND price_cache_read >= 0)
    ),
    CONSTRAINT ck_assistant_models_current_priced CHECK (
        NOT is_current OR price_input IS NOT NULL
    )
)
"""
CURRENT_INDEX = (
    f"CREATE UNIQUE INDEX uq_assistant_models_current_family ON {MODELS} (family) WHERE is_current"
)
SEED = f"""
INSERT INTO {MODELS}
    (id, family, name, price_input, price_output, price_cache_write, price_cache_read,
     is_current, updated_at, updated_by)
VALUES
    ('claude-sonnet-5-5', 'sonnet', 'Sonnet 5.5', 2.00, 10.00, 2.50, 0.10, true, now(), NULL),
    ('claude-opus-5-5', 'opus', 'Opus 5.5', 4.00, 20.00, 5.00, 0.20, true, now(), NULL),
    ('claude-fable-5-2', 'fable', 'Fable 5.2', 8.00, 40.00, 10.00, 0.20, true, now(), NULL)
"""

# An answer of before «ПМ-3» whose pair is exactly a preset's.
PRESET_OF_OLD = f"""
UPDATE {MESSAGES} SET preset = CASE
        WHEN model = 'claude-sonnet-5-5' AND effort = 'high' THEN 'everyday'
        WHEN model = 'claude-opus-5-5' AND effort = 'xhigh' THEN 'engineering'
        ELSE 'hardest' END
WHERE role = 'assistant' AND preset IS NULL AND (
    (model = 'claude-sonnet-5-5' AND effort = 'high')
    OR (model = 'claude-opus-5-5' AND effort = 'xhigh')
    OR (model = 'claude-fable-5-2' AND effort = 'max'))
"""
# A finished answer of a seeded model, priced from its stored tokens.
COST_OF_OLD = f"""
UPDATE {MESSAGES} AS m SET cost_usd = round(
        (m.input_tokens * p.price_input + m.output_tokens * p.price_output
         + m.cache_write_tokens * p.price_cache_write
         + m.cache_read_tokens * p.price_cache_read) / 1000000
        + m.web_searches * {SEARCH_PRICE}, 6)
FROM {MODELS} AS p
WHERE p.id = m.model AND m.role = 'assistant' AND m.status = 'done'
  AND m.cost_usd IS NULL AND p.price_input IS NOT NULL
"""
# Each day's money: the answers finished that Kyiv day, as `_finish` adds it.
DAY_COST_OF_OLD = f"""
UPDATE {DAYS} AS d SET cost_usd = s.cost
FROM (
    SELECT (answered_at AT TIME ZONE 'Europe/Kyiv')::date AS day, sum(cost_usd) AS cost
    FROM {MESSAGES}
    WHERE role = 'assistant' AND cost_usd IS NOT NULL AND answered_at IS NOT NULL
    GROUP BY 1
) AS s
WHERE d.day = s.day AND d.cost_usd = 0 AND s.cost > 0
"""

COLUMN_TYPE = (
    "SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
    "AND table_name = :table AND column_name = :column"
)
# A hand-made column of another type is made anew (each holds nothing yet
# that the rows themselves cannot say again).
ADOPT = (
    (MESSAGES, "preset", "character varying", "VARCHAR(12)"),
    (MESSAGES, "cost_usd", "numeric", "NUMERIC(12, 6)"),
    (DAYS, "cost_usd", "numeric", "NUMERIC(14, 6)"),
    (SETTINGS, "monthly_usd_limit", "numeric", "NUMERIC(10, 2)"),
    (SETTINGS, "hardest_per_day", "integer", "INTEGER"),
    (SETTINGS, "warned_month", "date", "DATE"),
)
ADD_COLUMN = {
    (table, column): f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {kind}"
    for table, column, _, kind in ADOPT
}
REMAKE_COLUMN = {
    (table, column): (
        f"ALTER TABLE {table} DROP COLUMN {column}",
        f"ALTER TABLE {table} ADD COLUMN {column} {kind}",
    )
    for table, column, _, kind in ADOPT
}


def _type_of(conn, table: str, column: str) -> str | None:
    import sqlalchemy as sa

    return conn.execute(sa.text(COLUMN_TYPE), {"table": table, "column": column}).scalar()


def _count(conn, sql: str) -> int:
    return int(conn.exec_driver_sql(sql).rowcount or 0)


def upgrade() -> None:
    conn = op.get_bind()

    # --- the table of models ---------------------------------------------------
    conn.exec_driver_sql(CREATE_MODELS)
    conn.exec_driver_sql(CURRENT_INDEX)
    conn.exec_driver_sql(SEED)

    # --- the columns, adopted where somebody made them by hand -----------------
    remade = 0
    for table, column, expected, _kind in ADOPT:
        conn.exec_driver_sql(ADD_COLUMN[(table, column)])
        if _type_of(conn, table, column) != expected:
            for statement in REMAKE_COLUMN[(table, column)]:
                conn.exec_driver_sql(statement)
            remade += 1
    print(f"[МІГРАЦІЯ] Колонок асистента іншого типу створено заново: {remade}")

    # --- repair ------------------------------------------------------------------
    presets = _count(
        conn,
        f"UPDATE {MESSAGES} SET preset = NULL WHERE preset IS NOT NULL "
        f"AND (role <> 'assistant' OR preset NOT IN ({PRESETS}))",
    )
    adopted = _count(conn, PRESET_OF_OLD)
    print(
        f"[МІГРАЦІЯ] Наборів у повідомленнях асистента виправлено: {presets}, "
        f"проставлено старим відповідям: {adopted}"
    )
    costs = _count(
        conn,
        f"UPDATE {MESSAGES} SET cost_usd = NULL WHERE cost_usd IS NOT NULL "
        "AND (role <> 'assistant' OR cost_usd < 0)",
    )
    priced = _count(conn, COST_OF_OLD)
    conn.exec_driver_sql(f"UPDATE {DAYS} SET cost_usd = 0 WHERE cost_usd IS NULL OR cost_usd < 0")
    days = _count(conn, DAY_COST_OF_OLD)
    print(
        f"[МІГРАЦІЯ] Цін відповідей асистента виправлено: {costs}, пораховано: {priced}, "
        f"днів із сумою: {days}"
    )
    limits = _count(
        conn,
        f"UPDATE {SETTINGS} SET monthly_usd_limit = 60 WHERE monthly_usd_limit IS NULL "
        "OR monthly_usd_limit NOT BETWEEN 1 AND 100000",
    )
    hardest = _count(
        conn,
        f"UPDATE {SETTINGS} SET hardest_per_day = 10 WHERE hardest_per_day IS NULL "
        "OR hardest_per_day NOT BETWEEN 1 AND 1000",
    )
    print(
        f"[МІГРАЦІЯ] Налаштування асистента виправлено: ліміт на місяць {limits}, "
        f"найскладніших задач за день {hardest}"
    )

    # --- constrain -----------------------------------------------------------------
    conn.exec_driver_sql(
        f"ALTER TABLE {DAYS} ALTER COLUMN cost_usd SET DEFAULT 0, "
        "ALTER COLUMN cost_usd SET NOT NULL"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {SETTINGS} ALTER COLUMN monthly_usd_limit SET DEFAULT 60, "
        "ALTER COLUMN monthly_usd_limit SET NOT NULL, "
        "ALTER COLUMN hardest_per_day SET DEFAULT 10, "
        "ALTER COLUMN hardest_per_day SET NOT NULL"
    )
    for _table, name, _check in CHECKS:
        conn.exec_driver_sql(DROP_CHECK[name])
        conn.exec_driver_sql(ADD_CHECK[name])
    conn.exec_driver_sql(f"DROP INDEX IF EXISTS {PRESET_INDEX}")
    conn.exec_driver_sql(f"CREATE INDEX {PRESET_INDEX} ON {MESSAGES} (preset, id)")


def downgrade() -> None:
    conn = op.get_bind()
    for _table, name, _check in CHECKS:
        conn.exec_driver_sql(DROP_CHECK[name])
    models = _count(
        conn,
        f"UPDATE {SETTINGS} SET model = {DEFAULT_MODEL} WHERE model NOT IN ({OLD_MODELS})",
    )
    lists = _count(
        conn,
        f"UPDATE {SETTINGS} SET public_models = ARRAY("
        f"SELECT known.model FROM unnest({OLD_MODELS_ARRAY}) WITH ORDINALITY AS known(model, place) "
        "WHERE known.model = ANY(public_models) ORDER BY known.place"
        f")::varchar(40)[] WHERE NOT (public_models <@ {OLD_MODELS_ARRAY})",
    )
    print(
        f"[МІГРАЦІЯ] Моделі асистента повернуто до списку «ПМ-2e»: модель {models}, "
        f"«Моделі для всіх» {lists}"
    )
    for statement in RESTORE_OLD:
        conn.exec_driver_sql(statement)
    conn.exec_driver_sql(f"DROP INDEX IF EXISTS {PRESET_INDEX}")
    conn.exec_driver_sql(
        f"ALTER TABLE {MESSAGES} DROP COLUMN IF EXISTS preset, DROP COLUMN IF EXISTS cost_usd"
    )
    conn.exec_driver_sql(f"ALTER TABLE {DAYS} DROP COLUMN IF EXISTS cost_usd")
    conn.exec_driver_sql(
        f"ALTER TABLE {SETTINGS} DROP COLUMN IF EXISTS monthly_usd_limit, "
        "DROP COLUMN IF EXISTS hardest_per_day, DROP COLUMN IF EXISTS warned_month"
    )
    conn.exec_driver_sql(f"DROP TABLE IF EXISTS {MODELS}")
