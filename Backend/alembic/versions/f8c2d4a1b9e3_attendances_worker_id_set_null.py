"""attendances.worker_id: CASCADE -> SET NULL (owner decision D-3)

Revision ID: f8c2d4a1b9e3
Revises: e7a91b3c5d20
Create Date: 2026-08-11

Deleting a worker destroyed their HOURS for any not-yet-exported shift while
their piece-rate output survived (work_logs went SET NULL in a006a978024a).
The two halves of the same person's pay disagreed about what deletion means.
After this migration both halves survive: the daily export shows
«Видалений працівник» for attendance exactly as it already does for output.

Autogenerate is helpless here — Alembic does not compare ondelete rules.
Written by hand, mirroring a006a978024a: data cleaned BEFORE the constraint
goes on, and no assumption about which constraints the factory database
already has (it was born from create_all() and drifted for years).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f8c2d4a1b9e3"
down_revision: str | None = "e7a91b3c5d20"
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

    # NULL must be writable before anything may become NULL. The baseline
    # created the column nullable already, but the factory schema has drifted
    # before — state it rather than assume it.
    op.alter_column("attendances", "worker_id", existing_type=sa.INTEGER(), nullable=True)

    # Under the CASCADE rule no orphaned rows can exist — but only if the rule
    # was actually there. Neutralise any orphans first so create_foreign_key
    # cannot die on the factory database.
    orphans = conn.execute(
        sa.text("""
        UPDATE attendances SET worker_id = NULL
        WHERE worker_id IS NOT NULL
          AND worker_id NOT IN (SELECT id FROM workers)
    """)
    ).rowcount
    print(f"[MIGRATION] attendances.worker_id: orphaned timesheet rows neutralised -- {orphans}")

    dropped = _drop_foreign_keys_on(conn, "attendances", "worker_id")
    if dropped:
        print(f"[MIGRATION] attendances.worker_id: dropped old constraints — {', '.join(dropped)}")

    op.create_foreign_key(
        "attendances_worker_id_fkey",
        "attendances",
        "workers",
        ["worker_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("attendances_worker_id_fkey", "attendances", type_="foreignkey")

    # Under CASCADE these rows would have been deleted with their worker, so
    # the downgrade deletes them: they cannot exist in the old world.
    removed = op.get_bind().execute(sa.text("DELETE FROM attendances WHERE worker_id IS NULL"))
    print(
        f"[MIGRATION] attendances.worker_id: deleted-worker timesheet rows removed -- {removed.rowcount}"
    )

    op.create_foreign_key(
        "attendances_worker_id_fkey",
        "attendances",
        "workers",
        ["worker_id"],
        ["id"],
        ondelete="CASCADE",
    )
