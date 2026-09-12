"""What the shop floor is told, and when.

Three jobs in one module, because they are one subject: keeping the audio for a
slot in step with its text, dispatching the slots whose minute has come, and
saying something out loud right now because a director typed it.

What this replaces. Until now the daily announcements were a systemd unit on
the server reading `/opt/factory_audio/config/schedule.json`, and adding one
meant an SSH session, a browser tab at ElevenLabs, and scp. The owner asked,
25.08.2026, that adding a new time and what to say at it be nothing more than
typing it in and saving.

Where the sound comes from is `audio_pipeline` (synthesis and loudness) and
`broadcast_service` (ducking and playback); this module owns the database and
the decisions.

One announcement at a time, enforced here by `_speaking`. Two overlapping
announcements would each duck the radio, and the first to finish would restore
its snapshot — which was taken while the other was already playing. The lock is
the reason that cannot happen, and it is also why the 12:30 and 13:15 slots
would queue rather than talk over each other if they were ever set a second
apart.
"""

import asyncio
import hashlib
from datetime import time

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.timeutils import now_kyiv
from database.config import AsyncSessionLocal
from database.models import AnnouncementSlot, AudioSettings
from services import audio_pipeline, broadcast_service

# Held for the whole of an announcement, chime included. Not a database lock:
# APScheduler runs in this process and there is exactly one of it (there is a
# comment in docker-compose.yml about why there is no `--workers`), so the
# announcements that can collide are all in this event loop.
_speaking = asyncio.Lock()

# The two values of `announcement_slots.audio_source`, matching
# ck_announcement_slots_audio_source. 'tts' is a machine reading the row's
# text; 'upload' is a file somebody recorded and sent up, and the difference
# decides whether editing the text can make the audio stale.
SOURCE_TTS = "tts"
SOURCE_UPLOAD = "upload"


def audio_hash(text: str, voice_id: str | None, tempo: int) -> str:
    """What the stored mp3 was made from.

    Text, voice and tempo together: changing any of them means the audio no
    longer says what the row says it does, or no longer says it the way the
    settings now call for. Stored beside the audio so the panel can show
    «текст змінено» instead of silently playing yesterday's wording.

    The tempo joined this in batch «Д3». Migration c3f8b1d64a29 rewrites every
    existing recording's hash at tempo 100 for that reason — without it the
    plant's sixteen perfectly good slots would all have read «Запис застарів»
    on the morning of the deploy.

    Since «К-N12» the number passed here is the slot's effective tempo, not the
    plant-wide setting: see `effective_tempo`.
    """
    return hashlib.sha256(f"{voice_id or ''}\n{text}\n{tempo}".encode()).hexdigest()


def tempo_or_plant_wide(own: int | None, settings: AudioSettings) -> int:
    """A chosen speed, or the plant's when nobody chose one.

    The rule of `effective_tempo` over a bare number rather than a stored row,
    because the «Прослухати» button has to answer the same question about a
    speed that is still only typed into the editor: there is no slot yet, and
    saving one to hear it is the ceremony that button exists to remove.

    Owner, 12.09.2026:
    «в общем темпе, но если стоит кастомная скорость — с кастомной».
    One rule, two callers, so a preview cannot promise a speed the
    saved recording will not have.
    """
    return own if own is not None else settings.speech_tempo


def effective_tempo(slot: AnnouncementSlot, settings: AudioSettings) -> int:
    """How fast THIS announcement is read — its own speed, or the plant's.

    «К-N12» (owner, 11.09.2026): the safety notice is not read at the speed of
    the lunch call, and until now the only way to slow one down was to slow the
    whole plant down. `slot.tempo` NULL is «як загальний» — the row follows
    `audio_settings.speech_tempo` and keeps following it when that knob moves,
    which is exactly the shape `gain` already has for loudness.

    One rule in one place, because three callers have to agree: the `atempo`
    stage at synthesis, the `audio_hash` stored beside the mp3, and the
    `is_stale` the panel draws its badge from. Two of them disagreeing is a
    recording that reads as fresh and sounds wrong.

    The behaviour this buys, written up in `docs/audio-runbook.md`: moving the
    global slider re-voices only the slots that never asked for a speed of
    their own.
    """
    return tempo_or_plant_wide(slot.tempo, settings)


async def get_settings(db: AsyncSession) -> AudioSettings:
    """The single settings row, created if this database has never had one.

    The migration seeds it, so in the plant it always exists. The upsert is for
    every other database — a test schema built from the models, a developer's
    empty stack — because a service with two code paths for "the settings may
    not be there" is a service that gets one of them wrong.
    """
    await db.execute(
        pg_insert(AudioSettings)
        .values(id=1, duck_percent=10, announce_gain=250, speech_tempo=100)
        .on_conflict_do_nothing(index_elements=["id"])
    )
    settings = await db.get(AudioSettings, 1)
    assert settings is not None  # noqa: S101 — just inserted if it was missing
    return settings


async def regenerate_slot(db: AsyncSession, slot: AnnouncementSlot) -> None:
    """Make the mp3 this slot's text and voice call for, and store it.

    Raises `audio_pipeline.SynthesisError` and leaves the row alone. Callers
    save the text first and treat a failed synthesis as a slot to retry, never
    as a save that failed: the words are what the owner typed, the audio is
    something a machine can make again.
    """
    settings = await get_settings(db)
    voice_id = settings.voice_id
    if not voice_id:
        raise audio_pipeline.SynthesisError("Не обрано голос — оберіть його у налаштуваннях звуку.")

    # The slot's own reading speed when it has one, the plant's when it does
    # not: both the mp3 and the hash beside it are made from the same number,
    # or the row would be stale the moment it was recorded.
    tempo = effective_tempo(slot, settings)
    slot.audio = await audio_pipeline.synthesize(slot.text, voice_id, tempo)
    slot.audio_hash = audio_hash(slot.text, voice_id, tempo)
    # Which voice this recording is in, not which voice it wants: there is one
    # house voice and it lives in the settings. Storing it here is what lets
    # the panel say «записано іншим голосом» after somebody changes it.
    slot.voice_id = voice_id
    # Recording over an uploaded file is how «Озвучити» un-does an upload —
    # the row goes back to being a machine reading its own text, and starts
    # tracking the wording again.
    slot.audio_source = SOURCE_TTS
    logger.info(f"[ОГОЛОШЕННЯ] Озвучено слот {slot.time:%H:%M} ({len(slot.audio)} байт)")


def is_stale(slot: AnnouncementSlot, house_voice: str | None, tempo: int) -> bool:
    """Whether the stored audio still matches the text, the voice and the tempo.

    Four ways to be out of date, and the panel draws the same badge for all
    of them because the repair is the same button: never recorded, recorded
    from wording that has since been edited, recorded in the voice that was
    the house voice before somebody changed it, or recorded at a reading speed
    the row has since moved off.

    `tempo` is the slot's effective one — `effective_tempo(slot, settings)`,
    never the plant-wide setting straight out of the row. That is what makes a
    move of the global slider leave a slot with a tempo of its own alone: its
    effective tempo did not change, so neither did its hash.

    An uploaded recording is never stale. Nothing about it was derived from the
    row — the text beside it is a caption somebody wrote so the schedule reads
    sensibly, and re-typing that caption must not offer to overwrite a file the
    owner recorded. «Озвучити» still does, deliberately and on a press.
    """
    if slot.audio is None:
        return True
    if slot.audio_source == SOURCE_UPLOAD:
        return False
    if slot.voice_id != house_voice:
        return True
    return slot.audio_hash != audio_hash(slot.text, slot.voice_id, tempo)


async def play_audio(db: AsyncSession, mp3: bytes, chime: bool, gain: int | None = None) -> None:
    """Put an mp3 out of the speakers, one announcement at a time.

    Playback is subprocesses from end to end (ffmpeg, paplay, pactl), so it
    goes to a thread — invariant 21, and the event loop here is also serving
    the tablets.

    The ducking always comes out of the settings row: how far the radio steps
    aside is a property of the plant, not of the thing being said. Loudness
    used to be too; since 28.08.2026 a slot may carry its own (`gain` here,
    the caller passes `slot.gain`), and None keeps the plant-wide setting —
    both for slots that never chose one and for callers, like the director's
    broadcast, that have no slot at all.

    The chime is read from the settings here rather than looked up down in
    `broadcast_service`: that module plays sound and knows nothing about the
    database, and this one has the session open already.
    """
    settings = await get_settings(db)
    duck = settings.duck_percent
    effective_gain = gain if gain is not None else settings.announce_gain
    gong = settings.gong_audio if chime else None
    async with _speaking:
        await asyncio.to_thread(
            broadcast_service.play_announcement_audio, mp3, chime, duck, effective_gain, gong
        )


async def speak_text(db: AsyncSession, text: str, chime: bool = True) -> None:
    """Say something now, in the best voice available.

    ElevenLabs first, because that is the voice the plant's announcements are
    in and a broadcast should not sound like a different building. gTTS when
    that fails for any reason — no key configured, no credit, no answer — since
    the director pressing «Колонки» wants the shop floor told, not a lesson in
    which synthesiser was unavailable. Both are normalised to the same loudness
    on the way out.
    """
    settings = await get_settings(db)
    mp3: bytes | None = None

    tempo = settings.speech_tempo
    if audio_pipeline.is_configured() and settings.voice_id:
        try:
            mp3 = await audio_pipeline.synthesize(text, settings.voice_id, tempo)
        except audio_pipeline.SynthesisError as exc:
            logger.warning(f"[ОГОЛОШЕННЯ] ElevenLabs недоступний, беремо gTTS: {exc}")

    if mp3 is None:
        raw = await asyncio.to_thread(broadcast_service.gtts_mp3, text)
        # The reading speed follows the same setting down the fallback path:
        # a director's one-off announcement that gabbles because ElevenLabs
        # was down is the same complaint in a different voice.
        mp3 = await asyncio.to_thread(audio_pipeline.normalize_loudness, raw, tempo)

    await play_audio(db, mp3, chime)


async def due_slots(db: AsyncSession, at: time) -> list[AnnouncementSlot]:
    """The enabled slots whose minute this is.

    Compared to the minute and not to the second: the dispatcher runs on a
    cron trigger every minute, and a slot is «10:20», not «10:20:00».
    """
    result = await db.execute(
        select(AnnouncementSlot)
        .where(
            AnnouncementSlot.enabled.is_(True),
            AnnouncementSlot.time >= at.replace(second=0, microsecond=0),
            AnnouncementSlot.time <= at.replace(second=59, microsecond=999999),
        )
        .order_by(AnnouncementSlot.id)
    )
    return list(result.scalars().all())


async def announce_due_slots() -> None:
    """The dispatcher: once a minute, all day.

    Re-raises after logging, as every scheduled job must (invariant 22) — a job
    that swallows its exception defeats `job_guard`, and the failure mode this
    protects against is the shop floor quietly stopping being told about lunch.

    A slot with no audio is skipped with a warning rather than an exception:
    that is a row somebody saved while the synthesiser was down, and it is a
    thing to fix in the panel, not a reason to page anyone at 10:20.
    """
    async with AsyncSessionLocal() as db:
        slots = await due_slots(db, now_kyiv().time())
        if not slots:
            return

        failure: Exception | None = None
        for slot in slots:
            if not slot.audio:
                logger.warning(
                    f"[ОГОЛОШЕННЯ] Слот {slot.time:%H:%M} увімкнено, але не озвучено — пропускаємо"
                )
                continue
            try:
                logger.info(f"[ОГОЛОШЕННЯ] {slot.time:%H:%M} — {slot.text[:60]}")
                await play_audio(db, slot.audio, slot.chime, slot.gain)
            except Exception as exc:
                # One slot that will not play must not take the rest of the
                # minute's announcements with it. The failure still has to
                # leave the building, so the first one is kept and raised once
                # every other slot has had its turn.
                logger.error(f"[ОГОЛОШЕННЯ] Слот {slot.time:%H:%M} не відтворено: {exc}")
                failure = failure or exc

        if failure is not None:
            raise failure
