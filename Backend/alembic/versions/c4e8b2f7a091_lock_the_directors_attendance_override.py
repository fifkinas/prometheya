"""lock the director's attendance override so a tablet cannot undo it

Revision ID: c4e8b2f7a091
Revises: b7d1c93a0f45
Create Date: 2026-08-18 22:05:00.000000

«Перезаписати явку в усіх бригадирів» wrote the director's mark into every
foreman's shift for the date and then lost it, usually within seconds. The
foreman panel autosaves through /sync-shift, that payload carries his own mark,
and `_upsert_attendance`'s ON CONFLICT DO UPDATE had no guard — so his value
went straight back over the override. The day then resolved to whoever had
submitted last, which is why the button looked broken while doing exactly what
it was written to do.

The reset button never had this problem: it leaves an `attendance_resets`
tombstone, and the foreman writers honour it. The override deleted that
tombstone and left nothing in its place. These two columns are the missing
counterpart — not "this day has no value" but "this day has THIS value".

Two nullable columns, so there is nothing to repair (invariant 10): every
existing row reads as unlocked, which is what it is. `check_migration_repairs`
proves that on a database seeded with attendance from before the upgrade.
`locked_by_id` is SET NULL like every other actor column on this table —
deleting a director must forget whose signature it was, never unlock the day.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4e8b2f7a091"
down_revision: str | None = "b7d1c93a0f45"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "attendances",
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("attendances", sa.Column("locked_by_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_attendances_locked_by_id",
        "attendances",
        "workers",
        ["locked_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # No index. Attendance is read by shift_id in every reader — the panel, the
    # export, the salary report — and ix_attendances_shift_worker already
    # serves that. A lock is a property of rows already fetched, never a
    # search key, so an index here would cost writes and earn nothing.


def downgrade() -> None:
    op.drop_constraint("fk_attendances_locked_by_id", "attendances", type_="foreignkey")
    op.drop_column("attendances", "locked_by_id")
    op.drop_column("attendances", "locked_at")
