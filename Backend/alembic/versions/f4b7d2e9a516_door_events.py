"""«Прохідна»: the door's events kept on our server, the day at work, the plant's breaks

Revision ID: f4b7d2e9a516
Revises: a4c7e2f9b318
Create Date: 2026-10-18

Batch «ХК», items «ХК-6» and «ХК-7» (the owner on 18.10.2026: the time a person
scanned in in the morning and the time they left must be kept on our own server,
and the plant's breaks counted). Three tables and one column:

  * **`door_events`** -- every access event the portal ever gave us, by any of
    the three doors (`source`, `ck_door_events_source`: the webhook, the poll,
    the import of a portal export, or a manual row). Kept for all time («Ш»):
    nothing in the application deletes one. `external_id` is the portal's own
    event id, or for an import row without one the sha1 of person · time ·
    device; `uq_door_events_source_external` is a partial unique index over
    (`source`, `external_id`) WHERE `external_id IS NOT NULL`, the natural key
    every insert targets with ON CONFLICT DO NOTHING -- so the same event sent
    twice is one row. `worker_id` is NULL until the person is known
    (`fk_door_events_worker`, no cascade: people are archived, never deleted);
    the relink fills it from `hik_persons`. `direction`
    (`ck_door_events_direction`: in, out, unknown) is stored and shown, never
    paired in v1. `parsed` is false for a record the parser could not read: it is
    stored with its raw payload and counted, never dropped, and never enters the
    day's arithmetic. `payload` is the raw record with every image field
    stripped, at most 4 KB (`ck_door_events_payload_size`). Indexes: (worker,
    time) for the day's events, (time) for the tab's day and the Excel, and
    (hik_person_id) WHERE worker_id IS NULL for the relink.
  * **`presence_days`** -- the derived record, one row per person per day
    (`uq_presence_days_worker_day`), always recomputed as a target from the
    events and the breaks in force that day: first in, last out, the span, the
    breaks inside it, the net time, and the status (`ck_presence_days_status`:
    at_work, closed, no_exit). An index on `day`: the tab and the export read a
    day for everybody.
  * **`work_breaks`** -- the plant's breaks as dated rows («ХК-7»), retired and
    added, never edited in place, so a past day keeps the breaks that were in
    force on it: `ck_work_breaks_span` (the end after the start),
    `ck_work_breaks_days` (one bit per weekday, Mon = 1 … Sun = 64, at least
    one), `ck_work_breaks_retired` (retired on or after the start). Seeded with
    the six breaks the announcements already speak (`c4e1b9d70f52`): five
    five-minute ones and the 45-minute lunch, every day, all deducted, in force
    from 29.08.2026, the day the announcements started -- so a portal export
    of older days is imported with its breaks taken (the «ХК-7» review).
  * **`hik_settings.events_since`** -- the poll's watermark: the newest event
    ingested minus ten minutes of overlap.

**No repair.** The three tables are new and nothing on the plant ever wrote them
by hand; the one column is new on a table one migration old.

**The downgrade drops all three and the column, and counts what goes** -- the
one place the «nothing is deleted» rule yields: one release back nothing reads
them. The portal keeps its own copy of the events; an import re-reads one.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence
from datetime import date, time

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f4b7d2e9a516"
down_revision: str | None = "a4c7e2f9b318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENTS = "door_events"
DAYS = "presence_days"
BREAKS = "work_breaks"
SETTINGS = "hik_settings"

SOURCE_CHECK = "source IN ('webhook', 'poll', 'import', 'manual')"
DIRECTION_CHECK = "direction IN ('in', 'out', 'unknown')"
# 4 KB of the raw record as text, images already stripped by the parser.
PAYLOAD_CHECK = "payload IS NULL OR octet_length(payload::text) <= 4096"
STATUS_CHECK = "status IN ('at_work', 'closed', 'no_exit')"
SPAN_CHECK = "ends > starts"
DAYS_CHECK = "days_mask BETWEEN 1 AND 127"
RETIRED_CHECK = "retired_on IS NULL OR retired_on >= valid_from"

# The day the dictionary starts: the day the announcements started speaking
# these breaks on the floor (the audio cutover, 29.08.2026).
SEED_FROM = date(2026, 8, 29)
EVERY_DAY = 127
# The six breaks of `c4e1b9d70f52_shop_floor_sound.py:48-62`, 70 minutes a day.
SEED_BREAKS: list[tuple[str, time, time]] = [
    ("Перерва", time(10, 20), time(10, 25)),
    ("Перерва", time(11, 20), time(11, 25)),
    ("Обід", time(12, 30), time(13, 15)),
    ("Перерва", time(14, 20), time(14, 25)),
    ("Перерва", time(15, 20), time(15, 25)),
    ("Перерва", time(16, 20), time(16, 25)),
]

COUNT_EVENTS = "SELECT count(*) FROM door_events"
COUNT_UNLINKED = "SELECT count(*) FROM door_events WHERE worker_id IS NULL"
COUNT_DAYS = "SELECT count(*) FROM presence_days"
COUNT_BREAKS = "SELECT count(*) FROM work_breaks"
COUNT_RETIRED = "SELECT count(*) FROM work_breaks WHERE retired_on IS NOT NULL"


def upgrade() -> None:
    op.create_table(
        EVENTS,
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("external_id", sa.String(128), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("hik_person_id", sa.String(64), nullable=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_door_events_worker"),
            nullable=True,
        ),
        sa.Column("device_id", sa.String(64), nullable=True),
        sa.Column("device_name", sa.String(120), nullable=True),
        sa.Column("direction", sa.String(8), nullable=False, server_default="unknown"),
        sa.Column("event_code", sa.String(16), nullable=True),
        sa.Column("verify_mode", sa.String(16), nullable=True),
        sa.Column("parsed", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("payload", postgresql.JSONB(), nullable=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(SOURCE_CHECK, name="ck_door_events_source"),
        sa.CheckConstraint(DIRECTION_CHECK, name="ck_door_events_direction"),
        sa.CheckConstraint(PAYLOAD_CHECK, name="ck_door_events_payload_size"),
    )
    op.create_index(
        "uq_door_events_source_external",
        EVENTS,
        ["source", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )
    op.create_index("ix_door_events_worker_occurred", EVENTS, ["worker_id", "occurred_at"])
    op.create_index("ix_door_events_occurred", EVENTS, ["occurred_at"])
    op.create_index(
        "ix_door_events_unlinked",
        EVENTS,
        ["hik_person_id"],
        postgresql_where=sa.text("worker_id IS NULL"),
    )

    op.create_table(
        DAYS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_presence_days_worker"),
            nullable=False,
        ),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("first_in", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_out", sa.DateTime(timezone=True), nullable=True),
        sa.Column("events_count", sa.Integer(), nullable=False),
        sa.Column("span_minutes", sa.Integer(), nullable=True),
        sa.Column("break_minutes", sa.Integer(), nullable=True),
        sa.Column("net_minutes", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("worker_id", "day", name="uq_presence_days_worker_day"),
        sa.CheckConstraint(STATUS_CHECK, name="ck_presence_days_status"),
    )
    op.create_index("ix_presence_days_day", DAYS, ["day"])

    breaks = op.create_table(
        BREAKS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("starts", sa.Time(), nullable=False),
        sa.Column("ends", sa.Time(), nullable=False),
        sa.Column("days_mask", sa.SmallInteger(), nullable=False, server_default="127"),
        sa.Column("deducted", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("retired_on", sa.Date(), nullable=True),
        sa.CheckConstraint(SPAN_CHECK, name="ck_work_breaks_span"),
        sa.CheckConstraint(DAYS_CHECK, name="ck_work_breaks_days"),
        sa.CheckConstraint(RETIRED_CHECK, name="ck_work_breaks_retired"),
    )
    op.bulk_insert(
        breaks,
        [
            {
                "name": name,
                "starts": starts,
                "ends": ends,
                "days_mask": EVERY_DAY,
                "deducted": True,
                "valid_from": SEED_FROM,
            }
            for name, starts, ends in SEED_BREAKS
        ],
    )

    op.add_column(SETTINGS, sa.Column("events_since", sa.DateTime(timezone=True), nullable=True))
    minutes = sum(
        (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute)
        for _, start, end in SEED_BREAKS
    )
    print(
        "[МІГРАЦІЯ] Прохідна: таблиці подій і днів створено порожніми; "
        f"перерв заводу внесено: {len(SEED_BREAKS)} ({minutes} хв на день, віднімаються)"
    )


def downgrade() -> None:
    conn = op.get_bind()
    events = conn.execute(sa.text(COUNT_EVENTS)).scalar_one()
    unlinked = conn.execute(sa.text(COUNT_UNLINKED)).scalar_one()
    days = conn.execute(sa.text(COUNT_DAYS)).scalar_one()
    breaks = conn.execute(sa.text(COUNT_BREAKS)).scalar_one()
    retired = conn.execute(sa.text(COUNT_RETIRED)).scalar_one()
    if events:
        print(
            f"[МІГРАЦІЯ] Буде втрачено подій прохідної: {events} (без особи: {unlinked}), "
            f"днів присутності: {days}; у порталі події залишаються"
        )
    else:
        print("[МІГРАЦІЯ] Подій прохідної не було — втрачати нічого")
    print(f"[МІГРАЦІЯ] Буде втрачено перерв заводу: {breaks} (знятих: {retired})")
    op.drop_column(SETTINGS, "events_since")
    op.drop_table(BREAKS)
    op.drop_index("ix_presence_days_day", table_name=DAYS)
    op.drop_table(DAYS)
    op.drop_index("ix_door_events_unlinked", table_name=EVENTS)
    op.drop_index("ix_door_events_occurred", table_name=EVENTS)
    op.drop_index("ix_door_events_worker_occurred", table_name=EVENTS)
    op.drop_index("uq_door_events_source_external", table_name=EVENTS)
    op.drop_table(EVENTS)
