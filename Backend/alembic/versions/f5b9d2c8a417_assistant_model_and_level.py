"""The assistant's model and level of thought, picked per question («ПМ-2e», P-198 D2)

Revision ID: f5b9d2c8a417
Revises: e8c4a2f7d193
Create Date: 2026-12-11

The composer gets «Модель» and «Рівень роздумів»; the card decides what
everybody but its managers may pick, and every answer keeps the pair it was
made with.

  * `assistant_settings.public_models` (VARCHAR(40)[], '{}'): «Моделі для всіх»,
    the models besides the card's own; `public_max_effort` (VARCHAR(10),
    'medium'): «Найвищий рівень для всіх».
  * `ck_assistant_settings_model` narrows from a pattern to the three models of
    the code's table (`core/assistant_models.py`): Sonnet 5.5, Opus 5.5,
    Fable 5.2. No Haiku.
  * `assistant_messages.effort` (VARCHAR(10), NULL): the level an answer was
    made with, beside its `model`, which the accept now writes.

The lists below are the table as it stands today, frozen here: a migration
never imports the app's code.

**Repair, then constrain (invariant 10).** The columns are new, so on the plant
there is nothing to repair but the card's model; they are still adopted rather
than created, because a column is the easiest thing in a plan to add by hand:

  * each column is added only where it is missing and made its type; a
    `public_models` that is not an array is made anew, said in the deploy log;
  * a card model outside the three is Sonnet 5.5 (today's default), a missing
    or unknown model in «Моделі для всіх» is dropped from the list, a missing
    or unknown top level is «Середній», and a level stored on a question, on an
    answer without a model, or outside the five is NULL; each counted in the
    deploy log;
  * only then the defaults, NOT NULL and the CHECKs.

**The downgrade** drops the CHECKs and the columns and restores the pattern
CHECK on the card's model, which every model of the table satisfies. The
pairs stored on answers go with the column; the model stays.

No SQL here is built from anything but the constants below (`docs/database.md`
rule 4).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f5b9d2c8a417"
down_revision: str | Sequence[str] | None = "e8c4a2f7d193"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETTINGS = "assistant_settings"
MESSAGES = "assistant_messages"

MODEL = "ck_assistant_settings_model"
PUBLIC_MODELS = "ck_assistant_settings_public_models"
PUBLIC_EFFORT = "ck_assistant_settings_public_effort"
EFFORT = "ck_assistant_messages_effort"

DEFAULT_MODEL = "'claude-sonnet-5-5'"
MODELS = "'claude-sonnet-5-5', 'claude-opus-5-5', 'claude-fable-5-2'"
MODELS_ARRAY = "ARRAY['claude-sonnet-5-5', 'claude-opus-5-5', 'claude-fable-5-2']::varchar[]"
LEVELS = "'low', 'medium', 'high', 'xhigh', 'max'"

MODEL_CHECK = f"model IN ({MODELS})"
MODEL_CHECK_BEFORE = "model ~ '^claude-[a-z0-9.-]{1,60}$'"
PUBLIC_MODELS_CHECK = f"public_models <@ {MODELS_ARRAY}"
PUBLIC_EFFORT_CHECK = f"public_max_effort IN ({LEVELS})"
EFFORT_CHECK = (
    f"effort IS NULL OR (role = 'assistant' AND model IS NOT NULL AND effort IN ({LEVELS}))"
)

# Each CHECK as the statements that drop it and add it again: built here from
# the constants, so no statement below interpolates anything.
CHECKS = (
    (SETTINGS, MODEL, MODEL_CHECK),
    (SETTINGS, PUBLIC_MODELS, PUBLIC_MODELS_CHECK),
    (SETTINGS, PUBLIC_EFFORT, PUBLIC_EFFORT_CHECK),
    (MESSAGES, EFFORT, EFFORT_CHECK),
)
DROP_CHECK = {
    name: f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}" for table, name, _ in CHECKS
}
ADD_CHECK = {
    name: f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check})"
    for table, name, check in CHECKS
}
ADD_MODEL_BEFORE = f"ALTER TABLE {SETTINGS} ADD CONSTRAINT {MODEL} CHECK ({MODEL_CHECK_BEFORE})"

# The known models of a list, in the table's order, each once; NULL reads as
# an empty list.
KEEP_KNOWN_MODELS = (
    f"UPDATE {SETTINGS} SET public_models = ARRAY("
    f"SELECT known.model FROM unnest({MODELS_ARRAY}) WITH ORDINALITY AS known(model, place) "
    "WHERE known.model = ANY(coalesce(public_models, '{}')) ORDER BY known.place"
    f")::varchar(40)[] WHERE public_models IS NULL OR NOT (public_models <@ {MODELS_ARRAY}) "
    "OR cardinality(public_models) <> "
    "(SELECT count(DISTINCT one) FROM unnest(public_models) AS one)"
)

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
        f"ALTER TABLE {SETTINGS} ADD COLUMN IF NOT EXISTS public_models VARCHAR(40)[]"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {SETTINGS} ADD COLUMN IF NOT EXISTS public_max_effort VARCHAR(10)"
    )
    conn.exec_driver_sql(f"ALTER TABLE {MESSAGES} ADD COLUMN IF NOT EXISTS effort VARCHAR(10)")

    # A hand-made column of another type. An array of text is cast (a value
    # too long for the column cannot be a model and is dropped below); any
    # other type is made anew: the list is the card's to tick again.
    if _type_of(conn, SETTINGS, "public_models") == "ARRAY":
        conn.exec_driver_sql(
            f"ALTER TABLE {SETTINGS} ALTER COLUMN public_models TYPE VARCHAR(40)[] "
            "USING public_models::varchar(40)[]"
        )
    else:
        conn.exec_driver_sql(f"ALTER TABLE {SETTINGS} DROP COLUMN public_models")
        conn.exec_driver_sql(f"ALTER TABLE {SETTINGS} ADD COLUMN public_models VARCHAR(40)[]")
        print("[МІГРАЦІЯ] «Моделі для всіх» не список: колонку створено заново")
    if _type_of(conn, SETTINGS, "public_max_effort") != "character varying":
        conn.exec_driver_sql(
            f"ALTER TABLE {SETTINGS} ALTER COLUMN public_max_effort TYPE VARCHAR(10) "
            "USING left(public_max_effort::text, 10)"
        )
    if _type_of(conn, MESSAGES, "effort") != "character varying":
        conn.exec_driver_sql(
            f"ALTER TABLE {MESSAGES} ALTER COLUMN effort TYPE VARCHAR(10) "
            "USING left(effort::text, 10)"
        )

    # --- repair ---------------------------------------------------------------
    models = _count(
        conn,
        f"UPDATE {SETTINGS} SET model = {DEFAULT_MODEL} WHERE model IS NULL "
        f"OR model NOT IN ({MODELS})",
    )
    lists = _count(conn, KEEP_KNOWN_MODELS)
    tops = _count(
        conn,
        f"UPDATE {SETTINGS} SET public_max_effort = 'medium' WHERE public_max_effort IS NULL "
        f"OR public_max_effort NOT IN ({LEVELS})",
    )
    print(
        f"[МІГРАЦІЯ] Налаштування моделей асистента виправлено: модель {models}, "
        f"«Моделі для всіх» {lists}, найвищий рівень {tops}"
    )
    levels = _count(
        conn,
        f"UPDATE {MESSAGES} SET effort = NULL WHERE effort IS NOT NULL "
        f"AND (role <> 'assistant' OR model IS NULL OR effort NOT IN ({LEVELS}))",
    )
    print(f"[МІГРАЦІЯ] Рівнів роздумів у повідомленнях асистента виправлено: {levels}")

    # --- constrain ------------------------------------------------------------
    conn.exec_driver_sql(
        f"ALTER TABLE {SETTINGS} ALTER COLUMN public_models SET DEFAULT '{{}}', "
        "ALTER COLUMN public_models SET NOT NULL, "
        "ALTER COLUMN public_max_effort SET DEFAULT 'medium', "
        "ALTER COLUMN public_max_effort SET NOT NULL"
    )
    for _table, name, _check in CHECKS:
        conn.exec_driver_sql(DROP_CHECK[name])
        conn.exec_driver_sql(ADD_CHECK[name])


def downgrade() -> None:
    conn = op.get_bind()
    for _table, name, _check in CHECKS:
        conn.exec_driver_sql(DROP_CHECK[name])
    conn.exec_driver_sql(ADD_MODEL_BEFORE)
    conn.exec_driver_sql(
        f"ALTER TABLE {SETTINGS} DROP COLUMN IF EXISTS public_models, "
        "DROP COLUMN IF EXISTS public_max_effort"
    )
    conn.exec_driver_sql(f"ALTER TABLE {MESSAGES} DROP COLUMN IF EXISTS effort")
