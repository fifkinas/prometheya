"""How a day two foremen marked differently is settled, as a setting

Revision ID: d9a4c7e2f318
Revises: c3f8b1d6e295
Create Date: 2026-09-24

Batch «Р», the schema half of item «Р-22» (owner #32, 20.09.2026).

`core/timesheet.consolidate_attendance` settled a disputed day by code: the
lowest figure paid, and the most recently submitted statement chose which
reason an absence carried. The owner fixed the order of the reasons --
«Лікарняний» before «Відпустка» before «Відгул» before «Прогул» -- and asked for
both halves as a setting the director changes from «Система». This file creates
the one row that holds it:

  * `hours_rule` -- `lowest` (the smaller claim paid; an absence beats any
    presence) or `highest` (the larger claim paid; any presence beats an
    absence). Seeded `lowest`, the rule the plant ran on that morning, so the
    deploy changes no figure that was already settled by hours.
  * `absence_order` -- the four codes, most important first, exactly once each.
    Seeded in the owner's order. This half DOES change what a day says: until
    now two absences with different reasons carried the later one; from this
    file on they carry the more important one. The owner asked for exactly that.

The table is adoption-shaped like every settings table in the house: a
hand-made `merge_settings` is brought to the canon -- a second row removed, an
hours rule nobody has heard of reset to `lowest`, an order that is not the four
codes once each reset to the owner's -- each printed, and only then the CHECKs.

**«Р-23», amended in place on 25.09.2026, before this file reached the plant:
who ran the day's merge.** `day_exports` knew which revision a file was and when
it was made, and not who made it -- the 17:40 job and the hourly catch-up run by
themselves, and «Фінальне зведення дня» is a person pressing a button, and the
panel could not tell the two apart. `day_exports.triggered_by_name` is that
person's name, copied at the moment of the press; NULL is the scheduler. Rows
written before this file cannot be told apart and stay NULL, counted out loud.
The downgrade drops the column after printing how many named rows it loses.

**The downgrade is honest.** It drops the table; one release back the rule is
code again, and that code is `lowest` with the most recent reason. A rule the
director had changed is printed before the drop, so a morning that goes
backwards leaves it in the log.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d9a4c7e2f318"
down_revision: str | None = "c3f8b1d6e295"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "merge_settings"
# «Р-23»: who ran the day's merge.
EXPORTS = "day_exports"
ACTOR_COLUMN = "triggered_by_name"
SINGLETON = "ck_merge_settings_singleton"
CK_HOURS = "ck_merge_settings_hours_rule"
CK_ORDER = "ck_merge_settings_absence_order"

HOURS_RULES = ("lowest", "highest")
SEED_HOURS = "lowest"
# The owner's order of 20.09.2026, most important first.
SEED_ORDER = ("sick", "vacation", "personal", "truancy")

HOURS_WORDS = {"lowest": "менше", "highest": "більше"}
REASON_WORDS = {
    "sick": "Лікарняний",
    "vacation": "Відпустка",
    "personal": "Відгул",
    "truancy": "Прогул",
}


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


ORDER_ARRAY = f"ARRAY[{_quoted(SEED_ORDER)}]::varchar(16)[]"
HOURS_CHECK = f"hours_rule IN ({_quoted(HOURS_RULES)})"
ORDER_CHECK = f"cardinality(absence_order) = {len(SEED_ORDER)} AND absence_order @> {ORDER_ARRAY}"
# The same test, over text, for a hand-made column whose element type is not
# yet varchar(16): the repair runs before the type is canonical.
ORDER_READABLE = (
    f"cardinality(absence_order) = {len(SEED_ORDER)} "
    f"AND absence_order::text[] @> ARRAY[{_quoted(SEED_ORDER)}]::text[]"
)


def _table_exists(conn) -> bool:
    return bool(conn.execute(sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": TABLE}).scalar())


def _column_type(conn, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = :c"
        ),
        {"t": TABLE, "c": column},
    ).scalar()


def _order_words(order) -> str:
    return ", ".join(REASON_WORDS.get(code, code) for code in order)


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn):
        op.create_table(
            TABLE,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "hours_rule",
                sa.String(8),
                nullable=False,
                server_default=sa.text(f"'{SEED_HOURS}'"),
            ),
            sa.Column(
                "absence_order",
                sa.ARRAY(sa.String(16)),
                nullable=False,
                server_default=sa.text(ORDER_ARRAY),
            ),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.CheckConstraint("id = 1", name=SINGLETON),
            sa.CheckConstraint(HOURS_CHECK, name=CK_HOURS),
            sa.CheckConstraint(ORDER_CHECK, name=CK_ORDER),
        )
        conn.execute(sa.text(f"INSERT INTO {TABLE} (id) VALUES (1)"))
        print(
            "[МІГРАЦІЯ] Правила злиття явки перенесено в базу: години — "
            f"{HOURS_WORDS[SEED_HOURS]}, порядок відсутностей — {_order_words(SEED_ORDER)}"
        )
    else:
        print(f"[МІГРАЦІЯ] Таблиця {TABLE} уже є — приводимо її до канону")
        _adopt(conn)

    _export_actor(conn)


def _export_actor(conn) -> None:
    """`day_exports.triggered_by_name`: the person who pressed the button.

    Adoption-shaped like the rest of the house: a column somebody made by hand
    as wider text, or as something that is not text at all, is brought to
    VARCHAR(120) -- the width of every other copied name -- keeping what fits.
    """
    conn.exec_driver_sql(
        f"ALTER TABLE {EXPORTS} ADD COLUMN IF NOT EXISTS {ACTOR_COLUMN} VARCHAR(120)"
    )
    shape = conn.execute(
        sa.text(
            "SELECT data_type, character_maximum_length FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = :c"
        ),
        {"t": EXPORTS, "c": ACTOR_COLUMN},
    ).one()
    if tuple(shape) != ("character varying", 120):
        print(
            f"[МІГРАЦІЯ] Колонку {EXPORTS}.{ACTOR_COLUMN} було створено як "
            f"{shape[0]} — приводимо до VARCHAR(120)"
        )
        conn.exec_driver_sql(
            f"ALTER TABLE {EXPORTS} ALTER COLUMN {ACTOR_COLUMN} TYPE VARCHAR(120) "
            f"USING left({ACTOR_COLUMN}::text, 120)"
        )
    unknown = conn.exec_driver_sql(
        f"SELECT count(*) FROM {EXPORTS} WHERE {ACTOR_COLUMN} IS NULL"
    ).scalar_one()
    print(
        "[МІГРАЦІЯ] Вивантажень дня без імені того, хто їх запустив "
        f"(автоматичні або давніші за цей файл): {unknown}"
    )


def _adopt(conn) -> None:
    """A hand-made table brought to the canon: columns, then values, then CHECKs."""
    for name in (SINGLETON, CK_HOURS, CK_ORDER):
        conn.exec_driver_sql(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {name}")

    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS hours_rule TEXT")
    conn.exec_driver_sql(
        f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS absence_order varchar(16)[]"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE "
        "DEFAULT now()"
    )

    # An order typed as something other than an array cannot be read as one.
    if _column_type(conn, "absence_order") != "ARRAY":
        unreadable = conn.exec_driver_sql(
            f"SELECT count(*) FROM {TABLE} WHERE absence_order IS NOT NULL"
        ).scalar_one()
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLE} ALTER COLUMN absence_order TYPE varchar(16)[] "
            "USING NULL::varchar(16)[]"
        )
        print(f"[МІГРАЦІЯ] Порядків відсутностей, які не є списком: {unreadable}")

    extra = conn.exec_driver_sql(f"DELETE FROM {TABLE} WHERE id IS DISTINCT FROM 1").rowcount
    print(f"[МІГРАЦІЯ] Зайвих рядків правил злиття видалено: {extra}")

    wrong_hours = conn.execute(
        sa.text(
            f"UPDATE {TABLE} SET hours_rule = :seed "
            f"WHERE hours_rule IS NULL OR hours_rule NOT IN ({_quoted(HOURS_RULES)})"
        ),
        {"seed": SEED_HOURS},
    ).rowcount
    print(
        f"[МІГРАЦІЯ] Невідомих правил годин скинуто на «{HOURS_WORDS[SEED_HOURS]}»: {wrong_hours}"
    )

    wrong_order = conn.exec_driver_sql(
        f"UPDATE {TABLE} SET absence_order = {ORDER_ARRAY} "
        f"WHERE absence_order IS NULL OR NOT ({ORDER_READABLE})"
    ).rowcount
    print(
        "[МІГРАЦІЯ] Порядків відсутностей не з чотирьох причин скинуто на "
        f"«{_order_words(SEED_ORDER)}»: {wrong_order}"
    )

    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ALTER COLUMN hours_rule TYPE varchar(8)")
    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ALTER COLUMN absence_order TYPE varchar(16)[]")
    op.alter_column(
        TABLE,
        "hours_rule",
        existing_type=sa.String(8),
        nullable=False,
        server_default=sa.text(f"'{SEED_HOURS}'"),
    )
    op.alter_column(
        TABLE,
        "absence_order",
        existing_type=sa.ARRAY(sa.String(16)),
        nullable=False,
        server_default=sa.text(ORDER_ARRAY),
    )

    op.create_check_constraint(SINGLETON, TABLE, "id = 1")
    op.create_check_constraint(CK_HOURS, TABLE, HOURS_CHECK)
    op.create_check_constraint(CK_ORDER, TABLE, ORDER_CHECK)

    # Only after the constraints exist, so a table that arrived empty leaves
    # with exactly one row, and that row is the owner's rule.
    conn.exec_driver_sql(f"INSERT INTO {TABLE} (id) VALUES (1) ON CONFLICT (id) DO NOTHING")


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()
    if _table_exists(conn):
        row = conn.execute(
            sa.text(f"SELECT hours_rule, absence_order FROM {TABLE} WHERE id = 1")
        ).first()
        if row is None:
            print("[МІГРАЦІЯ] Правил злиття явки не було — втрачати нічого")
        else:
            hours, order = row
            print(
                "[МІГРАЦІЯ] Правила злиття явки, які буде втрачено: години — "
                f"{HOURS_WORDS.get(hours, hours)}, порядок відсутностей — "
                f"{_order_words(order or ())}"
            )
    # One release back the rule is code again: the lowest figure, and the most
    # recent reason.
    op.drop_table(TABLE)

    has_actor = conn.execute(
        sa.text(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = :c"
        ),
        {"t": EXPORTS, "c": ACTOR_COLUMN},
    ).scalar_one()
    if has_actor:
        named = conn.exec_driver_sql(
            f"SELECT count(*) FROM {EXPORTS} WHERE {ACTOR_COLUMN} IS NOT NULL"
        ).scalar_one()
        print(f"[МІГРАЦІЯ] Імен тих, хто запускав зведення дня, буде втрачено: {named}")
    op.execute(f"ALTER TABLE {EXPORTS} DROP COLUMN IF EXISTS {ACTOR_COLUMN}")
