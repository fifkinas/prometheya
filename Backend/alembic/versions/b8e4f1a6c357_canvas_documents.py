"""The hall plan as a document: one JSONB list of items per key, versioned

Revision ID: b8e4f1a6c357
Revises: d9a4c7e2f318
Create Date: 2026-09-26

Batch «О», item «О-5» (the hall constructor, designed 19.09.2026), which pulls
the drawings table of «И-6» forward.

The plant's tables lived in `workplaces` without a place: a code, a label, a
kind, and nothing that said where in the hall the bench stands. The owner kept
the hall in a workbook («СХЕМА ЗАЛУ НАРЯД.xlsx»). This file creates the table
the plan is drawn in:

  * `doc_key` -- which drawing. `hall` is seeded here, empty; the personnel
    canvas of «И-6» becomes a second key on the same table when it is built. A slug,
    because the key travels in code and never on a screen.
  * `items` -- the whole drawing as one JSONB array of
    `{id, kind, x, y, w, h, z, payload}`. One document, not a row per item:
    the constructor saves the drawing as a whole, and two people arranging
    the hall at once are told so by `version` rather than merged item by item.
    A table on the plan points at its `workplaces` row by id inside `payload`;
    the row stays the one truth about the table, the plan only says where it
    stands.
  * `version` -- optimistic locking. A save names the version it was drawn
    over; a save over an older one is refused with
    «Хтось зберіг новішу версію», and nobody's drawing is silently overwritten.
  * `updated_by_name` -- a copied name, like every actor column in the house:
    the drawing keeps saying who saved it after the account is gone.

The table is adoption-shaped like every table in the house: one somebody made
by hand is brought to the canon -- a drawing that is not a list emptied, a
version below one set to one, a key the rule refuses removed, a key held twice
kept once (the newest version) -- each printed, and only then the constraints.

**The downgrade is honest.** It drops the table and prints how many items of
each drawing go with it. The tables themselves are `workplaces` rows and are
not touched: one release back the hall is a list again, and every table on it
is still there.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b8e4f1a6c357"
down_revision: str | None = "d9a4c7e2f318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "canvas_documents"
UQ_KEY = "uq_canvas_documents_key"
CK_KEY = "ck_canvas_documents_key"
CK_ITEMS = "ck_canvas_documents_items"
CK_VERSION = "ck_canvas_documents_version"

HALL = "hall"
KEY_RULE = "^[a-z][a-z0-9_]{0,31}$"
KEY_CHECK = f"doc_key ~ '{KEY_RULE}'"
ITEMS_CHECK = "jsonb_typeof(items) = 'array'"
VERSION_CHECK = "version >= 1"

# What a key is called in the log, in the accusative the downgrade line needs.
DOCUMENT_WORDS = {HALL: "схему залу"}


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


def _document_words(key: str) -> str:
    return DOCUMENT_WORDS.get(key, f"схему «{key}»")


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn):
        op.create_table(
            TABLE,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("doc_key", sa.String(32), nullable=False),
            sa.Column(
                "items",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
            sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
            sa.Column("updated_by_name", sa.String(120), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint("doc_key", name=UQ_KEY),
            sa.CheckConstraint(KEY_CHECK, name=CK_KEY),
            sa.CheckConstraint(ITEMS_CHECK, name=CK_ITEMS),
            sa.CheckConstraint(VERSION_CHECK, name=CK_VERSION),
        )
        print("[МІГРАЦІЯ] Таблицю схем створено")
    else:
        print(f"[МІГРАЦІЯ] Таблиця {TABLE} уже є — приводимо її до канону")
        _adopt(conn)

    seeded = conn.execute(
        sa.text(f"INSERT INTO {TABLE} (doc_key) VALUES (:k) ON CONFLICT (doc_key) DO NOTHING"),
        {"k": HALL},
    ).rowcount
    if seeded:
        print("[МІГРАЦІЯ] Схему залу створено порожньою: 0")
    else:
        count = conn.execute(
            sa.text(f"SELECT jsonb_array_length(items) FROM {TABLE} WHERE doc_key = :k"),
            {"k": HALL},
        ).scalar_one()
        print(f"[МІГРАЦІЯ] Схему залу вже було створено — елементів на ній залишено: {count}")


def _adopt(conn) -> None:
    """A hand-made table brought to the canon: columns, then values, then constraints."""
    for name in (UQ_KEY, CK_KEY, CK_ITEMS, CK_VERSION):
        conn.exec_driver_sql(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {name}")

    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS doc_key TEXT")
    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS items JSONB")
    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS version INTEGER")
    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS updated_by_name TEXT")
    for column in ("updated_at", "created_at"):
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {column} "
            "TIMESTAMP WITH TIME ZONE DEFAULT now()"
        )

    # A drawing stored as something other than JSON cannot be read as a list of
    # items. Nothing in it is recoverable by rule, so it is emptied and counted.
    if _column_type(conn, "items") != "jsonb":
        unreadable = conn.exec_driver_sql(
            f"SELECT count(*) FROM {TABLE} WHERE items IS NOT NULL"
        ).scalar_one()
        conn.exec_driver_sql(f"ALTER TABLE {TABLE} ALTER COLUMN items TYPE jsonb USING '[]'::jsonb")
        print(f"[МІГРАЦІЯ] Схем, записаних не як JSON, очищено: {unreadable}")
    not_a_list = conn.exec_driver_sql(
        f"UPDATE {TABLE} SET items = '[]'::jsonb "
        "WHERE items IS NULL OR jsonb_typeof(items) <> 'array'"
    ).rowcount
    print(f"[МІГРАЦІЯ] Схем, які не є списком елементів, очищено: {not_a_list}")

    if _column_type(conn, "version") != "integer":
        conn.exec_driver_sql(f"ALTER TABLE {TABLE} ALTER COLUMN version TYPE integer USING 1")
    low_version = conn.exec_driver_sql(
        f"UPDATE {TABLE} SET version = 1 WHERE version IS NULL OR version < 1"
    ).rowcount
    print(f"[МІГРАЦІЯ] Версій схем, нижчих за 1, виправлено: {low_version}")

    bad_keys = conn.execute(
        sa.text(f"DELETE FROM {TABLE} WHERE doc_key IS NULL OR doc_key !~ :rule"),
        {"rule": KEY_RULE},
    ).rowcount
    print(f"[МІГРАЦІЯ] Схем із недопустимим ключем видалено: {bad_keys}")

    # One drawing per key: the newest version stays, ties broken by the lowest id.
    twins = conn.exec_driver_sql(
        f"DELETE FROM {TABLE} t USING {TABLE} keep "
        "WHERE t.doc_key = keep.doc_key AND t.id <> keep.id "
        "AND (keep.version > t.version OR (keep.version = t.version AND keep.id < t.id))"
    ).rowcount
    print(f"[МІГРАЦІЯ] Повторів однієї схеми видалено (залишено новішу версію): {twins}")

    conn.exec_driver_sql(
        f"ALTER TABLE {TABLE} ALTER COLUMN doc_key TYPE varchar(32), "
        "ALTER COLUMN updated_by_name TYPE varchar(120) USING left(updated_by_name::text, 120)"
    )
    op.alter_column(TABLE, "doc_key", existing_type=sa.String(32), nullable=False)
    op.alter_column(
        TABLE,
        "items",
        existing_type=postgresql.JSONB(),
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    )
    op.alter_column(
        TABLE,
        "version",
        existing_type=sa.Integer(),
        nullable=False,
        server_default=sa.text("1"),
    )

    op.create_unique_constraint(UQ_KEY, TABLE, ["doc_key"])
    op.create_check_constraint(CK_KEY, TABLE, KEY_CHECK)
    op.create_check_constraint(CK_ITEMS, TABLE, ITEMS_CHECK)
    op.create_check_constraint(CK_VERSION, TABLE, VERSION_CHECK)


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()
    if _table_exists(conn):
        rows = conn.exec_driver_sql(
            f"SELECT doc_key, jsonb_array_length(items), version FROM {TABLE} ORDER BY doc_key"
        ).all()
        for key, count, version in rows:
            print(
                f"[МІГРАЦІЯ] Буде втрачено {_document_words(key)}, версію {version}; "
                f"елементів на ній: {count}"
            )
        if not rows:
            print("[МІГРАЦІЯ] Схем не було — втрачати нічого")
    # The tables stay: they are `workplaces` rows, and one release back the hall
    # is the list it always was.
    op.drop_table(TABLE)
