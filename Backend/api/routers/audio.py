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

from datetime import time

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.permissions import Permission
from core.ratelimit import RateLimit
from core.security import RequirePermission
from database.config import get_db
from database.models import (
    AdminActionLog,
    AnnouncementSlot,
    RadioStation,
    VoicePreview,
    Worker,
)
from services import announce_service, audio_pipeline, radio_service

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


class SettingsIn(BaseModel):
    voice_id: str | None = None
    # 0 is a mute and 100 is no ducking at all; both are legitimate answers to
    # "how loud should the radio be while somebody is talking".
    duck_percent: int = Field(ge=0, le=100)
    # 100 is the recording as made; the plant runs at 250. The bounds match
    # ck_audio_settings_announce_gain, so the panel is refused here with a
    # field error rather than by the database with a constraint name.
    announce_gain: int = Field(ge=100, le=300)


class VolumeIn(BaseModel):
    percent: int = Field(ge=0, le=100)


# ==========================================
# WHAT GOES OUT
# ==========================================


def _slot_out(slot: AnnouncementSlot, house_voice: str | None) -> dict:
    """A slot as the panel needs it — the audio itself is a separate request.

    `has_audio` and `stale` are the two things the row's badge is drawn from:
    nothing recorded yet, or a recording that no longer matches what the row
    now says — different wording, or a different house voice.
    """
    return {
        "id": slot.id,
        "time": slot.time.strftime("%H:%M"),
        "text": slot.text,
        "enabled": slot.enabled,
        "chime": slot.chime,
        "gain": slot.gain,
        "has_audio": slot.audio is not None,
        "stale": announce_service.is_stale(slot, house_voice),
        "voice_id": slot.voice_id,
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
                "Потрібне правило фаєрвола на сервері — docs/audio-runbook.md.",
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
            detail="Радіосервер недоступний — станцію не перемкнено.",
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
            status_code=503, detail="Радіосервер недоступний — гучність не змінено."
        ) from exc
    return {"status": "success", "message": f"Гучність радіо — {payload.percent}%"}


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
    return {
        "status": "success",
        "data": [_slot_out(s, settings.voice_id) for s in result.scalars().all()],
    }


async def _save_and_voice(db: AsyncSession, slot: AnnouncementSlot) -> dict:
    """Commit the words, then try to record them. In that order, always.

    A synthesis that fails must never cost somebody the sentence they typed —
    it is one API call away from working again, and the panel offers the retry.
    So the row is committed first and the mp3 is a second, best-effort step
    whose failure comes back as a message beside a saved slot (invariant 29
    the other way round: this write DID happen, and says so).
    """
    await db.commit()
    await db.refresh(slot)

    settings = await announce_service.get_settings(db)
    house_voice = settings.voice_id
    warning: str | None = None
    try:
        await announce_service.regenerate_slot(db, slot)
        await db.commit()
        await db.refresh(slot)
    except audio_pipeline.SynthesisError as exc:
        logger.warning(f"[ОГОЛОШЕННЯ] Слот {slot.time:%H:%M} збережено без озвучення: {exc}")
        await db.rollback()
        await db.refresh(slot)
        warning = f"Слот збережено, але не озвучено: {exc}"

    return {"status": "success", "data": _slot_out(slot, house_voice), "warning": warning}


@router.post("/slots")
async def add_slot(
    payload: SlotIn,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    slot = AnnouncementSlot(
        time=payload.time.replace(second=0, microsecond=0),
        text=payload.text.strip(),
        enabled=payload.enabled,
        chime=payload.chime,
        gain=payload.gain,
    )
    db.add(slot)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Оголошення",
            description=f"Додав оголошення о {payload.time:%H:%M}",
        )
    )
    return await _save_and_voice(db, slot)


@router.put("/slots/{slot_id}")
async def edit_slot(
    slot_id: int,
    payload: SlotIn,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Change a slot, and re-record it only if the words changed.

    Switching one on and off is the common edit by far, and it must not spend
    an ElevenLabs character or three seconds of a director's afternoon.
    """
    slot = await db.get(AnnouncementSlot, slot_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="Оголошення не знайдено")

    text_changed = slot.text != payload.text.strip()
    slot.time = payload.time.replace(second=0, microsecond=0)
    slot.text = payload.text.strip()
    slot.enabled = payload.enabled
    slot.chime = payload.chime
    slot.gain = payload.gain

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Оголошення",
            description=f"Змінив оголошення о {payload.time:%H:%M}",
        )
    )

    if not text_changed:
        settings = await announce_service.get_settings(db)
        await db.commit()
        await db.refresh(slot)
        return {"status": "success", "data": _slot_out(slot, settings.voice_id), "warning": None}

    return await _save_and_voice(db, slot)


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

    settings = await announce_service.get_settings(db)
    await db.commit()
    await db.refresh(slot)
    return {"status": "success", "data": _slot_out(slot, settings.voice_id)}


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
        await announce_service.play_audio(db, slot.audio, slot.chime, slot.gain)
    except Exception as exc:
        # The real message, unlike /broadcast: the caller holds MANAGE_SYSTEM,
        # is standing on this screen to diagnose the sound, and the alternative
        # is reading container logs over SSH.
        logger.error(f"[ОГОЛОШЕННЯ] Тест слоту не пройшов: {exc}")
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {"status": "success", "message": "Відтворено в цеху"}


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
            detail="Не налаштовано ключ ElevenLabs — прослухати голос неможливо",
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
            "elevenlabs_configured": audio_pipeline.is_configured(),
        },
    }


@router.put("/settings")
async def update_settings(
    payload: SettingsIn,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """Change the house voice, how far the radio ducks, or how loud the words are.

    Changing the voice does not re-record anything. Seventeen slots is
    seventeen paid calls and a minute of waiting, and it should be a decision
    rather than a side effect of a dropdown — the panel marks every slot whose
    recording no longer matches and offers the button.
    """
    settings = await announce_service.get_settings(db)

    # Read before writing, and name only what moved. The panel saves a voice
    # the moment it is picked, so this route now fires on either half alone --
    # and a journal that says «приглушення радіо — 10%» every time is a journal
    # that never records the voice changing at all.
    changed: list[str] = []
    if settings.voice_id != payload.voice_id:
        changed.append(f"голос оголошень — {payload.voice_id or 'не обрано'}")
    if settings.duck_percent != payload.duck_percent:
        changed.append(f"приглушення радіо — {payload.duck_percent}%")
    if settings.announce_gain != payload.announce_gain:
        changed.append(f"гучність оголошень — {payload.announce_gain}%")

    settings.voice_id = payload.voice_id
    settings.duck_percent = payload.duck_percent
    settings.announce_gain = payload.announce_gain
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
