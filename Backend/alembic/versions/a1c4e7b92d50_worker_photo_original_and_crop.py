"""A photograph keeps its source frame, and the crop that was taken from it

Revision ID: a1c4e7b92d50
Revises: e5c9d7a2b148
Create Date: 2026-08-27

Until now the pipeline threw the uploaded picture away: it cut the person out,
composited them on white, took a centred square and stored only that. Two
things follow from it, and HR complained about both (owner, 27.08.2026).

The face is off centre. A centred square crop centres the *frame*, and a person
photographed against a shop wall is rarely in the middle of it — heads come out
clipped at the top and swimming in white at the bottom.

And it could not be fixed by hand. Re-cropping needs pixels outside the square
that was kept, and there were none: the only thing left of a 4000px photograph
was a 480px square of the wrong part of it.

`original` is that source frame — the decoded, upright, background-replaced
image, capped at the same 1600px the segmentation model already works at, so
the column costs a couple of hundred kilobytes rather than the full phone
upload. `crop_x`/`crop_y`/`crop_size` are the window taken from it, in its own
pixel coordinates: they let the editor open where the last crop left off
instead of resetting to the middle every time.

All four are nullable and stay NULL for every photograph already stored. There
is nothing to backfill from — the source frames are gone — so those keep the
picture they have and offer re-upload rather than re-cropping. Honest
degradation: a disabled «Змінити кадрування» on the old rows, not a button
that fails.

The reverse leg drops the four columns. The stored `full`/`thumb` squares are
untouched by it, so a downgrade loses the ability to re-crop and no faces.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1c4e7b92d50"
down_revision: str | None = "e5c9d7a2b148"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("worker_photos", sa.Column("original", sa.LargeBinary(), nullable=True))
    op.add_column("worker_photos", sa.Column("crop_x", sa.Integer(), nullable=True))
    op.add_column("worker_photos", sa.Column("crop_y", sa.Integer(), nullable=True))
    op.add_column("worker_photos", sa.Column("crop_size", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("worker_photos", "crop_size")
    op.drop_column("worker_photos", "crop_y")
    op.drop_column("worker_photos", "crop_x")
    op.drop_column("worker_photos", "original")
