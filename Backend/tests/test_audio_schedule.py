"""The announcement schedule: the panel's routes, and the dispatcher.

Nothing here plays a sound or synthesises one — both are faked at the seam. The
subject is what the plant depends on: that a slot saved while the synthesiser
is down keeps the words, that a slot with no recording is skipped instead of
crashing the job, and that only the right people can put a voice through the
speakers.
"""

from datetime import UTC, date, datetime, time

import pytest
import pytest_asyncio
from sqlalchemy import select

import services.announce_service as ann
from api.routers.audio import SLOT_TEMPO_MESSAGE
from core.redis_client import redis_client
from database.models import (
    AdminActionLog,
    AnnouncementSlot,
    AudioSettings,
    RadioStation,
    VoicePreview,
)
from main import CONSTRAINT_MESSAGES

MP3 = b"pretend-this-is-speech"
A_DAY = date(2026, 12, 24)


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

    async def fake(text: str, voice_id: str, tempo: int = 100) -> bytes:
        return MP3

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", fake)
    monkeypatch.setattr(ann.audio_pipeline, "is_configured", lambda: True)
    return fake


@pytest.fixture
def broken_synthesiser(monkeypatch):
    async def fake(text: str, voice_id: str, tempo: int = 100) -> bytes:
        raise ann.audio_pipeline.SynthesisError("Сервіс синтезу мовлення недоступний.")

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", fake)
    monkeypatch.setattr(ann.audio_pipeline, "is_configured", lambda: True)
    return fake


@pytest.fixture
def speaker(monkeypatch):
    """Records what would have gone to the workshop."""
    played: list[tuple[bytes, bool, int, int, bytes | None]] = []

    def fake(
        mp3: bytes,
        chime: bool = True,
        duck_percent: int = 10,
        announce_gain: int = 250,
        gong: bytes | None = None,
    ) -> None:
        played.append((mp3, chime, duck_percent, announce_gain, gong))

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

    async def counted(text: str, voice_id: str, tempo: int = 100) -> bytes:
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
    slot.audio_hash = ann.audio_hash(slot.text, "voice-7", 100)
    assert ann.is_stale(slot, "voice-7", 100) is False

    slot.text = "Щось інше"
    assert ann.is_stale(slot, "voice-7", 100) is True


@pytest.mark.asyncio
async def test_changing_the_house_voice_marks_the_old_recordings(db, slot):
    """Otherwise the panel offers no clue that half the day is in another voice.

    Nothing is re-recorded on a voice change — seventeen slots is seventeen
    paid calls — so the only thing standing between the owner and a workshop
    that announces lunch in two different voices is this flag.
    """
    slot.audio = MP3
    slot.voice_id = "voice-7"
    slot.audio_hash = ann.audio_hash(slot.text, "voice-7", 100)

    assert ann.is_stale(slot, "voice-9", 100) is True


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
    assert speaker == [(MP3, True, 25, 250, None)]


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
    assert speaker == [(MP3, slot.chime, 10, 180, None)]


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
    assert speaker == [(MP3, slot.chime, 10, 140, None)]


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


# --- the version a recording is fetched by ----------------------------------


@pytest.mark.asyncio
async def test_every_slot_says_which_version_of_its_recording_to_fetch(client, director, slot, db):
    """The panel builds the ▶ address as `…/audio?v=<audio_version>`.

    A field the server stops sending is not a missing badge: zod refuses the
    whole listing, and the «Розклад оголошень» card goes blank.
    """
    _worker, headers = director

    response = await client.get("/api/v1/audio/slots", headers=headers)

    assert response.status_code == 200
    rows = response.json()["data"]
    assert rows
    assert all(isinstance(row["audio_version"], int) for row in rows)


@pytest.mark.asyncio
async def test_recording_a_slot_again_moves_the_version_in_its_url(
    client, director, slot, with_a_voice, synthesiser, db
):
    """«Озвучити», then ▶, played the take that had just been replaced.

    The GET answers `no-store` and Chrome's media cache ignored it anyway, so
    the address itself has to change — which it does only while the version is
    made of the row's `updated_at`.

    Written back to a past instant first: PostgreSQL's `now()` is the
    transaction's, and this whole test is one transaction, so every row touched
    in it carries the same timestamp. A version that moved is only visible
    against one recorded before the edit — which is exactly what the browser
    holds when it replays the wrong recording.
    """
    _worker, headers = director
    heard_at = datetime(2026, 8, 29, 10, 20, tzinfo=UTC)
    slot.updated_at = heard_at
    await db.flush()

    response = await client.post(f"/api/v1/audio/slots/{slot.id}/voice", headers=headers)

    assert response.status_code == 200
    version = response.json()["data"]["audio_version"]
    assert version != int(heard_at.timestamp()), "the browser would replay the old recording"
    await db.refresh(slot)
    assert version == int(slot.updated_at.timestamp())


# --- the dispatcher ---------------------------------------------------------


@pytest.mark.asyncio
async def test_only_the_slots_for_this_minute_are_due(db, slot):
    other = AnnouncementSlot(time=time(11, 20), text="Пізніше", enabled=True)
    db.add(other)
    await db.flush()

    due = await ann.due_slots(db, time(10, 20, 41), A_DAY)

    assert [s.id for s in due] == [slot.id]


@pytest.mark.asyncio
async def test_a_disabled_slot_is_never_due(db, slot):
    slot.enabled = False
    await db.flush()

    assert await ann.due_slots(db, time(10, 20), A_DAY) == []


@pytest.mark.asyncio
async def test_a_slot_with_no_recording_is_skipped_not_raised(db, slot, speaker, caplog):
    """A row saved during an outage must not become a failed scheduler job."""
    slot.audio = None
    await db.flush()

    due = await ann.due_slots(db, time(10, 20), A_DAY)
    assert due, "the slot is due; it simply has nothing to play"

    for row in due:
        if row.audio:
            await ann.play_audio(db, row.audio, row.chime, said=ann.said_of(row, ann.BY_SCHEDULE))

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

    async def fake(text: str, voice_id: str, tempo: int = 100) -> bytes:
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

    async def broken(text: str, voice_id: str, tempo: int = 100) -> bytes:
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
    assert "голос оголошень - voice-9" in line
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
    assert "гучність оголошень - 200%" in line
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
    assert set(data) == {
        "voice_id",
        "duck_percent",
        "announce_gain",
        "speech_tempo",
        "elevenlabs_configured",
        "custom_gong",
        "gong_version",
    }
    assert data["announce_gain"] == 250
    assert data["speech_tempo"] == 100
    # Not a setting anybody sends back — it is what the gong button's `?v=` is
    # built from, and without it a replaced gong plays as the one before it.
    assert isinstance(data["gong_version"], int)


# --- how fast the voice reads -----------------------------------------------


@pytest.mark.asyncio
async def test_the_reading_speed_is_part_of_what_a_recording_was_made_from(db, slot):
    """The owner, 29.08.2026: «очень бистро читает».

    The tempo is baked into the mp3 at synthesis, unlike the two loudness
    knobs, so a recording made at 100% is not the recording the settings now
    call for — and the panel has to say so rather than keep playing the fast
    one for ever.
    """
    slot.audio = MP3
    slot.voice_id = "voice-7"
    slot.audio_hash = ann.audio_hash(slot.text, "voice-7", 100)

    assert ann.is_stale(slot, "voice-7", 100) is False
    assert ann.is_stale(slot, "voice-7", 85) is True


@pytest.mark.asyncio
async def test_a_slot_is_recorded_at_the_speed_the_settings_ask_for(
    client, director, slot, with_a_voice, db, monkeypatch
):
    _worker, headers = director
    with_a_voice.speech_tempo = 85
    await db.flush()
    asked: list[int] = []

    async def fake(text: str, voice_id: str, tempo: int = 100) -> bytes:
        asked.append(tempo)
        return MP3

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", fake)

    response = await client.post(f"/api/v1/audio/slots/{slot.id}/voice", headers=headers)

    assert response.status_code == 200
    assert asked == [85]
    # And the row records that speed, so it does not immediately read as stale.
    assert response.json()["data"]["stale"] is False


# --- one announcement read slower than the rest («К-N12») --------------------


@pytest.mark.asyncio
async def test_an_announcement_reads_at_its_own_speed_or_at_the_plants(db, slot, with_a_voice):
    """The owner, 11.09.2026: the safety notice is not the lunch call.

    NULL is «як загальний», and it keeps following the plant-wide knob — the
    same shape `gain` has for loudness.
    """
    assert with_a_voice.speech_tempo == 100
    assert ann.effective_tempo(slot, with_a_voice) == 100

    slot.tempo = 70
    assert ann.effective_tempo(slot, with_a_voice) == 70


@pytest.mark.asyncio
async def test_a_slot_that_takes_a_speed_of_its_own_stops_matching_its_recording(
    db, slot, with_a_voice
):
    """The hash covers the speed, so choosing one dates the mp3 made without it."""
    slot.audio = MP3
    slot.voice_id = "voice-7"
    slot.audio_hash = ann.audio_hash(slot.text, "voice-7", 100)
    assert ann.is_stale(slot, "voice-7", ann.effective_tempo(slot, with_a_voice)) is False

    slot.tempo = 70
    assert ann.is_stale(slot, "voice-7", ann.effective_tempo(slot, with_a_voice)) is True


@pytest.mark.asyncio
async def test_a_global_change_dates_the_slots_that_follow_it_and_no_others(
    client, director, db, with_a_voice
):
    """Question 15(a): the plant-wide slider no longer re-voices an overridden slot.

    This is the behaviour change of «К-N12», and the one worth a test through
    the route: the panel's badge is drawn from what the listing says, so a
    caller that reached for `speech_tempo` instead of the slot's effective
    tempo would offer to re-record a recording that is exactly right.
    """
    own = AnnouncementSlot(time=time(9, 0), text="Обережно, кран.", tempo=70)
    follows = AnnouncementSlot(time=time(12, 30), text="Обідня перерва.")
    for row in (own, follows):
        row.audio = MP3
        row.voice_id = "voice-7"
        db.add(row)
    await db.flush()
    own.audio_hash = ann.audio_hash(own.text, "voice-7", 70)
    follows.audio_hash = ann.audio_hash(follows.text, "voice-7", 100)
    # The owner moves the plant-wide slider.
    with_a_voice.speech_tempo = 85
    await db.flush()

    _worker, headers = director
    response = await client.get("/api/v1/audio/slots", headers=headers)

    assert response.status_code == 200
    listed = {row["time"]: row for row in response.json()["data"]}
    assert listed["09:00"]["tempo"] == 70
    assert listed["09:00"]["stale"] is False
    assert listed["12:30"]["tempo"] is None
    assert listed["12:30"]["stale"] is True


@pytest.mark.asyncio
async def test_a_changed_speed_records_the_slot_again(
    client, director, slot, with_a_voice, synthesiser, db, monkeypatch
):
    """Unlike the loudness, a speed is baked into the mp3.

    Saving one without re-recording would write a row that is stale the moment
    it is saved, over a change somebody had just made on purpose.
    """
    _worker, headers = director
    slot.audio = MP3
    slot.voice_id = "voice-7"
    slot.audio_hash = ann.audio_hash(slot.text, "voice-7", 100)
    await db.flush()
    # Over the `synthesiser` fixture, which keeps `is_configured` true: the
    # number that reached the synthesiser is the whole claim here, and the
    # stored hash cannot vouch for it — both are made from the same local.
    asked: list[int] = []

    async def fake(text: str, voice_id: str, tempo: int = 100) -> bytes:
        asked.append(tempo)
        return MP3

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", fake)

    response = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={"time": "10:20", "text": slot.text, "enabled": True, "tempo": 70},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["tempo"] == 70
    assert response.json()["data"]["stale"] is False
    assert asked == [70]


@pytest.mark.asyncio
async def test_an_overridden_slot_is_read_at_its_own_speed_not_the_plants(
    client, director, slot, with_a_voice, db, monkeypatch
):
    """The part a worker hears, asserted where the mp3 is actually made.

    Every other test of «К-N12» goes through `audio_hash` or `is_stale`, and
    `regenerate_slot` builds the hash from the same local it synthesises from
    — so none of them can tell a right recording from a right hash over a
    wrong mp3. The plant reads at 85 here and the slot at 70, so a caller that
    reached back for `speech_tempo` would hand over 85 and be caught.
    """
    _worker, headers = director
    with_a_voice.speech_tempo = 85
    slot.tempo = 70
    await db.flush()
    asked: list[int] = []

    async def fake(text: str, voice_id: str, tempo: int = 100) -> bytes:
        asked.append(tempo)
        return MP3

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", fake)

    response = await client.post(f"/api/v1/audio/slots/{slot.id}/voice", headers=headers)

    assert response.status_code == 200
    assert asked == [70]
    assert response.json()["data"]["stale"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [59, 111])
async def test_a_slot_speed_outside_the_range_is_refused_in_the_checks_words(
    client, director, slot, db, bad
):
    """Refused at the edge, and with the sentence the CHECK would have given."""
    _worker, headers = director

    response = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={"time": "10:20", "text": slot.text, "enabled": True, "tempo": bad},
        headers=headers,
    )

    assert response.status_code == 422
    assert SLOT_TEMPO_MESSAGE in response.json()["detail"][0]["msg"]
    await db.refresh(slot)
    assert slot.tempo is None


def test_the_routers_refusal_is_the_constraints_own_sentence():
    """The router holds a copy, since main.py imports it and not the other way."""
    assert CONSTRAINT_MESSAGES["ck_announcement_slots_tempo"] == SLOT_TEMPO_MESSAGE


@pytest.mark.asyncio
async def test_the_slot_put_is_a_full_replace_tempo_included(client, director, slot, db):
    """The same contract `gain` has: a payload without the field clears it.

    Which is why every editor in the panel, the enable toggle included, sends
    the slot back whole.
    """
    _worker, headers = director
    slot.tempo = 70
    await db.flush()

    kept = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={
            "time": "10:20",
            "text": slot.text,
            "enabled": False,
            "tempo": 70,
            "synthesize": False,
        },
        headers=headers,
    )
    assert kept.status_code == 200
    assert kept.json()["data"]["tempo"] == 70

    cleared = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={"time": "10:20", "text": slot.text, "enabled": False, "synthesize": False},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["data"]["tempo"] is None


@pytest.mark.asyncio
async def test_the_journal_names_the_tempo_that_moved(client, director, with_a_voice, db):
    _worker, headers = director

    response = await client.put(
        "/api/v1/audio/settings",
        json={
            "voice_id": "voice-7",
            "duck_percent": 10,
            "announce_gain": 250,
            "speech_tempo": 85,
        },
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
    assert "темп мовлення - 85%" in line


@pytest.mark.asyncio
@pytest.mark.parametrize("tempo", [59, 111, 0])
async def test_a_reading_speed_outside_the_range_is_refused(client, director, db, tempo):
    """The bounds the CHECK holds, refused at the edge with a field error."""
    _worker, headers = director
    before = (await ann.get_settings(db)).speech_tempo

    response = await client.put(
        "/api/v1/audio/settings",
        json={
            "voice_id": None,
            "duck_percent": 10,
            "announce_gain": 250,
            "speech_tempo": tempo,
        },
        headers=headers,
    )

    assert response.status_code == 422
    assert (await ann.get_settings(db)).speech_tempo == before


# --- a recording somebody made themselves -----------------------------------


@pytest.fixture
def accepts_any_audio(monkeypatch):
    """ffprobe and loudnorm, faked: neither is the subject of these tests."""
    import api.routers.audio as audio_router

    monkeypatch.setattr(audio_router.audio_pipeline, "has_audio_stream", lambda raw: True)
    monkeypatch.setattr(
        audio_router.audio_pipeline,
        "normalize_loudness",
        lambda raw, tempo=100: b"levelled:" + raw,
    )


@pytest.fixture
def refuses_any_audio(monkeypatch):
    import api.routers.audio as audio_router

    monkeypatch.setattr(audio_router.audio_pipeline, "has_audio_stream", lambda raw: False)


@pytest.mark.asyncio
async def test_an_uploaded_recording_replaces_the_synthesised_one(
    client, director, slot, accepts_any_audio, db
):
    """The owner, 29.08.2026: «поле куда можно прикрепить свой файл»."""
    _worker, headers = director

    response = await client.post(
        f"/api/v1/audio/slots/{slot.id}/audio",
        files={"recording": ("jingle.mp3", b"my-own-voice", "audio/mpeg")},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["audio_source"] == "upload"
    await db.refresh(slot)
    # Levelled on the way in, like everything else that plays in the workshop.
    assert slot.audio == b"levelled:my-own-voice"
    # Neither means anything for a file nobody synthesised, and stale values
    # would have the panel claim a voice this recording has never been in.
    assert slot.voice_id is None
    assert slot.audio_hash is None


@pytest.mark.asyncio
async def test_an_uploaded_recording_never_goes_out_of_date(
    client, director, slot, accepts_any_audio, db
):
    """Its text is a caption, not a script — nothing about the row made it.

    Re-typing the caption so the schedule reads sensibly must not offer to
    overwrite a file somebody recorded, and neither must changing the house
    voice.
    """
    _worker, headers = director
    await client.post(
        f"/api/v1/audio/slots/{slot.id}/audio",
        files={"recording": ("jingle.mp3", b"my-own-voice", "audio/mpeg")},
        headers=headers,
    )
    await db.refresh(slot)

    slot.text = "Зовсім інший підпис"
    assert ann.is_stale(slot, "voice-9", 60) is False


@pytest.mark.asyncio
async def test_editing_the_caption_of_an_upload_does_not_re_record_it(
    client, director, slot, accepts_any_audio, with_a_voice, db, monkeypatch
):
    _worker, headers = director
    await client.post(
        f"/api/v1/audio/slots/{slot.id}/audio",
        files={"recording": ("jingle.mp3", b"my-own-voice", "audio/mpeg")},
        headers=headers,
    )
    calls: list[str] = []

    async def counted(text: str, voice_id: str, tempo: int = 100) -> bytes:
        calls.append(text)
        return MP3

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", counted)

    # No `synthesize` key at all: the panel sends none when nobody touched the
    # switch, and the standing rule — «record when the words changed» — would
    # throw away a file somebody made over a corrected typo.
    response = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={
            "time": "10:20",
            "text": "Інший підпис",
            "enabled": True,
            "chime": False,
        },
        headers=headers,
    )

    assert response.status_code == 200
    assert calls == [], "the caption changed, the recording is still theirs"
    await db.refresh(slot)
    assert slot.audio == b"levelled:my-own-voice"
    assert slot.audio_source == "upload"


@pytest.mark.asyncio
async def test_recording_an_uploaded_slot_again_hands_it_back_to_the_machine(
    client, director, slot, accepts_any_audio, with_a_voice, synthesiser, db
):
    """«Озвучити» is the deliberate, pressed undo for an upload."""
    _worker, headers = director
    await client.post(
        f"/api/v1/audio/slots/{slot.id}/audio",
        files={"recording": ("jingle.mp3", b"my-own-voice", "audio/mpeg")},
        headers=headers,
    )

    response = await client.post(f"/api/v1/audio/slots/{slot.id}/voice", headers=headers)

    assert response.status_code == 200
    assert response.json()["data"]["audio_source"] == "tts"
    await db.refresh(slot)
    assert slot.audio == MP3


@pytest.mark.asyncio
async def test_a_file_with_no_sound_in_it_is_refused_in_words(
    client, director, slot, refuses_any_audio, db
):
    """Checked by decoding, because the name and the content type are free text."""
    _worker, headers = director

    response = await client.post(
        f"/api/v1/audio/slots/{slot.id}/audio",
        files={"recording": ("photo.mp3", b"\x89PNG\r\n", "audio/mpeg")},
        headers=headers,
    )

    assert response.status_code == 422
    assert "немає звуку" in response.json()["detail"]
    await db.refresh(slot)
    assert slot.audio is None


@pytest.mark.asyncio
async def test_an_empty_upload_is_refused(client, director, slot, accepts_any_audio):
    _worker, headers = director

    response = await client.post(
        f"/api/v1/audio/slots/{slot.id}/audio",
        files={"recording": ("silence.mp3", b"", "audio/mpeg")},
        headers=headers,
    )

    assert response.status_code == 422
    assert "порожній" in response.json()["detail"]


@pytest.mark.asyncio
async def test_a_foreman_cannot_upload_a_recording(client, make_worker, auth_cookie, slot):
    foreman = await make_worker(role="sub_admin")

    response = await client.post(
        f"/api/v1/audio/slots/{slot.id}/audio",
        files={"recording": ("jingle.mp3", b"x", "audio/mpeg")},
        headers=auth_cookie(foreman),
    )

    assert response.status_code == 403


# --- record it, re-record it, or leave it alone -----------------------------


@pytest.mark.asyncio
async def test_saving_with_the_recording_switched_off_spends_nothing(
    client, director, slot, with_a_voice, monkeypatch
):
    """The owner, 29.08.2026: «озвучивать или переозвучивать или не озвучивать».

    Changed wording used to mean a recording, always. That is wrong for
    somebody fixing a typo in the caption of an uploaded file, and for anybody
    editing a batch of slots before recording them in one go.
    """
    _worker, headers = director
    calls: list[str] = []

    async def counted(text: str, voice_id: str, tempo: int = 100) -> bytes:
        calls.append(text)
        return MP3

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", counted)

    response = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={
            "time": "10:20",
            "text": "Геть інші слова",
            "enabled": True,
            "chime": False,
            "synthesize": False,
        },
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["text"] == "Геть інші слова"
    assert calls == [], "asked not to record"


@pytest.mark.asyncio
async def test_asking_for_a_recording_of_unchanged_words_gets_one(
    client, director, slot, with_a_voice, monkeypatch
):
    """The other half of the switch: a voice that read one word oddly."""
    _worker, headers = director
    calls: list[str] = []

    async def counted(text: str, voice_id: str, tempo: int = 100) -> bytes:
        calls.append(text)
        return MP3

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", counted)

    response = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json={
            "time": "10:20",
            "text": slot.text,
            "enabled": True,
            "chime": False,
            "synthesize": True,
        },
        headers=headers,
    )

    assert response.status_code == 200
    assert calls == [slot.text]


@pytest.mark.asyncio
async def test_a_new_slot_can_be_saved_silently_for_its_own_recording(
    client, director, with_a_voice, monkeypatch, db
):
    _worker, headers = director
    calls: list[str] = []

    async def counted(text: str, voice_id: str, tempo: int = 100) -> bytes:
        calls.append(text)
        return MP3

    monkeypatch.setattr(ann.audio_pipeline, "synthesize", counted)

    response = await client.post(
        "/api/v1/audio/slots",
        json={
            "time": "12:30",
            "text": "Тут буде свій запис",
            "enabled": False,
            "synthesize": False,
        },
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["has_audio"] is False
    assert response.json()["warning"] is None, "nothing failed — nothing was attempted"
    assert calls == []


# --- hearing a sentence before it becomes a slot ----------------------------


@pytest.mark.asyncio
async def test_the_editor_can_hear_a_sentence_without_saving_it(
    client, director, with_a_voice, db, counting_synthesiser
):
    """The owner, 29.08.2026: «кнопку прослушивания тестового возле поля текст».

    Nothing is stored — not a slot, not a cached clip — because the whole point
    is that the wording is different every time it is pressed.
    """
    _worker, headers = director
    before = len((await db.execute(select(AnnouncementSlot.id))).scalars().all())

    response = await client.post(
        "/api/v1/audio/preview-text",
        json={"text": "Перекур п'ять хвилин"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.headers["cache-control"] == "no-store"
    assert response.content == MP3
    assert counting_synthesiser == [("Перекур п'ять хвилин", "voice-7")]
    after = len((await db.execute(select(AnnouncementSlot.id))).scalars().all())
    assert after == before
    assert (await db.execute(select(VoicePreview))).scalars().all() == []


@pytest.mark.asyncio
async def test_the_test_listen_uses_the_house_voice_and_speed(
    client, director, with_a_voice, db, monkeypatch
):
    _worker, headers = director
    with_a_voice.speech_tempo = 70
    await db.flush()
    asked: list[tuple[str, int]] = []

    import api.routers.audio as audio_router

    async def fake(text: str, voice_id: str, tempo: int = 100) -> bytes:
        asked.append((voice_id, tempo))
        return MP3

    monkeypatch.setattr(audio_router.audio_pipeline, "synthesize", fake)
    monkeypatch.setattr(audio_router.audio_pipeline, "is_configured", lambda: True)

    response = await client.post(
        "/api/v1/audio/preview-text", json={"text": "Перевірка"}, headers=headers
    )

    assert response.status_code == 200
    assert asked == [("voice-7", 70)]


@pytest.mark.asyncio
async def test_a_test_listen_reads_at_the_speed_typed_into_the_editor(
    client, director, with_a_voice, db, monkeypatch
):
    """Owner, 12.09.2026: «если стоит кастомная скорость — с кастомной».

    The speed is the one showing in the editor, and the row it belongs to need
    not exist yet — tuning the slow safety notice by saving it, listening, and
    saving again is the ceremony this button was added to remove.
    """
    _worker, headers = director
    with_a_voice.speech_tempo = 100
    await db.flush()
    asked: list[tuple[str, int]] = []

    import api.routers.audio as audio_router

    async def fake(text: str, voice_id: str, tempo: int = 100) -> bytes:
        asked.append((voice_id, tempo))
        return MP3

    monkeypatch.setattr(audio_router.audio_pipeline, "synthesize", fake)
    monkeypatch.setattr(audio_router.audio_pipeline, "is_configured", lambda: True)

    response = await client.post(
        "/api/v1/audio/preview-text",
        json={"text": "Увага, працює кран", "tempo": 70},
        headers=headers,
    )

    assert response.status_code == 200
    assert asked == [("voice-7", 70)]


@pytest.mark.asyncio
async def test_a_test_listen_outside_the_speed_range_is_refused(
    client, director, with_a_voice, counting_synthesiser
):
    """The bounds of the slot's own CHECK, in the CHECK's words, before the money.

    A preview is a paid call to ElevenLabs, so a speed the row could never be
    saved with must not reach it — and the refusal has to be the sentence the
    director would have got from the editor, not pydantic's English.
    """
    _worker, headers = director

    for out_of_range in (59, 111):
        response = await client.post(
            "/api/v1/audio/preview-text",
            json={"text": "Перевірка", "tempo": out_of_range},
            headers=headers,
        )

        assert response.status_code == 422
        assert SLOT_TEMPO_MESSAGE in response.json()["detail"][0]["msg"]

    assert counting_synthesiser == [], "a refused speed costs nothing"


@pytest.mark.asyncio
async def test_a_test_listen_never_reaches_the_workshop(
    client, director, with_a_voice, counting_synthesiser, speaker
):
    # Somebody at a desk writing an announcement must not broadcast every draft
    # of it to a hundred people. «У цех» is the button that does that.
    _worker, headers = director

    await client.post("/api/v1/audio/preview-text", json={"text": "Чернетка"}, headers=headers)

    assert speaker == []


@pytest.mark.asyncio
async def test_the_test_listen_says_which_setting_is_missing(client, director, db, monkeypatch):
    """No voice chosen is a setting to fix, not a broken button."""
    _worker, headers = director
    import api.routers.audio as audio_router

    monkeypatch.setattr(audio_router.audio_pipeline, "is_configured", lambda: True)

    response = await client.post(
        "/api/v1/audio/preview-text", json={"text": "Перевірка"}, headers=headers
    )

    assert response.status_code == 503
    assert "Не обрано голос" in response.json()["detail"]


@pytest.mark.asyncio
async def test_a_foreman_cannot_spend_a_synthesis_on_a_test_listen(
    client, make_worker, auth_cookie
):
    foreman = await make_worker(role="sub_admin")

    response = await client.post(
        "/api/v1/audio/preview-text", json={"text": "Перевірка"}, headers=auth_cookie(foreman)
    )

    assert response.status_code == 403


# --- the gong ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_standard_gong_is_what_plays_until_one_is_uploaded(client, director, db):
    """The ding-dong in the image, which is what the plant has always heard."""
    _worker, headers = director

    response = await client.get("/api/v1/audio/gong", headers=headers)

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content == ann.broadcast_service.default_gong_path().read_bytes()
    settings = await ann.get_settings(db)
    assert settings.gong_audio is None


@pytest.mark.asyncio
async def test_an_uploaded_gong_replaces_it_and_can_be_put_back(
    client, director, accepts_any_audio, db
):
    """Asked for on 29.08.2026: replacing the chime used to be a deploy."""
    _worker, headers = director

    uploaded = await client.put(
        "/api/v1/audio/gong",
        files={"gong": ("bell.mp3", b"my-bell", "audio/mpeg")},
        headers=headers,
    )
    assert uploaded.status_code == 200

    heard = await client.get("/api/v1/audio/gong", headers=headers)
    assert heard.content == b"levelled:my-bell"
    settings = await client.get("/api/v1/audio/settings", headers=headers)
    assert settings.json()["data"]["custom_gong"] is True

    restored = await client.delete("/api/v1/audio/gong", headers=headers)
    assert restored.status_code == 200
    back = await client.get("/api/v1/audio/gong", headers=headers)
    assert back.content == ann.broadcast_service.default_gong_path().read_bytes()


@pytest.mark.asyncio
async def test_a_gong_that_is_not_audio_is_refused_in_words(
    client, director, refuses_any_audio, db
):
    _worker, headers = director

    response = await client.put(
        "/api/v1/audio/gong",
        files={"gong": ("bell.mp3", b"\x89PNG\r\n", "audio/mpeg")},
        headers=headers,
    )

    assert response.status_code == 422
    assert "немає звуку" in response.json()["detail"]
    assert (await ann.get_settings(db)).gong_audio is None


@pytest.mark.asyncio
async def test_the_uploaded_gong_is_what_the_workshop_gets(client, director, slot, db, speaker):
    """The bytes have to reach the player, not merely the database."""
    _worker, headers = director
    slot.audio = MP3
    slot.chime = True
    settings = await ann.get_settings(db)
    settings.gong_audio = b"my-bell"
    await db.flush()

    response = await client.post(f"/api/v1/audio/slots/{slot.id}/play", headers=headers)

    assert response.status_code == 200
    assert speaker == [(MP3, True, 10, 250, b"my-bell")]


@pytest.mark.asyncio
async def test_a_slot_without_a_chime_is_sent_no_gong(client, director, slot, db, speaker):
    """Most slots have none: seventeen ding-dongs a day is how people stop hearing it."""
    _worker, headers = director
    slot.audio = MP3
    slot.chime = False
    settings = await ann.get_settings(db)
    settings.gong_audio = b"my-bell"
    await db.flush()

    response = await client.post(f"/api/v1/audio/slots/{slot.id}/play", headers=headers)

    assert response.status_code == 200
    assert speaker == [(MP3, False, 10, 250, None)]


@pytest.mark.asyncio
async def test_a_foreman_cannot_change_the_gong(client, make_worker, auth_cookie):
    foreman = await make_worker(role="sub_admin")

    response = await client.delete("/api/v1/audio/gong", headers=auth_cookie(foreman))

    assert response.status_code == 403
