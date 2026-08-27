"""voice_previews: hear a voice before making it the plant's

Revision ID: d9c4e7b1a086
Revises: e5a3c92d17b8
Create Date: 2026-08-27

Picking the house voice meant picking a name off a list, saving it, re-recording
a slot and listening to that — a paid call and a change to what the workshop
hears, per candidate. The preview is one fixed Ukrainian sentence per voice,
synthesised once and kept, so the first audition of a voice costs a call and
every later one costs nothing.

Nothing is backfilled: an empty table means every voice is simply unheard yet,
and the first press of ▶ fills its row. Dropping the table is therefore safe and
`downgrade()` does exactly that — the cost of rebuilding it is one call per
voice somebody actually listens to again.
"""

import sqlalchemy as sa

from alembic import op

revision = "d9c4e7b1a086"
down_revision = "e5a3c92d17b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    # Re-entrant, like every migration here: a database somebody has already
    # been repairing by hand must still be able to run this (invariant 10).
    if "voice_previews" not in set(inspector.get_table_names()):
        op.create_table(
            "voice_previews",
            # The ElevenLabs id IS the identity — no surrogate key, because
            # «this voice, that sentence» is exactly one row and a second one
            # for the same voice would be two answers to one question.
            sa.Column("voice_id", sa.String(length=64), primary_key=True),
            sa.Column("voice_name", sa.String(length=120), nullable=True),
            sa.Column("audio", sa.LargeBinary(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=True,
            ),
        )
        print("[МІГРАЦІЯ] Таблиця прослуховування голосів готова: voice_previews")
    else:
        print("[МІГРАЦІЯ] voice_previews уже існує — пропускаємо")


def downgrade() -> None:
    op.drop_table("voice_previews")
