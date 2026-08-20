"""Which bit is black, per printer

Revision ID: b3e7a1d5c084
Revises: a7d2e4f81c93
Create Date: 2026-08-20

The extended battery label and the box label are drawn as a bitmap and sent with
EZPL's `GW` (services/label_render.py). Godex documents the payload as a raw
one-bit-per-dot image and does not say, consistently across firmware lines,
whether a set bit burns a dot or leaves it white. That question cannot be
answered from a development machine; it is answered by one test print.

So it is a column rather than a constant. Getting it wrong prints a solid black
rectangle -- a wasted label and a wasted ribbon, and, if the answer lived in
code, a deploy in the middle of a shift to correct. As a checkbox on the printer
card it is thirty seconds.

Seeded false for every existing machine, which is «a set bit is black»: the
reading that matches how the rest of the industry packs these commands, and the
one that costs a single label to disprove.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b3e7a1d5c084"
down_revision: str | None = "a7d2e4f81c93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()

    # Bare, then filled, then defaulted -- the order this repository always uses.
    # Since PostgreSQL 11 an ADD COLUMN carrying a DEFAULT would fill every row
    # in one step, which happens to be right here; doing it in three keeps the
    # backfill visible and countable, and keeps the pattern the same as the
    # migrations where the difference matters.
    op.execute("ALTER TABLE printers ADD COLUMN IF NOT EXISTS graphic_invert BOOLEAN")
    filled = bind.execute(
        sa.text("UPDATE printers SET graphic_invert = false WHERE graphic_invert IS NULL")
    ).rowcount
    op.execute("ALTER TABLE printers ALTER COLUMN graphic_invert SET DEFAULT false")
    op.execute("ALTER TABLE printers ALTER COLUMN graphic_invert SET NOT NULL")

    print(f"[МІГРАЦІЯ] printers.graphic_invert: принтерів налаштовано «біт = чорний» — {filled}")


def downgrade() -> None:
    op.execute("ALTER TABLE printers DROP COLUMN IF EXISTS graphic_invert")
