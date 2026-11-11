"""A QR code has an absolute life («СК-31», M2-21 F3, CWE-613, plan P-58).

`GET /auth/check` needs no cookie, and every poll used to reset the code's
expiry, so one code opened within its minute could be kept alive from home for
days and then spent on a colleague's phone number. Now every code carries its
`issued_at` and dies at issue + TTL + the claim window whatever was polled:
a table code at 60 + 600 s = 11 min, a kiosk code at 300 + 600 s = 15 min.

Time is moved through `_wall_clock`, never slept; what Redis itself would do is
read back from the key's TTL.
"""

import json
import time
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

import services.ws_manager as wm
from api.routers import auth as auth_router
from core.redis_client import redis_client
from database.models import Workplace, WorkplaceBinding
from services.ws_manager import (
    MAX_SESSIONS_PER_TABLET,
    QR_CLAIM_TTL,
    QR_SESSION_TTL,
    TABLE_QR_REFRESH_MS,
    TABLE_QR_TTL,
    manager,
)

pytestmark = pytest.mark.db

LOGIN = "/api/v1/auth/login"
CHECK = "/api/v1/auth/check"
IDENTIFY = "/api/v1/auth/identify"
WAN = {"X-Forwarded-For": "203.0.113.7"}
SCREEN = "station-sk31"

TABLE_CAP = TABLE_QR_TTL + QR_CLAIM_TTL
KIOSK_CAP = QR_SESSION_TTL + QR_CLAIM_TTL


class BrokenRedis:
    """Redis, unreachable. Every call raises, whatever it is."""

    def __getattr__(self, name):
        def refuse(*args, **kwargs):
            raise ConnectionError("Redis is down")

        return refuse


class Screen:
    """A station socket that swallows every frame it is sent."""

    async def send_json(self, data: dict) -> None:
        return None


class Clock:
    """The store's wall clock, moved by hand."""

    def __init__(self) -> None:
        self.start = time.time()
        self.now = self.start

    def at(self, seconds: float) -> None:
        self.now = self.start + seconds

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch) -> Clock:
    moved = Clock()
    monkeypatch.setattr(manager.sessions, "_wall_clock", moved)
    return moved


@pytest_asyncio.fixture(autouse=True)
async def _clean_screen_index():
    """The screen's two indexes, emptied so one test's claims cannot evict another's."""
    for key in (f"qr:t:{SCREEN}", f"qr:c:{SCREEN}"):
        await redis_client.delete(key)
    yield


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture
def screen(monkeypatch) -> Screen:
    live = Screen()
    monkeypatch.setitem(manager.screen_to_ws, SCREEN, live)
    return live


def kiosk_id() -> str:
    return f"wall-{uuid.uuid4().hex[:10]}"


def phone() -> str:
    return f"+38067{uuid.uuid4().int % 10_000_000:07d}"


async def make_table(db) -> Workplace:
    table = Workplace(
        code=f"t_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(table)
    await db.flush()
    return table


async def table_code(table: Workplace) -> str:
    session_id = f"tq-{uuid.uuid4().hex[:12]}"
    await manager.sessions.assign(session_id, SCREEN, workplace_code=table.code)
    return session_id


async def open_bindings(db, table: Workplace) -> list[WorkplaceBinding]:
    found = await db.execute(
        select(WorkplaceBinding).where(
            WorkplaceBinding.workplace_id == table.id, WorkplaceBinding.released_at.is_(None)
        )
    )
    return list(found.scalars())


# --- the cap, whatever was polled ---


async def test_the_design_numbers_hold():
    assert TABLE_CAP == 660, "a table code dies at 11 min"
    assert KIOSK_CAP == 900, "a kiosk code dies at 15 min"


async def test_a_table_code_polled_every_30_s_dies_at_the_cap(db, clock):
    code = await table_code(await make_table(db))

    last_alive = 0
    for second in range(30, TABLE_CAP + 120, 30):
        clock.at(second)
        if await manager.claim_session(code):
            last_alive = second

    assert last_alive == TABLE_CAP, "alive up to its cap and not one poll beyond it"
    clock.at(TABLE_CAP + 1)
    assert await manager.sessions.get(code) is None
    assert await manager.sessions.claim(code) is None
    assert (await manager.sessions.take(code, "sid-late"))[1] == "gone"
    assert await manager.sessions.consume(code) is None


async def test_a_kiosk_code_polled_every_30_s_dies_at_the_cap(clock):
    code = f"qr-{uuid.uuid4().hex}"
    await manager.sessions.assign(code, kiosk_id())

    last_alive = 0
    for second in range(30, KIOSK_CAP + 120, 30):
        clock.at(second)
        if await manager.sessions.claim(code):
            last_alive = second

    assert last_alive == KIOSK_CAP
    clock.at(KIOSK_CAP + 1)
    assert await manager.sessions.get(code) is None
    assert await manager.sessions.consume(code) is None


async def test_polling_does_not_push_the_redis_expiry_past_the_cap(db, clock):
    """The key itself dies at the cap, not only the checks in front of it."""
    code = await table_code(await make_table(db))
    key = f"qr:s:{code}"

    clock.at(30)
    assert await manager.sessions.claim(code) is not None
    clock.at(TABLE_CAP - 100)
    assert await manager.sessions.claim(code) is not None

    left = await redis_client.ttl(key)
    assert 0 < left <= 100, f"the key may outlive the cap by nothing, it has {left} s"


async def test_a_polled_code_cannot_log_in_past_its_cap(client, db, make_worker, screen, clock):
    """The finding's exploit, end to end: polled from home, then spent on a phone number."""
    victim = phone()
    await make_worker("worker", specialization="welder", phone=victim)
    table = await make_table(db)
    code = await table_code(table)

    for second in range(30, TABLE_CAP + 300, 30):
        clock.at(second)
        await client.get(CHECK, params={"session_id": code}, headers=WAN)

    answer = await client.get(CHECK, params={"session_id": code}, headers=WAN)
    assert answer.json()["qr_valid"] is False

    resp = await client.post(LOGIN, json={"session_id": code, "contact_info": victim}, headers=WAN)
    assert resp.status_code == 401, resp.text
    assert await open_bindings(db, table) == []


async def test_identify_stops_counting_a_dead_code_as_at_the_tablet(client, db, clock, monkeypatch):
    """`at_screen` reads the same `get()`, however long the code was polled."""
    seen: list[bool] = []

    async def spy(contact, db, *, at_screen=False):
        seen.append(at_screen)
        return "unknown", None

    monkeypatch.setattr(auth_router, "identify_contact", spy)
    code = await table_code(await make_table(db))
    body = {"contact": phone(), "session_id": code}

    assert await manager.claim_session(code)
    clock.at(TABLE_CAP - 1)
    assert await manager.claim_session(code)
    assert (await client.post(IDENTIFY, json=body, headers=WAN)).status_code == 200

    clock.at(TABLE_CAP + 1)
    await manager.claim_session(code)
    assert (await client.post(IDENTIFY, json=body, headers=WAN)).status_code == 200

    assert seen == [True, False]


# --- the sliding window stays, inside the cap ---


async def test_a_worker_who_scanned_ten_minutes_ago_still_logs_in(
    client, db, make_worker, screen, clock
):
    """The 19.08 reason: interrupted on the floor, back at the page, the code still works."""
    worker = phone()
    await make_worker("worker", specialization="welder", phone=worker)
    table = await make_table(db)
    code = await table_code(table)

    clock.at(30)
    assert (await client.get(CHECK, params={"session_id": code}, headers=WAN)).status_code == 200
    clock.at(30 + 600)

    resp = await client.post(LOGIN, json={"session_id": code, "contact_info": worker}, headers=WAN)

    assert resp.status_code == 200, resp.text


async def test_the_last_moment_scan_gets_the_whole_claim_window(db, clock):
    """Scanned in the last second of its TTL, a code still has the full window to act."""
    code = await table_code(await make_table(db))

    clock.at(TABLE_QR_TTL)
    assert await manager.sessions.claim(code) is not None

    assert await redis_client.ttl(f"qr:s:{code}") >= QR_CLAIM_TTL - 2
    clock.at(TABLE_QR_TTL + QR_CLAIM_TTL)
    assert await manager.sessions.get(code) is not None


async def test_an_unscanned_code_still_dies_by_its_own_ttl(clock):
    code = f"qr-{uuid.uuid4().hex}"
    await manager.sessions.assign(code, kiosk_id())

    clock.at(QR_SESSION_TTL + 1)

    assert await manager.sessions.get(code) is None, "the cap is for a claimed code"


# --- every code carries its issue time; one that has none is refused ---


async def test_a_kiosk_code_is_stamped_at_issue(clock):
    code = f"qr-{uuid.uuid4().hex}"
    session = await manager.sessions.assign(code, kiosk_id())

    assert session.issued_at == clock.now
    assert json.loads(await redis_client.get(f"qr:s:{code}"))["at"] == clock.now


async def test_a_code_from_before_this_deploy_is_refused(clock):
    """No `at` is a kiosk code drawn before «СК-31»: refused, the tablet draws the next."""
    code = f"qr-{uuid.uuid4().hex}"
    await redis_client.set(
        f"qr:s:{code}", json.dumps({"t": kiosk_id(), "c": True}), ex=QR_CLAIM_TTL
    )

    assert await manager.sessions.get(code) is None
    assert await manager.sessions.claim(code) is None
    assert (await manager.sessions.take(code, "sid-old"))[1] == "gone"
    assert await manager.sessions.consume(code) is None


# --- the owner key expires with the code ---


async def test_the_owner_key_expires_with_the_code(db, clock):
    code = await table_code(await make_table(db))
    clock.at(30)
    assert await manager.sessions.claim(code) is not None
    clock.at(TABLE_CAP - 100)

    _, state, first = await manager.sessions.take(code, "sid-one")

    assert state == "ok" and first
    assert 0 < await redis_client.ttl(f"qr:o:{code}") <= 100


async def test_the_owners_later_touch_does_not_outlive_the_cap(db, clock):
    code = await table_code(await make_table(db))
    clock.at(30)
    await manager.sessions.take(code, "sid-one")
    assert await redis_client.ttl(f"qr:o:{code}") > 100

    clock.at(TABLE_CAP - 50)
    _, state, first = await manager.sessions.take(code, "sid-one")

    assert state == "ok" and not first
    assert 0 < await redis_client.ttl(f"qr:o:{code}") <= 50


# --- a superseded claimed code is gone from Redis ---


async def test_a_superseded_claimed_table_code_is_gone_from_redis(db, clock):
    """Claimed codes leave the redraw's cap, so they carry a cap of their own: more
    than MAX_SESSIONS_PER_TABLET claimed on one screen and the oldest is deleted."""
    table = await make_table(db)
    oldest = await table_code(table)
    await manager.sessions.take(oldest, "sid-oldest")
    assert await redis_client.get(f"qr:o:{oldest}") == "sid-oldest"

    newer = []
    for step in range(1, MAX_SESSIONS_PER_TABLET + 1):
        clock.at(step)
        code = await table_code(table)
        assert await manager.sessions.claim(code) is not None
        newer.append(code)

    assert await redis_client.exists(f"qr:s:{oldest}") == 0, "deleted, not only unindexed"
    assert await redis_client.exists(f"qr:o:{oldest}") == 0
    assert await manager.sessions.get(oldest) is None
    for code in newer:
        assert await manager.sessions.get(code) is not None


async def test_the_redraw_alone_supersedes_nothing(db):
    """A phone busy with its code outlives any number of redraws: only other claims count."""
    table = await make_table(db)
    held = await table_code(table)
    assert await manager.sessions.claim(held) is not None

    for _ in range(MAX_SESSIONS_PER_TABLET * 2):
        await table_code(table)

    assert await manager.sessions.get(held) is not None


async def test_dead_claimed_codes_do_not_count_against_a_live_one(db, clock):
    """An entry past its cap is pruned, so a day's old claims cannot evict a person busy now."""
    table = await make_table(db)
    for step in range(MAX_SESSIONS_PER_TABLET):
        clock.at(step)
        assert await manager.sessions.claim(await table_code(table)) is not None

    clock.at(TABLE_CAP + 10)
    busy = await table_code(table)
    assert await manager.sessions.claim(busy) is not None
    clock.at(TABLE_CAP + 20)
    assert await manager.sessions.claim(await table_code(table)) is not None

    assert await manager.sessions.get(busy) is not None
    assert await redis_client.zcard(f"qr:c:{SCREEN}") == 2


async def test_a_spent_code_leaves_the_claimed_index(db):
    table = await make_table(db)
    code = await table_code(table)
    assert await manager.sessions.claim(code) is not None
    assert await redis_client.zscore(f"qr:c:{SCREEN}", code) is not None

    assert await manager.sessions.consume(code) is not None

    assert await redis_client.zscore(f"qr:c:{SCREEN}", code) is None


# --- the fallback leg holds the same cap ---


async def test_the_memory_leg_holds_the_same_cap(clock, monkeypatch):
    monkeypatch.setattr(wm, "redis_client", BrokenRedis())
    code = f"tq-{uuid.uuid4().hex}"
    await manager.sessions.assign(code, kiosk_id(), workplace_code="t_memory")

    for second in range(30, TABLE_CAP + 1, 30):
        clock.at(second)
        assert await manager.sessions.claim(code) is not None

    clock.at(TABLE_CAP + 1)
    assert await manager.sessions.claim(code) is None
    assert await manager.sessions.get(code) is None
    assert await manager.sessions.consume(code) is None


async def test_the_memory_leg_forgets_an_owner_with_its_code(clock, monkeypatch):
    monkeypatch.setattr(wm, "redis_client", BrokenRedis())
    store = manager.sessions
    code = f"tq-{uuid.uuid4().hex}"
    await store.assign(code, kiosk_id(), workplace_code="t_memory")
    await store.take(code, "sid-one")
    assert store._memory_owners.get(code) == "sid-one"

    expired_at = time.monotonic() - 1
    store._memory[code] = (store._memory[code][0], expired_at)
    assert await store.get(code) is None

    assert code not in store._memory_owners


# --- invariant 25 still holds ---


async def test_invariant_25_the_redraw_stays_under_the_ttl():
    assert TABLE_QR_REFRESH_MS < TABLE_QR_TTL * 1000
    assert QR_SESSION_TTL * 1000 > 90_000, "the wall tablet redraws every 90 s"
    assert TABLE_CAP - TABLE_QR_TTL == QR_CLAIM_TTL
