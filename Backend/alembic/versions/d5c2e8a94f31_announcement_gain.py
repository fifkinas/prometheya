"""Announcements get a loudness of their own

Revision ID: d5c2e8a94f31
Revises: a3f7c81b5d24
Create Date: 2026-08-28

The recordings are already correct. `audio_pipeline` normalises every one of
them to -14 LUFS with a true peak at -1.5 dBTP, which is broadcast practice and
the reason announcements stopped sounding like a barrel. What that fixed was
the recording; what it cannot fix is the room. The owner stood on the shop
floor on 28.08.2026 and asked for two to two and a half times what comes out
now.

Two ways to make an announcement louder, and only one of them is this column.
The other is to synthesise louder, which means re-recording seventeen slots
through a paid API every time the number moves and leaving them permanently
clipped for anyone who later turns it back down. So the boost is applied at
playback, to the bytes on their way to the speaker, and the stored recording
stays the honest -14 LUFS master it is.

250 is the shipping default rather than 100, because the whole point of the
change is that the current level is too quiet: a deploy that lands at 100 is a
deploy the owner has to go and undo before anything sounds different.

Repair before constrain (invariant 10). The column is new, so on the plant's
database there is nothing to repair — but this migration also runs on databases
where a half-applied earlier attempt left the column without its CHECK, and a
value outside 100..300 there would make the ALTER fail rather than the row get
fixed.
"""

import sqlalchemy as sa

from alembic import op

revision = "d5c2e8a94f31"
down_revision = "a3f7c81b5d24"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_audio_settings_announce_gain"
DEFAULT_GAIN = 250


def upgrade() -> None:
    conn = op.get_bind()

    # `audio_settings` arrives with c4e1b9d70f52. A database being rebuilt from
    # a broken state may not have reached it yet, and ALTER on a table that is
    # not there is a migration chain that stops halfway.
    if not conn.exec_driver_sql("SELECT to_regclass('public.audio_settings') IS NOT NULL").scalar():
        print("[МІГРАЦІЯ] Таблиці audio_settings ще немає — гучність оголошень не додано")
        return

    columns = {c["name"] for c in sa.inspect(conn).get_columns("audio_settings")}
    if "announce_gain" in columns:
        print("[МІГРАЦІЯ] Колонка announce_gain вже є — лишаємо значення як є")
    else:
        op.add_column(
            "audio_settings",
            sa.Column(
                "announce_gain",
                sa.Integer(),
                nullable=False,
                server_default=sa.text(str(DEFAULT_GAIN)),
            ),
        )
        print(f"[МІГРАЦІЯ] Гучність оголошень — {DEFAULT_GAIN}% від запису")

    # Repair: anything the column already holds that the rule below would
    # refuse. NULL cannot occur through the ADD COLUMN above, but it can
    # through a hand-added column, and a NULL here would silently play at
    # whatever the service falls back to.
    repaired = conn.exec_driver_sql(
        "UPDATE audio_settings SET announce_gain = "
        f"COALESCE(LEAST(GREATEST(announce_gain, 100), 300), {DEFAULT_GAIN}) "
        "WHERE announce_gain IS NULL OR announce_gain < 100 OR announce_gain > 300"
    ).rowcount
    if repaired:
        print(f"[МІГРАЦІЯ] Виправлено гучність поза межами 100–300%: {repaired}")

    existing = {c["name"] for c in sa.inspect(conn).get_check_constraints("audio_settings")}
    if CONSTRAINT in existing:
        print("[МІГРАЦІЯ] Обмеження гучності вже стоїть")
    else:
        op.create_check_constraint(
            CONSTRAINT, "audio_settings", "announce_gain >= 100 AND announce_gain <= 300"
        )


def downgrade() -> None:
    conn = op.get_bind()
    if not conn.exec_driver_sql("SELECT to_regclass('public.audio_settings') IS NOT NULL").scalar():
        return

    existing = {c["name"] for c in sa.inspect(conn).get_check_constraints("audio_settings")}
    if CONSTRAINT in existing:
        op.drop_constraint(CONSTRAINT, "audio_settings", type_="check")

    columns = {c["name"] for c in sa.inspect(conn).get_columns("audio_settings")}
    if "announce_gain" in columns:
        op.drop_column("audio_settings", "announce_gain")
