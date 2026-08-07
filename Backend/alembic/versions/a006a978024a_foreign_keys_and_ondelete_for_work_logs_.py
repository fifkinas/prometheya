"""foreign keys and ondelete for work_logs and warehouse

Revision ID: a006a978024a
Revises: 7cb62549afdc
Create Date: 2026-08-07 07:11:04.505786

Автогенерація тут безсила: Alembic не порівнює правила ondelete і не помічає
зовнішніх ключів, яких у базі ніколи не було. Написано вручну, і головне —
з очищенням даних ПЕРЕД накладанням обмежень, інакше на заводській базі
міграція впаде на першому ж записі-сироті.

Що виправляємо:
  * work_logs.worker_id — зовнішнього ключа не було зовсім, а працівників
    видаляють назавжди. Записи виробітку лишалися з посиланням у нікуди
    і мовчки випадали зі звітів через внутрішнє з'єднання.
  * work_logs.order_id — панель бригадира надсилала 0, тобто посилання на
    неіснуюче замовлення.
  * work_logs.shift_id — без ondelete нічне очищення старих змін падало
    з ForeignKeyViolation.
  * склад — проводки захищаємо від каскадного зникнення разом з матеріалом.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a006a978024a'
down_revision: Union[str, None] = '7cb62549afdc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _drop_foreign_keys_on(conn, table: str, column: str) -> list[str]:
    """
    Drop every foreign key defined on table(column), whatever it is named.

    Dropping by hardcoded name is not enough here: the production schema was
    created by create_all() and drifted from the models over the years, so a
    constraint may exist under a name this migration never chose. Returns the
    names that were dropped, so the migration log says what it touched.
    """
    names = conn.execute(sa.text("""
        SELECT tc.constraint_name
        FROM information_schema.table_constraints AS tc
        JOIN information_schema.key_column_usage AS kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND tc.table_name = :table
          AND kcu.column_name = :column
    """), {"table": table, "column": column}).scalars().all()

    for name in names:
        conn.execute(sa.text(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"'))

    return list(names)


def upgrade() -> None:
    conn = op.get_bind()

    # ------------------------------------------------------------------
    # 1. Спершу дані, потім обмеження.
    # ------------------------------------------------------------------

    # order_id = 0 (саме його слав фронтенд) та будь-які інші посилання на
    # неіснуючі замовлення перетворюємо на NULL. Звіти вже вміють це читати:
    # вони роблять outerjoin і підставляють battery_name.
    orders_fixed = conn.execute(sa.text("""
        UPDATE work_logs SET order_id = NULL
        WHERE order_id IS NOT NULL
          AND order_id NOT IN (SELECT id FROM production_orders)
    """)).rowcount
    print(f"[MIGRATION] work_logs.order_id: знешкоджено хибних посилань — {orders_fixed}")

    # worker_id мусить стати nullable ДО очищення: інакше NULL туди не записати.
    # Видаляти самі рядки не можна — це історія виробітку, яка входить
    # у загальні підсумки цеху.
    op.alter_column('work_logs', 'worker_id', existing_type=sa.INTEGER(), nullable=True)

    workers_fixed = conn.execute(sa.text("""
        UPDATE work_logs SET worker_id = NULL
        WHERE worker_id IS NOT NULL
          AND worker_id NOT IN (SELECT id FROM workers)
    """)).rowcount
    print(f"[MIGRATION] work_logs.worker_id: осиротілих записів виробітку — {workers_fixed}")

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
        ('work_logs', 'shift_id', 'shifts', 'id', 'CASCADE'),
        ('work_logs', 'worker_id', 'workers', 'id', 'SET NULL'),
        ('work_logs', 'order_id', 'production_orders', 'id', 'SET NULL'),
        # Stock movements are a financial record: RESTRICT keeps a material
        # with transactions from quietly disappearing.
        ('material_transactions', 'material_id', 'materials', 'id', 'RESTRICT'),
        # A spec without its material is meaningless, so let it go along.
        ('battery_specs', 'material_id', 'materials', 'id', 'CASCADE'),
    ):
        dropped = _drop_foreign_keys_on(conn, table, column)
        if dropped:
            print(f"[MIGRATION] {table}.{column}: dropped old constraints — {', '.join(dropped)}")

        op.create_foreign_key(
            f'{table}_{column}_fkey', table, target,
            [column], [target_column], ondelete=ondelete,
        )


def downgrade() -> None:
    op.drop_constraint('battery_specs_material_id_fkey', 'battery_specs', type_='foreignkey')
    op.create_foreign_key(
        'battery_specs_material_id_fkey', 'battery_specs', 'materials',
        ['material_id'], ['id'],
    )

    op.drop_constraint('material_transactions_material_id_fkey', 'material_transactions', type_='foreignkey')
    op.create_foreign_key(
        'material_transactions_material_id_fkey', 'material_transactions', 'materials',
        ['material_id'], ['id'],
    )

    op.drop_constraint('work_logs_order_id_fkey', 'work_logs', type_='foreignkey')
    op.drop_constraint('work_logs_worker_id_fkey', 'work_logs', type_='foreignkey')

    op.drop_constraint('work_logs_shift_id_fkey', 'work_logs', type_='foreignkey')
    op.create_foreign_key(
        'work_logs_shift_id_fkey', 'work_logs', 'shifts',
        ['shift_id'], ['id'],
    )

    # Повернення NOT NULL можливе лише за відсутності NULL — інакше
    # відкат впаде. Осиротілі записи прибираємо, бо в старій схемі
    # їх просто не могло існувати.
    op.execute("DELETE FROM work_logs WHERE worker_id IS NULL")
    op.alter_column('work_logs', 'worker_id', existing_type=sa.INTEGER(), nullable=False)
