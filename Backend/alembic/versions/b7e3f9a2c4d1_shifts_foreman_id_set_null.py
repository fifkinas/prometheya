"""shifts.foreman_id: RESTRICT -> SET NULL (owner decision D-4)

Revision ID: b7e3f9a2c4d1
Revises: f8c2d4a1b9e3
Create Date: 2026-08-11

RESTRICT made deleting a foreman impossible while they owned shifts — so
remove_worker deleted the shifts first, and the shift CASCADE took the whole
crew's timesheet and output with it. Ten people's records died because one
person left. After this migration the shift is orphaned instead: foreman_id
becomes NULL, every crew row survives, and the evening export already reads
ownerless shifts (they are why the column was left nullable in d3f1a70c9e42).

Autogenerate is helpless here — Alembic does not compare ondelete rules.
Written by hand, mirroring f8c2d4a1b9e3: data cleaned BEFORE the constraint
goes on, and no assumption about which constraints the factory database
already has (it was born from create_all() and drifted for years).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7e3f9a2c4d1"
down_revision: str | None = "f8c2d4a1b9e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _drop_foreign_keys_on(conn, table: str, column: str) -> list[str]:
    """Drop every foreign key on table(column), whatever it is named."""
    names = (
        conn.execute(
            sa.text("""
        SELECT tc.constraint_name
        FROM information_schema.table_constraints AS tc
        JOIN information_schema.key_column_usage AS kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND tc.table_name = :table
          AND kcu.column_name = :column
    """),
            {"table": table, "column": column},
        )
        .scalars()
        .all()
    )

    for name in names:
        conn.execute(sa.text(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"'))

    return list(names)


def upgrade() -> None:
    conn = op.get_bind()

    # The column has been nullable since the baseline (an ownerless shift must
    # still reach payroll) — but the factory schema has drifted before, so
    # state it rather than assume it.
    op.alter_column("shifts", "foreman_id", existing_type=sa.INTEGER(), nullable=True)

    # Under RESTRICT no orphaned rows can exist — but only if the rule was
    # actually there. Neutralise any orphans first so create_foreign_key
    # cannot die on the factory database.
    orphans = conn.execute(
        sa.text("""
        UPDATE shifts SET foreman_id = NULL
        WHERE foreman_id IS NOT NULL
          AND foreman_id NOT IN (SELECT id FROM workers)
    """)
    ).rowcount
    print(f"[MIGRATION] shifts.foreman_id: orphaned shifts neutralised -- {orphans}")

    dropped = _drop_foreign_keys_on(conn, "shifts", "foreman_id")
    if dropped:
        print(f"[MIGRATION] shifts.foreman_id: dropped old constraints — {', '.join(dropped)}")

    op.create_foreign_key(
        "shifts_foreman_id_fkey",
        "shifts",
        "workers",
        ["foreman_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("shifts_foreman_id_fkey", "shifts", type_="foreignkey")

    # No rows to delete: NULL foreman_id was legal under RESTRICT too — the
    # column has been nullable since the baseline.
    op.create_foreign_key(
        "shifts_foreman_id_fkey",
        "shifts",
        "workers",
        ["foreman_id"],
        ["id"],
        ondelete="RESTRICT",
    )
