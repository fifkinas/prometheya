"""A face beside the name

Revision ID: b3f7d1c9a248
Revises: a9e4c7b1d503
Create Date: 2026-08-25

The owner, 25.08.2026, on the attendance list:
«в явке у бригадира должны такие как аватарки быть возле имен».
A foreman marking thirty people reads a list of names, and two workers
both called «Іван Коваленко» are told apart by a payroll number nobody
remembers.

Two sizes, both stored, because they are downloaded in different quantities:
one 480px picture when a card is opened, a hundred 96px ones when an attendance
list is drawn. Resizing the big one in the browser would mean sending a hundred
big ones to a tablet on factory Wi-Fi.

Its own table rather than columns on `workers`: `select(Worker)` is the roster
query, it runs every two minutes on every management screen, and bytea columns
on that table would ride along with each one. Nothing here is read unless a
browser asks for the image.

In the database rather than on a volume, which is the decision worth recording.
The backend's only writable mount is `./Backend/logs`; a new volume would be a
new thing to back up, and the one thing already backed up nightly — encrypted,
with the restore verified in CI — is Postgres. A hundred people at ~44 KB is a
few megabytes.

Additive, so there is no repair step (invariant 10 has nothing to repair): the
table does not exist yet, and no existing row means anything different once it
does. Absent photo = no row.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b3f7d1c9a248"
down_revision: str | None = "a9e4c7b1d503"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Idempotent by inspection rather than by exception: this runs on the
    # factory database on every deploy, and a migration that half-applied once
    # must not turn the next deploy into a failed container.
    if "worker_photos" in sa.inspect(op.get_bind()).get_table_names():
        print("[МІГРАЦІЯ] Таблиця worker_photos вже існує — пропускаємо")
        return

    op.create_table(
        "worker_photos",
        # The worker id IS the primary key: one person, one photo. A surrogate
        # id would permit two rows for one person and leave "which is current"
        # for a reader to decide.
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", ondelete="CASCADE", name="fk_worker_photos_worker_id"),
            primary_key=True,
        ),
        sa.Column("full", sa.LargeBinary(), nullable=False),
        sa.Column("thumb", sa.LargeBinary(), nullable=False),
        # Cache-busting, not bookkeeping: the image is served with a month-long
        # Cache-Control, so a replacement is invisible until the URL changes.
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        # What actually happened to the background, which is not the same as
        # what was asked for: a photo the model could not read is stored as it
        # came in (owner decision, 25.08.2026).
        sa.Column("bg_removed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    print("[МІГРАЦІЯ] Створено таблицю worker_photos (фото працівників)")


def downgrade() -> None:
    if "worker_photos" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("worker_photos")
