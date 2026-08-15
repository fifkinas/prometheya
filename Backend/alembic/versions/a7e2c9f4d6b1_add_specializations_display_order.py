"""add specializations.display_order

Revision ID: a7e2c9f4d6b1
Revises: f3b8d5a1c7e4
Create Date: 2026-08-14 15:00:00.000000

The director drags «посади» into the order the plant wants its rosters and
reports in. The backfill freezes the historic ROLE_PRIORITY report order
(director_service) translated to the dictionary's codes, so the first deploy
changes nothing visually; unknown legacy codes keep their today's place at
the end, ordered by id.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7e2c9f4d6b1"
down_revision: str | None = "f3b8d5a1c7e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen code -> historic report rank (ROLE_PRIORITY keyed by Ukrainian label,
# mapped back through ROLE_TRANSLATIONS). The seed must not import from the
# application: the application moves on, migrations do not. Management roles
# are not dictionary rows, so ranks 1-4 do not appear here.
_HISTORIC_RANK = {
    "group_leader": 5,
    "product_engineer": 6,
    "industrial_engineer": 7,
    "senior_solderer": 8,
    "senior_welder": 9,
    "solderer": 10,
    "welder": 11,
    "assembler": 12,
    "preparator": 13,
    "feeder": 14,
    "packer": 15,
    "handyman": 16,
    "Стажер паяльщик": 17,
    "Стажер зварник": 17,
    "trainee": 17,
    "student": 18,
}


def upgrade() -> None:
    conn = op.get_bind()

    # IF NOT EXISTS + backfill-before-NOT-NULL: the defensive pattern every
    # workers.* boolean uses — the production schema has drifted before.
    op.execute("ALTER TABLE specializations ADD COLUMN IF NOT EXISTS display_order INTEGER")

    rank_case = " ".join(f"WHEN '{code}' THEN {rank}" for code, rank in _HISTORIC_RANK.items())
    # ROW_NUMBER over (historic rank, id): contiguous 1..N positions in
    # exactly today's report order; legacy free-text posts (rank 99) land
    # after the known ones the way `.get(x, 99)` already sorted them.
    conn.execute(
        sa.text(
            "UPDATE specializations s SET display_order = ranked.rn "
            "FROM (SELECT id, ROW_NUMBER() OVER "
            f"(ORDER BY CASE code {rank_case} ELSE 99 END, id) AS rn "
            "FROM specializations) ranked "
            "WHERE s.id = ranked.id AND s.display_order IS NULL"
        )
    )
    op.alter_column(
        "specializations",
        "display_order",
        existing_type=sa.INTEGER(),
        # 9999 = "the end of the list": only raw SQL inserts ever rely on it,
        # create_specialization computes max+1 explicitly.
        server_default=sa.text("9999"),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("specializations", "display_order")
