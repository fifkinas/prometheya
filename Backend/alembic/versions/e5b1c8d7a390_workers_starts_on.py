"""A hire who is on the books before they are on the floor

Revision ID: e5b1c8d7a390
Revises: a1c9e4b7d302
Create Date: 2026-08-21

The owner, 21.08.2026: «выбрать дату когда человек появится у бригадиров».

Until now the only two states a person could be in were «в штаті» and
«в архіві», so somebody hired on the 25th for the 1st had to be entered on the
1st — by which point they are standing in the shop and the foreman is waiting.
Entering them early instead put them straight onto every roster, where a
foreman could mark a person who does not work here yet.

`starts_on` is the third state, and it is deliberately not a flag. A flag would
need somebody to remember to clear it; a date clears itself, because every
reader compares it against today.

NULL means «вже працює». That is what every existing row is, which is why this
migration adds a column and stops: there is no backfill to invent, and a
server_default would be a lie about people who started years ago.

No index. `workers` is the staff of one plant, and the rosters that read this
column read the whole table anyway.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5b1c8d7a390"
down_revision: str | None = "a1c9e4b7d302"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()

    # Idempotent by inspection rather than by exception: this runs on the
    # factory database on every deploy, and a migration that half-applied
    # once must not turn the next deploy into a failed container.
    columns = {c["name"] for c in sa.inspect(bind).get_columns("workers")}
    if "starts_on" in columns:
        print("[МІГРАЦІЯ] Колонка workers.starts_on вже існує — пропускаємо")
        return

    op.add_column("workers", sa.Column("starts_on", sa.Date(), nullable=True))
    print("[МІГРАЦІЯ] Додано workers.starts_on (NULL = працівник уже працює)")


def downgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("workers")}
    if "starts_on" in columns:
        op.drop_column("workers", "starts_on")
