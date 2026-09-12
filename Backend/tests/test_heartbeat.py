"""The pulse out of the plant, and the alarm for the failures that are quiet.

A dead man's switch is only worth having if a pulse means what it says. The
failure it exists for — 24.08.2026, the server unreachable while every
container reported healthy — is one that nothing inside the factory can
report, so the direction is reversed and silence becomes the alarm.

The second half is finding C-8: the rate limiter fails open when Redis is
gone, on purpose, so the plant keeps working — and the protection against
password guessing switches itself off with nothing but a line in a log file
inside a container to say so.
"""

import contextlib

import httpx
import pytest
import pytest_asyncio

from core import http
from core.redis_client import redis_client
from services import health_service, heartbeat

pytestmark = pytest.mark.db

WATCHDOG_URL = "https://hc.example/ping/abc"

ALL_WELL = {"database": True, "redis": True, "scheduler": True}
REDIS_GONE = {"database": True, "redis": False, "scheduler": True}
DB_GONE = {"database": False, "redis": True, "scheduler": True}


@pytest_asyncio.fixture(autouse=True)
async def live_redis_connection():
    """Same reasoning as in test_health.py: the client pools per event loop."""
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


@pytest.fixture(autouse=True)
def forget_what_was_reported():
    """
    The watch remembers across calls on purpose — that is what stops a message
    a minute. Tests must not inherit each other's memory of it.
    """
    heartbeat._reset_component_watch()
    yield
    heartbeat._reset_component_watch()


class RecordingClient:
    """Stands in for the shared httpx client and remembers what it was asked."""

    def __init__(self, raises: Exception | None = None):
        self.urls: list[str] = []
        self.raises = raises

    async def get(self, url, timeout=None):
        self.urls.append(url)
        if self.raises:
            raise self.raises
        return httpx.Response(200, request=httpx.Request("GET", url))


@pytest.fixture
def watchdog(monkeypatch):
    client = RecordingClient()
    monkeypatch.setattr(http, "get_client", lambda: client)
    return client


@pytest.fixture
def sent(monkeypatch):
    """Every Telegram message this module tries to send."""
    messages: list[str] = []

    async def fake_recipients(code: str) -> set[str]:
        # «К-N17»: the audience is asked for by kind now, and this module sends
        # exactly one. A stub that ignored the argument would hide a caller
        # asking for the wrong kind — and every preference would apply to the
        # wrong message with nothing on screen to say so.
        assert code == "component_down"
        return {"1001"}

    async def fake_notify(chat_ids, text, document=None):
        messages.append(text)

    monkeypatch.setattr(heartbeat, "management_chat_ids", fake_recipients)
    monkeypatch.setattr(heartbeat, "notify_chats", fake_notify)
    return messages


# --- the pulse -------------------------------------------------------------


async def test_nothing_is_pinged_at_all_without_a_url(monkeypatch, watchdog):
    monkeypatch.delenv("HEARTBEAT_URL", raising=False)

    await heartbeat.send_heartbeat(ALL_WELL)

    assert watchdog.urls == []


async def test_a_healthy_backend_pings(monkeypatch, watchdog):
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)

    await heartbeat.send_heartbeat(ALL_WELL)

    assert watchdog.urls == [WATCHDOG_URL]


async def test_a_backend_that_lost_its_database_stays_silent(monkeypatch, watchdog):
    """
    The test this file exists for.

    A pulse sent while the database is unreachable keeps the watchdog quiet
    through exactly the outage it was bought to catch — and it would look fine
    on every screen anyone thought to check.
    """
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)

    await heartbeat.send_heartbeat(DB_GONE)

    assert watchdog.urls == []


async def test_a_flickering_uplink_does_not_raise(monkeypatch):
    """
    The documented exception to invariant 22.

    Re-raising here would reach job_guard, which Telegrams management — every
    minute the plant uplink flickers. The missing ping already tells the
    watchdog everything it needs, so this one is logged and swallowed.
    """
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)
    client = RecordingClient(raises=httpx.ConnectError("network is unreachable"))
    monkeypatch.setattr(http, "get_client", lambda: client)

    await heartbeat.send_heartbeat(ALL_WELL)

    assert client.urls == [WATCHDOG_URL]


# --- the alarm -------------------------------------------------------------


async def test_a_healthy_start_is_not_news(sent):
    await heartbeat.report_component_changes(ALL_WELL)

    assert sent == []


async def test_redis_going_down_is_said_out_loud(sent):
    """C-8. Until now this was a log line inside a container and nothing else."""
    await heartbeat.report_component_changes(ALL_WELL)
    await heartbeat.report_component_changes(REDIS_GONE)

    assert len(sent) == 1
    assert "Redis" in sent[0]
    # Named in terms the owner can act on, not by the component's code name.
    assert "захист від підбору пароля" in sent[0]


async def test_it_does_not_repeat_itself_every_minute(sent):
    """
    The reason this reports transitions and not states. A message a minute is
    a message nobody reads, which would leave the plant where C-8 found it,
    only louder.
    """
    await heartbeat.report_component_changes(ALL_WELL)
    for _ in range(5):
        await heartbeat.report_component_changes(REDIS_GONE)

    assert len(sent) == 1


async def test_coming_back_is_reported_too(sent):
    await heartbeat.report_component_changes(ALL_WELL)
    await heartbeat.report_component_changes(REDIS_GONE)
    await heartbeat.report_component_changes(ALL_WELL)

    assert len(sent) == 2
    assert "відновилося" in sent[1]


async def test_a_second_component_failing_is_a_new_message(sent):
    await heartbeat.report_component_changes(ALL_WELL)
    await heartbeat.report_component_changes(REDIS_GONE)
    await heartbeat.report_component_changes({"database": False, "redis": False, "scheduler": True})

    assert len(sent) == 2
    assert "база даних" in sent[1]


async def test_a_restart_into_a_broken_plant_still_reports(sent):
    """
    No healthy call first: the process has just started and the database is
    already gone. Treating «nothing seen yet» as «nothing was wrong» would
    make a restart erase the alarm.
    """
    await heartbeat.report_component_changes(DB_GONE)

    assert len(sent) == 1
    assert "база даних" in sent[0]


async def test_a_restart_does_not_announce_a_recovery_nobody_heard_about(sent):
    heartbeat._reset_component_watch()

    await heartbeat.report_component_changes(ALL_WELL)

    assert sent == []


# --- the two halves together ----------------------------------------------


async def test_one_look_drives_both_halves(monkeypatch, watchdog, sent):
    """
    `pulse` takes a single snapshot. Two would mean two round trips to Postgres
    and Redis every minute for the same question, and could answer it two
    different ways in one breath.

    The snapshot here is the real one, not a stub: ASGITransport never runs the
    lifespan, so the scheduler genuinely is not running, and both halves must
    act on that — no ping, and one alarm naming the scheduler.
    """
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)
    assert (await health_service.health_snapshot())["scheduler"] is False

    await heartbeat.pulse()

    assert watchdog.urls == []
    assert len(sent) == 1
    assert "планувальник" in sent[0]
