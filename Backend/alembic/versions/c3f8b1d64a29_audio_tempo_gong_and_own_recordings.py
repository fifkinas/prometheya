"""Speech tempo, a gong of one's own, and uploaded slot recordings

Revision ID: c3f8b1d64a29
Revises: d7a3f9c2e815
Create Date: 2026-09-02

Three columns, one release, because they are one screen and one deploy window
(the «Звук» screen, batch «Д3»). The owner's three complaints on 29.08.2026:

- «очень бистро читает» — `audio_settings.speech_tempo`, applied as an ffmpeg
  `atempo` stage inside the existing loudness pipeline. ElevenLabs has no
  tempo control, and this way the gTTS fallback slows down too.
- «прослухать гонг и загрузить свой» — `audio_settings.gong_audio`, NULL
  meaning the ding-dong baked into the image. Replacing that file is a deploy;
  a column is a form.
- «поле куда можно прикрепить свой файл и он озвучится» —
  `announcement_slots.audio_source`, 'tts' or 'upload'. An uploaded recording
  is never stale: its text is a caption, not a script.

The hash recomputation is the part that must not be skipped. `audio_hash`
gains the tempo (`sha256(voice\\ntext\\ntempo)`), so every one of the plant's
16 recorded slots would read as «Запис застарів» the moment this deploys — and
the repair the panel offers for that is 16 paid re-syntheses of audio that is
perfectly correct. Rows whose stored hash matches the OLD formula exactly are
rewritten to the new one at tempo 100, which is what they were made at. A hash
that already disagreed with its row stays wrong, because that row IS stale.

Repair before constrain (invariant 10). The columns are new, so on the plant's
database there is nothing to repair; the repairs are for a database where
somebody added one of them by hand — nullable, without a default and holding
whatever was typed — and where that value would make the ADD CONSTRAINT fail
rather than the row get fixed. Whichever way a column got here, it leaves this
migration as the model declares it.
"""

import hashlib

import sqlalchemy as sa

from alembic import op

revision = "c3f8b1d64a29"
down_revision = "d7a3f9c2e815"
branch_labels = None
depends_on = None

TEMPO_CHECK = "ck_audio_settings_speech_tempo"
SOURCE_CHECK = "ck_announcement_slots_audio_source"

# The tempo every existing recording was made at, by definition: there was no
# tempo before this migration.
LEGACY_TEMPO = 100


def _table_exists(conn, name: str) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{name}') IS NOT NULL").scalar())


def _old_hash(text: str, voice_id: str | None) -> str:
    """The formula as it stood before this migration, frozen here on purpose.

    A migration that imported `announce_service.audio_hash` would compute
    whatever that function means on the day it is re-run, which is exactly the
    thing this rewrite exists to pin down.
    """
    return hashlib.sha256(f"{voice_id or ''}\n{text}".encode()).hexdigest()


def _new_hash(text: str, voice_id: str | None, tempo: int) -> str:
    return hashlib.sha256(f"{voice_id or ''}\n{text}\n{tempo}".encode()).hexdigest()


def upgrade() -> None:
    conn = op.get_bind()

    # --- audio_settings: tempo and the gong ---------------------------------
    if not _table_exists(conn, "audio_settings"):
        print("[МІГРАЦІЯ] Таблиці audio_settings ще немає — темп і гонг не додано")
    else:
        columns = {c["name"] for c in sa.inspect(conn).get_columns("audio_settings")}

        if "speech_tempo" in columns:
            print("[МІГРАЦІЯ] Колонка speech_tempo вже є — лишаємо значення як є")
        else:
            op.add_column(
                "audio_settings",
                sa.Column(
                    "speech_tempo",
                    sa.Integer(),
                    nullable=False,
                    server_default=sa.text("100"),
                ),
            )
            print("[МІГРАЦІЯ] Темп мовлення — 100% (як синтезатор читає зараз)")

        if "gong_audio" in columns:
            print("[МІГРАЦІЯ] Колонка gong_audio вже є — лишаємо запис як є")
        else:
            op.add_column(
                "audio_settings", sa.Column("gong_audio", sa.LargeBinary(), nullable=True)
            )
            print("[МІГРАЦІЯ] Свій гонг можна завантажити; порожньо — штатний ding_dong.mp3")

        # Repair, in one statement, the two states a hand-added column can be
        # in: empty, because it arrived nullable and nobody filled it, and out
        # of range, because nothing was checking. An empty tempo is «as the
        # synthesiser reads» — 100 — and a number outside the rule is clamped
        # rather than refused: failing here is a backend that will not start.
        repaired = conn.exec_driver_sql(
            "UPDATE audio_settings "
            "SET speech_tempo = LEAST(GREATEST(COALESCE(speech_tempo, 100), 60), 110) "
            "WHERE speech_tempo IS NULL OR speech_tempo < 60 OR speech_tempo > 110"
        ).rowcount
        if repaired:
            print(f"[МІГРАЦІЯ] Виправлено темп мовлення поза межами 60–110%: {repaired}")

        # `add_column` above already did this; a column somebody added by hand
        # did not, and the model says NOT NULL with a default.
        op.alter_column(
            "audio_settings",
            "speech_tempo",
            existing_type=sa.Integer(),
            nullable=False,
            server_default=sa.text("100"),
        )

        checks = {c["name"] for c in sa.inspect(conn).get_check_constraints("audio_settings")}
        if TEMPO_CHECK in checks:
            print("[МІГРАЦІЯ] Обмеження темпу мовлення вже стоїть")
        else:
            op.create_check_constraint(
                TEMPO_CHECK, "audio_settings", "speech_tempo >= 60 AND speech_tempo <= 110"
            )

    # --- announcement_slots: where the bytes came from ----------------------
    if not _table_exists(conn, "announcement_slots"):
        print("[МІГРАЦІЯ] Таблиці announcement_slots ще немає — джерело запису не додано")
        return

    columns = {c["name"] for c in sa.inspect(conn).get_columns("announcement_slots")}
    if "audio_source" in columns:
        print("[МІГРАЦІЯ] Колонка audio_source вже є — лишаємо значення як є")
    else:
        op.add_column(
            "announcement_slots",
            sa.Column(
                "audio_source",
                sa.String(length=10),
                nullable=False,
                server_default=sa.text("'tts'"),
            ),
        )
        print("[МІГРАЦІЯ] Кожен наявний запис позначено як синтезований ('tts')")

    # Repair: anything unreadable becomes 'tts'. That is the safe direction —
    # a row wrongly called 'upload' would never be re-recorded again, while a
    # row wrongly called 'tts' at worst offers a «Озвучити» button.
    repaired = conn.exec_driver_sql(
        "UPDATE announcement_slots SET audio_source = 'tts' "
        "WHERE audio_source IS NULL OR audio_source NOT IN ('tts', 'upload')"
    ).rowcount
    if repaired:
        print(f"[МІГРАЦІЯ] Незрозумілих джерел запису виправлено на «синтезовано»: {repaired}")

    op.alter_column(
        "announcement_slots",
        "audio_source",
        existing_type=sa.String(length=10),
        nullable=False,
        server_default=sa.text("'tts'"),
    )

    checks = {c["name"] for c in sa.inspect(conn).get_check_constraints("announcement_slots")}
    if SOURCE_CHECK in checks:
        print("[МІГРАЦІЯ] Обмеження джерела запису вже стоїть")
    else:
        op.create_check_constraint(
            SOURCE_CHECK, "announcement_slots", "audio_source IN ('tts', 'upload')"
        )

    # --- the hashes, so the plant's 16 slots do not falsely go stale --------
    rows = conn.exec_driver_sql(
        "SELECT id, text, voice_id, audio_hash FROM announcement_slots "
        "WHERE audio IS NOT NULL AND audio_hash IS NOT NULL"
    ).fetchall()
    rewritten = 0
    for slot_id, text, voice_id, stored in rows:
        if stored != _old_hash(text, voice_id):
            # Already out of step with its own row: genuinely stale, and the
            # panel is right to keep saying so.
            continue
        conn.execute(
            sa.text("UPDATE announcement_slots SET audio_hash = :h WHERE id = :i"),
            {"h": _new_hash(text, voice_id, LEGACY_TEMPO), "i": slot_id},
        )
        rewritten += 1
    print(f"[МІГРАЦІЯ] Підписи наявних записів перераховано під темп 100%: {rewritten}")


def downgrade() -> None:
    conn = op.get_bind()

    if _table_exists(conn, "announcement_slots"):
        # The hashes first, while the rows still say what they were made from.
        rows = conn.exec_driver_sql(
            "SELECT id, text, voice_id, audio_hash FROM announcement_slots "
            "WHERE audio IS NOT NULL AND audio_hash IS NOT NULL"
        ).fetchall()
        for slot_id, text, voice_id, stored in rows:
            if stored != _new_hash(text, voice_id, LEGACY_TEMPO):
                continue
            conn.execute(
                sa.text("UPDATE announcement_slots SET audio_hash = :h WHERE id = :i"),
                {"h": _old_hash(text, voice_id), "i": slot_id},
            )

        checks = {c["name"] for c in sa.inspect(conn).get_check_constraints("announcement_slots")}
        if SOURCE_CHECK in checks:
            op.drop_constraint(SOURCE_CHECK, "announcement_slots", type_="check")
        columns = {c["name"] for c in sa.inspect(conn).get_columns("announcement_slots")}
        if "audio_source" in columns:
            op.drop_column("announcement_slots", "audio_source")

    if _table_exists(conn, "audio_settings"):
        checks = {c["name"] for c in sa.inspect(conn).get_check_constraints("audio_settings")}
        if TEMPO_CHECK in checks:
            op.drop_constraint(TEMPO_CHECK, "audio_settings", type_="check")
        columns = {c["name"] for c in sa.inspect(conn).get_columns("audio_settings")}
        # An uploaded gong is lost here, and there is nowhere else to put it:
        # the file in the image is the only other gong there is.
        for column in ("speech_tempo", "gong_audio"):
            if column in columns:
                op.drop_column("audio_settings", column)
