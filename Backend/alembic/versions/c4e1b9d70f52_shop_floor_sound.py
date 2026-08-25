"""The shop floor's sound, edited from the panel

Revision ID: c4e1b9d70f52
Revises: b3f7d1c9a248
Create Date: 2026-08-25

The plant's radio and its spoken breaks have lived outside this application
since before it existed: MPD plays the stream, a systemd unit reads a JSON file
of times, and the mp3s were made by hand in a browser and copied over with scp.
What the owner asked for instead, 25.08.2026: adding a time and the words to
say at it should be two fields and a save button.

Three tables, and one of them holds audio. The mp3 sits in the row with the
text it was made from because 10:20 is not a good moment to discover that the
synthesiser is unreachable — the announcement is made once, when it is written,
and played from the database for the rest of its life.

The seventeen slots below are the times the old `schedule.json` fired at, with
draft wording: what each one currently says is inside an mp3 nobody can read.
They arrive DISABLED and without audio on purpose. The old systemd announcer
keeps running until the owner has been through this list, fixed the words,
pressed «Згенерувати» and switched them on — two systems both announcing
«перекур» at 10:20 is the one outcome worth designing against.

Additive: three new tables, nothing existing is touched, so there is nothing to
repair (invariant 10).
"""

from collections.abc import Sequence
from datetime import time

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4e1b9d70f52"
down_revision: str | None = "b3f7d1c9a248"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The stream that was playing when this was written, so the first screen has a
# row in it and the station currently on air is a recognised one rather than
# «невідома станція».
SEED_STATION = ("Radio ROKS", "http://online.radioroks.ua/RadioROKS_HD")

# (time, draft text, is this the start of a break)
SEED_SLOTS: list[tuple[time, str]] = [
    (time(9, 0), "Доброго ранку! Робочу зміну розпочато. Гарної та безпечної роботи."),
    (time(10, 20), "Увага! Перерва п'ять хвилин."),
    (time(10, 25), "Перерву закінчено. Повертаємось до роботи."),
    (time(11, 20), "Увага! Перерва п'ять хвилин."),
    (time(11, 25), "Перерву закінчено. Повертаємось до роботи."),
    (time(12, 30), "Увага! Обідня перерва. Смачного!"),
    (time(13, 15), "Обідню перерву закінчено. Повертаємось до роботи."),
    (time(14, 20), "Увага! Перерва п'ять хвилин."),
    (time(14, 25), "Перерву закінчено. Повертаємось до роботи."),
    (time(15, 20), "Увага! Перерва п'ять хвилин."),
    (time(15, 25), "Перерву закінчено. Повертаємось до роботи."),
    (time(16, 20), "Увага! Перерва п'ять хвилин."),
    (time(16, 25), "Перерву закінчено. Повертаємось до роботи."),
    (time(17, 0), "Увага! До кінця зміни залишилась одна година."),
    (time(17, 55), "До кінця зміни п'ять хвилин. Завершуйте роботу та прибирайте робочі місця."),
    (time(18, 0), "Зміну закінчено. Дякуємо за роботу!"),
    (time(18, 5), "Не забудьте відмітитись у бригадира. До завтра!"),
]


def upgrade() -> None:
    # Idempotent by inspection, not by exception: this runs against the factory
    # database on every deploy, and a half-applied migration must not turn the
    # next one into a container that will not start.
    existing = set(sa.inspect(op.get_bind()).get_table_names())

    if "radio_stations" in existing:
        print("[МІГРАЦІЯ] Таблиця radio_stations вже існує — пропускаємо")
    else:
        stations = op.create_table(
            "radio_stations",
            sa.Column("id", sa.Integer(), primary_key=True, index=True),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("stream_url", sa.String(), nullable=False),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint("name", name="uq_radio_stations_name"),
        )
        op.bulk_insert(
            stations,
            [{"name": SEED_STATION[0], "stream_url": SEED_STATION[1], "sort_order": 0}],
        )
        print("[МІГРАЦІЯ] Створено radio_stations, додано станцію «Radio ROKS»")

    if "announcement_slots" in existing:
        print("[МІГРАЦІЯ] Таблиця announcement_slots вже існує — пропускаємо")
    else:
        slots = op.create_table(
            "announcement_slots",
            sa.Column("id", sa.Integer(), primary_key=True, index=True),
            sa.Column("time", sa.Time(), nullable=False),
            sa.Column("text", sa.String(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("chime", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            # Nullable: a synthesis that failed must never cost somebody the
            # words they typed. The panel retries it.
            sa.Column("audio", sa.LargeBinary(), nullable=True),
            sa.Column("audio_hash", sa.String(), nullable=True),
            sa.Column("voice_id", sa.String(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_announcement_slots_time", "announcement_slots", ["time"])
        op.bulk_insert(
            slots,
            [
                # Disabled, as the module docstring explains: the old announcer
                # is still running when this migration lands.
                {"time": at, "text": text, "enabled": False, "chime": False}
                for at, text in SEED_SLOTS
            ],
        )
        print(f"[МІГРАЦІЯ] Створено announcement_slots, додано {len(SEED_SLOTS)} вимкнених слотів")

    if "audio_settings" in existing:
        print("[МІГРАЦІЯ] Таблиця audio_settings вже існує — пропускаємо")
    else:
        settings = op.create_table(
            "audio_settings",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("voice_id", sa.String(), nullable=True),
            sa.Column("duck_percent", sa.Integer(), nullable=False, server_default=sa.text("10")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.CheckConstraint("id = 1", name="ck_audio_settings_singleton"),
            sa.CheckConstraint(
                "duck_percent >= 0 AND duck_percent <= 100",
                name="ck_audio_settings_duck_percent",
            ),
        )
        # The single row is created here rather than on first read: a service
        # that has to cope with "the settings row may not exist" is a service
        # with two code paths for one question.
        op.bulk_insert(settings, [{"id": 1, "voice_id": None, "duck_percent": 10}])
        print("[МІГРАЦІЯ] Створено audio_settings (приглушення радіо — 10%)")


def downgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    for table in ("audio_settings", "announcement_slots", "radio_stations"):
        if table in existing:
            op.drop_table(table)
