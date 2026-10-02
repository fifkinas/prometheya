"""What `/health` promises, and the failure it was written for.

On 24.08.2026 the plant looked at «Перевіряємо сесію» all morning. Every
container was healthy, `GET /` answered {"status": "online"} the whole time,
and the server had simply moved off the address the router forwarded to. The
old health check could not have told anybody: it touches nothing.

So these tests care about two things a liveness ping cannot do — noticing that
a dependency is DOWN, and noticing that one is HANGING, which is the failure
the morning actually was.
"""

import asyncio
import contextlib

import pytest
import pytest_asyncio
from apscheduler.schedulers.base import STATE_RUNNING

from core.redis_client import redis_client
from services import health_service
from services.scheduler_service import scheduler

pytestmark = pytest.mark.db


@pytest_asyncio.fixture(autouse=True)
async def live_redis_connection():
    """
    The same medicine as `kiosk_budget` in test_network_policy.py: the redis
    client is module-level and pools connections bound to whichever event loop
    reached it first, so a later test finds a connection belonging to a loop
    that has since closed. Here that would report Redis down for a reason that
    exists only in the test suite. Best-effort, because dropping such a
    connection raises from inside the very loop being cleaned up.
    """
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


@pytest.fixture
def scheduler_running(monkeypatch):
    """
    ASGITransport does not run the lifespan, so nothing has started the
    scheduler and every `/health` here would fail on it for the wrong reason.
    `running` is a read-only property over `state`, so `state` is what moves.
    """
    monkeypatch.setattr(scheduler, "state", STATE_RUNNING)


async def test_the_liveness_ping_still_answers_without_touching_anything(client):
    resp = await client.get("/")

    assert resp.status_code == 200
    assert resp.json() == {"status": "online"}


async def test_everything_up_is_a_plain_200(client, scheduler_running):
    resp = await client.get("/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["routes"] > 200, "the deploy refuses a build with fewer than 20 routes"
    assert body == {
        "status": "ok",
        "checks": {"database": "ok", "redis": "ok", "scheduler": "ok"},
        "routes": body["routes"],
    }


async def test_a_refused_database_is_503_and_says_which_one(client, scheduler_running, monkeypatch):
    async def refused() -> bool:
        raise OSError("connection refused")

    monkeypatch.setattr(health_service, "_database_answers", refused)

    resp = await client.get("/health")

    assert resp.status_code == 503
    assert resp.json()["checks"] == {"database": "fail", "redis": "ok", "scheduler": "ok"}


async def test_a_refused_redis_is_503(client, scheduler_running, monkeypatch):
    """
    Redis holds the login sessions. The rate limiter fails open on purpose so
    the plant keeps working, and that made Redis look optional — it is not:
    without it no QR pairs and nobody signs in.
    """

    async def refused() -> bool:
        raise OSError("connection refused")

    monkeypatch.setattr(health_service, "_redis_answers", refused)

    resp = await client.get("/health")

    assert resp.status_code == 503
    assert resp.json()["checks"]["redis"] == "fail"


async def test_a_backend_that_came_up_without_its_scheduler_is_not_healthy(client):
    """
    This one looks perfect from outside and silently never runs the 17:40
    export. No `scheduler_running` fixture here — that is the whole test.
    """
    resp = await client.get("/health")

    assert resp.status_code == 503
    assert resp.json()["checks"]["scheduler"] == "fail"


async def test_a_dependency_that_hangs_is_reported_rather_than_waited_for(
    client, scheduler_running, monkeypatch
):
    """
    The 24.08 failure mode, and the reason each probe carries its own deadline.
    A check that hangs with its dependency is not a check — it is a second
    spinner. The budget is shortened here so the suite does not pay for it.
    """
    monkeypatch.setattr(health_service, "HEALTH_PROBE_TIMEOUT_S", 0.05)

    async def never_answers() -> bool:
        await asyncio.sleep(30)
        return True

    monkeypatch.setattr(health_service, "_database_answers", never_answers)

    resp = await asyncio.wait_for(client.get("/health"), timeout=5)

    assert resp.status_code == 503
    assert resp.json()["checks"]["database"] == "fail"


async def test_the_body_never_says_why(client, scheduler_running, monkeypatch):
    """
    `/health` is reachable from the internet once TLS is on. A driver's error
    text describes the inside of the machine to a stranger — «postgresql://
    admin@db:5432» included. The reason belongs in the log, not in the answer.
    """

    async def refused() -> bool:
        raise OSError("could not connect to server at db:5432, user admin")

    monkeypatch.setattr(health_service, "_database_answers", refused)

    resp = await client.get("/health")

    assert "5432" not in resp.text
    assert "admin" not in resp.text
    assert "db" not in resp.json()["checks"]["database"]
