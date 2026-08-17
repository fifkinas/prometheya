"""
The factory-LAN policy (core/netpolicy.py).

Once svarog.net.ua exposes the backend to the internet, management keeps
working from anywhere (password + Telegram 2FA), but a worker session — whose
only credential is a QR scan — must be usable exclusively from the plant's
own network.

The test client reaches the app from 127.0.0.1, which is both a trusted proxy
and part of the default FACTORY_LAN_CIDRS — so plain requests count as LAN,
and an X-Forwarded-For header simulates a client from the internet exactly
the way nginx would report one.
"""

import pytest
from starlette.requests import Request

from core.netpolicy import (
    WORKER_LOGIN_LAN_ONLY_DETAIL,
    WORKERS_LAN_ONLY_DETAIL,
    ip_on_factory_lan,
)
from core.ratelimit import client_ip

WAN_ADDRESS = "203.0.113.7"


def _wan(headers: dict | None = None) -> dict:
    return {**(headers or {}), "X-Forwarded-For": WAN_ADDRESS}


# ---------------------------------------------------------------------------
# Worker sessions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_worker_on_the_lan_works(client, make_worker, auth_cookie):
    worker = await make_worker("worker")
    resp = await client.get(f"/api/v1/stats/{worker.unique_code}", headers=auth_cookie(worker))
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_a_worker_session_is_refused_from_outside(client, make_worker, auth_cookie):
    worker = await make_worker("worker")
    resp = await client.get(
        f"/api/v1/stats/{worker.unique_code}", headers=_wan(auth_cookie(worker))
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == WORKERS_LAN_ONLY_DETAIL


@pytest.mark.asyncio
async def test_management_works_from_anywhere(client, make_worker, auth_cookie):
    director = await make_worker("director")
    resp = await client.get("/api/v1/admin/leaderboard", headers=_wan(auth_cookie(director)))
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_a_senior_works_from_anywhere(client, make_worker, auth_cookie):
    """
    The one worker-tier exception: a senior holds a password + Telegram login
    (PASSWORD_2FA_ROLES), so unlike a QR-only worker their session is honoured
    off the factory LAN.
    """
    senior = await make_worker("senior", tg_chat_id="1000002")
    resp = await client.get(
        f"/api/v1/stats/{senior.unique_code}", headers=_wan(auth_cookie(senior))
    )
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# The QR login endpoints
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_worker_login_is_lan_only(client):
    # No QR session exists — and the WAN client must not even find that out:
    # the LAN check answers first.
    resp = await client.post(
        "/api/v1/auth/login",
        json={"session_id": "irrelevant", "contact_info": "0501112233"},
        headers=_wan(),
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == WORKER_LOGIN_LAN_ONLY_DETAIL


@pytest.mark.asyncio
async def test_worker_registration_is_lan_only(client):
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "session_id": "irrelevant",
            "full_name": "Тест Мережа",
            "email": "test@example.com",
            "phone": "0501112233",
            "role": "solderer",
        },
        headers=_wan(),
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == WORKER_LOGIN_LAN_ONLY_DETAIL


@pytest.mark.asyncio
async def test_login_from_the_lan_still_checks_the_qr(client):
    # On the LAN the old contract holds: a dead QR session answers 401.
    resp = await client.post(
        "/api/v1/auth/login",
        json={"session_id": "expired-session", "contact_info": "0501112233"},
    )
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# /auth/check — the fourth place the policy has to hold
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_auth_check_confirms_a_worker_on_the_lan(client, make_worker, auth_cookie):
    worker = await make_worker("worker")
    resp = await client.get("/api/v1/auth/check", headers=auth_cookie(worker))
    assert resp.status_code == 200
    assert resp.json()["status"] == "success"


@pytest.mark.asyncio
async def test_auth_check_refuses_a_worker_cookie_from_outside(client, make_worker, auth_cookie):
    """
    The route used to answer any valid worker cookie from anywhere, handing an
    off-site holder the name, payroll number, role and full permission list.
    """
    worker = await make_worker("worker")
    resp = await client.get("/api/v1/auth/check", headers=_wan(auth_cookie(worker)))
    assert resp.status_code == 403
    assert resp.json()["detail"] == WORKERS_LAN_ONLY_DETAIL


@pytest.mark.asyncio
async def test_auth_check_does_not_clear_the_cookie_when_it_refuses(
    client, make_worker, auth_cookie
):
    """
    Refused off-site is not "logged out": the same worker walking back into the
    plant must find the session intact, exactly as get_current_user leaves it.
    """
    worker = await make_worker("worker")
    refused = await client.get("/api/v1/auth/check", headers=_wan(auth_cookie(worker)))
    assert refused.status_code == 403
    assert "set-cookie" not in refused.headers

    back_inside = await client.get("/api/v1/auth/check", headers=auth_cookie(worker))
    assert back_inside.json()["status"] == "success"


@pytest.mark.asyncio
async def test_auth_check_still_answers_management_from_outside(client, make_worker, auth_cookie):
    director = await make_worker("director")
    resp = await client.get("/api/v1/auth/check", headers=_wan(auth_cookie(director)))
    assert resp.status_code == 200
    assert resp.json()["status"] == "success"


@pytest.mark.asyncio
async def test_auth_check_without_a_cookie_is_unaffected_off_site(client):
    """No cookie means no session to protect — the phone still gets the form."""
    resp = await client.get("/api/v1/auth/check", headers=_wan())
    assert resp.status_code == 200
    assert resp.json()["status"] == "not_authorized"


# ---------------------------------------------------------------------------
# Address attribution (the spoofing surface)
# ---------------------------------------------------------------------------


def _fake_request(peer: str, forwarded_for: str | None = None) -> Request:
    headers = []
    if forwarded_for:
        headers.append((b"x-forwarded-for", forwarded_for.encode()))
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "query_string": b"",
            "headers": headers,
            "client": (peer, 12345),
        }
    )


def test_forwarded_header_from_an_untrusted_peer_is_ignored():
    # A direct internet client claiming a LAN address in X-Forwarded-For:
    # only the socket address counts, so the claim changes nothing.
    req = _fake_request(WAN_ADDRESS, forwarded_for="192.168.0.5")
    assert client_ip(req) == WAN_ADDRESS


def test_forwarded_header_from_our_own_proxy_is_honoured():
    # nginx (a trusted proxy) appends the address it saw to the right;
    # anything the client wrote earlier in the list stays ignored.
    req = _fake_request("127.0.0.1", forwarded_for=f"192.168.0.5, {WAN_ADDRESS}")
    assert client_ip(req) == WAN_ADDRESS


def test_factory_lan_membership():
    assert ip_on_factory_lan("192.168.0.42") is True
    assert ip_on_factory_lan("127.0.0.1") is True
    assert ip_on_factory_lan(WAN_ADDRESS) is False
    assert ip_on_factory_lan("not-an-address") is False
