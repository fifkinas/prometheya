"""Catalogue media: a photograph or a 3D model beside a card

Revision ID: c4d7e9a2f318
Revises: e8b3d5f2a7c4
Create Date: 2026-09-05

This is the «Ж-2» half of a contract the «Ж-1» migration wrote down and did not
build. `docs/database.md` line 283 lists, under «What attaches here later», a
row that reads: «Ж-2» attaches by `(owner_kind, owner_id)` on `catalog_media`
to `battery_configs.id`, `battery_cells.id` and `materials.id`. The attach points
were created first on purpose -- that is the only order that does not need a
second migration over live data -- and this migration is the thing that
attaches.

**The `(owner_kind, owner_id)` shape becomes three real foreign key columns,
and that is a deliberate departure from the sentence in the document.** A
polymorphic pair cannot be a foreign key at all: one column would have to name
three different tables, so the database could not refuse an `owner_id` that
points at nothing, and -- the part that matters here -- deleting a battery card
would leave its picture and its 4.6 MB model behind as rows nothing points at,
nothing lists and nothing can find again. Those orphans would then be dumped
every night, restored every time the backup is verified, and grow forever.
`battery_id`, `cell_id` and `material_id`, each with ON DELETE CASCADE, mean
the media dies with the thing it describes; `ck_catalog_media_one_owner` is
what keeps the three columns a discriminated union rather than three
independent ones, and it is written with `num_nonnulls` so that a row naming
two owners at once is refused as loudly as a row naming none.

**Purely additive, and it says so out loud.** docs/database.md rule 1 is
«repair, then constrain, in the same migration», and every migration in this
directory that changes an existing table carries a repair step with a printed
count. This one has none, which is not an omission: `catalog_media` does not
exist a statement before it is created, so there are no rows to backfill, no
values to clamp and no duplicates to merge, and the constraints go inline in
`create_table` for the reason `c2d7f4b8e163` and `e8b3d5f2a7c4` both give --
there is nothing to repair on a table that did not exist. The one printed line
is the count of what was invented, and it is zero: no seed rows, no placeholder
media, no picture attached to anything. Every row in this table will have been
uploaded by a person who chose the file.

What the plant's own database will print, and what the staging rehearsal must
show before this reaches `main`: one line, `catalog_media 0`, and no table
smaller than it was.

Notes on the columns, for whoever reads this before reading the model:

- `content` holds WebP for a photo and the GZIPPED stamped GLB for a model.
  Gzip is stored rather than applied per request because the measured saving is
  4,605,292 B down to 1,972,050 B and paying for it once at upload costs the
  shop-floor phone nothing; `content_encoding` is the literal value of the
  response header, so the serving path has nothing to translate.
- `byte_size` and `sha256` are both about the DECOMPRESSED bytes. The digest
  goes into the URL, sixteen hex characters of it, which is what lets the
  response be `immutable` and what makes a replaced model a new URL rather than
  an invisible one behind a browser cache.
- `layers`, `report` and `frame_box` are JSONB and empty for a photograph. The
  first is the checkbox manifest the viewer draws, the second is what the
  validator measured, and the third is the battery's own bounding box -- the
  owner's export carries the flat preparation layout beside the assembled pack,
  so the scene box is thirteen times too wide and a viewer that framed the
  scene would draw the battery at a third of its size.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4d7e9a2f318"
down_revision: str | None = "e8b3d5f2a7c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "catalog_media",
        sa.Column("id", sa.Integer(), primary_key=True),
        # Nullable, and exactly one of the three is filled -- see the docstring
        # and `ck_catalog_media_one_owner` below.
        sa.Column("battery_id", sa.Integer(), nullable=True),
        sa.Column("cell_id", sa.Integer(), nullable=True),
        sa.Column("material_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("content_type", sa.String(length=40), nullable=False),
        sa.Column(
            "content_encoding",
            sa.String(length=10),
            nullable=False,
            server_default=sa.text("'identity'"),
        ),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("thumb", sa.LargeBinary(), nullable=True),
        sa.Column("thumb_sha256", sa.String(length=64), nullable=True),
        sa.Column("report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("layers", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("frame_box", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("uploaded_by_name", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        # One owner, never two and never none. `num_nonnulls` is one expression
        # over the three columns, so a fourth owner is one word to add here
        # rather than a rewritten tangle of booleans.
        sa.CheckConstraint(
            "num_nonnulls(battery_id, cell_id, material_id) = 1",
            name="ck_catalog_media_one_owner",
        ),
        sa.CheckConstraint("kind IN ('photo', 'model3d')", name="ck_catalog_media_kind"),
        # The two values the serving path knows how to put in the header. A
        # third one would be sent to the browser verbatim and the file would
        # arrive as bytes nothing can decode.
        sa.CheckConstraint(
            "content_encoding IN ('identity', 'gzip')", name="ck_catalog_media_encoding"
        ),
        sa.CheckConstraint("byte_size > 0", name="ck_catalog_media_byte_size"),
        # Lower-case hex, exactly 64 of it, because sixteen characters of it go
        # into a URL path and the response is served `immutable` on that key.
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_catalog_media_sha256"),
        # PLAIN unique constraints, not partial indexes, and that is the whole
        # rule rather than an approximation of it. Postgres treats NULLs as
        # distinct, so UNIQUE(battery_id, kind) allows any number of rows whose
        # `battery_id` is NULL -- which is every cell's and every material's
        # media -- while allowing exactly one photo and exactly one model per
        # real battery card. A partial index with `WHERE battery_id IS NOT NULL`
        # would enforce the same thing and would not appear in `pg_constraint`,
        # where the schema-contract test looks.
        sa.UniqueConstraint("battery_id", "kind", name="uq_catalog_media_battery_kind"),
        sa.UniqueConstraint("cell_id", "kind", name="uq_catalog_media_cell_kind"),
        sa.UniqueConstraint("material_id", "kind", name="uq_catalog_media_material_kind"),
        # CASCADE on all three: a card that is deleted takes its media with it.
        # The alternative is an orphan blob in every nightly dump from then on,
        # unreachable from any screen and undeletable by anything but hand SQL.
        sa.ForeignKeyConstraint(
            ["battery_id"],
            ["battery_configs.id"],
            name="fk_catalog_media_battery",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["cell_id"],
            ["battery_cells.id"],
            name="fk_catalog_media_cell",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["material_id"],
            ["materials.id"],
            name="fk_catalog_media_material",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_catalog_media_id", "catalog_media", ["id"])
    print("[МІГРАЦІЯ] Таблицю медіа каталогу створено порожньою, нічого не вигадано: 0")


def downgrade() -> None:
    """Drop the table, and say how many uploaded files went with it.

    There is no repair to reverse -- nothing outside this table was touched on
    the way up -- so the whole of the way down is the table itself. What that
    costs is not zero and must not be printed as though it were: every row here
    is a file a person chose and uploaded, the source export it came from is
    145,808,700 B on somebody's own machine, and nothing in this database can
    reconstruct one. So the count is read before the DROP and printed, the way
    every other repair in this directory prints what it touched.
    """
    bind = op.get_bind()
    files = bind.execute(sa.text("SELECT count(*) FROM catalog_media")).scalar_one()

    op.drop_index("ix_catalog_media_id", table_name="catalog_media")
    op.drop_table("catalog_media")
    print(f"[МІГРАЦІЯ] Таблицю медіа каталогу вилучено, разом із нею втрачено файлів: {files}")
