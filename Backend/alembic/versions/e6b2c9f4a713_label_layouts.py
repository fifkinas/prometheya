"""The label editor's versions: one append-only row per saved layout of a kind on a roll

Revision ID: e6b2c9f4a713
Revises: d4a8f2c6e917
Create Date: 2026-10-10

Item «П-9» (the label editor, designed 10.10.2026 on Fable). The owner's words of
19.09.2026: the fields of a sticker switched on and dragged into place with the
mouse, printed exactly as shown, every change kept with a button to go back. Three
kinds take part -- `unit_qr`, `battery_small`, `box`; the worker sticker, the badge
and the big spec label stay as the code lays them out.

  * `label_kind`, `roll_w_mm`, `roll_h_mm` -- the key. A layout belongs to a kind on
    a roll, not to a printer: one roll is held by many station printers, and a
    layout drawn for 58 x 40 must not follow the kind onto a 30 x 20 roll.
  * `version` -- 1, 2, 3 ... per key. A save INSERTs the next one; nothing UPDATEs
    `items`, nothing deletes a row. «Повернути цю версію» INSERTs a copy.
  * `items` -- the template as a JSONB array of `{kind, field, x, y, ...}`.
  * `is_active` -- the one column a save flips. The partial unique index
    `uq_label_layouts_active` is what keeps one printing version per key.
  * `note`, `created_by_name` -- what was changed and who did it, copied: the
    version keeps saying who drew it after the account is gone.

**Nothing is seeded.** Until somebody saves a layout the code's own builders
print, byte for byte as before, and they stay the fallback afterwards.

The table is adoption-shaped like every table in the house: one somebody made by
hand is brought to the canon -- a row that cannot be a layout (no kind, a kind the
rule refuses, no roll, a template that is not a list, no version) removed, a
version held twice kept once (the first row), two printing versions of one key
cut to the newest -- each printed, and only then the constraints.

**The downgrade is honest.** It counts the versions of every key that go with
the table. Nothing else is touched: one release back every label prints as the
code lays it out, which is what it did before the first save.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6b2c9f4a713"
down_revision: str | None = "d4a8f2c6e917"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "label_layouts"
UQ_VERSION = "uq_label_layouts_version"
UQ_ACTIVE = "uq_label_layouts_active"
CK_KIND = "ck_label_layouts_kind"
CK_ROLL = "ck_label_layouts_roll"
CK_VERSION = "ck_label_layouts_version"
CK_ITEMS = "ck_label_layouts_items"

KIND_RULE = "^[a-z][a-z0-9_]{0,31}$"
KIND_CHECK = f"label_kind ~ '{KIND_RULE}'"
ROLL_CHECK = "roll_w_mm > 0 AND roll_h_mm > 0"
VERSION_CHECK = "version >= 1"
ITEMS_CHECK = "jsonb_typeof(items) = 'array'"
KEY = ("label_kind", "roll_w_mm", "roll_h_mm")

# The adoption's two clause lists, spelled out so every SQL string interpolates
# constants only (M2-20l).
DROP_CONSTRAINTS = (
    f"DROP CONSTRAINT IF EXISTS {UQ_VERSION}, DROP CONSTRAINT IF EXISTS {CK_KIND}, "
    f"DROP CONSTRAINT IF EXISTS {CK_ROLL}, DROP CONSTRAINT IF EXISTS {CK_VERSION}, "
    f"DROP CONSTRAINT IF EXISTS {CK_ITEMS}"
)
ADD_COLUMNS = (
    "ADD COLUMN IF NOT EXISTS label_kind TEXT, "
    "ADD COLUMN IF NOT EXISTS roll_w_mm INTEGER, "
    "ADD COLUMN IF NOT EXISTS roll_h_mm INTEGER, "
    "ADD COLUMN IF NOT EXISTS version INTEGER, "
    "ADD COLUMN IF NOT EXISTS items JSONB, "
    "ADD COLUMN IF NOT EXISTS is_active BOOLEAN, "
    "ADD COLUMN IF NOT EXISTS note TEXT, "
    "ADD COLUMN IF NOT EXISTS created_by_name TEXT, "
    "ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now()"
)

# What a kind is called in the log. A kind the editor does not cover is named
# by its code, which is what a programmer reading the log would look for.
KIND_WORDS = {
    "unit_qr": "етикетки виробу",
    "battery_small": "малої наклейки батареї",
    "box": "наклейки на коробку",
}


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


def _kind_words(kind: str) -> str:
    return KIND_WORDS.get(kind, f"«{kind}»")


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()

    if _table_exists(conn):
        print(f"[МІГРАЦІЯ] Таблиця {TABLE} уже є — приводимо її до канону")
        _adopt(conn)
        return

    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("label_kind", sa.String(32), nullable=False),
        sa.Column("roll_w_mm", sa.SmallInteger(), nullable=False),
        sa.Column("roll_h_mm", sa.SmallInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("items", postgresql.JSONB(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("note", sa.String(200), nullable=False, server_default=sa.text("''")),
        sa.Column("created_by_name", sa.String(120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint(*KEY, "version", name=UQ_VERSION),
        sa.CheckConstraint(KIND_CHECK, name=CK_KIND),
        sa.CheckConstraint(ROLL_CHECK, name=CK_ROLL),
        sa.CheckConstraint(VERSION_CHECK, name=CK_VERSION),
        sa.CheckConstraint(ITEMS_CHECK, name=CK_ITEMS),
    )
    _active_index()
    print("[МІГРАЦІЯ] Таблицю макетів наклейок створено порожньою: друкують макети з коду")


def _active_index() -> None:
    op.create_index(UQ_ACTIVE, TABLE, list(KEY), unique=True, postgresql_where=sa.text("is_active"))


def _adopt(conn) -> None:
    """A hand-made table brought to the canon: columns, then values, then constraints."""
    conn.exec_driver_sql(f"ALTER TABLE {TABLE} {DROP_CONSTRAINTS}")
    conn.exec_driver_sql(f"DROP INDEX IF EXISTS {UQ_ACTIVE}")
    conn.exec_driver_sql(f"ALTER TABLE {TABLE} {ADD_COLUMNS}")

    # A template stored as something other than JSON cannot be read as a list of
    # fields, and nothing in it is recoverable by rule: the row is not a layout.
    if _column_type(conn, "items") != "jsonb":
        conn.exec_driver_sql(f"ALTER TABLE {TABLE} ALTER COLUMN items TYPE jsonb USING NULL")
    # A roll typed in words is no roll: it becomes NULL here and the row goes below.
    if _column_type(conn, "roll_w_mm") != "smallint":
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLE} ALTER COLUMN roll_w_mm TYPE integer USING CASE "
            "WHEN roll_w_mm::text ~ '^[0-9]{1,4}$' THEN roll_w_mm::text::integer END"
        )
    if _column_type(conn, "roll_h_mm") != "smallint":
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLE} ALTER COLUMN roll_h_mm TYPE integer USING CASE "
            "WHEN roll_h_mm::text ~ '^[0-9]{1,4}$' THEN roll_h_mm::text::integer END"
        )
    if _column_type(conn, "version") != "integer":
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLE} ALTER COLUMN version TYPE integer "
            "USING CASE WHEN version::text ~ '^[0-9]{1,9}$' THEN version::text::integer END"
        )

    broken = conn.execute(
        sa.text(
            f"DELETE FROM {TABLE} WHERE label_kind IS NULL OR label_kind !~ :rule "
            "OR roll_w_mm IS NULL OR roll_h_mm IS NULL OR roll_w_mm <= 0 OR roll_h_mm <= 0 "
            "OR roll_w_mm > 32767 OR roll_h_mm > 32767 "
            "OR version IS NULL OR version < 1 "
            "OR items IS NULL OR jsonb_typeof(items) <> 'array'"
        ),
        {"rule": KIND_RULE},
    ).rowcount
    print(f"[МІГРАЦІЯ] Рядків, що не є макетом, видалено: {broken}")

    # One row per version of a key: the first one written stays.
    twins = conn.exec_driver_sql(
        f"DELETE FROM {TABLE} t USING {TABLE} keep "
        "WHERE t.label_kind = keep.label_kind AND t.roll_w_mm = keep.roll_w_mm "
        "AND t.roll_h_mm = keep.roll_h_mm AND t.version = keep.version AND keep.id < t.id"
    ).rowcount
    print(f"[МІГРАЦІЯ] Повторів однієї версії макета видалено (залишено перший): {twins}")

    conn.exec_driver_sql(f"UPDATE {TABLE} SET is_active = false WHERE is_active IS NULL")
    # Two printing versions of one key: the newest keeps printing.
    demoted = conn.exec_driver_sql(
        f"UPDATE {TABLE} t SET is_active = false FROM {TABLE} newer "
        "WHERE t.is_active AND newer.is_active AND t.label_kind = newer.label_kind "
        "AND t.roll_w_mm = newer.roll_w_mm AND t.roll_h_mm = newer.roll_h_mm "
        "AND newer.version > t.version"
    ).rowcount
    print(f"[МІГРАЦІЯ] Зайвих чинних версій вимкнено (друкує новіша): {demoted}")
    conn.exec_driver_sql(f"UPDATE {TABLE} SET note = '' WHERE note IS NULL")

    conn.exec_driver_sql(
        f"ALTER TABLE {TABLE} "
        "ALTER COLUMN label_kind TYPE varchar(32), "
        "ALTER COLUMN roll_w_mm TYPE smallint, "
        "ALTER COLUMN roll_h_mm TYPE smallint, "
        "ALTER COLUMN note TYPE varchar(200) USING left(note, 200), "
        "ALTER COLUMN created_by_name TYPE varchar(120) USING left(created_by_name, 120)"
    )
    for column, kind in (
        ("label_kind", sa.String(32)),
        ("roll_w_mm", sa.SmallInteger()),
        ("roll_h_mm", sa.SmallInteger()),
        ("version", sa.Integer()),
        ("items", postgresql.JSONB()),
    ):
        op.alter_column(TABLE, column, existing_type=kind, nullable=False)
    op.alter_column(
        TABLE,
        "is_active",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    )
    op.alter_column(
        TABLE, "note", existing_type=sa.String(200), nullable=False, server_default=sa.text("''")
    )

    op.create_unique_constraint(UQ_VERSION, TABLE, [*KEY, "version"])
    op.create_check_constraint(CK_KIND, TABLE, KIND_CHECK)
    op.create_check_constraint(CK_ROLL, TABLE, ROLL_CHECK)
    op.create_check_constraint(CK_VERSION, TABLE, VERSION_CHECK)
    op.create_check_constraint(CK_ITEMS, TABLE, ITEMS_CHECK)
    _active_index()

    kept = conn.exec_driver_sql(f"SELECT count(*) FROM {TABLE}").scalar_one()
    print(f"[МІГРАЦІЯ] Версій макетів залишено: {kept}")


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()
    if _table_exists(conn):
        rows = conn.exec_driver_sql(
            f"SELECT label_kind, roll_w_mm, roll_h_mm, count(*), "
            "max(version) FILTER (WHERE is_active) "
            f"FROM {TABLE} GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"
        ).all()
        for kind, width, height, count, active in rows:
            printing = f"друкувалася версія {active}" if active else "жодна не друкувалася"
            print(
                f"[МІГРАЦІЯ] Буде втрачено версій макета {_kind_words(kind)} "
                f"{width} × {height}: {count} ({printing})"
            )
        if not rows:
            print("[МІГРАЦІЯ] Макетів не було — втрачати нічого")
    # The labels themselves lose nothing: one release back the code's builders
    # print every kind, which is what they did before the first save.
    op.drop_table(TABLE)
