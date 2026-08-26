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

import contextlib
import importlib

import pytest
import pytest_asyncio
from sqlalchemy.future import select
from starlette.requests import Request

import core.netpolicy as netpolicy
from core.netpolicy import (
    WORKER_LOGIN_LAN_ONLY_DETAIL,
    WORKERS_LAN_ONLY_DETAIL,
    ip_on_factory_lan,
)
from core.ratelimit import client_ip
from core.security import create_access_token, kiosk_token_is_valid
from database.models import AdminActionLog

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
    director = await make_worker("super_admin")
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
async def test_worker_registration_no_longer_exists_at_all(client):
    """The strongest form of LAN-only: the route is not there from anywhere."""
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
    assert resp.status_code == 404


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
    director = await make_worker("super_admin")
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
# /auth/kiosk-unlock — the second gate, for inside the plant
# ---------------------------------------------------------------------------

KIOSK_PASSWORD = "correct-horse-battery"


@pytest_asyncio.fixture
async def kiosk_budget():
    """
    Redis is not rolled back between tests, and the unlock limiter counts ten
    attempts per address per ten minutes. Six tests share one address here,
    and a suite re-run inside that window shares it too — without this the
    last of them collects a 429 that belongs to nobody.

    The disconnect either side is the same medicine as test_auth_security.py:
    the redis client is module-level and pools connections bound to whichever
    event loop reached it first, so without it a fixture that talks to Redis
    directly inherits a connection from a loop that has since closed. Dropping
    such a connection raises from inside that dead loop, which is exactly what
    this is trying to clean up — hence best-effort. Every connection it did
    reach is marked disconnected and reopened on the live loop.
    """
    from core.redis_client import redis_client

    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    async for key in redis_client.scan_iter("rl:kiosk_unlock:*"):
        await redis_client.delete(key)
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


@pytest.mark.asyncio
async def test_kiosk_unlock_is_refused_from_outside(client, kiosk_budget, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    resp = await client.post(
        "/api/v1/auth/kiosk-unlock", json={"password": KIOSK_PASSWORD}, headers=_wan()
    )
    # The whole point of the cookie is to mark a device standing in the plant,
    # so there is no case where this should answer the internet — not even
    # with the right password.
    assert resp.status_code == 403
    assert resp.json()["detail"] == WORKER_LOGIN_LAN_ONLY_DETAIL


@pytest.mark.asyncio
async def test_a_wrong_kiosk_password_gets_no_cookie(client, kiosk_budget, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    resp = await client.post("/api/v1/auth/kiosk-unlock", json={"password": "guess"})
    assert resp.status_code == 401
    assert "set-cookie" not in resp.headers


@pytest.mark.asyncio
async def test_the_right_kiosk_password_mints_a_kiosk_cookie(client, kiosk_budget, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    resp = await client.post("/api/v1/auth/kiosk-unlock", json={"password": KIOSK_PASSWORD})

    assert resp.status_code == 200
    token = resp.cookies.get("kiosk_token")
    assert token, "the tablet is identified by this cookie and nothing else"
    assert kiosk_token_is_valid(token) is True
    assert "httponly" in resp.headers["set-cookie"].lower()


@pytest.mark.asyncio
async def test_an_unconfigured_password_cannot_be_matched_by_an_empty_one(client, kiosk_budget):
    """
    Fail-open means the WebSocket stops asking, NOT that the endpoint starts
    handing out cookies: with no password configured, `""` must not match `""`.
    """
    resp = await client.post("/api/v1/auth/kiosk-unlock", json={"password": ""})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_a_cyrillic_attempt_is_refused_rather_than_crashing(
    client, kiosk_budget, monkeypatch
):
    """
    One Cyrillic character used to answer 500.

    `secrets.compare_digest` on two `str` accepts ASCII only and raises
    TypeError on anything else, so a wall tablet where somebody typed «пароль»
    got «Внутрішня помилка сервера» instead of being told the password was
    wrong. The same defect was found and fixed in core/passwords.py (A-20);
    this is the kiosk half of it.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    resp = await client.post("/api/v1/auth/kiosk-unlock", json={"password": "пароль"})
    assert resp.status_code == 401
    assert "set-cookie" not in resp.headers


@pytest.mark.asyncio
async def test_a_cyrillic_kiosk_password_can_actually_be_used(client, kiosk_budget, monkeypatch):
    """
    The worse half of the same bug: with a Cyrillic password CONFIGURED, every
    unlock in the plant raised, so no tablet could ever show a QR again — and
    nothing in the deploy would have said why.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "Зміна-2026")
    resp = await client.post("/api/v1/auth/kiosk-unlock", json={"password": "Зміна-2026"})

    assert resp.status_code == 200
    assert kiosk_token_is_valid(resp.cookies.get("kiosk_token")) is True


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


# ---------------------------------------------------------------------------
# How the policy reads its own configuration
# ---------------------------------------------------------------------------


def _reload_with(monkeypatch, cidrs: str | None):
    """
    Re-run core.netpolicy's module body under a different FACTORY_LAN_CIDRS.

    The networks are parsed once, at import, so this is the only way to test
    what the parsing does. reload() mutates the existing module object in
    place, which means every caller that imported these functions by name sees
    the change too — hence the unconditional restore in each test's finally.
    """
    if cidrs is None:
        monkeypatch.delenv("FACTORY_LAN_CIDRS", raising=False)
    else:
        monkeypatch.setenv("FACTORY_LAN_CIDRS", cidrs)
    importlib.reload(netpolicy)


def test_a_public_range_in_the_config_is_dropped_rather_than_obeyed(monkeypatch, caplog):
    """
    `0.0.0.0/0` is a plausible typo and it parses perfectly. Obeyed, it would
    declare the whole internet to be the factory LAN — switching off every
    check in this module at once, silently, while the plant kept working and
    nobody had any reason to look. The entry has to cost itself, not the policy.
    """
    try:
        with caplog.at_level("CRITICAL"):
            _reload_with(monkeypatch, "192.168.0.0/24,0.0.0.0/0")

        assert netpolicy.ip_on_factory_lan("192.168.0.42") is True
        assert netpolicy.ip_on_factory_lan(WAN_ADDRESS) is False
        assert "0.0.0.0/0" in caplog.text
    finally:
        monkeypatch.undo()
        importlib.reload(netpolicy)


def test_a_single_public_host_is_kept_because_the_hairpin_needs_it(monkeypatch):
    """
    The plant's own WAN address has to be listable: this router SNATs
    hairpinned traffic, so a phone standing in the plant and dialling
    svarog.net.ua arrives bearing it. Nothing else can arrive bearing it —
    an outside client comes with its own address — so one host is safe where
    a range is not.
    """
    gateway = "95.46.73.84"
    try:
        _reload_with(monkeypatch, f"192.168.0.0/24,{gateway}/32")

        assert netpolicy.ip_on_factory_lan(gateway) is True
        assert netpolicy.ip_on_factory_lan("192.168.0.42") is True
        # The neighbouring address is a different subscriber entirely.
        assert netpolicy.ip_on_factory_lan("95.46.73.85") is False
    finally:
        monkeypatch.undo()
        importlib.reload(netpolicy)


def test_a_public_range_wider_than_one_host_is_still_refused(monkeypatch):
    """The exception above is one address, not "public addresses are fine"."""
    try:
        _reload_with(monkeypatch, "192.168.0.0/24,95.46.0.0/16")

        assert netpolicy.ip_on_factory_lan("95.46.73.84") is False
        assert netpolicy.ip_on_factory_lan("192.168.0.42") is True
    finally:
        monkeypatch.undo()
        importlib.reload(netpolicy)


def test_a_config_with_nothing_usable_left_falls_back_to_the_plant(monkeypatch):
    """
    Not fail-closed, deliberately: "nobody is on the LAN" locks every worker
    out of the QR login and stops the shop floor. The default list is the
    plant's real address plan, so falling back to it keeps people working.
    """
    try:
        _reload_with(monkeypatch, "0.0.0.0/0")

        assert netpolicy.ip_on_factory_lan("192.168.0.42") is True
        assert netpolicy.ip_on_factory_lan(WAN_ADDRESS) is False
    finally:
        monkeypatch.undo()
        importlib.reload(netpolicy)


@pytest.mark.asyncio
async def test_changing_the_kiosk_password_stops_the_tablets_that_had_the_old_one(
    client, kiosk_budget, monkeypatch
):
    """
    C-5. These cookies last a year, and until now they carried nothing that
    said which password had bought them — so a device unlocked in January went
    on showing QR codes in December on a password changed in between, and a
    password that had leaked could not be taken back. Changing it revoked
    nothing at all; the only real remedy was rotating the JWT secret, which
    signs out the whole plant, workers included.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    resp = await client.post("/api/v1/auth/kiosk-unlock", json={"password": KIOSK_PASSWORD})
    token = resp.cookies.get("kiosk_token")
    assert kiosk_token_is_valid(token) is True

    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "Новий-пароль-2026")

    assert kiosk_token_is_valid(token) is False


@pytest.mark.asyncio
async def test_a_tablet_keeps_working_while_the_password_stands(client, kiosk_budget, monkeypatch):
    """
    The other side of it, and the one that matters daily: nothing about an
    ordinary day may ask the shop floor for the password again.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    resp = await client.post("/api/v1/auth/kiosk-unlock", json={"password": KIOSK_PASSWORD})
    token = resp.cookies.get("kiosk_token")

    for _ in range(3):
        assert kiosk_token_is_valid(token) is True


@pytest.mark.asyncio
async def test_a_token_minted_before_this_existed_is_no_longer_accepted(
    client, kiosk_budget, monkeypatch
):
    """
    Every tablet in the plant is holding one of these right now, and they will
    all ask for the password once after this deploys. That is the intended
    price and it is worth writing down: a token with no `kiosk_ver` cannot be
    told apart from one minted against a password nobody remembers.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    legacy = create_access_token({"sub": "kiosk", "typ": "kiosk", "tid": "old-device"})

    assert kiosk_token_is_valid(legacy) is False


@pytest.mark.asyncio
async def test_both_outcomes_reach_the_journal(client, kiosk_budget, monkeypatch, db):
    """
    2.4. One password is shared by every tablet, so «who unlocked a kiosk» has
    no answer beyond an address and a time — and unwritten, a password that has
    been passed around leaves no trace whatsoever. The failures are the more
    interesting half: a run of them from one address is somebody guessing, and
    the rate limiter alone only slows that down quietly.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)

    await client.post("/api/v1/auth/kiosk-unlock", json={"password": "не той"})
    await client.post("/api/v1/auth/kiosk-unlock", json={"password": KIOSK_PASSWORD})

    rows = (
        (
            await db.execute(
                select(AdminActionLog)
                .where(AdminActionLog.action_type == "Планшет")
                .order_by(AdminActionLog.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 2
    assert "Невдала спроба" in rows[0].description
    assert "розблоковано" in rows[1].description
    # The address is the only «who» a shared password can have.
    assert all(r.admin_name.startswith("Планшет ") for r in rows)
