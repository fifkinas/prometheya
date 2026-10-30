"""A battery card's own layout for its article on the stickers («Ж-1f»)

Revision ID: c7e4a1f9d362
Revises: c4e7a2d9f316
Create Date: 2026-10-30

The owner, 30.10.2026, looking at «PRO-6S3P-21700-EVE50E-01 (стрлк)» split in
two by «Ж-1e»: the article should go on one line, with a custom setting right
on the card to shrink it or to carry a few words over to the next line.

  * **`battery_configs.label_title_break`** SMALLINT NULL -- how many words of
    the article print on the first line; 1..7
    (`ck_battery_configs_label_title_break`).
  * **`battery_configs.label_title_font`** CHAR(1) NULL -- a narrower internal
    face the article prints in, 'B' or 'C'
    (`ck_battery_configs_label_title_font`).

Both NULL is «Автоматично», the layout every card printed with yesterday.

**No repair.** Both columns arrive NULL and both CHECKs are satisfied by NULL,
so there is nothing a live row could break.

**The downgrade** counts the cards whose setting it forgets, then drops the two
constraints and the two columns.

Every value is spelled out rather than imported from `core.*`.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7e4a1f9d362"
down_revision: str | None = "c4e7a2d9f316"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CARDS = "battery_configs"
BREAK_CHECK = "label_title_break IS NULL OR label_title_break BETWEEN 1 AND 7"
FONT_CHECK = "label_title_font IS NULL OR label_title_font IN ('B', 'C')"


def upgrade() -> None:
    op.add_column(CARDS, sa.Column("label_title_break", sa.SmallInteger(), nullable=True))
    op.add_column(CARDS, sa.Column("label_title_font", sa.CHAR(1), nullable=True))
    op.create_check_constraint("ck_battery_configs_label_title_break", CARDS, BREAK_CHECK)
    op.create_check_constraint("ck_battery_configs_label_title_font", CARDS, FONT_CHECK)


def downgrade() -> None:
    bind = op.get_bind()
    chosen = bind.execute(
        sa.text(
            "SELECT count(*) FROM battery_configs "
            "WHERE label_title_break IS NOT NULL OR label_title_font IS NOT NULL"
        )
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Буде втрачено налаштувань артикула в картках батарей: {chosen}")

    op.drop_constraint("ck_battery_configs_label_title_font", CARDS, type_="check")
    op.drop_constraint("ck_battery_configs_label_title_break", CARDS, type_="check")
    op.drop_column(CARDS, "label_title_font")
    op.drop_column(CARDS, "label_title_break")
