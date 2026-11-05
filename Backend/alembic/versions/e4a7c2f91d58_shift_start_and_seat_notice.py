"""The shift start and the minutes before it the table is told («ТГ-1», P-65)

Revision ID: e4a7c2f91d58
Revises: d1f4a8c3e672
Create Date: 2026-11-05

Two settings on `production_settings`: `shift_start` (08:45, the time the stock
forecast has hard-coded so far) and `seat_notice_minutes` (30). Three named CHECKs,
each with its sentence in `CONSTRAINT_MESSAGES`: the start inside the plant's
working window, N from 5 to 240, and `start − N` not before 06:00, so the message
always falls where `seat_notice` will send it. There is no value that switches the
message off: the owner's word.

**Nothing to repair** (invariant 10): both columns arrive with their defaults on
the one row, and those defaults satisfy all three checks. The row may be absent on
a hand-made database; `ensure_settings` creates it, and the defaults hold then too.

**Who seated whom is not in this revision.** The design said `day_plan` assignments
gain a column by migration, but an assignment is not a row: it is a list inside the
JSONB of `canvas_documents.items`, so `assigned_by_id` is a key on the card and a
seat from before it simply lacks one.

The downgrade forgets a start and an N somebody may have chosen, and says so.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4a7c2f91d58"
down_revision: str | None = "d1f4a8c3e672"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "production_settings"
CK_START = "ck_production_settings_shift_start"
CK_MINUTES = "ck_production_settings_seat_notice"
CK_WINDOW = "ck_production_settings_seat_notice_window"


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column("shift_start", sa.Time(), server_default=sa.text("'08:45'"), nullable=False),
    )
    op.add_column(
        TABLE,
        sa.Column(
            "seat_notice_minutes", sa.Integer(), server_default=sa.text("30"), nullable=False
        ),
    )
    op.create_check_constraint(
        CK_START,
        TABLE,
        "shift_start BETWEEN TIME '06:00' AND TIME '18:59' "
        "AND EXTRACT(SECOND FROM shift_start) = 0",
    )
    op.create_check_constraint(CK_MINUTES, TABLE, "seat_notice_minutes BETWEEN 5 AND 240")
    op.create_check_constraint(
        CK_WINDOW,
        TABLE,
        "shift_start - seat_notice_minutes * INTERVAL '1 minute' >= TIME '06:00'",
    )
    print("[МІГРАЦІЯ] Початок зміни 08:45 і повідомлення про стіл за 30 хв: колонки додано")


def downgrade() -> None:
    row = (
        op.get_bind()
        .execute(sa.text("SELECT shift_start, seat_notice_minutes FROM production_settings"))
        .first()
    )
    op.drop_constraint(CK_WINDOW, TABLE, type_="check")
    op.drop_constraint(CK_MINUTES, TABLE, type_="check")
    op.drop_constraint(CK_START, TABLE, type_="check")
    op.drop_column(TABLE, "seat_notice_minutes")
    op.drop_column(TABLE, "shift_start")
    print(f"[МІГРАЦІЯ] Початок зміни і повідомлення про стіл: забуто значення {row}")
