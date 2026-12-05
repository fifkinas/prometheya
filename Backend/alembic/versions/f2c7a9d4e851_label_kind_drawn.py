"""«НЛ-1b»: the switch «Малюнком» on every kind of sticker.

Revision ID: f2c7a9d4e851
Revises: d9f3b6a2c418
Create Date: 2026-12-05

Plan P-160, blocks N1–N7, the brief «НЛ-1b». One column,
`label_kinds.drawn`, BOOLEAN NOT NULL DEFAULT false. A sticker is drawn by the
server when its printer is on «Малюнок (рівні поля)» AND its kind's `drawn`
is on AND no saved layout is active for the kind (`printer_service.drawn_kind`).

Deploy day changes no byte: every kind starts false except `battery_spec`,
which is set true here because it is the one kind that printed as a picture on
a `picture` printer before the switch existed («НЛ-1a»). A test holds that
(`test_label_kind_drawn.py`).

Invariant 10 has nothing to repair: the column is new and the server default
fills every row. No named constraint, so no `CONSTRAINT_MESSAGES` line. The
downgrade forgets every switch, and says how many were on.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f2c7a9d4e851"
down_revision: str | Sequence[str] | None = "d9f3b6a2c418"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "label_kinds"
COLUMN = "drawn"


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(COLUMN, sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    switched = (
        op.get_bind()
        .execute(sa.text(f"UPDATE {TABLE} SET {COLUMN} = true WHERE code = 'battery_spec'"))
        .rowcount
    )
    print(f"[MIGRATION] label_kinds.drawn added; on for battery_spec ({switched} row)")


def downgrade() -> None:
    switched = (
        op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE {COLUMN}")).scalar_one()
    )
    op.drop_column(TABLE, COLUMN)
    print(f"[MIGRATION] label_kinds.drawn dropped; switches forgotten: {switched}")
