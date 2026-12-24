"""«ОГ-1», «ОГ-2»: the journal of announcements and a slot for one day.

The subject is what the owner asked for on 24.12.2026: the site shows that an
announcement played. So every play leaves a row whichever way it was started
and however it ended, a row that cannot be written costs the shop nothing, a
minute nobody played is called missed only when it really was, and a recording
for one day sounds on that day and goes quiet by itself.

Nothing here makes a sound: `play_announcement_audio` is faked at the seam.
"""

import contextlib
from datetime import date, datetime, time, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import api.routers.audio as audio_router
import services.announce_service as ann
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ, now_kyiv
from database.models import AnnouncementPlay, AnnouncementSlot
from main import CONSTRAINT_MESSAGES
from services.audio_pipeline import mp3_seconds
from services.broadcast_service import PlaybackError

MP3 = b"pretend-this-is-speech"
TODAY = date(2026, 12, 24)


def at(clock: str, day: date = TODAY) -> datetime:
    return datetime.combine(day, time.fromisoformat(clock), tzinfo=KYIV_TZ)


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """Each test has its own event loop; `docs/testing.md` says why this is needed."""
    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


@pytest_asyncio.fixture(autouse=True)
async def journal_in_the_test(db, monkeypatch):
    """The row's own session, on the test's connection, so it rolls back with it."""

    @contextlib.asynccontextmanager
    async def session():
        own = AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        try:
            yield own
        finally:
            await own.close()

    monkeypatch.setattr(ann, "open_session", session)
    return session


@pytest.fixture
def clock(monkeypatch):
    """The wall clock of the service and of the routes, set by hand."""

    class Clock:
        now = at("15:00")

        def set(self, value: datetime) -> None:
            self.now = value

    hands = Clock()
    monkeypatch.setattr(ann, "now_kyiv", lambda: hands.now)
    monkeypatch.setattr(audio_router, "now_kyiv", lambda: hands.now)
    return hands


@pytest.fixture
def speaker(monkeypatch):
    """What went out, and what the speakers answer: a device, or a refusal."""

    class Speaker:
        def __init__(self) -> None:
            self.played: list[bytes] = []
            self.sink: str | None = "Sync Speaker"
            self.refusal: Exception | None = None

        def __call__(self, mp3: bytes, *_args: object) -> str | None:
            self.played.append(mp3)
            if self.refusal is not None:
                raise self.refusal
            return self.sink

    fake = Speaker()
    monkeypatch.setattr(ann.broadcast_service, "play_announcement_audio", fake)
    return fake


@pytest_asyncio.fixture
async def director(make_worker, auth_cookie):
    return auth_cookie(await make_worker(role="super_admin"))


async def add_slot(db, clock_time: str = "10:20", **fields) -> AnnouncementSlot:
    row = AnnouncementSlot(
        time=time.fromisoformat(clock_time),
        text=fields.pop("text", "Увага! Перерва п'ять хвилин."),
        enabled=fields.pop("enabled", True),
        audio=fields.pop("audio", MP3),
        updated_at=fields.pop("updated_at", at("08:00", date(2026, 12, 1))),
        **fields,
    )
    db.add(row)
    await db.flush()
    return row


async def add_play(db, slot: AnnouncementSlot | None, started: datetime, **fields):
    row = AnnouncementPlay(
        slot_id=slot.id if slot else None,
        slot_time=slot.time if slot else started.time(),
        text=slot.text if slot else "Вільний текст",
        source=fields.pop("source", ann.BY_SCHEDULE),
        started_at=started,
        finished_at=started + timedelta(seconds=fields.pop("seconds", 9)),
        ok=fields.pop("ok", True),
        error=fields.pop("error", None),
        sink=fields.pop("sink", "Sync Speaker"),
    )
    db.add(row)
    await db.flush()
    return row


async def journal(db) -> list[AnnouncementPlay]:
    return list(
        (await db.execute(select(AnnouncementPlay).order_by(AnnouncementPlay.id))).scalars().all()
    )


def dispatcher_reads(monkeypatch, db) -> None:
    """The scheduler's job opens a session of its own; here it gets the test's."""

    @contextlib.asynccontextmanager
    async def the_tests_session():
        yield db

    monkeypatch.setattr(ann, "AsyncSessionLocal", the_tests_session)


async def is_on(db, slot: AnnouncementSlot) -> bool:
    return bool(
        await db.scalar(select(AnnouncementSlot.enabled).where(AnnouncementSlot.id == slot.id))
    )


# --- which slots are due ----------------------------------------------------


@pytest.mark.asyncio
async def test_a_slot_is_due_every_day_or_on_its_own_date_alone(db):
    daily = await add_slot(db)
    today = await add_slot(db, play_on=TODAY)
    await add_slot(db, play_on=TODAY + timedelta(days=1))
    await add_slot(db, play_on=TODAY - timedelta(days=1))

    due = await ann.due_slots(db, time(10, 20), TODAY)

    assert [s.id for s in due] == [daily.id, today.id]


# --- the row a play leaves --------------------------------------------------


@pytest.mark.asyncio
async def test_a_play_by_the_schedule_is_written_down(db, speaker, clock, monkeypatch):
    slot = await add_slot(db, "15:00")

    dispatcher_reads(monkeypatch, db)
    await ann.announce_due_slots()

    (row,) = await journal(db)
    assert (row.slot_id, row.slot_time, row.source) == (slot.id, time(15, 0), "schedule")
    assert (row.ok, row.error, row.sink) == (True, None, "Sync Speaker")
    assert row.text == slot.text
    assert row.started_at == clock.now
    assert speaker.played == [MP3]


@pytest.mark.asyncio
async def test_the_schedule_plays_a_dated_slot_once(db, speaker, clock, monkeypatch):
    dated = await add_slot(db, "15:00", play_on=TODAY)
    dispatcher_reads(monkeypatch, db)

    await ann.announce_due_slots()
    assert await is_on(db, dated) is False

    await ann.announce_due_slots()
    assert speaker.played == [MP3], "the second tick of the same minute says nothing"


@pytest.mark.asyncio
async def test_one_slot_that_fails_does_not_silence_the_minute(db, clock, monkeypatch):
    """The failure still leaves the job, once the others have had their turn."""
    failing = await add_slot(db, "15:00", audio=b"broken", play_on=TODAY)
    fine = await add_slot(db, "15:00", play_on=TODAY)
    expected = {failing.id: False, fine.id: True}

    def play(mp3: bytes, *_args: object) -> str:
        if mp3 == b"broken":
            raise PlaybackError("Не вдалося декодувати звуковий файл.", "Sync Speaker")
        return "Sync Speaker"

    monkeypatch.setattr(ann.broadcast_service, "play_announcement_audio", play)
    dispatcher_reads(monkeypatch, db)

    with pytest.raises(PlaybackError, match="декодувати"):
        await ann.announce_due_slots()

    assert {row.slot_id: row.ok for row in await journal(db)} == expected
    assert (await is_on(db, failing), await is_on(db, fine)) == (True, False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cause",
    [
        "Аудіосистема сервера недоступна з контейнера: PulseAudio-сокет не змонтовано.",
        "Не вдалося декодувати звуковий файл для відтворення.",
        "Аудіосистема сервера відхилила відтворення.",
        "Відтворення зависло - програвач зупинено через 60 с.",
        "Немає пристрою звуку - колонка не підключена.",
    ],
)
async def test_a_play_that_failed_is_written_down_with_its_cause_and_raised(
    db, speaker, clock, cause
):
    slot = await add_slot(db)
    speaker.refusal = PlaybackError(cause, None)

    with pytest.raises(PlaybackError, match=cause[:20]):
        await ann.play_audio(db, MP3, False, said=ann.said_of(slot, ann.BY_SCHEDULE))

    (row,) = await journal(db)
    assert (row.ok, row.error, row.sink) == (False, cause, None)


@pytest.mark.asyncio
async def test_a_failed_play_names_the_device_it_was_sent_to(db, speaker, clock):
    slot = await add_slot(db)
    speaker.refusal = PlaybackError("Аудіосистема відхилила", "Built-in Audio")

    with pytest.raises(PlaybackError):
        await ann.play_audio(db, MP3, False, said=ann.said_of(slot, ann.BY_HAND))

    assert (await journal(db))[0].sink == "Built-in Audio"


@pytest.mark.asyncio
async def test_free_text_is_written_down_without_a_slot(db, speaker, clock, monkeypatch):
    monkeypatch.setattr(ann.audio_pipeline, "is_configured", lambda: False)
    monkeypatch.setattr(ann.broadcast_service, "gtts_mp3", lambda text: MP3)
    monkeypatch.setattr(ann.audio_pipeline, "normalize_loudness", lambda raw, tempo: raw)

    await ann.speak_text(db, "Усі бригадири - на склад! " * 20)

    (row,) = await journal(db)
    assert (row.slot_id, row.source, row.slot_time) == (None, "manual", time(15, 0))
    assert len(row.text) == ann.PLAY_TEXT_CHARS


@pytest.mark.asyncio
async def test_a_row_that_cannot_be_written_does_not_break_the_play(
    db, speaker, clock, monkeypatch, caplog
):
    slot = await add_slot(db)

    def no_database():
        raise RuntimeError("база не відповідає")

    monkeypatch.setattr(ann, "open_session", no_database)
    said: list[str] = []
    monkeypatch.setattr(ann.logger, "error", said.append)

    await ann.play_audio(db, MP3, False, said=ann.said_of(slot, ann.BY_SCHEDULE))

    assert speaker.played == [MP3]
    assert said == ["[ОГОЛОШЕННЯ] журнал не записано: база не відповідає"]


@pytest.mark.asyncio
async def test_a_slot_deleted_while_it_sounded_still_leaves_a_row(db, speaker, clock):
    gone = ann.Said(text="Було", source=ann.BY_SCHEDULE, slot_id=987654, slot_time=time(9, 0))

    await ann.play_audio(db, MP3, False, said=gone)

    (row,) = await journal(db)
    assert (row.slot_id, row.slot_time, row.text) == (None, time(9, 0), "Було")


@pytest.mark.asyncio
async def test_the_history_outlives_its_slot(client, db, director, speaker, clock):
    slot = await add_slot(db)
    await add_play(db, slot, at("10:20"))

    answer = await client.delete(f"/api/v1/audio/slots/{slot.id}", headers=director)

    assert answer.status_code == 200
    db.expire_all()
    (row,) = await journal(db)
    assert (row.slot_id, row.text) == (None, "Увага! Перерва п'ять хвилин.")


# --- a slot for one day -----------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [ann.BY_SCHEDULE, ann.BY_HAND])
async def test_a_one_day_slot_goes_off_once_it_played(db, speaker, clock, source):
    slot = await add_slot(db, "13:45", play_on=TODAY)

    await ann.play_audio(db, MP3, False, said=ann.said_of(slot, source))

    assert await is_on(db, slot) is False
    assert (await journal(db))[0].ok is True


@pytest.mark.asyncio
async def test_a_one_day_slot_stays_on_when_the_play_failed(db, speaker, clock):
    slot = await add_slot(db, "13:45", play_on=TODAY)
    speaker.refusal = PlaybackError("Немає пристрою звуку - колонка не підключена.")

    with pytest.raises(PlaybackError):
        await ann.play_audio(db, MP3, False, said=ann.said_of(slot, ann.BY_SCHEDULE))

    assert await is_on(db, slot) is True


@pytest.mark.asyncio
async def test_hearing_it_before_its_moment_does_not_use_it_up(db, speaker, clock):
    """«У цех» at noon is a trial: the announcement still has to play at 13:45."""
    slot = await add_slot(db, "13:45", play_on=TODAY)
    clock.set(at("12:00"))

    await ann.play_audio(db, MP3, False, said=ann.said_of(slot, ann.BY_HAND))

    assert await is_on(db, slot) is True


@pytest.mark.asyncio
async def test_a_daily_slot_stays_on_after_it_played(db, speaker, clock):
    slot = await add_slot(db)

    await ann.play_audio(db, MP3, False, said=ann.said_of(slot, ann.BY_SCHEDULE))

    assert await is_on(db, slot) is True


def payload(**over) -> dict:
    return {"time": "13:45", "text": "Вітання", "enabled": True, "synthesize": False, **over}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("clock_time", "day", "status"),
    [
        ("15:01", TODAY, 200),
        ("15:00", TODAY, 422),
        ("13:45", TODAY, 422),
        ("23:59", TODAY - timedelta(days=1), 422),
        ("06:00", TODAY + timedelta(days=1), 200),
    ],
)
async def test_a_one_day_slot_is_saved_only_for_a_moment_ahead(
    client, director, db, clock, clock_time, day, status
):
    body = payload(time=clock_time, play_on=day.isoformat())

    added = await client.post("/api/v1/audio/slots", json=body, headers=director)

    assert added.status_code == status
    if status == 422:
        assert added.json()["detail"] == "Цей час уже минув - оберіть пізніший час або іншу дату."
        dated = select(AnnouncementSlot).where(AnnouncementSlot.play_on.is_not(None))
        assert (await db.execute(dated)).scalars().all() == []
    else:
        assert added.json()["data"]["play_on"] == day.isoformat()


@pytest.mark.asyncio
async def test_an_edit_is_held_to_the_same_moment_and_can_go_back_to_every_day(
    client, director, db, clock
):
    slot = await add_slot(db)
    url = f"/api/v1/audio/slots/{slot.id}"

    past = await client.put(url, json=payload(play_on="2026-12-24"), headers=director)
    ahead = await client.put(url, json=payload(play_on="2026-12-31"), headers=director)
    daily = await client.put(url, json=payload(play_on=None), headers=director)

    assert (past.status_code, ahead.status_code, daily.status_code) == (422, 200, 200)
    assert ahead.json()["data"]["play_on"] == "2026-12-31"
    assert daily.json()["data"]["play_on"] is None


@pytest.mark.asyncio
async def test_a_one_day_slot_that_failed_can_still_be_switched_off(client, director, db, clock):
    slot = await add_slot(db, "13:45", play_on=TODAY)

    answer = await client.put(
        f"/api/v1/audio/slots/{slot.id}",
        json=payload(play_on="2026-12-24", enabled=False),
        headers=director,
    )

    assert answer.status_code == 200
    assert answer.json()["data"]["enabled"] is False


@pytest.mark.asyncio
async def test_a_tab_from_before_the_deploy_does_not_make_a_day_every_day(
    client, director, db, clock
):
    """It sends no `play_on` at all, and its toggle meant «on» or «off» only."""
    slot = await add_slot(db, "16:00", play_on=TODAY)
    url = f"/api/v1/audio/slots/{slot.id}"

    kept = await client.put(url, json=payload(time="16:30"), headers=director)
    past = await client.put(url, json=payload(time="13:45"), headers=director)
    daily = await client.put(url, json=payload(play_on=None), headers=director)

    assert kept.json()["data"]["play_on"] == "2026-12-24"
    assert past.status_code == 422, "the kept day is held to the same rule"
    assert daily.json()["data"]["play_on"] is None


# --- what the list says about each slot -------------------------------------


async def listed(client, headers) -> dict[int, dict]:
    answer = await client.get("/api/v1/audio/slots", headers=headers)
    assert answer.status_code == 200
    return {row["id"]: row for row in answer.json()["data"]}


@pytest.mark.asyncio
async def test_the_list_carries_the_last_play_of_every_slot(client, director, db, clock):
    first = await add_slot(db, "10:20")
    second = await add_slot(db, "12:30")
    never = await add_slot(db, "17:20")
    await add_play(db, first, at("10:20", TODAY - timedelta(days=1)), sink="Built-in Audio")
    await add_play(db, first, at("10:20"), seconds=40)
    await add_play(db, second, at("12:30"), ok=False, error="Зависло", sink=None, seconds=0)

    rows = await listed(client, director)

    assert rows[first.id]["last_play"] == {
        "at": "2026-12-24T10:20:00+02:00",
        "ok": True,
        "error": None,
        "sink": "Sync Speaker",
        "seconds": 40,
        "source": "schedule",
        "previous_sink": "Built-in Audio",
    }
    assert rows[second.id]["last_play"]["error"] == "Зависло"
    assert rows[second.id]["last_play"]["ok"] is False
    assert rows[never.id]["last_play"] is None


@pytest.mark.asyncio
async def test_a_slots_own_answer_after_a_save_says_the_same(client, director, db, clock):
    slot = await add_slot(db, "10:20")
    await add_play(db, slot, at("10:20"))

    saved = await client.put(
        f"/api/v1/audio/slots/{slot.id}", json=payload(time="10:20"), headers=director
    )

    assert saved.json()["data"]["last_play"]["at"] == "2026-12-24T10:20:00+02:00"


@pytest.mark.asyncio
async def test_a_minute_nobody_played_is_missed_after_two(client, director, db, clock):
    other = await add_slot(db, "09:00")
    slot = await add_slot(db, "14:25")
    await add_play(db, other, at("09:00"))
    await add_play(db, slot, at("14:25", TODAY - timedelta(days=1)))

    clock.set(at("14:27"))
    assert (await listed(client, director))[slot.id]["missed_today"] is False
    clock.set(at("14:28"))
    assert (await listed(client, director))[slot.id]["missed_today"] is True


@pytest.mark.asyncio
async def test_what_is_not_a_miss(client, director, db, clock):
    began = await add_slot(db, "09:00")
    await add_play(db, began, at("09:00"))
    played = await add_slot(db, "10:20")
    await add_play(db, played, at("10:20"))
    failed = await add_slot(db, "10:21")
    await add_play(db, failed, at("10:21"), ok=False, error="Зависло")
    by_hand_only = await add_slot(db, "10:22")
    await add_play(db, by_hand_only, at("09:30"), source=ann.BY_HAND)
    off = await add_slot(db, "10:23", enabled=False)
    edited = await add_slot(db, "10:24", updated_at=at("11:00"))
    silent = await add_slot(db, "10:25", audio=None)
    another_day = await add_slot(db, "10:26", play_on=TODAY + timedelta(days=7))
    ahead = await add_slot(db, "16:00")
    before_the_journal = await add_slot(db, "08:30")

    rows = await listed(client, director)

    missed = {slot_id for slot_id, row in rows.items() if row["missed_today"]}
    assert missed == {by_hand_only.id}, {
        "off": off.id,
        "edited": edited.id,
        "silent": silent.id,
        "another day": another_day.id,
        "ahead": ahead.id,
        "before the journal": before_the_journal.id,
    }


@pytest.mark.asyncio
async def test_a_recording_that_came_after_its_only_minute_is_a_miss(client, director, db, clock):
    """A daily slot plays tomorrow; one for today alone is lost, and says so."""
    began = await add_slot(db, "09:00")
    await add_play(db, began, at("09:00"))
    late = {"updated_at": at("10:40")}
    daily = await add_slot(db, "10:20", **late)
    dated = await add_slot(db, "10:20", play_on=TODAY, **late)

    rows = await listed(client, director)

    assert (rows[daily.id]["missed_today"], rows[dated.id]["missed_today"]) == (False, True)


@pytest.mark.asyncio
async def test_an_empty_journal_accuses_nobody(client, director, db, clock):
    """The day of the deploy: the morning's slots played, and nothing wrote it down."""
    slot = await add_slot(db, "10:20")

    assert (await listed(client, director))[slot.id]["missed_today"] is False


# --- the journal ------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_journal_is_read_newest_first_fifty_at_a_time(client, director, db, clock):
    slot = await add_slot(db)
    for minute in range(53):
        await add_play(db, slot, at("10:00") + timedelta(minutes=minute))

    first = (await client.get("/api/v1/audio/plays", headers=director)).json()["data"]
    last_id = first["rows"][-1]["id"]
    rest = (await client.get(f"/api/v1/audio/plays?before={last_id}", headers=director)).json()

    assert (len(first["rows"]), first["has_more"]) == (50, True)
    assert first["rows"][0]["at"] == "2026-12-24T10:52:00+02:00"
    assert first["rows"][0]["slot_time"] == "10:20"
    assert [r["at"][11:16] for r in rest["data"]["rows"]] == ["10:02", "10:01", "10:00"]
    assert rest["data"]["has_more"] is False


@pytest.mark.asyncio
async def test_the_journal_never_answers_more_than_a_hundred(client, director, db, clock):
    for minute in range(103):
        await add_play(db, None, at("08:00") + timedelta(minutes=minute))

    answer = await client.get("/api/v1/audio/plays?limit=5000", headers=director)

    assert len(answer.json()["data"]["rows"]) == ann.PLAYS_PAGE_MAX == 100


@pytest.mark.asyncio
async def test_the_journal_is_behind_the_tabs_own_right(client, make_worker, auth_cookie):
    worker = await make_worker(role="worker")

    answer = await client.get("/api/v1/audio/plays", headers=auth_cookie(worker))

    assert answer.status_code == 403


@pytest.mark.asyncio
async def test_playing_a_slot_from_the_panel_shows_on_its_line(client, director, db, speaker):
    slot = await add_slot(db)

    played = await client.post(f"/api/v1/audio/slots/{slot.id}/play", headers=director)

    assert played.status_code == 200
    last = (await listed(client, director))[slot.id]["last_play"]
    assert (last["ok"], last["source"], last["sink"]) == (True, "manual", "Sync Speaker")
    assert last["at"][:10] == now_kyiv().date().isoformat()


# --- the schema -------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("columns", "constraint"),
    [
        ({"source": "robot"}, "ck_announcement_plays_source"),
        ({"ok": False}, "ck_announcement_plays_error_iff_failed"),
        ({"error": "причина"}, "ck_announcement_plays_error_iff_failed"),
    ],
)
async def test_the_schema_holds_the_two_rules(db, columns, constraint):
    row = await add_play(db, None, at("10:20"))

    with pytest.raises(IntegrityError, match=constraint):
        async with db.begin_nested():
            await db.execute(
                update(AnnouncementPlay).where(AnnouncementPlay.id == row.id).values(**columns)
            )

    assert CONSTRAINT_MESSAGES[constraint]


def test_the_slots_key_has_its_sentence():
    assert CONSTRAINT_MESSAGES["fk_announcement_plays_slot"] == "Оголошення не знайдено"


@pytest.mark.asyncio
async def test_the_two_reads_have_their_indexes(db):
    found = set(
        (
            await db.execute(
                text("SELECT indexname FROM pg_indexes WHERE tablename = 'announcement_plays'")
            )
        ).scalars()
    )

    assert {"ix_announcement_plays_started_at", "ix_announcement_plays_slot_started"} <= found


# --- the length of a recording ----------------------------------------------


def _frame(tag: bytes = b"") -> bytes:
    """One MPEG-1 layer III frame's head at 128 kbit/s, 44.1 kHz, stereo."""
    return b"\xff\xfb\x90\x00" + b"\0" * 32 + tag


def test_the_length_comes_from_the_encoders_frame_count():
    # 1 455 frames of 1 152 samples at 44 100 Hz are 38 seconds.
    tag = b"Info" + (1).to_bytes(4, "big") + (1455).to_bytes(4, "big")

    assert mp3_seconds(_frame(tag) + b"\0" * 500) == 38


def test_without_a_count_it_is_the_bytes_over_the_bitrate():
    # 128 kbit/s is 16 000 bytes a second; an ID3 tag in front is not sound.
    body = _frame().ljust(6 * 16000, b"\0")

    assert mp3_seconds(body) == 6
    assert mp3_seconds(b"ID3\x04\x00\x00\x00\x00\x02\x00" + b"\0" * 256 + body) == 6


@pytest.mark.parametrize("raw", [b"", b"ID3", b"RIFF....WAVE", b"\xff\xfb\xf0\x00", MP3])
def test_what_is_not_an_mp3_has_no_length(raw):
    assert mp3_seconds(raw) is None
