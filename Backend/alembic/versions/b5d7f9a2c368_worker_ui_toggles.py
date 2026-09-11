"""The two roster lists become a person's own setting: `worker_ui_settings` toggles

Revision ID: b5d7f9a2c368
Revises: a4c6e8f1d257
Create Date: 2026-09-11

Batch «К», item «К-N11», the persistence half (owner, 11.09.2026). The roster
screens can show the people present, the people absent, or both; F3 gave that
choice a control, and this migration gives it a place to live. Server-side and
not `localStorage`, because a shared tablet's browser would remember the last
foreman's choice rather than this one's (question 14).

Two columns of the shape every column here has -- `BOOLEAN NOT NULL DEFAULT
true` -- `show_present` and `show_absent`. Missing row or default: both lists
shown. No named constraint is added, so there is no CONSTRAINT_MESSAGES line to
go with it: a boolean NOT NULL column refuses nothing a person can send.

**Repair, then constrain (invariant 10).** Two nullable booleans are easy to add
by hand, so they are adopted:

* each column is added only where missing;
* a hand-made column of another type is read as a boolean where it is one
  (true/false, t/f, 1/0, «так»/«ні») and emptied where it is not;
* an empty value becomes TRUE, the shipped default -- NULL is a column nobody
  filled, not somebody asking for a list to disappear. A deliberate FALSE is a
  preference and is left alone;
* only then NOT NULL and the default.

The downgrade drops both columns; one release back the lists follow the screen's
own default again, which is what every person had before.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b5d7f9a2c368"
down_revision: str | None = "a4c6e8f1d257"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "worker_ui_settings"
COLUMNS = ("show_present", "show_absent")


def _column_type(conn, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": TABLE, "c": column},
    ).scalar()


def repair(conn) -> None:
    """Everything before NOT NULL, on columns that are already BOOLEAN.

    Separate from upgrade() so tests/test_k_schema.py can run it over NULLs.
    """
    for column in COLUMNS:
        empty = conn.exec_driver_sql(
            f"UPDATE {TABLE} SET {column} = true WHERE {column} IS NULL"
        ).rowcount
        if empty:
            print(
                f"[МІГРАЦІЯ] {TABLE}.{column}: порожніх перемикачів повернуто "
                f"до типового (показувати): {empty}"
            )


def upgrade() -> None:
    conn = op.get_bind()

    for column in COLUMNS:
        conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {column} BOOLEAN")
        if _column_type(conn, column) != "boolean":
            conn.exec_driver_sql(
                f"ALTER TABLE {TABLE} ALTER COLUMN {column} TYPE BOOLEAN USING CASE "
                f"WHEN lower(trim({column}::text)) IN ('true', 't', '1', 'так') THEN true "
                f"WHEN lower(trim({column}::text)) IN ('false', 'f', '0', 'ні') THEN false END"
            )

    repair(conn)

    for column in COLUMNS:
        op.alter_column(
            TABLE,
            column,
            existing_type=sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        )
    print("[МІГРАЦІЯ] Налаштування списків «присутні» і «відсутні» зберігаються для акаунта")


def downgrade() -> None:
    for column in COLUMNS:
        op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS {column}")
