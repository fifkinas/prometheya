"""The instructions: a knowledge base filed by post and by article

Revision ID: c6e2a8d4f175
Revises: a3f7d1c5e982
Create Date: 2026-09-11

Batch «З», item «З-11» («И-4» until 11.09.2026). An instruction is a title and a
markdown text addressed to a post, to an article, or to both; its attachments
are photographs, videos and 3D models. Two tables and no third: the indexes on
`(spec_code, display_order)` and `(battery_id, display_order)` are the two ways
a person looks for one, by post and by article.

**Repair, then constrain (invariant 10).** Both tables are new. The plan was
readable before the deploy, and `instructions` is a table a person could have
started by hand — a title and a text typed in with psql — so it is adopted
rather than created, the way a3f7d1c5e982 adopts `workplaces`:

* its `id` is made whole (a primary key on `id`, a NULL or repeated id
  renumbered, a sequence default set past the ids typed in by hand) and every
  missing column is added with its default — `is_published` false, so nothing
  typed by hand reaches the shop floor before somebody has read it;
* a `kind` that is empty or not one of the four becomes `process`, each named;
* a `spec_code` naming no post and a `battery_id` naming no card are emptied
  before their foreign keys (both are SET NULL anyway), each named;
* a blank title is **repaired, not deleted**: it becomes the first non-empty
  line of the body with its markdown marks stripped, cut to 160 characters, or
  «Інструкція №<id>» when the body is empty too;
* a row that names no post and no card — after the step above — is the one
  shape the scope CHECK cannot hold and no repair can address, because an
  owner cannot be guessed. It is **deleted with its words kept**: the title and
  the whole body are first written into the action journal as an «Інструкції»
  line, which `KEEP_FOREVER_SQL` keeps forever, and printed to the deploy log,
  so the director can read it back and file it again under a post. Refusing
  the deploy instead — what a3f7d1c5e982 does with a pack that names no card —
  would stop the plant on a shift morning over a document every word of which
  can be kept; the pack could not be.

`instruction_media` is created plainly. Its rows are files the upload route
decoded and re-encoded, so a hand-made one is not a shape anybody can arrive
with.

Every value is spelled out rather than imported from `core.*`, and the adoption
helpers are copied from a3f7d1c5e982 rather than imported from it: a migration
has to reproduce 11 September 2026 forever, and an import reproduces whatever
the other file says next year.
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c6e2a8d4f175"
down_revision: str | None = "a3f7d1c5e982"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = ("process", "safety", "quality", "equipment")
FALLBACK_KIND = "process"
TITLE_MAX = 160

# The journal line an unaddressed instruction leaves behind. «Інструкції» is the
# action type every write of the instructions tab uses, and it is outside
# KEEP_FOREVER_SQL's short list of what may be purged, so the text stays.
JOURNAL_ACTION = "Інструкції"
JOURNAL_ADMIN = "Система (міграція)"

# Markdown marks that open a line and are not words: a heading's hashes, a
# quote's angle bracket, a list bullet.
LEADING_MARKS = re.compile(r"^[#>*+\-\s]+")

INSTRUCTION_COLUMNS: list[tuple[str, str, str | None, bool]] = [
    ("title", "VARCHAR(160)", None, True),
    ("body_md", "TEXT", "''", True),
    ("spec_code", "VARCHAR", None, False),
    ("battery_id", "INTEGER", None, False),
    ("kind", "VARCHAR(12)", None, True),
    ("display_order", "INTEGER", "9999", True),
    ("is_published", "BOOLEAN", "false", True),
    ("created_at", "TIMESTAMP WITH TIME ZONE", "now()", True),
    ("updated_at", "TIMESTAMP WITH TIME ZONE", "now()", True),
]


# --- adoption helpers, copied from a3f7d1c5e982 ---------------------------


def _table_exists(conn, name: str) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{name}') IS NOT NULL").scalar())


def _constraints(conn, table: str) -> set[str]:
    rows = conn.execute(
        sa.text("SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:t)"),
        {"t": f"public.{table}"},
    ).fetchall()
    return {row[0] for row in rows}


def _indexes(conn, table: str) -> set[str]:
    rows = conn.execute(
        sa.text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename = :t"),
        {"t": table},
    ).fetchall()
    return {row[0] for row in rows}


def _ensure_identity(conn, table: str) -> None:
    """Give a hand-made `table` the `id` the application and the foreign keys use.

    As in a3f7d1c5e982: an `id` is added when missing; a key on anything else
    is replaced by one on `id`; a NULL or repeated id is renumbered past the
    highest before the key goes on, with the count in the log; and the column
    gets a sequence default set past the highest id typed in by hand.
    """
    has_id = conn.exec_driver_sql(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' "
        f"AND table_name = '{table}' AND column_name = 'id'"
    ).scalar()
    if not has_id:
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN id SERIAL")
        print(f"[МІГРАЦІЯ] Таблиця {table} була без id — рядки пронумеровано")

    primary = conn.execute(
        sa.text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = to_regclass(:t) AND contype = 'p'"
        ),
        {"t": f"public.{table}"},
    ).first()
    if primary is not None and primary[1] != "PRIMARY KEY (id)":
        conn.exec_driver_sql(f"ALTER TABLE {table} DROP CONSTRAINT {primary[0]}")
        print(f"[МІГРАЦІЯ] {table}: ключ «{primary[1]}» замінено ключем за id")
        primary = None
    if primary is None:
        renumbered = conn.exec_driver_sql(
            f"WITH ranked AS (SELECT ctid AS row_ref, id, "
            f"row_number() OVER (PARTITION BY id ORDER BY ctid) AS n FROM {table}), "
            f"bad AS (SELECT row_ref, row_number() OVER (ORDER BY row_ref) AS k "
            f"FROM ranked WHERE id IS NULL OR n > 1) "
            f"UPDATE {table} t SET id = (SELECT coalesce(max(id), 0) FROM {table}) + bad.k "
            f"FROM bad WHERE t.ctid = bad.row_ref"
        ).rowcount
        if renumbered:
            print(
                f"[МІГРАЦІЯ] {table}: рядків без номера або з повтореним номером "
                f"перенумеровано: {renumbered}"
            )
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD PRIMARY KEY (id)")

    sequence = conn.execute(
        sa.text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": f"public.{table}"}
    ).scalar()
    if sequence is None:
        sequence = f"{table}_id_seq"
        conn.exec_driver_sql(f"CREATE SEQUENCE IF NOT EXISTS {sequence}")
        conn.exec_driver_sql(f"ALTER SEQUENCE {sequence} OWNED BY {table}.id")
        conn.exec_driver_sql(
            f"ALTER TABLE {table} ALTER COLUMN id SET DEFAULT nextval('{sequence}')"
        )
    # Ids typed in by hand never moved the sequence, so the application's
    # first row would land on one of them.
    conn.exec_driver_sql(
        f"SELECT setval('{sequence}', GREATEST(max(id), (SELECT last_value FROM {sequence}))) "
        f"FROM {table} HAVING max(id) IS NOT NULL"
    )


def _adopt(conn, table: str, columns: list[tuple[str, str, str | None, bool]]) -> bool:
    """Make `table` exist with every column, however it got here.

    Returns whether the table was already there. A column the hand-made table
    lacked arrives with its default on every row; a column it had keeps its
    values and has its NULLs filled with the default where there is one. NOT
    NULL is set only later, by `_lock_columns`, after the caller's repairs.
    """
    existed = _table_exists(conn, table)
    conn.exec_driver_sql(f"CREATE TABLE IF NOT EXISTS {table} (id SERIAL PRIMARY KEY)")
    if existed:
        _ensure_identity(conn, table)
    for name, sql_type, default, _not_null in columns:
        clause = f" DEFAULT {default}" if default is not None else ""
        conn.exec_driver_sql(
            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {sql_type}{clause}"
        )
        if default is not None:
            filled = conn.exec_driver_sql(
                f"UPDATE {table} SET {name} = {default} WHERE {name} IS NULL"
            ).rowcount
            if filled:
                print(f"[МІГРАЦІЯ] {table}.{name}: порожніх значень заповнено типовим: {filled}")
    return existed


VARCHAR_RE = re.compile(r"^VARCHAR\((\d+)\)$")


def _lock_columns(conn, table: str, columns: list[tuple[str, str, str | None, bool]]) -> None:
    for name, sql_type, default, not_null in columns:
        # The cast below cuts a longer text to the width without a word, so
        # every row it is about to cut is printed whole first.
        width = VARCHAR_RE.match(sql_type)
        if width:
            limit = int(width.group(1))
            for row_id, value in conn.exec_driver_sql(
                f"SELECT id, {name}::text FROM {table} "
                f"WHERE length({name}::text) > {limit} ORDER BY id"
            ).fetchall():
                print(
                    f"[МІГРАЦІЯ] {table} #{row_id}: {name} довше за {limit} символів, "
                    f"обрізано — було «{value}»"
                )
        conn.exec_driver_sql(
            f"ALTER TABLE {table} ALTER COLUMN {name} TYPE {sql_type} USING {name}::{sql_type}"
        )
        if default is not None:
            conn.exec_driver_sql(f"ALTER TABLE {table} ALTER COLUMN {name} SET DEFAULT {default}")
        if not_null:
            conn.exec_driver_sql(f"ALTER TABLE {table} ALTER COLUMN {name} SET NOT NULL")


def _add_constraint(conn, table: str, name: str, definition: str) -> None:
    if name in _constraints(conn, table):
        print(f"[МІГРАЦІЯ] Обмеження {name} вже стоїть")
        return
    conn.exec_driver_sql(f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition}")


def _add_index(conn, table: str, name: str, definition: str) -> None:
    if name in _indexes(conn, table):
        print(f"[МІГРАЦІЯ] Індекс {name} вже стоїть")
        return
    conn.exec_driver_sql(f"CREATE {definition.replace('{name}', name)}")


# --- the two tables -------------------------------------------------------


def _title_from_body(row_id: int, body: str | None) -> str:
    """What a nameless instruction is called: its first line that has words in it."""
    for line in (body or "").splitlines():
        words = LEADING_MARKS.sub("", line).strip()
        if words:
            return words[:TITLE_MAX].rstrip()
    return f"Інструкція №{row_id}"


def _instructions(conn) -> None:
    existed = _adopt(conn, "instructions", INSTRUCTION_COLUMNS)
    if existed:
        print("[МІГРАЦІЯ] Таблиця instructions уже є — приводимо її до канону")

    # An unknown kind is not a reason to lose the text: `process` is what an
    # instruction is when nobody said otherwise, and the director re-files it.
    unknown_kind = (
        "FROM instructions WHERE kind IS NULL OR kind::text <> ALL(CAST(:kinds AS text[]))"
    )
    for row_id, kind in conn.execute(
        sa.text(f"SELECT id, kind {unknown_kind} ORDER BY id"), {"kinds": list(KINDS)}
    ).fetchall():
        shown = kind if kind is not None else "—"
        print(f"[МІГРАЦІЯ] Інструкція #{row_id}: тип «{shown}» невідомий — став «{FALLBACK_KIND}»")
    conn.execute(
        sa.text(
            "UPDATE instructions SET kind = :fallback "
            "WHERE kind IS NULL OR kind::text <> ALL(CAST(:kinds AS text[]))"
        ),
        {"fallback": FALLBACK_KIND, "kinds": list(KINDS)},
    )

    # A post or a card that does not exist is emptied, exactly what the SET
    # NULL key would have done had it been there when the row was typed.
    dangling_spec = (
        "FROM instructions i WHERE i.spec_code IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM specializations s WHERE s.code = i.spec_code::text)"
    )
    for row_id, code in conn.exec_driver_sql(
        f"SELECT i.id, i.spec_code {dangling_spec} ORDER BY i.id"
    ).fetchall():
        print(f"[МІГРАЦІЯ] Інструкція #{row_id}: посади «{code}» немає в довіднику — посаду знято")
    conn.exec_driver_sql(
        "UPDATE instructions i SET spec_code = NULL WHERE i.spec_code IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM specializations s WHERE s.code = i.spec_code::text)"
    )
    dangling_battery = (
        "FROM instructions i WHERE i.battery_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM battery_configs b WHERE b.id = i.battery_id)"
    )
    for row_id, battery in conn.exec_driver_sql(
        f"SELECT i.id, i.battery_id {dangling_battery} ORDER BY i.id"
    ).fetchall():
        print(f"[МІГРАЦІЯ] Інструкція #{row_id}: батареї #{battery} немає — виріб знято")
    conn.exec_driver_sql(
        "UPDATE instructions i SET battery_id = NULL WHERE i.battery_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM battery_configs b WHERE b.id = i.battery_id)"
    )

    # Before the unaddressed rows go, so the journal line they leave names them.
    for row_id, body in conn.exec_driver_sql(
        "SELECT id, body_md FROM instructions "
        "WHERE title IS NULL OR btrim(title::text) = '' ORDER BY id"
    ).fetchall():
        title = _title_from_body(row_id, body)
        conn.execute(
            sa.text("UPDATE instructions SET title = :title WHERE id = :id"),
            {"title": title, "id": row_id},
        )
        print(f"[МІГРАЦІЯ] Інструкція #{row_id} була без назви — названо «{title}»")

    orphans = conn.exec_driver_sql(
        "SELECT id, title, body_md FROM instructions "
        "WHERE spec_code IS NULL AND battery_id IS NULL ORDER BY id"
    ).fetchall()
    for row_id, title, body in orphans:
        conn.execute(
            sa.text(
                "INSERT INTO admin_action_logs (admin_name, action_type, description) "
                "VALUES (:admin, :action, :description)"
            ),
            {
                "admin": JOURNAL_ADMIN,
                "action": JOURNAL_ACTION,
                "description": (
                    f"Інструкцію #{row_id} «{title}» не було прив'язано ні до посади, "
                    f"ні до виробу, тож її прибрано під час оновлення. "
                    f"Її текст, щоб створити знову: {body or '(порожній)'}"
                ),
            },
        )
        print(
            f"[МІГРАЦІЯ] Інструкцію #{row_id} «{title}» не прив'язано ні до посади, ні до "
            f"виробу — видалено, текст збережено в журналі дій («{JOURNAL_ACTION}»)"
        )
    if orphans:
        conn.exec_driver_sql(
            "DELETE FROM instructions WHERE spec_code IS NULL AND battery_id IS NULL"
        )

    _lock_columns(conn, "instructions", INSTRUCTION_COLUMNS)
    _add_constraint(
        conn,
        "instructions",
        "ck_instructions_kind",
        "CHECK (kind IN ('process', 'safety', 'quality', 'equipment'))",
    )
    _add_constraint(
        conn,
        "instructions",
        "ck_instructions_scope",
        "CHECK (spec_code IS NOT NULL OR battery_id IS NOT NULL)",
    )
    _add_constraint(
        conn, "instructions", "ck_instructions_title_not_blank", "CHECK (btrim(title) <> '')"
    )
    _add_constraint(
        conn,
        "instructions",
        "fk_instructions_spec",
        "FOREIGN KEY (spec_code) REFERENCES specializations (code) "
        "ON DELETE SET NULL ON UPDATE CASCADE",
    )
    _add_constraint(
        conn,
        "instructions",
        "fk_instructions_battery",
        "FOREIGN KEY (battery_id) REFERENCES battery_configs (id) ON DELETE SET NULL",
    )
    _add_index(
        conn,
        "instructions",
        "ix_instructions_spec_order",
        "INDEX {name} ON instructions (spec_code, display_order)",
    )
    _add_index(
        conn,
        "instructions",
        "ix_instructions_battery_order",
        "INDEX {name} ON instructions (battery_id, display_order)",
    )


def _instruction_media() -> None:
    op.create_table(
        "instruction_media",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "instruction_id",
            sa.Integer(),
            sa.ForeignKey(
                "instructions.id", name="fk_instruction_media_instruction", ondelete="CASCADE"
            ),
            nullable=False,
        ),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("content_type", sa.String(40), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("thumb", sa.LargeBinary(), nullable=True),
        sa.Column("display_order", sa.Integer(), server_default=sa.text("9999"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('photo', 'video', 'model3d')", name="ck_instruction_media_kind"
        ),
        sa.CheckConstraint("bytes BETWEEN 1 AND 52428800", name="ck_instruction_media_bytes"),
    )
    op.create_index(
        "ix_instruction_media_instruction_order",
        "instruction_media",
        ["instruction_id", "display_order"],
    )


def upgrade() -> None:
    conn = op.get_bind()

    _instructions(conn)
    _instruction_media()


def downgrade() -> None:
    """Both tables, with every instruction and every file in them.

    There is nowhere below this revision to put an instruction, so this is a
    rehearsal step (staging, the repair harness) and not a rollback plan for a
    plant whose director has started writing them. The «Інструкції» lines in
    the action journal stay: the journal is kept forever, and they record what
    was done, which stays true after the tables are gone.
    """
    op.drop_table("instruction_media")
    op.drop_table("instructions")
