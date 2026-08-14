"""
The deny side of the management 2FA (F-9 / finding A-35).

«Так» approves a login; «Ні, заблокувати» used to be a purely client-side
error message — the confirm token stayed valid for its whole TTL, so refusing
a login attempt cost the attacker nothing. Denying must burn the token
exactly as confirming does, and the polling tablet must learn it was denied
rather than keep waiting.
"""

import json
import uuid

import pytest
import pytest_asyncio

from core.redis_client import redis_client

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """
    Each test runs in its own event loop, but the module-level redis client
    pools connections bound to whichever loop used them first. Reusing one
    across loops raises «attached to a different loop». (The app's rate
    limiter never noticed: it fails open on any Redis error.) Dropping the
    pool's connections makes every test dial Redis on its own loop.
    """
    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def _seed_pending_login() -> tuple[str, str]:
    """The two Redis keys exactly as process_auth_request writes them."""
    poll_token = f"test-poll-{uuid.uuid4().hex}"
    confirm_token = f"test-confirm-{uuid.uuid4().hex}"
    await redis_client.setex(
        f"auth_session:{poll_token}",
        60,
        json.dumps({"foreman_id": 1, "status": "pending"}),
    )
    await redis_client.setex(f"auth_confirm:{confirm_token}", 60, poll_token)
    return poll_token, confirm_token


async def test_deny_burns_the_confirm_token_for_good(client):
    _, confirm_token = await _seed_pending_login()

    denied = await client.post(f"/api/v1/foreman/deny-auth/{confirm_token}")
    assert denied.status_code == 200
    assert denied.json() == {"status": "denied"}

    # The link the owner just refused must not be able to approve the login
    # afterwards — that gap was the whole finding.
    confirmed = await client.post(f"/api/v1/foreman/confirm-auth/{confirm_token}")
    assert confirmed.status_code == 404


async def test_the_polling_tablet_learns_about_the_denial(client):
    poll_token, confirm_token = await _seed_pending_login()

    await client.post(f"/api/v1/foreman/deny-auth/{confirm_token}")

    status = await client.get(f"/api/v1/foreman/auth-status/{poll_token}")
    assert status.status_code == 200
    assert status.json() == {"status": "denied"}
    # A denial must never come with a session cookie.
    assert "set-cookie" not in status.headers


async def test_deny_with_an_unknown_token_is_404(client):
    response = await client.post(f"/api/v1/foreman/deny-auth/bogus-{uuid.uuid4().hex}")
    assert response.status_code == 404


async def test_a_denied_session_cannot_be_approved_later(client):
    poll_token, confirm_token = await _seed_pending_login()

    await client.post(f"/api/v1/foreman/deny-auth/{confirm_token}")

    # Even if new confirm attempts arrive, the session stays denied: the
    # confirm key is gone, so nothing can flip the status back to approved.
    status = await client.get(f"/api/v1/foreman/auth-status/{poll_token}")
    assert status.json() == {"status": "denied"}
    again = await client.get(f"/api/v1/foreman/auth-status/{poll_token}")
    assert again.json() == {"status": "denied"}
