"""The shop floor's sound, from the control panel.

Everything here is behind MANAGE_SYSTEM: this is the screen that decides what
a hundred people hear all day, and there is no read-only half of it worth
opening up.

Three subjects, deliberately in one router because they are one screen —
the radio (which station, how loud), the announcements (what is said and when),
and the two settings both of them share.

On the Ukrainian in the error messages: every `detail` in this file is rendered
straight into the panel, so it says what a director can act on rather than what
a developer would grep for. The details a developer needs go to the log.
"""

import asyncio
from datetime import date, time

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.permissions import Permission
from core.ratelimit import RateLimit
from core.security import RequirePermission
from core.timeutils import now_kyiv
from database.config import get_db
from database.models import (
    AdminActionLog,
    AnnouncementSlot,
    AudioSettings,
    RadioStation,
    VoicePreview,
    Worker,
)
from services import announce_service, audio_pipeline, broadcast_service, radio_service

router = APIRouter(prefix="/api/v1/audio", tags=["audio"])


# ==========================================
# WHAT COMES IN
# ==========================================


class StationIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    # An http(s) address with no whitespace in it. The pattern is here so a
    # mistyped address is a Ukrainian «неправильна адреса» from the form rather
    # than a refusal from MPD three seconds later — and it keeps a newline out
    # of a protocol whose commands end at one (radio_service refuses those too,
    # which is the layer that must not be relied on being reached).
    stream_url: str = Field(min_length=1, max_length=500, pattern=r"^https?://\S+$")
    sort_order: int = 0


# A copy of the CONSTRAINT_MESSAGES line for ck_announcement_slots_tempo
# (main.py), which cannot be imported here — main.py imports this router. The
# copy is deliberate and so is the duplication test: the sentence a director
# reads must be the same whether the value was stopped at the edge or by the
# CHECK, and the two arriving out of step is a bug nobody would see.
SLOT_TEMPO_MESSAGE = "Темп мовлення цього оголошення - від 60 до 110 %, або порожньо (як загальний)"


def _slot_tempo_or_none(value: int | None) -> int | None:
    """The CHECK's bounds, refused at the edge and in the CHECK's words.

    `ge`/`le` on the field would refuse the same values, but in pydantic's
    English — and this is a number a director types into a panel that renders
    the refusal straight onto the screen. The sentence is the one the database
    would have given if the row had got that far.

    Shared by the slot editor and the test listen, because the two now carry
    the same number and a speed the preview accepted must be a speed the slot
    can be saved with.
    """
    if value is not None and not (audio_pipeline.MIN_TEMPO <= value <= audio_pipeline.MAX_TEMPO):
        raise ValueError(SLOT_TEMPO_MESSAGE)
    return value


class SlotIn(BaseModel):
    # A time of day, no seconds: the dispatcher wakes once a minute, and a slot
    # at 10:20:30 would be a row that fires at 10:20 and reads as a lie.
    time: time
    text: str = Field(min_length=1, max_length=500)
    enabled: bool = True
    chime: bool = False
    # This slot's own playback loudness; None follows the plant-wide
    # announce_gain. Bounds match ck_announcement_slots_gain, so the panel is
    # refused here with a field error rather than by the database with a
    # constraint name. PUT replaces the whole row, so every editor — the
    # enable toggle included — must send this field back or it resets.
    gain: int | None = Field(default=None, ge=100, le=300)
    # This slot's own reading speed; None follows the plant-wide speech_tempo
    # and keeps following it when that knob moves («К-N12», owner 11.09.2026).
    # The PUT replaces the whole row, so this field obliges every editor the
    # way `gain` does — a payload without it clears a chosen speed.
    tempo: int | None = None
    # «ОГ-2»: the one Kyiv date this slot plays on; None is every day. The one
    # field a PUT may leave out: a tab opened before the deploy does not know
    # it, and its toggle turned a one-day slot into a daily one.
    play_on: date | None = None
    # Whether to record the slot after saving it. None keeps the rule that has
    # always applied — record when the words changed, and not when a toggle
    # moved — and the two explicit answers are the owner's, 29.08.2026:
    # «озвучивать или переозвучивать или не озвучивать». True re-records
    # wording that did not change (a voice that read a word oddly); False
    # saves the words and leaves the recording alone, which is what somebody
    # editing the caption of an uploaded file wants.
    synthesize: bool | None = None

    @field_validator("tempo")
    @classmethod
    def _a_speed_of_its_own_or_none_at_all(cls, value: int | None) -> int | None:
        return _slot_tempo_or_none(value)


class SettingsIn(BaseModel):
    voice_id: str | None = None
    # 0 is a mute and 100 is no ducking at all; both are legitimate answers to
    # "how loud should the radio be while somebody is talking".
    duck_percent: int = Field(ge=0, le=100)
    # 100 is the recording as made; the plant runs at 250. The bounds match
    # ck_audio_settings_announce_gain, so the panel is refused here with a
    # field error rather than by the database with a constraint name.
    announce_gain: int = Field(ge=100, le=300)
    # How fast the synthesiser reads, percent of its natural pace. Bounds from
    # ck_audio_settings_speech_tempo. Unlike the two above this is baked into
    # the recording, so moving it marks every synthesised slot stale rather
    # than changing how they sound tonight — the panel says so.
    speech_tempo: int = Field(
        default=audio_pipeline.DEFAULT_TEMPO,
        ge=audio_pipeline.MIN_TEMPO,
        le=audio_pipeline.MAX_TEMPO,
    )


class PreviewTextIn(BaseModel):
    """A sentence to hear before it becomes a slot. Same bounds as `SlotIn.text`."""

    text: str = Field(min_length=1, max_length=500)
    # The speed showing in the editor, saved or not; None is «як загальний» and
    # reads at the plant-wide `speech_tempo`, exactly as an unsaved slot would.
    # Owner, 12.09.2026: a test listen at the house speed is the wrong answer
    # when the announcement being written is the slow one.
    tempo: int | None = None

    @field_validator("tempo")
    @classmethod
    def _a_speed_of_its_own_or_none_at_all(cls, value: int | None) -> int | None:
        return _slot_tempo_or_none(value)


class VolumeIn(BaseModel):
    percent: int = Field(ge=0, le=100)


# nginx allows 15 MB of request body, and the same ceiling as a worker
# photograph for the same reason: it is comfortably above anything real (a
# ten-second chime is tens of kilobytes) and low enough that one long request
# cannot fill the server's disk.
MAX_AUDIO_BYTES = 10 * 1024 * 1024


async def _accept_audio_upload(upload: UploadFile) -> bytes:
    """A file somebody chose, checked and levelled, or a Ukrainian refusal.

    Read with a cap rather than in full: `UploadFile` spools to disk past a
    megabyte, so an unbounded read is not a memory problem but a way to fill
    the disk. Validated by decoding, because the name and the content type are
    both whatever the browser felt like sending, and a photograph stored as an
    announcement is silence at 10:20.

    Levelled through the same loudnorm the synthesised announcements go
    through, so an uploaded recording sits at the same -14 LUFS as the rest of
    the day and the loudness slider means one thing everywhere. The reading
    speed is deliberately NOT applied: it is a setting about how a machine
    reads, and stretching a recording a person made themselves would be the
    panel editing their voice.
    """
    raw = await upload.read(MAX_AUDIO_BYTES + 1)
    if len(raw) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Файл завеликий - оберіть запис до 10 МБ")
    if not raw:
        raise HTTPException(status_code=422, detail="Файл порожній")

    try:
        playable = await asyncio.to_thread(audio_pipeline.has_audio_stream, raw)
    except audio_pipeline.SynthesisError as exc:
        # The tooling, not the file: a 422 here would tell somebody their
        # perfectly good recording is broken.
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not playable:
        raise HTTPException(
            status_code=422,
            detail="У файлі немає звуку - оберіть аудіозапис (mp3, wav, ogg тощо)",
        )

    return await asyncio.to_thread(audio_pipeline.normalize_loudness, raw)


# ==========================================
# WHAT GOES OUT
# ==========================================


def _refuse_a_past_moment(payload: SlotIn, play_on: date | None) -> None:
    """A slot for one day has to have its moment still ahead of it («ОГ-2»).

    The database cannot hold this rule, a CHECK does not know the clock. A row
    saved switched off is let through: it cannot sound, and refusing it would
    leave a one-day slot that failed impossible to switch off.
    """
    if play_on is None or not payload.enabled:
        return
    if announce_service.moment_of(play_on, payload.time) <= now_kyiv():
        raise HTTPException(
            status_code=422,
            detail="Цей час уже минув - оберіть пізніший час або іншу дату.",
        )


async def _slot_answer(db: AsyncSession, slot: AnnouncementSlot) -> dict:
    """One slot as the panel needs it, with what the journal says about it."""
    settings = await announce_service.get_settings(db)
    plays = await announce_service.plays_of(db, now_kyiv().date(), [slot.id])
    return _slot_out(slot, settings, plays.get(slot.id))


def _slot_out(
    slot: AnnouncementSlot,
    settings: AudioSettings,
    plays: announce_service.SlotPlays | None = None,
) -> dict:
    """A slot as the panel needs it — the audio itself is a separate request.

    `has_audio`, `stale` and `audio_source` are what the row's badge is drawn
    from: nothing recorded yet, a recording that no longer matches what the row
    now says (different wording, a different house voice, a different reading
    speed), or a file somebody uploaded, which is none of the above and never
    goes out of date.

    The whole settings row rather than the two values pulled out of it, since
    «К-N12»: whether a recording is stale depends on the slot's effective
    tempo, and a caller that reached in for `speech_tempo` itself would be
    calling every overridden slot stale the moment the global slider moved.

    `audio_version` goes into the recording's URL as `?v=`. The GET already
    answers `no-store`, but Chrome's media cache ignores that often enough that
    ▶ after «Озвучити» replayed the previous voice — the same bug the worker
    photos had, fixed the same way. It moves on any edit of the row, not only
    on new audio; a spare refetch is nothing, a stale replay was the complaint.

    `last_play` and `missed_today` are what the row's second line is written
    from («ОГ-1»); `audio_seconds` is the length of the recording, which is all
    a person sees of a file they have just uploaded.
    """
    plays = plays or announce_service.SlotPlays()
    return {
        "id": slot.id,
        "time": slot.time.strftime("%H:%M"),
        "text": slot.text,
        "enabled": slot.enabled,
        "chime": slot.chime,
        "gain": slot.gain,
        "tempo": slot.tempo,
        "has_audio": slot.audio is not None,
        "stale": announce_service.is_stale(
            slot, settings.voice_id, announce_service.effective_tempo(slot, settings)
        ),
        "voice_id": slot.voice_id,
        "audio_source": slot.audio_source,
        "audio_version": int(slot.updated_at.timestamp()) if slot.updated_at else 0,
        "audio_seconds": audio_pipeline.mp3_seconds(slot.audio) if slot.audio else None,
        "play_on": slot.play_on.isoformat() if slot.play_on else None,
        "last_play": None
        if plays.last is None
        else {
            **announce_service.play_out(plays.last),
            "previous_sink": plays.previous_sink,
        },
        "missed_today": announce_service.missed_today(slot, plays, now_kyiv()),
    }


def _station_out(station: RadioStation) -> dict:
    return {
        "id": station.id,
        "name": station.name,
        "stream_url": station.stream_url,
        "sort_order": station.sort_order,
    }


# ==========================================
# THE RADIO
# ==========================================


@router.get("/radio/status")
async def radio_status(
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """What MPD is doing, and which of our stations that is.

    Answers 200 with `available: false` rather than 503 when MPD cannot be
    reached. The panel draws the station list either way — the fact that the
    music server is unreachable is information on that screen, not an error
    that should blank it.
    """
    stations = (
        (await db.execute(select(RadioStation).order_by(RadioStation.sort_order, RadioStation.id)))
        .scalars()
        .all()
    )

    try:
        state = await radio_service.status()
    except radio_service.RadioUnavailableError as exc:
        logger.warning(f"[РАДІО] Статус недоступний: {exc}")
        return {
            "status": "success",
            "data": {
                "available": False,
                "reason": "Радіосервер недоступний з контейнера. "
                "Потрібне правило фаєрвола на сервері - docs/audio-runbook.md.",
                "stations": [_station_out(s) for s in stations],
            },
        }

    # MPD reports the URL it is playing; matching it back to a row is what lets
    # the panel highlight a station instead of printing a stream address.
    playing_url = state.get("file", "")
    current = next((s for s in stations if s.stream_url == playing_url), None)

    return {
        "status": "success",
        "data": {
            "available": True,
            "state": state.get("state", "unknown"),
            "volume": int(state.get("volume", "0") or 0),
            "stream_url": playing_url,
            "station_id": current.id if current else None,
            # What the stream itself says it is playing, when it says anything:
            # the track title on a radio stream, which is nice to see and never
            # to be relied on.
            "now_playing": state.get("Title", ""),
            "stations": [_station_out(s) for s in stations],
        },
    }


@router.post("/radio/play/{station_id}")
async def play_station(
    station_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Switch the workshop to a station."""
    station = await db.get(RadioStation, station_id)
    if station is None:
        raise HTTPException(status_code=404, detail="Станцію не знайдено")

    try:
        await radio_service.play_stream(station.stream_url)
    except radio_service.RadioUnavailableError as exc:
        logger.error(f"[РАДІО] Не вдалося перемкнути станцію: {exc}")
        raise HTTPException(
            status_code=503,
            detail="Радіосервер недоступний - станцію не перемкнено.",
        ) from exc

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Радіо",
            description=f"Перемкнув радіо на «{station.name}»",
        )
    )
    await db.commit()
    return {"status": "success", "message": f"Увімкнено «{station.name}»"}


@router.put("/radio/volume")
async def set_radio_volume(
    payload: VolumeIn,
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """How loud the radio is when nothing is being announced."""
    try:
        await radio_service.set_volume(payload.percent)
    except radio_service.RadioUnavailableError as exc:
        logger.error(f"[РАДІО] Не вдалося змінити гучність: {exc}")
        raise HTTPException(
            status_code=503, detail="Радіосервер недоступний - гучність не змінено."
        ) from exc
    return {"status": "success", "message": f"Гучність радіо - {payload.percent}%"}


@router.get("/stations")
async def list_stations(
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    result = await db.execute(
        select(RadioStation).order_by(RadioStation.sort_order, RadioStation.id)
    )
    return {"status": "success", "data": [_station_out(s) for s in result.scalars().all()]}


@router.post("/stations")
async def add_station(
    payload: StationIn,
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    station = RadioStation(
        name=payload.name.strip(),
        stream_url=payload.stream_url.strip(),
        sort_order=payload.sort_order,
    )
    db.add(station)
    # The unique name is a database constraint, and the handler in main.py
    # turns its violation into the Ukrainian sentence from CONSTRAINT_MESSAGES.
    await db.commit()
    await db.refresh(station)
    return {"status": "success", "data": _station_out(station)}


@router.put("/stations/{station_id}")
async def edit_station(
    station_id: int,
    payload: StationIn,
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    station = await db.get(RadioStation, station_id)
    if station is None:
        raise HTTPException(status_code=404, detail="Станцію не знайдено")
    station.name = payload.name.strip()
    station.stream_url = payload.stream_url.strip()
    station.sort_order = payload.sort_order
    await db.commit()
    await db.refresh(station)
    return {"status": "success", "data": _station_out(station)}


@router.delete("/stations/{station_id}")
async def delete_station(
    station_id: int,
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Take a station off the list.

    Deliberately does not stop the radio: if this is what is playing, it keeps
    playing until somebody chooses something else. Silence in the workshop is
    not a thing to cause as a side effect of tidying a list.
    """
    station = await db.get(RadioStation, station_id)
    if station is None:
        raise HTTPException(status_code=404, detail="Станцію не знайдено")
    await db.delete(station)
    await db.commit()
    return {"status": "success"}


# ==========================================
# THE ANNOUNCEMENTS
# ==========================================


@router.get("/slots")
async def list_slots(
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """The day, in the order it happens."""
    settings = await announce_service.get_settings(db)
    await db.commit()
    result = await db.execute(
        select(AnnouncementSlot).order_by(AnnouncementSlot.time, AnnouncementSlot.id)
    )
    slots = result.scalars().all()
    plays = await announce_service.plays_of(db, now_kyiv().date())
    return {
        "status": "success",
        "data": [_slot_out(s, settings, plays.get(s.id)) for s in slots],
    }


@router.get("/plays")
async def list_plays(
    limit: int = Query(announce_service.PLAYS_PAGE, ge=1),
    before: int | None = Query(None, ge=1),
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """«Журнал відтворень», newest first («ОГ-1»).

    Keyset by `id` and never more than a hundred rows at once: the table is
    kept forever, so an offset would get slower with every announcement.
    """
    rows, has_more = await announce_service.list_plays(db, limit, before)
    return {
        "status": "success",
        "data": {
            "rows": [
                {
                    "id": row.id,
                    "slot_time": row.slot_time.strftime("%H:%M"),
                    "text": row.text,
                    **announce_service.play_out(row),
                }
                for row in rows
            ],
            "has_more": has_more,
        },
    }


async def _save_and_voice(db: AsyncSession, slot: AnnouncementSlot, record: bool) -> dict:
    """Commit the words, then try to record them. In that order, always.

    A synthesis that fails must never cost somebody the sentence they typed —
    it is one API call away from working again, and the panel offers the retry.
    So the row is committed first and the mp3 is a second, best-effort step
    whose failure comes back as a message beside a saved slot (invariant 29
    the other way round: this write DID happen, and says so).

    `record` false saves the words and stops there. The caller decides — the
    editor's «Озвучити після збереження» switch, or the old rule about the
    text having changed — and the same two commits happen either way, so a
    slot saved silently is still a slot saved.
    """
    await db.commit()
    await db.refresh(slot)

    warning: str | None = None
    if record:
        try:
            await announce_service.regenerate_slot(db, slot)
            await db.commit()
            await db.refresh(slot)
        except audio_pipeline.SynthesisError as exc:
            logger.warning(f"[ОГОЛОШЕННЯ] Слот {slot.time:%H:%M} збережено без озвучення: {exc}")
            await db.rollback()
            await db.refresh(slot)
            warning = f"Слот збережено, але не озвучено: {exc}"

    # Read after the rollback, never before it. A rollback expires every object
    # the session had loaded, whatever `expire_on_commit` says, so a settings
    # row fetched above and read down in `_slot_out` would be a lazy load —
    # which under async SQLAlchemy is a MissingGreenlet rather than a value,
    # and the path that hits it is the one where the synthesiser was down.
    return {"status": "success", "data": await _slot_answer(db, slot), "warning": warning}


@router.post("/slots")
async def add_slot(
    payload: SlotIn,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    _refuse_a_past_moment(payload, payload.play_on)
    slot = AnnouncementSlot(
        time=payload.time.replace(second=0, microsecond=0),
        text=payload.text.strip(),
        enabled=payload.enabled,
        chime=payload.chime,
        gain=payload.gain,
        tempo=payload.tempo,
        play_on=payload.play_on,
    )
    db.add(slot)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Оголошення",
            description=f"Додав оголошення о {payload.time:%H:%M}",
        )
    )
    # A new slot has nothing but new words in it, so the automatic answer is
    # yes; only an explicit `synthesize: false` — «save it, I will upload my
    # own recording» — holds the synthesiser back.
    return await _save_and_voice(db, slot, payload.synthesize is not False)


@router.put("/slots/{slot_id}")
async def edit_slot(
    slot_id: int,
    payload: SlotIn,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Change a slot, and re-record it when the change calls for that.

    The default rule is still «only if the words changed»: switching one on and
    off is the common edit by far, and it must not spend an ElevenLabs
    character or three seconds of a director's afternoon. Since 29.08.2026 the
    editor can also say so outright, either way — `synthesize` true re-records
    wording that did not change, false keeps the recording that is there.

    The one place the default rule does not apply is a slot holding an uploaded
    recording; see below.
    """
    slot = await db.get(AnnouncementSlot, slot_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="Оголошення не знайдено")
    play_on = payload.play_on if "play_on" in payload.model_fields_set else slot.play_on
    _refuse_a_past_moment(payload, play_on)

    text_changed = slot.text != payload.text.strip()
    # An uploaded recording's text is a caption, not a script, so editing it
    # says nothing about the audio. Under the default rule a corrected typo
    # would throw away a file somebody recorded and put a synthesised voice in
    # its place — the one thing the upload exists to avoid. Only an explicit
    # «Озвучити» converts such a slot back.
    was_uploaded = slot.audio_source == announce_service.SOURCE_UPLOAD
    # Unlike the loudness, a reading speed is baked into the mp3, so a slot
    # whose tempo moved is stale the moment it is saved. It joins the default
    # rule for that reason: leaving it out would save a row the panel then asks
    # somebody to repair by hand, over a change they had just made on purpose.
    tempo_changed = slot.tempo != payload.tempo
    slot.time = payload.time.replace(second=0, microsecond=0)
    slot.text = payload.text.strip()
    slot.enabled = payload.enabled
    slot.chime = payload.chime
    slot.gain = payload.gain
    slot.tempo = payload.tempo
    slot.play_on = play_on

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Оголошення",
            description=f"Змінив оголошення о {payload.time:%H:%M}",
        )
    )

    record = (
        payload.synthesize
        if payload.synthesize is not None
        else ((text_changed or tempo_changed) and not was_uploaded)
    )
    if not record:
        await db.commit()
        await db.refresh(slot)
        return {"status": "success", "data": await _slot_answer(db, slot), "warning": None}

    return await _save_and_voice(db, slot, True)


@router.delete("/slots/{slot_id}")
async def delete_slot(
    slot_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    slot = await db.get(AnnouncementSlot, slot_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="Оголошення не знайдено")
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Оголошення",
            description=f"Видалив оголошення о {slot.time:%H:%M}",
        )
    )
    await db.delete(slot)
    await db.commit()
    return {"status": "success"}


@router.post(
    "/slots/{slot_id}/voice",
    dependencies=[Depends(RateLimit("audio_synthesis", limit=60, window=600))],
)
async def voice_slot(
    slot_id: int,
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Record this slot again — the retry, and the way a changed voice is applied.

    Rate-limited because each call is money: a held-down button is a bill at
    ElevenLabs, and sixty in ten minutes is far more than seventeen slots need.
    """
    slot = await db.get(AnnouncementSlot, slot_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="Оголошення не знайдено")

    try:
        await announce_service.regenerate_slot(db, slot)
    except audio_pipeline.SynthesisError as exc:
        await db.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    await db.commit()
    await db.refresh(slot)
    return {"status": "success", "data": await _slot_answer(db, slot)}


@router.post(
    "/slots/{slot_id}/audio",
    dependencies=[Depends(RateLimit("audio_upload", limit=20, window=600))],
)
async def upload_slot_audio(
    slot_id: int,
    recording: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Somebody's own recording, in place of the synthesised one.

    The owner asked for it on 29.08.2026: «поле куда можно прикрепить свой файл».
    What it buys is the announcements a synthesiser reads badly: a jingle, a name
    it mispronounces, or simply a person's own voice.

    The row's text stays, and becomes a caption: it is what the schedule shows
    and what the journal records, and editing it no longer makes the audio
    stale, because nothing about the audio came from it. Pressing «Озвучити»
    is how a slot goes back to being read by the machine.

    Its own rate-limit bucket rather than `audio_synthesis`: nothing here is
    billed by ElevenLabs, but every upload is two ffmpeg runs and ten
    megabytes over the plant's link.
    """
    slot = await db.get(AnnouncementSlot, slot_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="Оголошення не знайдено")

    slot.audio = await _accept_audio_upload(recording)
    slot.audio_source = announce_service.SOURCE_UPLOAD
    # Neither means anything for a file nobody synthesised, and leaving the old
    # values behind would have the panel claim this recording is in a voice it
    # has never been in.
    slot.audio_hash = None
    slot.voice_id = None

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Оголошення",
            description=f"Завантажив свій запис для оголошення о {slot.time:%H:%M}",
        )
    )
    await db.commit()
    await db.refresh(slot)
    logger.info(f"[ОГОЛОШЕННЯ] Слот {slot.time:%H:%M} - свій запис ({len(slot.audio or b'')} байт)")
    return {"status": "success", "data": await _slot_answer(db, slot)}


@router.get("/slots/{slot_id}/audio")
async def slot_audio(
    slot_id: int,
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> Response:
    """The recording itself, for listening to in the browser before it goes out.

    `no-store`: the whole point of the button is to hear what is stored now,
    and a cached answer would play the version somebody just replaced.
    """
    slot = await db.get(AnnouncementSlot, slot_id)
    if slot is None or slot.audio is None:
        raise HTTPException(status_code=404, detail="Це оголошення ще не озвучено")
    return Response(
        content=slot.audio,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.post(
    "/slots/{slot_id}/play",
    dependencies=[Depends(RateLimit("audio_test", limit=10, window=600))],
)
async def play_slot_now(
    slot_id: int,
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Play a slot into the workshop right now, to hear it where it lands.

    Shares the `audio_test` bucket with the speaker test in the director panel:
    both put sound into a room full of people, and ten in ten minutes is
    already generous.
    """
    slot = await db.get(AnnouncementSlot, slot_id)
    if slot is None or slot.audio is None:
        raise HTTPException(status_code=404, detail="Це оголошення ще не озвучено")

    try:
        # The slot's own gain, exactly as the dispatcher would play it: the
        # button exists to hear what 10:20 will sound like, not a preview at
        # a loudness the real thing will not use.
        await announce_service.play_audio(
            db,
            slot.audio,
            slot.chime,
            slot.gain,
            said=announce_service.said_of(slot, announce_service.BY_HAND),
        )
    except Exception as exc:
        # The real message, unlike /broadcast: the caller holds MANAGE_SYSTEM,
        # is standing on this screen to diagnose the sound, and the alternative
        # is reading container logs over SSH.
        logger.error(f"[ОГОЛОШЕННЯ] Тест слоту не пройшов: {exc}")
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {"status": "success", "message": "Відтворено в цеху"}


@router.post(
    "/preview-text",
    dependencies=[Depends(RateLimit("audio_synthesis", limit=60, window=600))],
)
async def preview_text(
    payload: PreviewTextIn,
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> Response:
    """This wording, in the house voice, at the speed the editor shows, before it is saved.

    The owner, 29.08.2026: «кнопку прослушивания тестового возле поля текст».
    Writing an announcement is a matter of hearing how the synthesiser reads a
    particular sentence — where it puts the stress in «перекур», whether the
    tempo is right for it — and until now the only way to find out was to save
    the slot, which recorded it, listed it, and made it a thing to undo.

    The speed comes from the payload and falls back to the plant-wide one.
    The owner, 12.09.2026:
    «в общем темпе, но если стоит кастомная скорость — с кастомной».
    It is the slot's own number even before the row exists, which
    is the half of «before it is saved» that was missing: a director tuning the
    slow safety notice was hearing it at the lunch call's pace.

    Nothing is stored: not the slot, not the mp3, not a preview cache row. It
    shares the `audio_synthesis` bucket with «Озвучити» because it is the same
    paid call to the same account, and unlike the voice auditions it cannot be
    cached — the whole point is that the text is different every time.

    Plays in the browser of whoever pressed the button. Like a voice audition
    and unlike «У цех», it must not reach the workshop speakers.
    """
    settings = await announce_service.get_settings(db)
    await db.commit()

    if not audio_pipeline.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Не налаштовано ключ ElevenLabs - прослухати текст неможливо",
        )
    if not settings.voice_id:
        raise HTTPException(
            status_code=503,
            detail="Не обрано голос - оберіть його у налаштуваннях звуку нижче",
        )

    try:
        audio = await audio_pipeline.synthesize(
            payload.text.strip(),
            settings.voice_id,
            announce_service.tempo_or_plant_wide(payload.tempo, settings),
        )
    except audio_pipeline.SynthesisError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


# ==========================================
# THE GONG
# ==========================================


@router.get("/gong")
async def get_gong(
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> Response:
    """The chime an announcement with «З гонгом» plays before the words.

    Answers the uploaded one when there is one and the file from the image when
    there is not, so the button says «this is what the shop floor hears» rather
    than «this is what is in the database». `no-store` for the same reason a
    slot's recording is: the point of pressing it is to hear what is stored
    now, not the gong somebody replaced a moment ago.
    """
    settings = await announce_service.get_settings(db)
    await db.commit()

    if settings.gong_audio:
        return Response(
            content=settings.gong_audio,
            media_type="audio/mpeg",
            headers={"Cache-Control": "no-store"},
        )

    packaged = broadcast_service.default_gong_path()
    if not packaged.exists():
        # Only reachable on an image built wrong, and then it is worth saying
        # which file is missing rather than answering an empty body.
        logger.error(f"[ЗВУК] Штатний гонг відсутній в образі: {packaged}")
        raise HTTPException(
            status_code=503,
            detail="Штатного гонга немає в образі бекенда - потрібен деплой з оновленим образом.",
        )
    return Response(
        content=packaged.read_bytes(),
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.put(
    "/gong",
    dependencies=[Depends(RateLimit("audio_upload", limit=20, window=600))],
)
async def upload_gong(
    gong: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Replace the two-tone ding-dong with something the plant chose.

    Asked for on 29.08.2026. Until now the chime was a file inside the image,
    so changing it meant a commit and a deploy — for a sound whose whole job is
    to be the one the shop floor looks up at.

    Levelled on the way in, like every other announcement: a chime recorded
    quietly would be inaudible under the gain the words play at, and a loud one
    would arrive as the distortion loudnorm exists to prevent.
    """
    settings = await announce_service.get_settings(db)
    settings.gong_audio = await _accept_audio_upload(gong)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Звук",
            description="Завантажив свій гонг для оголошень",
        )
    )
    await db.commit()
    return {"status": "success", "message": "Гонг збережено"}


@router.delete("/gong")
async def reset_gong(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Back to the ding-dong that ships with the system."""
    settings = await announce_service.get_settings(db)
    if settings.gong_audio is None:
        # Not an error — the standard gong is already what plays — but saying
        # so beats a green toast for a deletion that deleted nothing.
        return {"status": "success", "message": "Уже звучить штатний гонг"}

    settings.gong_audio = None
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Звук",
            description="Повернув штатний гонг для оголошень",
        )
    )
    await db.commit()
    return {"status": "success", "message": "Повернуто штатний гонг"}


# ==========================================
# SETTINGS
# ==========================================


@router.get("/voices")
async def list_voices(
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """The voices available on the plant's ElevenLabs account."""
    if not audio_pipeline.is_configured():
        return {"status": "success", "data": [], "configured": False}
    try:
        voices = await audio_pipeline.list_voices()
    except audio_pipeline.SynthesisError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"status": "success", "data": voices, "configured": True}


@router.get(
    "/quota",
    dependencies=[Depends(RateLimit("audio_quota", limit=30, window=600))],
)
async def elevenlabs_quota(
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """How much of the ElevenLabs character allowance is used («К-N14», 11.09.2026).

    Three answers, and the panel draws each differently: no key at all
    (`configured: false` — the card above already says so, the meter stays
    away), a key but no figure (`known: false` —
    «Немає зв'язку з ElevenLabs — залишок невідомий»), and the figure with its
    level. Never a 503 for the
    middle case: an unknown quota is an ordinary answer on a screen whose other
    cards work fine without it.
    """
    if not audio_pipeline.is_configured():
        return {"status": "success", "data": {"configured": False, "known": False}}

    quota = await audio_pipeline.subscription()
    if quota is None:
        return {"status": "success", "data": {"configured": True, "known": False}}

    used = audio_pipeline.quota_used_percent(quota)
    return {
        "status": "success",
        "data": {
            "configured": True,
            "known": True,
            **quota,
            "used_percent": used,
            "level": audio_pipeline.quota_level(used),
        },
    }


@router.get(
    "/voices/{voice_id}/preview",
    dependencies=[Depends(RateLimit("voice_preview", limit=30, window=600))],
)
async def voice_preview(
    voice_id: str,
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> Response:
    """One fixed sentence in this voice, so it can be heard before it is chosen.

    Cached in `voice_previews` because synthesis is a paid call: the first
    audition of a voice buys the clip, every later one reads it back. The mp3
    plays in the browser of whoever pressed the button — this is somebody at a
    desk comparing voices, not an announcement, and it must not come out of the
    workshop speakers.

    Rate-limited on its own bucket rather than sharing `audio_test`: nothing
    here reaches the shop floor, so the limit exists to bound spend on a screen
    where every uncached press costs money.
    """
    cached = await db.get(VoicePreview, voice_id)
    if cached is not None:
        # A year-long cache would be as correct — the row never changes once
        # written — but a day is enough for one sitting of auditions and keeps
        # a deleted-and-resynthesised clip from being stuck in a browser.
        return Response(
            content=cached.audio,
            media_type="audio/mpeg",
            headers={"Cache-Control": "private, max-age=86400"},
        )

    if not audio_pipeline.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Не налаштовано ключ ElevenLabs - прослухати голос неможливо",
        )

    try:
        audio = await audio_pipeline.synthesize(audio_pipeline.PREVIEW_TEXT, voice_id)
    except audio_pipeline.SynthesisError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    # The name is for the log line only, and a voice list that failed to load
    # must not stop a preview playing (invariant: the audio is the answer).
    voice_name: str | None = None
    try:
        voice_name = next(
            (v["name"] for v in await audio_pipeline.list_voices() if v["voice_id"] == voice_id),
            None,
        )
    except audio_pipeline.SynthesisError:
        logger.warning(f"[ЗВУК] Не вдалося дізнатися назву голосу {voice_id}")

    # ON CONFLICT DO NOTHING (invariant 8): two administrators pressing ▶ on the
    # same voice at once both paid for a clip, and the second one landing is a
    # duplicate key rather than a reason to fail the request.
    await db.execute(
        pg_insert(VoicePreview)
        .values(voice_id=voice_id, voice_name=voice_name, audio=audio)
        .on_conflict_do_nothing(index_elements=["voice_id"])
    )
    await db.commit()
    logger.info(f"[ЗВУК] Прослуховування голосу {voice_name or voice_id} збережено в кеш")

    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/settings")
async def get_settings(
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    settings = await announce_service.get_settings(db)
    await db.commit()
    return {
        "status": "success",
        "data": {
            "voice_id": settings.voice_id,
            "duck_percent": settings.duck_percent,
            "announce_gain": settings.announce_gain,
            "speech_tempo": settings.speech_tempo,
            "elevenlabs_configured": audio_pipeline.is_configured(),
            # Whether the chime is one the plant uploaded. The bytes are not
            # sent — they are a separate request the browser plays — but the
            # panel needs the fact, to offer «Повернути стандартний» only when
            # there is something to return from.
            "custom_gong": settings.gong_audio is not None,
            # Cache-buster for the gong URL, same story as a slot's
            # audio_version: `no-store` alone did not keep Chrome's media cache
            # from replaying the gong somebody just replaced. Moves when any
            # setting moves, which only costs a refetch.
            "gong_version": int(settings.updated_at.timestamp()) if settings.updated_at else 0,
        },
    }


@router.put("/settings")
async def update_settings(
    payload: SettingsIn,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Change the house voice, the reading speed, the ducking, or the loudness.

    Changing the voice does not re-record anything. Seventeen slots is
    seventeen paid calls and a minute of waiting, and it should be a decision
    rather than a side effect of a dropdown — the panel marks every slot whose
    recording no longer matches and offers the button.

    The same goes for the tempo, and for the same money: it is baked into each
    mp3 at synthesis, so moving it changes what a new recording sounds like and
    marks the existing ones stale. The two loudness knobs are the opposite —
    they apply at playback, so they take effect on tonight's announcements
    without anything being re-recorded.
    """
    settings = await announce_service.get_settings(db)

    # Read before writing, and name only what moved. The panel saves a voice
    # the moment it is picked, so this route now fires on either half alone --
    # and a journal that says «приглушення радіо — 10%» every time is a journal
    # that never records the voice changing at all.
    changed: list[str] = []
    if settings.voice_id != payload.voice_id:
        changed.append(f"голос оголошень - {payload.voice_id or 'не обрано'}")
    if settings.duck_percent != payload.duck_percent:
        changed.append(f"приглушення радіо - {payload.duck_percent}%")
    if settings.announce_gain != payload.announce_gain:
        changed.append(f"гучність оголошень - {payload.announce_gain}%")
    if settings.speech_tempo != payload.speech_tempo:
        changed.append(f"темп мовлення - {payload.speech_tempo}%")

    settings.voice_id = payload.voice_id
    settings.duck_percent = payload.duck_percent
    settings.announce_gain = payload.announce_gain
    settings.speech_tempo = payload.speech_tempo
    if changed:
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Звук",
                description=f"Змінив налаштування звуку ({', '.join(changed)})",
            )
        )
    await db.commit()
    return {"status": "success"}
