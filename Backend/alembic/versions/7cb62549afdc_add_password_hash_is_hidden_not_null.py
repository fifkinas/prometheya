"""add password_hash, is_hidden not null

Revision ID: 7cb62549afdc
Revises: c5e4c87f84ab
Create Date: 2026-08-06 23:20:32.782405

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7cb62549afdc'
down_revision: Union[str, None] = 'c5e4c87f84ab'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Пароль керівництва (bcrypt). У робітників лишається порожнім —
    # вони входять лише через QR-код планшета.
    op.add_column('workers', sa.Column('password_hash', sa.String(), nullable=True))

    # ВАЖЛИВО: спершу заповнюємо наявні NULL, інакше SET NOT NULL впаде
    # на бойовій базі — колонку is_hidden додавали пізніше за таблицю,
    # тому в старих записів вона порожня. Саме ці NULL і ховали бригадирів
    # з панелі директора (у SQL `NULL = false` дає NULL, а не TRUE).
    op.execute("UPDATE workers SET is_hidden = false WHERE is_hidden IS NULL")

    op.alter_column(
        'workers', 'is_hidden',
        existing_type=sa.BOOLEAN(),
        server_default=sa.text('false'),
        nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        'workers', 'is_hidden',
        existing_type=sa.BOOLEAN(),
        server_default=None,
        nullable=True,
    )
    op.drop_column('workers', 'password_hash')