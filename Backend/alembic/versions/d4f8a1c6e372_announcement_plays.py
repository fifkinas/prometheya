"""The journal of announcements and a slot for one day («ОГ-1», «ОГ-2»)

Revision ID: d4f8a1c6e372
Revises: a7c4e2f9d318
Create Date: 2026-12-24

The owner (24.12.2026): the site must show that an announcement played. Until
now the only proof was the backend container's log, which dies with the
container at every deploy, and a recording for one day needed a hand to switch
its row off afterwards. One table and one column:

  * **`announcement_plays`** -- one row per announcement sent to the speakers,
    written after it ended, also when it failed. `slot_id`
    (`fk_announcement_plays_slot`, SET NULL) is NULL for free text said from
    the panel and for a slot deleted since, so the history outlives the row it
    came from; `text` is the first 200 characters said at that moment.
    `ck_announcement_plays_source`: by the schedule or by hand.
    `ck_announcement_plays_error_iff_failed`: a cause on every failed play and
    on no other. `sink` is what the device calls itself, NULL when there was
    none. The length is not stored: it is `finished_at - started_at`. Kept for
    good («Ш»). Indexes: the journal newest first, and a slot's latest row.
  * **`announcement_slots.play_on`** -- the one Kyiv date a slot plays on; NULL
    is every day, which is what every row was until now.

**No repair.** The table is new and starts empty; the column is new and arrives
NULL. Nothing is guessed about the days before.

**The downgrade** counts the plays it forgets and drops both. A slot for one
day is switched off first and counted: the image below knows no dates and would
play it every day.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d4f8a1c6e372"
down_revision: str | Sequence[str] | None = "a7c4e2f9d318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PLAYS = "announcement_plays"
SLOTS = "announcement_slots"
SOURCE_CHECK = "source IN ('schedule', 'manual')"
ERROR_CHECK = "(ok AND error IS NULL) OR (NOT ok AND error IS NOT NULL)"


def upgrade() -> None:
    op.create_table(
        PLAYS,
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "slot_id",
            sa.Integer(),
            sa.ForeignKey(
                "announcement_slots.id", name="fk_announcement_plays_slot", ondelete="SET NULL"
            ),
            nullable=True,
        ),
        sa.Column("slot_time", sa.Time(), nullable=False),
        sa.Column("text", sa.String(200), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("error", sa.String(300), nullable=True),
        sa.Column("sink", sa.String(200), nullable=True),
        sa.CheckConstraint(SOURCE_CHECK, name="ck_announcement_plays_source"),
        sa.CheckConstraint(ERROR_CHECK, name="ck_announcement_plays_error_iff_failed"),
    )
    op.create_index("ix_announcement_plays_started_at", PLAYS, [sa.text("started_at DESC")])
    op.create_index(
        "ix_announcement_plays_slot_started", PLAYS, ["slot_id", sa.text("started_at DESC")]
    )
    op.add_column(SLOTS, sa.Column("play_on", sa.Date(), nullable=True))
    print(f"[МІГРАЦІЯ] Журнал відтворень оголошень ({PLAYS}) створено, порожній")
    print(f"[МІГРАЦІЯ] {SLOTS}.play_on додано: усі оголошення лишаються щоденними")


def downgrade() -> None:
    conn = op.get_bind()
    dated = conn.execute(
        sa.text(
            "UPDATE announcement_slots SET enabled = false WHERE play_on IS NOT NULL AND enabled"
        )
    ).rowcount
    print(f"[МІГРАЦІЯ] Оголошень на один день вимкнено, щоб не звучали щодня: {dated}")
    op.drop_column(SLOTS, "play_on")
    plays = conn.execute(sa.text("SELECT count(*) FROM announcement_plays")).scalar_one()
    print(f"[МІГРАЦІЯ] Буде втрачено записів журналу відтворень: {plays}")
    op.drop_index("ix_announcement_plays_slot_started", table_name=PLAYS)
    op.drop_index("ix_announcement_plays_started_at", table_name=PLAYS)
    op.drop_table(PLAYS)
