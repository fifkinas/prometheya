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
    # 2. Обмеження.
    # ------------------------------------------------------------------

    op.drop_constraint('work_logs_shift_id_fkey', 'work_logs', type_='foreignkey')
    op.create_foreign_key(
        'work_logs_shift_id_fkey', 'work_logs', 'shifts',
        ['shift_id'], ['id'], ondelete='CASCADE',
    )

    op.create_foreign_key(
        'work_logs_worker_id_fkey', 'work_logs', 'workers',
        ['worker_id'], ['id'], ondelete='SET NULL',
    )

    op.create_foreign_key(
        'work_logs_order_id_fkey', 'work_logs', 'production_orders',
        ['order_id'], ['id'], ondelete='SET NULL',
    )

    # Склад: рух матеріалів — фінансовий документ, тому RESTRICT.
    # Матеріал з проводками просто так не видалиться.
    op.drop_constraint('material_transactions_material_id_fkey', 'material_transactions', type_='foreignkey')
    op.create_foreign_key(
        'material_transactions_material_id_fkey', 'material_transactions', 'materials',
        ['material_id'], ['id'], ondelete='RESTRICT',
    )

    # Специфікація без матеріалу безглузда — хай зникає разом з ним.
    op.drop_constraint('battery_specs_material_id_fkey', 'battery_specs', type_='foreignkey')
    op.create_foreign_key(
        'battery_specs_material_id_fkey', 'battery_specs', 'materials',
        ['material_id'], ['id'], ondelete='CASCADE',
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
