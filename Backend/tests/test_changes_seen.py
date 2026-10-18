"""«Нововведення»: which release notes a person has already read («Р-24»).

The owner, 20.09.2026, item #29: the management should learn about a deploy
from the panel, not from a chat. The entries live in `data/changes.json` («Ю»); the
server keeps one timestamp per account — the newest entry marked read — and
these tests pin the three things that make that timestamp honest: it belongs
to one person, it only moves forward, and it never runs ahead of the clock.
"""

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

# The pre-«Ю» path, kept one release; tests/test_changes.py covers the new one.
SEEN = "/api/v1/auth/changes-seen"
SESSION = "/api/v1/foreman/check-session"


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """The route goes through the rate limiter; see test_ui_settings.py."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def read_stamp(client, headers) -> datetime | None:
    answer = await client.get(SESSION, headers=headers)
    assert answer.status_code == 200, answer.text
    raw = answer.json()["seen_changes_at"]
    return datetime.fromisoformat(raw) if raw else None


async def test_somebody_who_never_pressed_read_sees_every_entry(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="6300001")

    assert await read_stamp(client, auth_cookie(boss)) is None


async def test_read_hides_every_entry_up_to_the_newest_one_shown(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="6300002")
    newest_shown = datetime(2026, 9, 20, 14, 0, tzinfo=UTC)

    saved = await client.put(
        SEEN, json={"up_to": newest_shown.isoformat()}, headers=auth_cookie(boss)
    )

    assert saved.status_code == 200, saved.text
    assert datetime.fromisoformat(saved.json()["seen_changes_at"]) == newest_shown
    assert await read_stamp(client, auth_cookie(boss)) == newest_shown


async def test_an_older_bundle_cannot_bring_back_what_was_read(client, make_worker, auth_cookie):
    """A second device still on yesterday's build sends yesterday's newest entry."""
    boss = await make_worker("super_admin", tg_chat_id="6300003")
    newest = datetime(2026, 9, 20, 14, 0, tzinfo=UTC)
    headers = auth_cookie(boss)

    await client.put(SEEN, json={"up_to": newest.isoformat()}, headers=headers)
    older = await client.put(
        SEEN, json={"up_to": (newest - timedelta(days=4)).isoformat()}, headers=headers
    )

    assert older.status_code == 200, older.text
    assert await read_stamp(client, headers) == newest


async def test_a_stamp_from_the_future_stops_at_the_servers_clock(client, make_worker, auth_cookie):
    """Otherwise a hand-made request could hide entries not yet written."""
    boss = await make_worker("super_admin", tg_chat_id="6300004")
    before = datetime.now(UTC)

    await client.put(
        SEEN, json={"up_to": (before + timedelta(days=365)).isoformat()}, headers=auth_cookie(boss)
    )

    stamp = await read_stamp(client, auth_cookie(boss))
    assert stamp is not None
    assert before <= stamp <= datetime.now(UTC)


async def test_one_persons_read_is_not_everybodys(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="6300005")
    kadry = await make_worker("hr", tg_chat_id="6300006")

    await client.put(
        SEEN,
        json={"up_to": datetime(2026, 9, 24, tzinfo=UTC).isoformat()},
        headers=auth_cookie(boss),
    )

    assert await read_stamp(client, auth_cookie(kadry)) is None


async def test_a_time_without_a_zone_is_refused(client, make_worker, auth_cookie):
    """«21:00» alone is a different moment in Kyiv and on the server's UTC clock."""
    boss = await make_worker("super_admin", tg_chat_id="6300007")

    refused = await client.put(
        SEEN, json={"up_to": "2026-09-24T21:00:00"}, headers=auth_cookie(boss)
    )

    assert refused.status_code == 422, refused.text


async def test_nobody_signed_out_may_mark_anything(client):
    refused = await client.put(SEEN, json={"up_to": "2026-09-24T21:00:00+00:00"})

    assert refused.status_code == 401, refused.text
