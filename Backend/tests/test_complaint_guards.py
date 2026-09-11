"""
«Поскаржитись на звіт» — who may complain about whose shift.

A complaint is «our marks for this day disagree», and it arrives as a Telegram
message in the named author's private chat, sent over the plant's live bot
token. The route checked none of that: any SUBMIT_REPORTS holder could pass any
integer as `shift_id` and any amount of text, so it was an addressed writing
channel into a manager's DMs with no rate limit in front of it.
"""

import contextlib
from datetime import timedelta

import pytest
import pytest_asyncio

from core.timeutils import today_kyiv

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture(autouse=True)
async def fresh_complaint_budget():
    """
    The limiter counts per IP in Redis, and Redis is NOT rolled back between
    tests — every test here comes from 127.0.0.1, so eight of them share one
    budget of ten and the last ones would get a 429 that belongs to nobody.
    The pool is dropped for the usual reason: its connections bind to whichever
    event loop dialled first, and each test gets a new one.

    Best-effort, as in test_worker_sessions.py: a connection another file left
    belongs to a loop that has closed, and dropping it raises «Event loop is
    closed» from that dead loop — the long-standing error on
    test_a_colleague_from_the_same_day_may_complain was exactly that. Every
    connection reached is still marked disconnected and reopened on the live one.
    """
    from core.redis_client import redis_client

    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    async for key in redis_client.scan_iter("rl:complain:*"):
        await redis_client.delete(key)
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


async def _complain(client, headers, shift_id, text="Розбіжність у годинах"):
    return await client.post(
        f"/api/v1/foreman/shift/{shift_id}/complain",
        headers=headers,
        json={"text": text},
    )


async def test_a_colleague_from_the_same_day_may_complain(client, make_worker, auth_cookie):
    author = await make_worker("sub_admin")
    colleague = await make_worker("sub_admin")

    theirs = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(author))
    # The complainer must own a shift for the date — opening the panel creates it.
    await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(colleague))

    resp = await _complain(client, auth_cookie(colleague), theirs.json()["shift_id"])
    assert resp.status_code == 200, resp.text


async def test_complaining_about_your_own_report_is_refused(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    mine = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))

    resp = await _complain(client, auth_cookie(foreman), mine.json()["shift_id"])
    assert resp.status_code == 400, resp.text


async def test_a_foreman_who_did_not_work_that_day_is_refused(
    db, client, make_worker, auth_cookie, make_shift
):
    """The reconnaissance version of this route: walking the integers to find
    which shift ids exist, each attempt notifying a real manager."""
    author = await make_worker("sub_admin")
    outsider = await make_worker("sub_admin")

    old_shift = await make_shift(author, status="closed", date=today_kyiv() - timedelta(days=9))

    resp = await _complain(client, auth_cookie(outsider), old_shift.id)
    assert resp.status_code == 403, resp.text
    assert "немає зміни за цю дату" in resp.json()["detail"]


async def test_a_supervisor_may_complain_about_any_day(client, make_worker, auth_cookie):
    """The one exemption: supervising the plant's shifts is the job, so the
    supervisor is not required to have worked the date themselves. Anyone at
    SUPERVISOR_RANK or above — «Директор» and «Програміст» at rank 6, and since
    «Ж-1b» (05.09.2026) «Керівник зміни» standing on the threshold itself."""
    author = await make_worker("sub_admin")
    supervisor = await make_worker("super_admin", tg_chat_id="1000004")

    theirs = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(author))

    resp = await _complain(client, auth_cookie(supervisor), theirs.json()["shift_id"])
    assert resp.status_code == 200, resp.text


async def test_an_oversized_complaint_is_refused(client, make_worker, auth_cookie):
    author = await make_worker("sub_admin")
    colleague = await make_worker("sub_admin")

    theirs = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(author))
    await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(colleague))

    resp = await _complain(client, auth_cookie(colleague), theirs.json()["shift_id"], "х" * 1001)
    assert resp.status_code == 422, resp.text


async def test_the_flood_stops_at_the_limit(client, make_worker, auth_cookie):
    """Ten in ten minutes is plenty for a disagreement about a day's marks;
    beyond that it is a writing channel into someone's private chat."""
    author = await make_worker("sub_admin")
    colleague = await make_worker("sub_admin")

    theirs = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(author))
    await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(colleague))
    shift_id = theirs.json()["shift_id"]

    for _ in range(10):
        assert (await _complain(client, auth_cookie(colleague), shift_id)).status_code == 200

    flooded = await _complain(client, auth_cookie(colleague), shift_id)
    assert flooded.status_code == 429, flooded.text


async def test_an_empty_complaint_is_refused(client, make_worker, auth_cookie):
    author = await make_worker("sub_admin")
    colleague = await make_worker("sub_admin")

    theirs = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(author))
    await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(colleague))

    resp = await _complain(client, auth_cookie(colleague), theirs.json()["shift_id"], "")
    assert resp.status_code == 422, resp.text
