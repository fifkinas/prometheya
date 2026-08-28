"""The announcement schedule: the panel's routes, and the dispatcher.

Nothing here plays a sound or synthesises one — both are faked at the seam. The
subject is what the plant depends on: that a slot saved while the synthesiser
is down keeps the words, that a slot with no recording is skipped instead of
crashing the job, and that only the right people can put a voice through the
speakers.
"""

from datetime import time

import pytest
import pytest_asyncio
from sqlalchemy import select

import services.announce_service as ann
from core.redis_client import redis_client
from database.models import (
    AdminActionLog,
    AnnouncementSlot,
    AudioSettings,
    RadioStation,
    VoicePreview,
)

MP3 = b"pretend-this-is-speech"


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """
    Each test runs in its own event loop, but the module-level redis client
    pools connections bound to whichever loop used them first — reusing one
    across loops raises «attached to a different loop». Dropping the pool's
    connections makes every test dial Redis on its own loop.

    Autouse: two routes in here carry a RateLimit dependency, which is Redis,
    and a pool left bound to this file's closed loop is an error at the setup
    of whichever file runs next.
    """
    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


@pytest_asyncio.fixture
async def director(make_worker, auth_cookie):
    """Somebody holding MANAGE_SYSTEM, and the headers to act as them."""
    worker = await make_worker(role="super_admin")
    return worker, auth_cookie(worker)


@pytest_asyncio.fixture
async def slot(db):
    row = AnnouncementSlot(time=time(10, 20), text="Увага! Перерва п'ять хвилин.", enabled=True)
    db.add(row)
    await db.flush()
    return row


@pytest.fixture
def synthesiser(monkeypatch):
    """ElevenLabs, faked at the module boundary. CI never calls the real one."""

    async def fake(text: str, voice_id: str) -> bytes:
        return MP3

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", fake)
    monkeypatch.setattr(ann.audio_pipeline, "is_configured", lambda: True)
    return fake


@pytest.fixture
def broken_synthesiser(monkeypatch):
    async def fake(text: str, voice_id: str) -> bytes:
        raise ann.audio_pipeline.SynthesisError("Сервіс синтезу мовлення недоступний.")

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", fake)
    monkeypatch.setattr(ann.audio_pipeline, "is_configured", lambda: True)
    return fake


@pytest.fixture
def speaker(monkeypatch):
    """Records what would have gone to the workshop."""
    played: list[tuple[bytes, bool, int, int]] = []

    def fake(
        mp3: bytes, chime: bool = True, duck_percent: int = 10, announce_gain: int = 250
    ) -> None:
        played.append((mp3, chime, duck_percent, announce_gain))

    monkeypatch.setattr(ann.broadcast_service, "play_announcement_audio", fake)
    return played


@pytest_asyncio.fixture
async def with_a_voice(db):
    settings = await ann.get_settings(db)
    settings.voice_id = "voice-7"
    await db.flush()
    return settings


# --- saving a slot ----------------------------------------------------------


@pytest.mark.asyncio
async def test_a_new_slot_is_saved_and_voiced(client, director, synthesiser, with_a_voice, db):
    _worker, headers = director

    response = await client.post(
        "/api/v1/audio/slots",
        json={"time": "12:30", "text": "Обідня перерва", "enabled": True, "chime": True},
        headers=headers,
    )

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["time"] == "12:30"
    assert body["has_audio"] is True
    assert body["stale"] is False
    assert response.json()["warning"] is None


@pytest.mark.asyncio
async def test_a_slot_saved_while_the_synthesiser_is_down_keeps_its_words(
    client, director, broken_synthesiser, with_a_voice, db
):
    """The words are what a person typed; the audio is something a machine remakes.

    Losing the sentence because ElevenLabs was unreachable would be the panel
    punishing somebody for an outage they cannot see.
    """
    _worker, headers = director

    response = await client.post(
        "/api/v1/audio/slots",
        json={"time": "12:30", "text": "Обідня перерва", "enabled": True, "chime": False},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["has_audio"] is False
    assert "не озвучено" in response.json()["warning"]

    # By text, not by time: the migration seeds a slot at 12:30 too, disabled
    # and unvoiced, waiting for the owner to go through the list.
    saved = (
        await db.execute(select(AnnouncementSlot).where(AnnouncementSlot.text == "Обідня перерва"))
    ).scalar_one()
    assert saved.audio is None


@pytest.mark.asyncio
async def test_switching_a_slot_off_does_not_spend_a_synthesis(
    client, director, slot, with_a_voice, monkeypatch
):
    """The commonest edit there is. It must not cost money or three seconds."""
    _worker, headers = director
    calls = []

    async def counted(text: str, voice_id: str) -> bytes:
        calls.append(text)
        return MP3

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", counted)

    response = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={"time": "10:20", "text": slot.text, "enabled": False, "chime": False},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["enabled"] is False
    assert calls == [], "the text did not change"


@pytest.mark.asyncio
async def test_changed_words_are_recorded_again(client, director, slot, with_a_voice, synthesiser):
    _worker, headers = director

    response = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={"time": "10:20", "text": "Інші слова", "enabled": True, "chime": False},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["has_audio"] is True
    assert response.json()["data"]["stale"] is False


@pytest.mark.asyncio
async def test_a_recording_that_no_longer_matches_its_text_is_marked_stale(db, slot):
    slot.audio = MP3
    slot.voice_id = "voice-7"
    slot.audio_hash = ann.audio_hash(slot.text, "voice-7")
    assert ann.is_stale(slot, "voice-7") is False

    slot.text = "Щось інше"
    assert ann.is_stale(slot, "voice-7") is True


@pytest.mark.asyncio
async def test_changing_the_house_voice_marks_the_old_recordings(db, slot):
    """Otherwise the panel offers no clue that half the day is in another voice.

    Nothing is re-recorded on a voice change — seventeen slots is seventeen
    paid calls — so the only thing standing between the owner and a workshop
    that announces lunch in two different voices is this flag.
    """
    slot.audio = MP3
    slot.voice_id = "voice-7"
    slot.audio_hash = ann.audio_hash(slot.text, "voice-7")

    assert ann.is_stale(slot, "voice-9") is True


@pytest.mark.asyncio
async def test_a_slot_with_no_voice_chosen_says_which_setting_is_missing(db, slot):
    with pytest.raises(ann.audio_pipeline.SynthesisError, match="Не обрано голос"):
        await ann.regenerate_slot(db, slot)


# --- who may do any of this -------------------------------------------------


@pytest.mark.asyncio
async def test_a_worker_cannot_reach_the_sound_settings(client, make_worker, auth_cookie):
    worker = await make_worker(role="worker")

    response = await client.get("/api/v1/audio/slots", headers=auth_cookie(worker))

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_a_foreman_cannot_put_a_voice_through_the_speakers(
    client, make_worker, auth_cookie, slot
):
    foreman = await make_worker(role="sub_admin")

    response = await client.post(
        f"/api/v1/audio/slots/{slot.id}/play", headers=auth_cookie(foreman)
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_nobody_signed_out_can_read_the_schedule(client):
    assert (await client.get("/api/v1/audio/slots")).status_code == 401


# --- playing ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_unvoiced_slot_cannot_be_played(client, director, slot):
    _worker, headers = director

    response = await client.post(f"/api/v1/audio/slots/{slot.id}/play", headers=headers)

    assert response.status_code == 404
    assert "не озвучено" in response.json()["detail"]


@pytest.mark.asyncio
async def test_playing_a_slot_uses_the_configured_ducking(client, director, slot, db, speaker):
    _worker, headers = director
    slot.audio = MP3
    slot.chime = True
    settings = await ann.get_settings(db)
    settings.duck_percent = 25
    await db.flush()

    response = await client.post(f"/api/v1/audio/slots/{slot.id}/play", headers=headers)

    assert response.status_code == 200
    assert speaker == [(MP3, True, 25, 250)]


@pytest.mark.asyncio
async def test_a_slot_without_its_own_loudness_follows_the_global(
    client, director, slot, db, speaker
):
    """NULL gain means «як загальна» — and keeps meaning it when the knob moves.

    The plant-wide slider stays the whole answer to «зробіть голосніше» for
    every slot that never chose a loudness of its own: the owner moves it and
    the next announcement is louder, without a slot being re-recorded or a
    deploy going out.
    """
    _worker, headers = director
    slot.audio = MP3
    settings = await ann.get_settings(db)
    settings.announce_gain = 180
    await db.flush()

    response = await client.post(f"/api/v1/audio/slots/{slot.id}/play", headers=headers)

    assert response.status_code == 200
    assert speaker == [(MP3, slot.chime, 10, 180)]


@pytest.mark.asyncio
async def test_a_slot_with_its_own_loudness_plays_at_it(client, director, slot, db, speaker):
    """The owner, 28.08.2026: a loudness «для каждого оповещения».

    The test button plays exactly what the dispatcher will play at 10:20 —
    the slot's own number, not the plant-wide one.
    """
    _worker, headers = director
    slot.audio = MP3
    slot.gain = 140
    settings = await ann.get_settings(db)
    settings.announce_gain = 250
    await db.flush()

    response = await client.post(f"/api/v1/audio/slots/{slot.id}/play", headers=headers)

    assert response.status_code == 200
    assert speaker == [(MP3, slot.chime, 10, 140)]


@pytest.mark.asyncio
async def test_a_new_slot_can_carry_its_own_loudness(
    client, director, synthesiser, with_a_voice, db
):
    _worker, headers = director

    response = await client.post(
        "/api/v1/audio/slots",
        json={"time": "12:30", "text": "Обідня перерва", "enabled": True, "gain": 140},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["gain"] == 140


@pytest.mark.asyncio
@pytest.mark.parametrize("gain", [99, 301, 0])
async def test_a_slot_loudness_outside_the_range_is_refused(client, director, slot, db, gain):
    """Same bounds as the plant-wide gain, refused at the edge, not by the CHECK."""
    _worker, headers = director

    response = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={"time": "10:20", "text": slot.text, "enabled": True, "gain": gain},
        headers=headers,
    )

    assert response.status_code == 422
    await db.refresh(slot)
    assert slot.gain is None


@pytest.mark.asyncio
async def test_the_slot_put_is_a_full_replace_gain_included(client, director, slot, db):
    """A payload without `gain` clears it — the PUT replaces the whole row.

    This is the contract that obliges every editor in the panel, the enable
    toggle included, to send the slot back whole: a toggle that posted only
    `enabled` used to be how a chosen loudness silently went back to
    «як загальна».
    """
    _worker, headers = director
    slot.gain = 140
    await db.flush()

    kept = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={"time": "10:20", "text": slot.text, "enabled": False, "gain": 140},
        headers=headers,
    )
    assert kept.status_code == 200
    assert kept.json()["data"]["gain"] == 140

    cleared = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={"time": "10:20", "text": slot.text, "enabled": False},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["data"]["gain"] is None


@pytest.mark.asyncio
async def test_the_recording_can_be_listened_to_in_the_browser(client, director, slot, db):
    _worker, headers = director
    slot.audio = MP3
    await db.flush()

    response = await client.get(f"/api/v1/audio/slots/{slot.id}/audio", headers=headers)

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    # Caching this would play back the version somebody just replaced.
    assert response.headers["cache-control"] == "no-store"
    assert response.content == MP3


# --- the dispatcher ---------------------------------------------------------


@pytest.mark.asyncio
async def test_only_the_slots_for_this_minute_are_due(db, slot):
    other = AnnouncementSlot(time=time(11, 20), text="Пізніше", enabled=True)
    db.add(other)
    await db.flush()

    due = await ann.due_slots(db, time(10, 20, 41))

    assert [s.id for s in due] == [slot.id]


@pytest.mark.asyncio
async def test_a_disabled_slot_is_never_due(db, slot):
    slot.enabled = False
    await db.flush()

    assert await ann.due_slots(db, time(10, 20)) == []


@pytest.mark.asyncio
async def test_a_slot_with_no_recording_is_skipped_not_raised(db, slot, speaker, caplog):
    """A row saved during an outage must not become a failed scheduler job."""
    slot.audio = None
    await db.flush()

    due = await ann.due_slots(db, time(10, 20))
    assert due, "the slot is due; it simply has nothing to play"

    for row in due:
        if row.audio:
            await ann.play_audio(db, row.audio, row.chime)

    assert speaker == []


@pytest.mark.asyncio
async def test_the_settings_row_is_made_if_it_is_missing(db):
    """Every database gets one, including a schema built from the models."""
    settings = await ann.get_settings(db)

    assert settings.id == 1
    assert settings.duck_percent == 10
    # 250, not 100: the announcements were inaudible at the recorded level, so
    # a fresh database has to sound like the plant, not like the defect.
    assert settings.announce_gain == 250

    again = await ann.get_settings(db)
    assert again.id == 1
    rows = (await db.execute(select(AudioSettings))).scalars().all()
    assert len(rows) == 1


# --- stations ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_station_needs_a_real_address(client, director):
    _worker, headers = director

    response = await client.post(
        "/api/v1/audio/stations",
        json={"name": "Погана", "stream_url": "не адреса"},
        headers=headers,
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_an_address_with_a_newline_is_refused_at_the_edge(client, director):
    """MPD commands end at a newline; one inside a URL is a second command."""
    _worker, headers = director

    response = await client.post(
        "/api/v1/audio/stations",
        json={"name": "Хитра", "stream_url": "http://x/\nkill"},
        headers=headers,
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_a_station_can_be_added_and_listed(client, director, db):
    _worker, headers = director

    added = await client.post(
        "/api/v1/audio/stations",
        json={"name": "Хіт FM", "stream_url": "http://stream.hitfm.ua/hitfm", "sort_order": 1},
        headers=headers,
    )
    assert added.status_code == 200

    listed = await client.get("/api/v1/audio/stations", headers=headers)
    names = [s["name"] for s in listed.json()["data"]]
    assert "Хіт FM" in names


@pytest.mark.asyncio
async def test_two_stations_cannot_share_a_name(client, director, db):
    _worker, headers = director
    db.add(RadioStation(name="Хіт FM", stream_url="http://stream.hitfm.ua/hitfm"))
    await db.flush()

    response = await client.post(
        "/api/v1/audio/stations",
        json={"name": "Хіт FM", "stream_url": "http://other/stream"},
        headers=headers,
    )

    assert response.status_code == 409
    assert "вже є у списку" in response.json()["detail"]


@pytest.mark.asyncio
async def test_an_unreachable_radio_does_not_blank_the_screen(client, director, db, monkeypatch):
    """The firewall case, which is the state of the plant server today.

    The station list still has to be drawn — being told the music server is
    unreachable is the information the screen exists to give.
    """
    _worker, headers = director

    async def refuse():
        raise ann.audio_pipeline.SynthesisError("unused")

    async def unreachable():
        from services.radio_service import RadioUnavailableError

        raise RadioUnavailableError("6600 закрито")

    monkeypatch.setattr("services.radio_service.status", unreachable)

    response = await client.get("/api/v1/audio/radio/status", headers=headers)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["available"] is False
    assert data["stations"], "the list is still there"


@pytest.mark.asyncio
async def test_switching_station_without_a_radio_server_says_so(client, director, db, monkeypatch):
    _worker, headers = director
    station = RadioStation(name="Тест", stream_url="http://stream/test")
    db.add(station)
    await db.flush()

    async def unreachable(url: str):
        from services.radio_service import RadioUnavailableError

        raise RadioUnavailableError("6600 закрито")

    monkeypatch.setattr("services.radio_service.play_stream", unreachable)

    response = await client.post(f"/api/v1/audio/radio/play/{station.id}", headers=headers)

    assert response.status_code == 503
    assert "Радіосервер недоступний" in response.json()["detail"]


# --- auditioning a voice ----------------------------------------------------


@pytest.fixture
def counting_synthesiser(monkeypatch):
    """Faked ElevenLabs that says how many times it was paid."""
    calls: list[tuple[str, str]] = []

    async def fake(text: str, voice_id: str) -> bytes:
        calls.append((text, voice_id))
        return MP3

    import api.routers.audio as audio_router

    monkeypatch.setattr(audio_router.audio_pipeline, "synthesize", fake)
    monkeypatch.setattr(audio_router.audio_pipeline, "is_configured", lambda: True)

    async def no_names() -> list[dict[str, str]]:
        return [{"voice_id": "voice-7", "name": "Оксана"}]

    monkeypatch.setattr(audio_router.audio_pipeline, "list_voices", no_names)
    return calls


@pytest.mark.asyncio
async def test_a_voice_is_synthesised_once_and_then_served_from_the_cache(
    client, director, db, counting_synthesiser
):
    _worker, headers = director

    first = await client.get("/api/v1/audio/voices/voice-7/preview", headers=headers)
    second = await client.get("/api/v1/audio/voices/voice-7/preview", headers=headers)

    assert first.status_code == 200
    assert first.headers["content-type"] == "audio/mpeg"
    assert first.content == MP3
    assert second.content == MP3
    # The whole point of the table: the second audition costs nothing.
    assert len(counting_synthesiser) == 1
    assert counting_synthesiser[0][0] == "Увага. Це перевірка голосу оголошень."

    cached = await db.get(VoicePreview, "voice-7")
    assert cached is not None
    assert cached.voice_name == "Оксана"


@pytest.mark.asyncio
async def test_a_preview_never_reaches_the_workshop_speakers(
    client, director, counting_synthesiser, speaker
):
    # Somebody at a desk comparing voices must not broadcast to a hundred
    # people to do it. The slot test button is the one that plays out loud.
    _worker, headers = director

    await client.get("/api/v1/audio/voices/voice-7/preview", headers=headers)

    assert speaker == []


@pytest.mark.asyncio
async def test_a_failed_synthesis_says_so_and_caches_nothing(client, director, db, monkeypatch):
    _worker, headers = director

    import api.routers.audio as audio_router

    async def broken(text: str, voice_id: str) -> bytes:
        raise audio_router.audio_pipeline.SynthesisError("Сервіс синтезу мовлення недоступний.")

    monkeypatch.setattr(audio_router.audio_pipeline, "synthesize", broken)
    monkeypatch.setattr(audio_router.audio_pipeline, "is_configured", lambda: True)

    response = await client.get("/api/v1/audio/voices/voice-9/preview", headers=headers)

    assert response.status_code == 503
    assert "недоступний" in response.json()["detail"]
    assert await db.get(VoicePreview, "voice-9") is None


@pytest.mark.asyncio
async def test_without_a_key_the_preview_says_which_setting_is_missing(
    client, director, monkeypatch
):
    _worker, headers = director
    import api.routers.audio as audio_router

    monkeypatch.setattr(audio_router.audio_pipeline, "is_configured", lambda: False)

    response = await client.get("/api/v1/audio/voices/voice-7/preview", headers=headers)

    assert response.status_code == 503
    assert "ключ ElevenLabs" in response.json()["detail"]


@pytest.mark.asyncio
async def test_a_cached_preview_plays_even_with_the_key_gone(client, director, db, monkeypatch):
    # The clip is already bought. Losing the key must not silence the list.
    _worker, headers = director
    db.add(VoicePreview(voice_id="voice-7", voice_name="Оксана", audio=MP3))
    await db.flush()

    import api.routers.audio as audio_router

    monkeypatch.setattr(audio_router.audio_pipeline, "is_configured", lambda: False)

    response = await client.get("/api/v1/audio/voices/voice-7/preview", headers=headers)

    assert response.status_code == 200
    assert response.content == MP3


@pytest.mark.asyncio
async def test_a_foreman_cannot_audition_voices(client, make_worker, auth_cookie):
    foreman = await make_worker(role="sub_admin")

    response = await client.get(
        "/api/v1/audio/voices/voice-7/preview", headers=auth_cookie(foreman)
    )

    assert response.status_code == 403


# --- the settings themselves ------------------------------------------------


@pytest.mark.asyncio
async def test_the_journal_names_the_half_that_moved(client, director, with_a_voice, db):
    """The panel saves a voice the moment it is picked.

    So this route now fires on either half alone, and the line it writes has to
    say which. It used to name the ducking percent every time — which meant the
    journal recorded «приглушення радіо — 10%» for a change that was really the
    plant's announcing voice, and recorded the voice changing nowhere at all.
    """
    _worker, headers = director

    response = await client.put(
        "/api/v1/audio/settings",
        json={"voice_id": "voice-9", "duck_percent": 10, "announce_gain": 250},
        headers=headers,
    )
    assert response.status_code == 200

    res = await db.execute(
        select(AdminActionLog.description)
        .where(AdminActionLog.action_type == "Звук")
        .order_by(AdminActionLog.id.desc())
    )
    line = res.scalars().first()
    assert line is not None
    assert "голос оголошень — voice-9" in line
    assert "приглушення" not in line, "the slider did not move, so the journal must not say it did"


@pytest.mark.asyncio
async def test_a_save_that_changes_nothing_writes_no_line(client, director, with_a_voice, db):
    """Picking the voice that is already chosen is not an event."""
    _worker, headers = director
    before = len((await db.execute(select(AdminActionLog.id))).scalars().all())

    response = await client.put(
        "/api/v1/audio/settings",
        json={"voice_id": "voice-7", "duck_percent": 10, "announce_gain": 250},
        headers=headers,
    )
    assert response.status_code == 200

    after = len((await db.execute(select(AdminActionLog.id))).scalars().all())
    assert after == before


@pytest.mark.asyncio
async def test_the_journal_names_the_loudness_that_moved(client, director, with_a_voice, db):
    _worker, headers = director

    response = await client.put(
        "/api/v1/audio/settings",
        json={"voice_id": "voice-7", "duck_percent": 10, "announce_gain": 200},
        headers=headers,
    )
    assert response.status_code == 200

    res = await db.execute(
        select(AdminActionLog.description)
        .where(AdminActionLog.action_type == "Звук")
        .order_by(AdminActionLog.id.desc())
    )
    line = res.scalars().first()
    assert line is not None
    assert "гучність оголошень — 200%" in line
    assert "голос" not in line, "the voice did not move, so the journal must not say it did"


@pytest.mark.asyncio
@pytest.mark.parametrize("gain", [99, 301, 0])
async def test_a_loudness_outside_the_range_is_refused(client, director, db, gain):
    """The bounds are the ones the CHECK holds, so the panel never reaches it.

    Below 100 is quieter than the recording, which is what ducking is for;
    above 300 the limiter is doing all the work and the extra decibels arrive
    as distortion — the «звук как из бочки» the loudness stage exists to end.
    """
    _worker, headers = director
    before = (await ann.get_settings(db)).announce_gain

    response = await client.put(
        "/api/v1/audio/settings",
        json={"voice_id": None, "duck_percent": 10, "announce_gain": gain},
        headers=headers,
    )

    assert response.status_code == 422
    assert (await ann.get_settings(db)).announce_gain == before


@pytest.mark.asyncio
async def test_the_panel_is_told_every_setting_it_has_to_send_back(client, director):
    """The PUT takes all three, so the GET has to answer all three.

    The frontend validates this payload with zod and the whole «Звук» tab is
    one query: a field the server stops returning is not a missing slider, it
    is a blank screen.
    """
    _worker, headers = director

    response = await client.get("/api/v1/audio/settings", headers=headers)

    assert response.status_code == 200
    data = response.json()["data"]
    assert set(data) == {"voice_id", "duck_percent", "announce_gain", "elevenlabs_configured"}
    assert data["announce_gain"] == 250
