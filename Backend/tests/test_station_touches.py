"""The pilot's two numbers per table: touches and phone opens («Т-6a», 18.10.2026).

A station page counts `pointerdown` since its last beat and the beat carries
the count; the phone's view of a table counts one open per GET. Both land in
Redis per (table, Kyiv day). What these tests hold the code to: two beats add
up within a day, the day is the plant's (`today_kyiv`), the 35-day life is set
once, «Пристрої» shows today's numbers on the device's row and the fourteen
days per table, the keeper's alone -- and Redis down costs the count, never
the beat.
"""

from datetime import UTC, date, datetime

import pytest

from core import timeutils
from core.redis_client import redis_client
from core.security import create_kiosk_token
from database.models import PrintAgent, StationTablet, Workplace
from services import print_agent_service as agents
from services import station_touches
from services.ws_manager import manager

pytestmark = pytest.mark.db

DEVICES = "/api/v1/admin/devices"
TOUCHES = "/api/v1/admin/devices/touches"
PHONE = "/api/v1/production/workplace/{code}"
KIOSK_PASSWORD = "дотики-тест"
TABLET = "a1b2c3d4e5f60718"
PAGE = "0a1b2c3d4e5f6a7b"
HERE = "127.0.0.1"


def station() -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
async def nothing_is_carried_between_tests():
    async def wipe():
        for pattern in (
            "station:touches:*",
            "station:phone_opens:*",
            "station:phone_seen:*",
            "pc:*",
            "rl:tablet_*",
            "rl:pc_beat*",
            "rl:devices_read*",
        ):
            async for key in redis_client.scan_iter(pattern):
                await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


async def a_table(db, code: str, label: str) -> Workplace:
    table = Workplace(code=code, station_kind="assembly", label_uk=label)
    db.add(table)
    await db.flush()
    return table


async def tablet_beat(client, code: str, touches: int | None = None):
    body: dict = {"device_id": TABLET, "battery": 80, "plugged": True}
    if touches is not None:
        body["touches"] = touches
    return await client.post(
        f"/api/v1/production/station/{code}/tablet", json=body, headers=station()
    )


async def pc_beat(client, code: str, touches: int):
    return await client.post(
        f"/api/v1/production/station/{code}/pc-beat",
        json={"device_id": PAGE, "touches": touches},
        headers=station(),
    )


async def counted(kind: str, code: str, day: date) -> int:
    raw = await redis_client.get(station_touches.key(kind, code, day))
    return int(raw) if raw is not None else 0


def fixed_day(monkeypatch, day: date) -> None:
    monkeypatch.setattr(station_touches, "today_kyiv", lambda: day)


async def keeper(make_worker, auth_cookie, chat: str) -> dict:
    return auth_cookie(await make_worker(role="programmer", tg_chat_id=chat))


# --------------------------------------------------------------------------
# The count
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_two_beats_add_up_within_the_day_whichever_device_sent_them(db, client, monkeypatch):
    await a_table(db, "tt_1", "Збирання 1")
    day = date(2026, 10, 19)
    fixed_day(monkeypatch, day)

    assert (await tablet_beat(client, "tt_1", 7)).status_code == 200
    assert (await tablet_beat(client, "tt_1", 5)).status_code == 200
    assert (await pc_beat(client, "TT_1", 3)).status_code == 200, "the PC page counts too"
    assert (await tablet_beat(client, "tt_1")).status_code == 200, "an older page sends none"

    assert await counted(station_touches.TOUCHES, "tt_1", day) == 15
    monkeypatch.undo()


@pytest.mark.asyncio
async def test_the_day_is_the_plants_and_its_life_is_set_once(db, client, monkeypatch):
    await a_table(db, "tt_1", "Збирання 1")
    monday, tuesday = date(2026, 10, 19), date(2026, 10, 20)
    name = station_touches.key(station_touches.TOUCHES, "tt_1", monday)

    fixed_day(monkeypatch, monday)
    await tablet_beat(client, "tt_1", 4)
    await redis_client.expire(name, 100)  # what is left of the life, marked
    await tablet_beat(client, "tt_1", 2)
    assert 0 < await redis_client.ttl(name) <= 100, "the second beat does not renew the life"

    fixed_day(monkeypatch, tuesday)
    await tablet_beat(client, "tt_1", 9)
    assert await counted(station_touches.TOUCHES, "tt_1", monday) == 6
    assert await counted(station_touches.TOUCHES, "tt_1", tuesday) == 9
    fresh = await redis_client.ttl(station_touches.key(station_touches.TOUCHES, "tt_1", tuesday))
    assert station_touches.KEEP_SECONDS - 5 <= fresh <= station_touches.KEEP_SECONDS
    monkeypatch.undo()


@pytest.mark.asyncio
async def test_a_touch_after_kyiv_midnight_is_the_next_days_while_utc_is_still_yesterday(
    db, client, monkeypatch
):
    await a_table(db, "tt_1", "Збирання 1")
    # 22:30 UTC on the 18th is 01:30 on the 19th in Kyiv (UTC+3 in October).
    late = datetime(2026, 10, 18, 22, 30, tzinfo=UTC)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return late.astimezone(tz) if tz else late.replace(tzinfo=None)

    monkeypatch.setattr(timeutils, "datetime", Frozen)
    await station_touches.add_touches("tt_1", 6)
    monkeypatch.undo()

    assert await counted(station_touches.TOUCHES, "tt_1", date(2026, 10, 19)) == 6
    assert await counted(station_touches.TOUCHES, "tt_1", date(2026, 10, 18)) == 0


@pytest.mark.asyncio
async def test_a_strange_count_is_clamped_never_refused(db, client, monkeypatch):
    await a_table(db, "tt_1", "Збирання 1")
    day = date(2026, 10, 19)
    fixed_day(monkeypatch, day)

    assert (await tablet_beat(client, "tt_1", -4)).status_code == 200
    assert (await tablet_beat(client, "tt_1", 10**9)).status_code == 200
    assert await counted(station_touches.TOUCHES, "tt_1", day) == (
        station_touches.TOUCHES_PER_BEAT_MAX
    )
    monkeypatch.undo()


@pytest.mark.asyncio
async def test_the_phones_view_counts_one_open_per_person_and_table_in_five_minutes(
    db, client, make_worker, device_cookie, monkeypatch
):
    table = await a_table(db, "tt_2", "Пайка 2")
    welder = await make_worker("worker")
    other = await make_worker("worker")
    day = date(2026, 10, 19)
    fixed_day(monkeypatch, day)

    async def look(worker) -> None:
        resp = await client.get(PHONE.format(code="TT_2"), headers=await device_cookie(worker))
        assert resp.status_code == 200, resp.text

    # The screen's 30-second refetch and a return to focus are the same look.
    await look(welder)
    await look(welder)
    assert await counted(station_touches.PHONE_OPENS, table.code, day) == 1
    guard = station_touches.seen_key(welder.id, table.code)
    window = station_touches.PHONE_OPEN_WINDOW_SECONDS
    assert window - 5 <= await redis_client.ttl(guard) <= window

    await look(other)
    assert await counted(station_touches.PHONE_OPENS, table.code, day) == 2, "another person"

    await redis_client.delete(guard)  # the five minutes have passed
    await look(welder)
    assert await counted(station_touches.PHONE_OPENS, table.code, day) == 3
    assert await counted(station_touches.TOUCHES, table.code, day) == 0
    monkeypatch.undo()


@pytest.mark.asyncio
async def test_redis_down_costs_the_count_never_the_beat_or_the_phone(
    db, client, make_worker, device_cookie, monkeypatch
):
    await a_table(db, "tt_1", "Збирання 1")
    worker = await make_worker("worker")

    async def down(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(redis_client, "incrby", down)
    assert (await tablet_beat(client, "tt_1", 5)).status_code == 200
    assert (await pc_beat(client, "tt_1", 5)).status_code == 200
    assert (
        await client.get(PHONE.format(code="tt_1"), headers=await device_cookie(worker))
    ).status_code == 200
    monkeypatch.undo()


# --------------------------------------------------------------------------
# «Пристрої»
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_tablet_and_the_pc_rows_carry_their_tables_numbers_today(
    db, client, make_worker, auth_cookie
):
    await a_table(db, "tt_1", "Збирання 1")
    await a_table(db, "tt_2", "Пайка 2")
    now = datetime.now(UTC)
    agent = PrintAgent(
        label_uk="",
        hostname="station-9",
        registered_at=now,
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(agents.new_key()),
        enrolled_at=now,
        last_seen_at=now,
        agent_version="1.1",
        address=HERE,
        last_report={"present": True, "device": "", "kiosk_units": ["tt_2"]},
    )
    db.add(agent)
    await db.flush()

    await tablet_beat(client, "tt_1", 7)
    await station_touches.add_phone_open(1, "tt_1")
    await station_touches.add_touches("tt_2", 3)

    resp = await client.get(DEVICES, headers=await keeper(make_worker, auth_cookie, "7701"))
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    (tablet,) = [t for t in data["tablets"] if t["device_id"] == TABLET]
    assert tablet["touches_today"] == {"available": True, "touches": 7, "phone_opens": 1}
    (pc,) = [p for p in data["pcs"] if p["agent_id"] == agent.id]
    assert pc["touches_today"] == {"available": True, "touches": 3, "phone_opens": 0}


@pytest.mark.asyncio
async def test_a_sticker_homed_pc_whose_kiosk_unit_names_no_table_draws_no_touches(
    db, client, make_worker, auth_cookie
):
    now = datetime.now(UTC)
    agent = PrintAgent(
        label_uk="",
        hostname="station-8",
        registered_at=now,
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(agents.new_key()),
        enrolled_at=now,
        last_seen_at=now,
        agent_version="1.1",
        address="192.0.2.8",
        last_report={"present": True, "device": "", "kiosk_units": [""]},
    )
    db.add(agent)
    await db.flush()

    resp = await client.get(DEVICES, headers=await keeper(make_worker, auth_cookie, "7706"))
    assert resp.status_code == 200, resp.text
    (pc,) = [p for p in resp.json()["data"]["pcs"] if p["agent_id"] == agent.id]
    assert pc["touches_today"] is None


@pytest.mark.asyncio
async def test_redis_down_says_so_on_the_rows_instead_of_a_zero(
    db, client, make_worker, auth_cookie, monkeypatch
):
    await a_table(db, "tt_1", "Збирання 1")
    await tablet_beat(client, "tt_1", 7)
    headers = await keeper(make_worker, auth_cookie, "7702")

    async def down(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(redis_client, "mget", down)
    resp = await client.get(DEVICES, headers=headers)
    assert resp.status_code == 200, resp.text
    (tablet,) = [t for t in resp.json()["data"]["tablets"] if t["device_id"] == TABLET]
    assert tablet["touches_today"]["available"] is False
    monkeypatch.undo()


@pytest.mark.asyncio
async def test_fourteen_days_per_table_that_counted_or_has_a_device(
    db, client, make_worker, auth_cookie, monkeypatch
):
    by_tablet = await a_table(db, "tt_1", "Збирання 1")
    await a_table(db, "tt_9", "Без пристрою")
    await a_table(db, "tt_5", "Зварювання 5")
    db.add(
        StationTablet(
            device_id=TABLET,
            workplace_id=by_tablet.id,
            first_seen_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
        )
    )
    await db.flush()
    today = date(2026, 10, 19)
    fixed_day(monkeypatch, today)
    await station_touches.add_touches("tt_1", 11)
    await station_touches.add_phone_open(1, "tt_1")
    fixed_day(monkeypatch, date(2026, 10, 18))
    await station_touches.add_touches("tt_1", 4)
    # A headless table: no device stands at it now, only phones opened it.
    await station_touches.add_phone_open(1, "tt_5")
    await station_touches.add_phone_open(2, "tt_5")
    fixed_day(monkeypatch, today)

    resp = await client.get(
        TOUCHES, params={"days": 14}, headers=await keeper(make_worker, auth_cookie, "7703")
    )
    assert resp.status_code == 200, resp.text
    rows = resp.json()["data"]
    assert [row["code"] for row in rows] == ["tt_1", "tt_5"], (
        "a table that counted is a column with or without a device; a silent one is not"
    )
    row, headless = rows
    assert row["label"] == "Збирання 1"
    assert headless["days"][1] == {"day": "2026-10-18", "touches": 0, "phone_opens": 2}
    assert len(row["days"]) == 14
    assert row["days"][0] == {"day": "2026-10-19", "touches": 11, "phone_opens": 1}
    assert row["days"][1] == {"day": "2026-10-18", "touches": 4, "phone_opens": 0}
    assert row["days"][13]["day"] == "2026-10-06"
    monkeypatch.undo()


@pytest.mark.asyncio
async def test_the_fourteen_days_are_the_device_keepers_alone(
    db, client, make_worker, auth_cookie, monkeypatch
):
    clerk = await make_worker(role="sub_admin", tg_chat_id="7704")
    assert (await client.get(TOUCHES, headers=auth_cookie(clerk))).status_code == 403
    headers = await keeper(make_worker, auth_cookie, "7705")
    assert (await client.get(TOUCHES, params={"days": 0}, headers=headers)).status_code == 422
    assert (await client.get(TOUCHES, params={"days": 36}, headers=headers)).status_code == 422

    async def down(*args, **kwargs):
        raise ConnectionError("redis is down")

    table = await a_table(db, "tt_1", "Збирання 1")
    db.add(
        StationTablet(
            device_id=TABLET,
            workplace_id=table.id,
            first_seen_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
        )
    )
    await db.flush()
    monkeypatch.setattr(redis_client, "mget", down)
    resp = await client.get(TOUCHES, headers=headers)
    assert resp.status_code == 409
    assert resp.json()["detail"] == station_touches.UNAVAILABLE
    monkeypatch.undo()
