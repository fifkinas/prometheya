"""foreign keys and ondelete for work_logs and warehouse

Revision ID: a006a978024a
Revises: 7cb62549afdc
Create Date: 2026-08-07 07:11:04.505786

Autogenerate is helpless here: Alembic does not compare ondelete rules and does not
notice foreign keys that never existed in the database. Written by hand, and above all
with the data cleaned up BEFORE the constraints go on -- otherwise the migration dies
on the factory database at the first orphaned row.

What this fixes:
  * work_logs.worker_id -- there was no foreign key at all, and workers are deleted
    permanently. Output rows were left pointing nowhere and silently dropped out of
    the reports through an inner join.
  * work_logs.order_id -- the foreman panel sent 0, i.e. a reference to an order
    that does not exist.
  * work_logs.shift_id -- without ondelete, the nightly cleanup of old shifts died
    with a ForeignKeyViolation.
  * warehouse -- transactions are protected from disappearing along with their material.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a006a978024a"
down_revision: str | None = "7cb62549afdc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _drop_foreign_keys_on(conn, table: str, column: str) -> list[str]:
    """
    Drop every foreign key defined on table(column), whatever it is named.

    Dropping by hardcoded name is not enough here: the production schema was
    created by create_all() and drifted from the models over the years, so a
    constraint may exist under a name this migration never chose. Returns the
    names that were dropped, so the migration log says what it touched.
    """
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

    # ------------------------------------------------------------------
    # 1. Data first, constraints second.
    # ------------------------------------------------------------------

    # order_id = 0 (exactly what the frontend sent) and any other reference to an order
    # that does not exist become NULL. The reports already read that correctly: they
    # outerjoin and fall back to battery_name.
    orders_fixed = conn.execute(
        sa.text("""
        UPDATE work_logs SET order_id = NULL
        WHERE order_id IS NOT NULL
          AND order_id NOT IN (SELECT id FROM production_orders)
    """)
    ).rowcount
    print(f"[MIGRATION] work_logs.order_id: bad references neutralised -- {orders_fixed}")

    # worker_id has to become nullable BEFORE the cleanup, or NULL cannot be written there.
    # The rows themselves must not be deleted -- this is production history, and it feeds
    # the shop's overall totals.
    op.alter_column("work_logs", "worker_id", existing_type=sa.INTEGER(), nullable=True)

    workers_fixed = conn.execute(
        sa.text("""
        UPDATE work_logs SET worker_id = NULL
        WHERE worker_id IS NOT NULL
          AND worker_id NOT IN (SELECT id FROM workers)
    """)
    ).rowcount
    print(f"[MIGRATION] work_logs.worker_id: orphaned output rows -- {workers_fixed}")

    # ------------------------------------------------------------------
    # 2. Constraints.
    # ------------------------------------------------------------------
    # We never assume which constraints a database already has.
    #
    # The production schema was originally built by create_all() from whatever
    # models.py looked like at the time, and it drifted from the models since:
    # work_logs.worker_id carried a foreign key in the database long after the
    # model had dropped it. A plain create_foreign_key() therefore died with
    # DuplicateObject and took the whole deployment down with it.
    #
    # So: find and drop every foreign key on the target column, whatever it is
    # named, and only then create ours.

    for table, column, target, target_column, ondelete in (
        ("work_logs", "shift_id", "shifts", "id", "CASCADE"),
        ("work_logs", "worker_id", "workers", "id", "SET NULL"),
        ("work_logs", "order_id", "production_orders", "id", "SET NULL"),
        # Stock movements are a financial record: RESTRICT keeps a material
        # with transactions from quietly disappearing.
        ("material_transactions", "material_id", "materials", "id", "RESTRICT"),
        # A spec without its material is meaningless, so let it go along.
        ("battery_specs", "material_id", "materials", "id", "CASCADE"),
    ):
        dropped = _drop_foreign_keys_on(conn, table, column)
        if dropped:
            print(f"[MIGRATION] {table}.{column}: dropped old constraints — {', '.join(dropped)}")

        op.create_foreign_key(
            f"{table}_{column}_fkey",
            table,
            target,
            [column],
            [target_column],
            ondelete=ondelete,
        )


def downgrade() -> None:
    op.drop_constraint("battery_specs_material_id_fkey", "battery_specs", type_="foreignkey")
    op.create_foreign_key(
        "battery_specs_material_id_fkey",
        "battery_specs",
        "materials",
        ["material_id"],
        ["id"],
    )

    op.drop_constraint(
        "material_transactions_material_id_fkey", "material_transactions", type_="foreignkey"
    )
    op.create_foreign_key(
        "material_transactions_material_id_fkey",
        "material_transactions",
        "materials",
        ["material_id"],
        ["id"],
    )

    op.drop_constraint("work_logs_order_id_fkey", "work_logs", type_="foreignkey")
    op.drop_constraint("work_logs_worker_id_fkey", "work_logs", type_="foreignkey")

    op.drop_constraint("work_logs_shift_id_fkey", "work_logs", type_="foreignkey")
    op.create_foreign_key(
        "work_logs_shift_id_fkey",
        "work_logs",
        "shifts",
        ["shift_id"],
        ["id"],
    )

    # Restoring NOT NULL is only possible when no NULLs remain, otherwise the downgrade
    # fails. Orphaned rows are removed, because under the old schema they simply could
    # not have existed.
    op.execute("DELETE FROM work_logs WHERE worker_id IS NULL")
    op.alter_column("work_logs", "worker_id", existing_type=sa.INTEGER(), nullable=False)
