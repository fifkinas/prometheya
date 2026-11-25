"""How a printer's stickers are made: resident fonts or a drawn picture («НЛ-1a»)

Revision ID: e5b8c2d7f413
Revises: d2a6f9c4e817
Create Date: 2026-11-25

`printers.print_mode` is `text` — the resident-font `A` commands the plant has
always printed — or `picture`, the server drawing the whole sticker and sending
one `Q` picture (services/label_draw.py). It is the rollout and the rollback in
one column: every machine starts on `text`, and nothing on the plant changes
until somebody turns a printer to «Малюнок (рівні поля)» on its card.

Repair, then constrain, in this migration (docs/database.md):

- a hand-made `print_mode` of another type than text is replaced empty;
- an empty value, or anything that is not exactly `text` or `picture`, becomes
  `text`: the mode every machine has printed in, and the one that needs no
  proof on paper. A misspelt «picture» is not read as one — a printer must not
  start drawing without the test print the card offers first;
- then the type, the default, NOT NULL and the named CHECK
  `ck_printers_print_mode`, replaced if a CHECK of that name already exists.

Each repair prints its count. The downgrade drops the column and says how many
printers were drawing pictures: they go back to the resident fonts.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5b8c2d7f413"
down_revision: str | None = "d2a6f9c4e817"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A fixed-width `character` column pads «text» with spaces, so it would fail
# the CHECK on every row; it is replaced like any other type.
TEXT_TYPES = ("character varying", "text")


def _column_type(conn) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name = 'printers' AND column_name = 'print_mode'"
        )
    ).scalar()


def _has_constraint(conn) -> bool:
    return bool(
        conn.execute(
            sa.text(
                "SELECT count(*) FROM pg_constraint WHERE conrelid = to_regclass('public.printers') "
                "AND conname = 'ck_printers_print_mode'"
            )
        ).scalar()
    )


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql("ALTER TABLE printers ADD COLUMN IF NOT EXISTS print_mode VARCHAR(8)")
    found = _column_type(conn)
    if found not in TEXT_TYPES:
        conn.exec_driver_sql("ALTER TABLE printers DROP COLUMN print_mode")
        conn.exec_driver_sql("ALTER TABLE printers ADD COLUMN print_mode VARCHAR(8)")
        print(f"[МІГРАЦІЯ] printers.print_mode: стовпчик типу «{found}» замінено")

    # A CHECK of this name made by hand may hold a different rule; it is
    # replaced below, and dropped first so the repair can write `text`.
    had_check = _has_constraint(conn)
    if had_check:
        conn.exec_driver_sql("ALTER TABLE printers DROP CONSTRAINT ck_printers_print_mode")

    filled = (
        conn.exec_driver_sql(
            "UPDATE printers SET print_mode = 'text' WHERE print_mode IS NULL"
        ).rowcount
        or 0
    )
    unknown = (
        conn.exec_driver_sql(
            "UPDATE printers SET print_mode = 'text' WHERE print_mode NOT IN ('text', 'picture')"
        ).rowcount
        or 0
    )
    print(f"[МІГРАЦІЯ] printers.print_mode: принтерів на «Шрифт принтера» — {filled}")
    if unknown:
        print(
            f"[МІГРАЦІЯ] printers.print_mode: невідомий вид наклейок замінено на "
            f"«Шрифт принтера» — {unknown}"
        )

    conn.exec_driver_sql("ALTER TABLE printers ALTER COLUMN print_mode TYPE VARCHAR(8)")
    conn.exec_driver_sql("ALTER TABLE printers ALTER COLUMN print_mode SET DEFAULT 'text'")
    conn.exec_driver_sql("ALTER TABLE printers ALTER COLUMN print_mode SET NOT NULL")
    conn.exec_driver_sql(
        "ALTER TABLE printers ADD CONSTRAINT ck_printers_print_mode "
        "CHECK (print_mode IN ('text', 'picture'))"
    )
    if had_check:
        print("[МІГРАЦІЯ] printers.print_mode: перевірку ck_printers_print_mode замінено")


def downgrade() -> None:
    conn = op.get_bind()
    drawing = 0
    if _column_type(conn) is not None:
        drawing = (
            conn.execute(
                sa.text("SELECT count(*) FROM printers WHERE print_mode = 'picture'")
            ).scalar()
            or 0
        )
    conn.exec_driver_sql("ALTER TABLE printers DROP CONSTRAINT IF EXISTS ck_printers_print_mode")
    conn.exec_driver_sql("ALTER TABLE printers DROP COLUMN IF EXISTS print_mode")
    print(
        f"[МІГРАЦІЯ] printers.print_mode прибрано: принтерів, що друкували малюнком, "
        f"повернуто до шрифту принтера — {drawing}"
    )
