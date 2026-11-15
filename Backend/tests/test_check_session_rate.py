"""`/foreman/check-session` is counted per device, over a loose address ceiling («СК-46»).

The night smoke of 14.11.2026: the route counted 240 checks per ten minutes per
client ADDRESS, and the plant reaches the server as one address — every phone,
tablet and office screen shared one budget, and the 429 landed on whoever asked
next. The working limit is now the device (`cookie_session_subject`); a request
with no valid cookie stays on the address, where the route refuses it before
any database read; `check_session_ip` bounds the key space underneath.
"""

import contextlib

import pytest
import pytest_asyncio

from api.routers import foreman
from core.ratelimit import RateLimit
from main import app

pytestmark = pytest.mark.db

SESSION = "/api/v1/foreman/check-session"


@pytest_asyncio.fixture
async def check_session_budget():
    """Both buckets fresh before the test and empty after it.

    The whole suite arrives as one address, so the address keys come in partly
    spent; and the cookie-less loops below spend the address bucket to its end,
    which every later cookie-less check in the suite would otherwise inherit.
    The pool disconnects are `hall_save_budget`'s, for the same reason.
    """
    from core.redis_client import redis_client

    async def clear() -> None:
        with contextlib.suppress(RuntimeError):
            await redis_client.connection_pool.disconnect()
        async for key in redis_client.scan_iter("rl:check_session*"):
            await redis_client.delete(key)

    await clear()
    yield
    await clear()
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


def forged(headers: dict) -> dict:
    """The same cookie with its signature replaced — what a forger can send."""
    token = headers["Cookie"].removeprefix("worker_code=")
    head, body, _signature = token.split(".")
    return {"Cookie": f"worker_code={head}.{body}.{'x' * 43}"}


async def test_two_devices_behind_one_address_do_not_spend_each_others_budget(
    client, make_worker, device_cookie, check_session_budget
):
    # One person, two phones: the counter follows the device, not the person.
    welder = await make_worker("worker")
    phone_a = await device_cookie(welder)
    phone_b = await device_cookie(welder)
    limit = foreman.check_session_rate.limit

    for _ in range(limit):
        assert (await client.get(SESSION, headers=phone_a)).status_code == 200
    spent = await client.get(SESSION, headers=phone_a)
    assert spent.status_code == 429, "a device does hit its own ceiling"

    other = await client.get(SESSION, headers=phone_b)
    assert other.status_code == 200, "and it is its own — the next device is untouched"


async def test_a_cookieless_loop_is_bounded_by_the_address(
    client, make_worker, device_cookie, check_session_budget
):
    limit = foreman.check_session_rate.limit

    last = None
    for _ in range(limit):
        last = await client.get(SESSION)
    # The route's own refusal, unchanged, before any database read.
    assert last is not None and last.status_code == 200
    assert last.json() == {"status": "error", "detail": "Немає токена (Cookie)"}

    assert (await client.get(SESSION)).status_code == 429

    # A signed-in device on the same address keeps its own budget.
    welder = await make_worker("worker")
    assert (await client.get(SESSION, headers=await device_cookie(welder))).status_code == 200


async def test_a_forged_cookie_is_counted_by_the_address(
    client, make_worker, device_cookie, check_session_budget
):
    welder = await make_worker("worker")
    real = await device_cookie(welder)
    fake = forged(real)
    limit = foreman.check_session_rate.limit

    last = None
    for _ in range(limit):
        last = await client.get(SESSION, headers=fake)
    assert last is not None and last.status_code == 200
    assert last.json() == {"status": "error", "detail": "Підроблений або недійсний токен"}

    # The forged checks filled the ADDRESS bucket — the one a cookie-less
    # request is counted in — and not the device the forged cookie names.
    assert (await client.get(SESSION)).status_code == 429
    assert (await client.get(SESSION, headers=real)).status_code == 200


async def test_the_address_ceiling_holds_across_many_devices(
    client, make_worker, device_cookie, check_session_budget, monkeypatch
):
    # The override the plant would use, read the way the route's own instance
    # reads it — at construction — rather than sending three thousand requests.
    monkeypatch.setenv("RATE_LIMIT_CHECK_SESSION_IP", "5")
    lowered = RateLimit("check_session_ip", limit=3000, window=600)
    assert lowered.limit == 5
    assert foreman.check_session_ip_rate.limit == 3000

    app.dependency_overrides[foreman.check_session_ip_rate] = lowered
    try:
        welder = await make_worker("worker")
        for _ in range(lowered.limit):
            fresh = await device_cookie(welder)
            assert (await client.get(SESSION, headers=fresh)).status_code == 200
        one_more = await device_cookie(welder)
        assert (await client.get(SESSION, headers=one_more)).status_code == 429
    finally:
        app.dependency_overrides.pop(foreman.check_session_ip_rate, None)
