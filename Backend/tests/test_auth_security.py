"""
Negative authentication checks -- one per hole found in Phase 1.

The happy path ("a manager signs in and sees the panel") breaks visibly.
What breaks invisibly is the opposite: a protection quietly stops working and
a stranger starts getting 200 where there should be a 401.
"""

import pytest
import pytest_asyncio
from starlette.requests import Request

from core.security import create_access_token

pytestmark = pytest.mark.db


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """
    Same medicine as test_auth_deny.py: the module-level redis client pools
    connections bound to whichever event loop used them first, and the 2FA
    e2e tests below talk to Redis both directly and through the app. Without
    the disconnect, a later test inherits a connection from an earlier loop
    and dies with «attached to a different loop».
    """
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


# Routes that were once open with no check at all. Each of them allowed either
# rewriting a timesheet (i.e. wages) or finding out, by name, who was on sick
# leave.
PROTECTED_GET_ROUTES = [
    "/api/v1/foreman/shift/1/readonly",
    "/api/v1/foreman/workers",
    "/api/v1/foreman/shift/current",
    "/api/v1/director/action-logs",
    "/api/v1/admin/leaderboard",
]


@pytest.mark.parametrize("route", PROTECTED_GET_ROUTES)
async def test_route_rejects_anonymous(client, route):
    resp = await client.get(route)
    assert resp.status_code == 401, f"{route} віддав {resp.status_code} без cookie"


@pytest.mark.parametrize("route", PROTECTED_GET_ROUTES)
async def test_route_rejects_admin_code_header(client, route):
    """
    The cheapest attack of the lot: payroll numbers are sequential, so the header
    `admin-code: 001` once granted super_admin rights with no password.
    """
    resp = await client.get(route, headers={"admin-code": "001"})
    assert resp.status_code == 401, f"{route} усе ще довіряє заголовку admin-code"


async def test_forged_cookie_is_rejected(client):
    resp = await client.get(
        "/api/v1/foreman/workers",
        headers={"Cookie": "worker_code=not-a-real-token"},
    )
    assert resp.status_code == 401


async def test_token_signed_with_another_key_is_rejected(client, make_worker):
    """A token with the right structure but a foreign signature must not pass."""
    import jwt

    worker = await make_worker(role="super_admin")
    forged = jwt.encode(
        {"sub": worker.unique_code}, "wrong-secret-key-" + "x" * 32, algorithm="HS256"
    )

    resp = await client.get("/api/v1/foreman/workers", headers={"Cookie": f"worker_code={forged}"})
    assert resp.status_code == 401


async def test_expired_token_is_rejected(client, make_worker):
    from datetime import timedelta

    worker = await make_worker(role="super_admin")
    expired = create_access_token({"sub": worker.unique_code}, expires_delta=timedelta(minutes=-5))

    resp = await client.get("/api/v1/foreman/workers", headers={"Cookie": f"worker_code={expired}"})
    assert resp.status_code == 401


async def test_ordinary_worker_cannot_read_management_data(client, make_worker, auth_cookie):
    worker = await make_worker(role="worker")
    resp = await client.get("/api/v1/director/action-logs", headers=auth_cookie(worker))
    assert resp.status_code == 403


async def test_public_leaderboard_leaks_nothing_but_a_name_and_two_counts(client, make_worker):
    """
    `/admin/leaderboard` once returned, anonymously, payroll numbers, every hourly
    rate and the is_hidden flag for the entire staff. That is where the number for
    the admin-code header came from. All that stays public is the leaderboard for
    the shop-floor screen.

    Two counts since 22.08.2026, not one: labels printed and work recorded, side
    by side and each named. Neither says anything about a person that the shop
    cannot already see, which is why the pair is still allowed out here — the
    id used to look the second one up is dropped before the row leaves.
    """
    await make_worker(role="worker", full_name="Публічний Тест", hourly_rate=999)

    resp = await client.get("/api/v1/public/leaderboard")
    assert resp.status_code == 200

    rows = resp.json().get("data", [])
    for row in rows:
        assert set(row) <= {
            "full_name",
            "today_total",
            "today_output",
        }, f"публічний рейтинг віддав зайве: {row}"


async def test_public_quality_carries_figures_and_no_names(client):
    """
    The quality tile hangs on the same wall as the leaderboard and answers to the
    same rule: three numbers about the process, nothing about a person. A scrap
    board with names on it is not a quality system.
    """
    resp = await client.get("/api/v1/public/quality/today")
    assert resp.status_code == 200

    data = resp.json().get("data", {})
    assert set(data) == {"good", "defect", "defect_rate"}


async def test_management_without_telegram_is_locked_out(client, make_worker, auth_cookie):
    """
    The second factor for management is a linked Telegram account. A manager with
    no tg_chat_id must not get through even with a valid token.
    """
    boss = await make_worker(role="super_admin", tg_chat_id=None)
    resp = await client.get("/api/v1/foreman/workers", headers=auth_cookie(boss))
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# The senior role: password + Telegram login with worker rights


async def test_a_senior_may_start_a_password_login(client, make_worker):
    """
    A «старший зварник/паяльщик» signs in with a password from anywhere — the
    whole reason the role exists. The legacy pin_code path is deliberate: it
    is how every real account created before the password flow works.
    """
    senior = await make_worker(role="senior", pin_code="1234")

    resp = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": senior.unique_code, "pin_code": "1234"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "pending"
    assert body["poll_token"]


async def test_a_plain_worker_may_not_start_a_password_login(client, make_worker):
    """The QR scan stays the only path for workers."""
    worker = await make_worker(role="worker", pin_code="1234")

    resp = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": worker.unique_code, "pin_code": "1234"},
    )
    assert resp.status_code == 404, resp.text


async def test_an_unknown_number_and_a_worker_are_indistinguishable(client, make_worker):
    """
    Three different answers before any credential check turned the payroll
    numbers — which are 001, 002, 003… — into a directory of every management
    account: the reconnaissance half of a PIN-guessing attack.
    """
    worker = await make_worker(role="worker", pin_code="1234")

    as_worker = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": worker.unique_code, "pin_code": "1234"},
    )
    as_nobody = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": "NO-SUCH-CODE", "pin_code": "1234"},
    )

    assert as_worker.status_code == as_nobody.status_code
    assert as_worker.json()["detail"] == as_nobody.json()["detail"]


async def test_check_session_accepts_a_senior_and_names_them(client, make_worker, auth_cookie):
    """
    The root page fills its auth store from this answer after a password
    login — role and full_name drive the redirect and the greeting.
    """
    senior = await make_worker(role="senior", full_name="Старший Тест")

    resp = await client.get("/api/v1/foreman/check-session", headers=auth_cookie(senior))
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "success"
    assert body["role"] == "senior"
    assert body["full_name"] == "Старший Тест"


async def test_a_senior_may_open_the_roster_the_promotion_was_for(client, make_worker, auth_cookie):
    """The bundle used to be a login and nothing else.

    «Старший зварник» is a foreman of one trade — marking that trade's
    attendance and closing its shift is the job — and every route behind
    /foreman-dashboard is gated on SUBMIT_REPORTS, which the bundle did not
    hold. So the panel answered 403 to the one screen the promotion existed for
    (owner, 28.08.2026, on rights not following the post).
    """
    senior = await make_worker(role="senior")

    resp = await client.get("/api/v1/foreman/workers", headers=auth_cookie(senior))

    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# Per-person rights: the Control Panel override rides the granted array (D1)


async def test_a_foreman_cannot_reach_the_permissions_route(client, make_worker, auth_cookie):
    """The checkbox needs ASSIGN_ROLES, which a plain foreman never holds."""
    foreman = await make_worker(role="sub_admin")
    target = await make_worker(role="sub_admin")

    resp = await client.put(
        f"/api/v1/admin/worker/{target.id}/permissions",
        json={"permission": "access_control_panel", "enabled": True},
        headers=auth_cookie(foreman),
    )
    assert resp.status_code == 403


async def test_director_grants_the_panel_and_it_is_audited(client, make_worker, auth_cookie, db):
    from sqlalchemy.future import select

    from database.models import AdminActionLog

    director = await make_worker(role="super_admin")
    target = await make_worker(role="sub_admin")

    resp = await client.put(
        f"/api/v1/admin/worker/{target.id}/permissions",
        json={"permission": "access_control_panel", "enabled": True},
        headers=auth_cookie(director),
    )
    assert resp.status_code == 200, resp.text

    await db.refresh(target)
    assert "access_control_panel" in (target.granted_permissions or [])

    logs_res = await db.execute(
        select(AdminActionLog).where(AdminActionLog.action_type == "Доступ")
    )
    logs = logs_res.scalars().all()
    assert any(target.full_name in log.description for log in logs), (
        "видане право не залишило запису в журналі дій"
    )


async def test_own_rights_are_refused_even_at_the_top(client, make_worker, auth_cookie):
    """
    Rank 6 does not open your own card: the road from one compromised
    director session to «everything, forever» has to run through a second
    person, the same rule update_worker_role enforces.
    """
    director = await make_worker(role="super_admin")

    resp = await client.put(
        f"/api/v1/admin/worker/{director.id}/permissions",
        json={"permission": "delete_action_logs", "enabled": True},
        headers=auth_cookie(director),
    )
    assert resp.status_code == 403


async def test_nobody_hands_out_a_right_they_do_not_hold(client, make_worker, auth_cookie):
    """
    HR holds ASSIGN_ROLES but not MANAGE_SYSTEM: the checkbox passes on what
    the granter carries, it does not mint rights out of thin air. Without
    this rule ASSIGN_ROLES alone would be a road to the whole system.
    """
    hr = await make_worker(role="hr")
    target = await make_worker(role="worker")

    resp = await client.put(
        f"/api/v1/admin/worker/{target.id}/permissions",
        json={"permission": "manage_system", "enabled": True},
        headers=auth_cookie(hr),
    )
    assert resp.status_code == 403
    assert "немає у вас" in resp.json()["detail"]


async def test_check_session_carries_a_granted_permission(client, make_worker, auth_cookie):
    foreman = await make_worker(role="sub_admin", granted_permissions=["access_control_panel"])

    resp = await client.get("/api/v1/foreman/check-session", headers=auth_cookie(foreman))
    assert resp.status_code == 200

    body = resp.json()
    assert body["status"] == "success"
    assert "access_control_panel" in body["permissions"]


# ---------------------------------------------------------------------------
# Session revocation: the "ver" claim against workers.token_version


async def test_a_stale_version_cookie_is_rejected(client, db, make_worker, auth_cookie):
    """Bumping token_version kills every cookie minted before the bump."""
    boss = await make_worker(role="super_admin")
    old_cookie = auth_cookie(boss)

    boss.token_version = 1
    await db.flush()

    resp = await client.get("/api/v1/foreman/workers", headers=old_cookie)
    assert resp.status_code == 401, "сесія зі старою версією мала померти"


async def test_a_versionless_legacy_token_is_valid_at_version_zero(
    client, make_worker, auth_cookie
):
    """
    Tokens minted before the "ver" claim existed read as version 0 — exactly
    the backfilled column value. The deploy itself logs nobody out; only a
    deliberate bump does.
    """
    boss = await make_worker(role="super_admin")
    assert (boss.token_version or 0) == 0

    resp = await client.get("/api/v1/foreman/workers", headers=auth_cookie(boss))
    assert resp.status_code == 200


async def test_check_session_reports_a_revoked_session(client, db, make_worker, auth_cookie):
    """
    The frontend re-validates a persisted management role through this
    endpoint — a revoked session must read as invalid, never as the old role.
    """
    boss = await make_worker(role="super_admin")
    old_cookie = auth_cookie(boss)

    boss.token_version = 1
    await db.flush()

    resp = await client.get("/api/v1/foreman/check-session", headers=old_cookie)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "error"
    assert body["detail"] == "Сесія недійсна"


# ---------------------------------------------------------------------------
# Legacy password comparison must answer False, never crash


def test_legacy_plaintext_match_accepts_non_ascii_without_crashing():
    # hmac.compare_digest on `str` accepts ASCII only; a Cyrillic password
    # attempt against a legacy plaintext pin used to raise TypeError and turn
    # a login into a 500 (ledger A-20).
    from core.passwords import legacy_secret_matches

    assert legacy_secret_matches("пароль", "1234") is False
    assert legacy_secret_matches("пароль", "пароль") is True
    assert legacy_secret_matches("1234", "1234") is True
    assert legacy_secret_matches("", "1234") is False


# ---------------------------------------------------------------------------
# Session lifetime by role + the 2FA message must actually reach Telegram


async def _reset_request_auth_budget():
    """
    The auth_request limiter counts per IP in Redis, and Redis is NOT rolled
    back between tests: every request-auth call in the whole suite (and in a
    suite re-run inside the 600 s window) shares one budget of 15. These two
    e2e tests arrive last and got the 429 that belongs to nobody.
    """
    from core.redis_client import redis_client

    async for key in redis_client.scan_iter("rl:auth_request:*"):
        await redis_client.delete(key)


def test_only_plain_workers_get_the_short_session():
    """Both the JWT expiry and the cookie max_age flow from this one helper."""
    from core.security import (
        ACCESS_TOKEN_EXPIRE_MINUTES,
        MANAGEMENT_SESSION_EXPIRE_MINUTES,
        PASSWORD_2FA_ROLES,
        session_expire_minutes,
    )

    assert session_expire_minutes("worker") == ACCESS_TOKEN_EXPIRE_MINUTES
    for role in PASSWORD_2FA_ROLES:
        assert session_expire_minutes(role) == MANAGEMENT_SESSION_EXPIRE_MINUTES
    assert MANAGEMENT_SESSION_EXPIRE_MINUTES > ACCESS_TOKEN_EXPIRE_MINUTES


async def test_a_failed_telegram_send_fails_the_login_loudly(client, make_worker, monkeypatch):
    """
    The confirmation used to go out fire-and-forget: with a dead chat the UI
    said «натисніть кнопку в Telegram» over a message that never arrived, and
    the spinner ran the full five minutes. A refused send must fail the
    request itself, with an instruction the person can act on.
    """
    import services.telegram_service as tg

    async def refuse(*args, **kwargs):
        return False

    monkeypatch.setattr(tg, "send_message", refuse)
    await _reset_request_auth_budget()

    boss = await make_worker(role="super_admin", pin_code="1234")
    resp = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": boss.unique_code, "pin_code": "1234"},
    )
    assert resp.status_code == 502, resp.text
    assert "Telegram" in resp.json()["detail"]


async def test_the_2fa_message_carries_no_url_at_all(monkeypatch):
    """
    The whole login used to hang off FRONTEND_URL being a public address:
    Telegram validates inline-button URLs and answers BUTTON_URL_INVALID for a
    LAN host, so the button was refused and request-auth 502'd. Text fallbacks
    did not save it either — <a href> to a private host is stripped, and the
    auto-linker on a bare IP URL stops at the port, so the visible link opened
    the site root. callback_data is never validated, so the message must not
    contain a URL anywhere.
    """
    import services.telegram_service as tg

    calls: list[tuple[str, dict | None]] = []

    async def record(chat_id, text, *, reply_markup=None, **kwargs):
        calls.append((text, reply_markup))
        return True

    monkeypatch.setattr(tg, "send_message", record)

    assert await tg.send_tg_confirmation("1000001", "tok-secret-1") is True
    assert len(calls) == 1, "one message, no fallback chain"

    text, markup = calls[0]
    assert "http" not in text, "no URL may appear in the message body"
    buttons = [b for row in markup["inline_keyboard"] for b in row]
    assert all("url" not in b for b in buttons), "no URL button may survive"
    assert [b["callback_data"] for b in buttons] == [
        "tg2fa_ok_tok-secret-1",
        "tg2fa_no_tok-secret-1",
    ]


async def test_the_2fa_callback_payload_fits_telegrams_limit(monkeypatch):
    """
    Telegram caps callback_data at 64 bytes and rejects the whole message
    above it. The real token is secrets.token_urlsafe(32) — 43 characters —
    so the prefix budget is 21 and there is no room to grow it casually.
    """
    import secrets

    import services.telegram_service as tg

    sent: list[dict] = []

    async def record(chat_id, text, *, reply_markup=None, **kwargs):
        sent.append(reply_markup)
        return True

    monkeypatch.setattr(tg, "send_message", record)

    await tg.send_tg_confirmation("1000001", secrets.token_urlsafe(32))

    for row in sent[0]["inline_keyboard"]:
        for button in row:
            assert len(button["callback_data"].encode()) <= 64


async def test_a_management_login_issues_the_long_cookie(client, make_worker, monkeypatch):
    """
    End-to-end password + Telegram login: the director was re-logging every
    single morning because the cookie carried the worker lifetime.
    """
    import services.telegram_service as tg
    from core.security import MANAGEMENT_SESSION_EXPIRE_MINUTES

    sent_payloads: list[str] = []

    async def record(chat_id, text, *, reply_markup=None, **kwargs):
        if reply_markup:
            sent_payloads.append(reply_markup["inline_keyboard"][0][0]["callback_data"])
        return True

    monkeypatch.setattr(tg, "send_message", record)
    await _reset_request_auth_budget()

    boss = await make_worker(role="super_admin", pin_code="1234")
    resp = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": boss.unique_code, "pin_code": "1234"},
    )
    assert resp.status_code == 200, resp.text
    poll_token = resp.json()["poll_token"]

    # The confirm token exists only inside the Telegram button's payload.
    confirm_token = sent_payloads[0].split("_", 2)[2]
    confirmed = await client.post(f"/api/v1/foreman/confirm-auth/{confirm_token}")
    assert confirmed.status_code == 200, confirmed.text

    status = await client.post(f"/api/v1/foreman/auth-status/{poll_token}")
    assert status.json()["status"] == "approved"
    assert f"Max-Age={MANAGEMENT_SESSION_EXPIRE_MINUTES * 60}" in status.headers["set-cookie"]


@pytest.mark.parametrize("verb", ["post", "get"])
async def test_the_login_poll_answers_both_verbs_for_one_release(
    client, make_worker, monkeypatch, verb
):
    """M2-19-3: the poll became a POST, and the GET leg is still load-bearing.

    Reaching this URL burns the session and sets a cookie, which is not
    something a GET should do — a prefetcher or a link scanner spends somebody
    else's login. But every wall tablet in the shop is running the bundle it
    was last given and polls with GET every two seconds, and a 405 there is
    neither the 404 that ends the wait nor a network blink: `useForemanLogin`
    would log a warning and spin until a person walked over. So both, for one
    release, and this test is what stops the GET being dropped early by
    somebody tidying up.
    """
    import services.telegram_service as tg
    from core.security import MANAGEMENT_SESSION_EXPIRE_MINUTES

    sent_payloads: list[str] = []

    async def record(chat_id, text, *, reply_markup=None, **kwargs):
        if reply_markup:
            sent_payloads.append(reply_markup["inline_keyboard"][0][0]["callback_data"])
        return True

    monkeypatch.setattr(tg, "send_message", record)
    await _reset_request_auth_budget()

    boss = await make_worker(role="super_admin", pin_code="1234")
    resp = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": boss.unique_code, "pin_code": "1234"},
    )
    assert resp.status_code == 200, resp.text
    poll_token = resp.json()["poll_token"]

    confirm_token = sent_payloads[0].split("_", 2)[2]
    await client.post(f"/api/v1/foreman/confirm-auth/{confirm_token}")

    status = await getattr(client, verb)(f"/api/v1/foreman/auth-status/{poll_token}")

    assert status.status_code == 200, status.text
    assert status.json()["status"] == "approved"
    # Both legs complete the login, cookie and all — a leg that answered 200
    # and set nothing would be worse than a 405, because the screen would say
    # nothing at all.
    assert f"Max-Age={MANAGEMENT_SESSION_EXPIRE_MINUTES * 60}" in status.headers["set-cookie"]


async def test_two_polls_that_land_together_finish_one_login(client, db, make_worker, monkeypatch):
    """One approved login mints one cookie, however many polls arrive at once.

    The phone polls this token every two seconds and never waits for the
    previous answer, so two requests can sit on the same token at the same
    moment. Before the claim became GETDEL the burn was a read and then a
    delete, with an await in between: both polls read "approved", both burnt
    the key, and both went on to open a device row. The owner saw it as one
    sign-in filling two lines on the devices screen, 19.09.2026.

    The barrier is what makes this a test and not a coin toss: it holds both
    callers at the status read until both have it, which is exactly the
    interleaving the event loop produced by itself on a slow phone. Without
    the barrier the two coroutines usually queue up and the second one meets
    an already-burnt key, so the broken code passes.
    """
    import asyncio

    from fastapi import HTTPException

    import services.foreman_service as foreman_service
    import services.telegram_service as tg
    from core.redis_client import redis_client

    sent_payloads: list[str] = []

    async def record(chat_id, text, *, reply_markup=None, **kwargs):
        if reply_markup:
            sent_payloads.append(reply_markup["inline_keyboard"][0][0]["callback_data"])
        return True

    monkeypatch.setattr(tg, "send_message", record)
    await _reset_request_auth_budget()

    boss = await make_worker(role="super_admin", pin_code="1234")
    resp = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": boss.unique_code, "pin_code": "1234"},
    )
    assert resp.status_code == 200, resp.text
    poll_token = resp.json()["poll_token"]

    confirm_token = sent_payloads[0].split("_", 2)[2]
    approved = await client.post(f"/api/v1/foreman/confirm-auth/{confirm_token}")
    assert approved.status_code == 200, approved.text

    # Installed only now: the login and the confirmation read this same key,
    # and they must not spend the barrier before the two polls get there.
    session_key = f"auth_session:{poll_token}"
    real_get = redis_client.get
    both_have_read = asyncio.Event()
    readers = 0

    async def get_holding_both_polls(key, *args, **kwargs):
        nonlocal readers
        value = await real_get(key, *args, **kwargs)
        if key == session_key:
            readers += 1
            if readers >= 2:
                both_have_read.set()
            await asyncio.wait_for(both_have_read.wait(), timeout=5)
        return value

    monkeypatch.setattr(redis_client, "get", get_holding_both_polls)

    # In production each poll is its own HTTP request with its own session
    # (get_db); here the fixture hands one session to both calls, and a session
    # used by two coroutines at once raises before either can finish. That
    # would fail the test for the wrong reason, so the session is serialised.
    # On the repaired code the lock is never contended: the loser is refused
    # at the claim and never reaches the database.
    session_in_use = asyncio.Lock()
    real_execute = db.execute

    async def one_query_at_a_time(*args, **kwargs):
        async with session_in_use:
            return await real_execute(*args, **kwargs)

    monkeypatch.setattr(db, "execute", one_query_at_a_time)

    outcomes = await asyncio.gather(
        foreman_service.check_auth_session_status(poll_token, db),
        foreman_service.check_auth_session_status(poll_token, db),
        return_exceptions=True,
    )

    winners = [o for o in outcomes if isinstance(o, tuple)]
    losers = [o for o in outcomes if isinstance(o, HTTPException)]
    assert len(winners) == 1, f"one login, one cookie: {outcomes}"
    assert winners[0][0] == "approved"
    assert winners[0][1] is not None and winners[0][1].id == boss.id
    assert len(losers) == 1, outcomes
    assert losers[0].status_code == 404

    # And the key is gone, so a third poll ends the wait instead of prolonging it.
    assert await real_get(session_key) is None


# ---------------------------------------------------------------------------
# The QR gate: what a worker is told when they have no code, and when the
# cookie alone is enough. Both reached the owner as the same report — the shop
# could not log in and could not register either (19.08.2026).


async def test_a_phone_with_no_qr_at_all_is_told_where_to_get_one(client):
    """
    An empty session_id is not a stale code — it is a phone opened from its
    home-screen icon, which never carries `?session=`. The old single message
    sent those people looking for a code they had never scanned.
    """
    from api.routers.auth import QR_MISSING_DETAIL

    resp = await client.post(
        "/api/v1/auth/login",
        json={"session_id": "", "contact_info": "0501112233"},
    )

    assert resp.status_code == 401
    assert resp.json()["detail"] == QR_MISSING_DETAIL


async def test_a_stale_qr_still_says_the_code_expired(client):
    from api.routers.auth import QR_REQUIRED_DETAIL

    resp = await client.post(
        "/api/v1/auth/login",
        json={"session_id": "long-gone-session", "contact_info": "0501112233"},
    )

    assert resp.status_code == 401
    assert resp.json()["detail"] == QR_REQUIRED_DETAIL


async def test_there_is_no_self_registration_from_a_phone(client):
    """
    The other half of the loop is not fixed, it is gone.

    Registration was the one caller that spent a QR code without signing anyone
    in, and it was reachable by anyone who scanned the tablet. New hires are
    entered where the payroll number is assigned, behind REGISTER_WORKERS.
    """
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "session_id": "",
            "full_name": "Новий Працівник",
            "email": "new@example.com",
            "phone": "0501112244",
            "role": "solderer",
        },
    )

    assert resp.status_code == 404


async def test_a_live_cookie_alone_identifies_the_worker(client, make_worker, auth_cookie):
    """
    No session_id, no tablet: the phone asks who its cookie belongs to and the
    server answers in full. The route always could — the phone simply never
    asked unless it had a QR in the address, which is why a worker whose 12-hour
    session was still alive was shown a login form they could not get through.
    """
    worker = await make_worker(role="worker", full_name="Живий Кукі")

    resp = await client.get("/api/v1/auth/check", headers=auth_cookie(worker))

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "success"
    assert body["worker_name"] == "Живий Кукі"
    assert body["worker_id"] == worker.unique_code
    # «И-6h»: the card's own id, which the phone compares a table's occupant to.
    assert body["worker_pk"] == worker.id
    assert "permissions" in body


async def test_no_cookie_and_no_qr_is_a_plain_not_authorized(client):
    """Not a 401 and not a 500: the phone must land on an instruction screen."""
    resp = await client.get("/api/v1/auth/check")

    assert resp.status_code == 200
    assert resp.json()["status"] == "not_authorized"


def test_the_auth_check_budget_is_counted_per_qr_session(client):
    """
    The whole plant reaches the internet through one NAT hairpin, so counting
    this route per address made it one counter for every phone in every shop.
    """
    from api.routers.auth import qr_session_subject

    def asked(query: str) -> str:
        return qr_session_subject(
            Request(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/api/v1/auth/check",
                    "headers": [],
                    "query_string": query.encode(),
                    "client": ("203.0.113.9", 4242),
                }
            )
        )

    assert asked("session_id=abc123") == "qr:abc123"
    # A phone opened from its home-screen icon carries no code at all; it falls
    # back to the address, which is what the ceiling is sized for.
    assert asked("") == "203.0.113.9"


async def test_one_phone_running_out_of_tries_does_not_lock_the_plant_out(client):
    """
    /auth/check is also what keeps a scanned code alive, so a 429 here does not
    merely delay somebody — it lets their QR code die. Under an address counter
    the person who tripped the limit was never the person who filled it.
    """
    import uuid

    from core.ratelimit import RateLimit
    from core.redis_client import redis_client

    # The whole suite shares one address, so the bucket arrives partly spent.
    async for key in redis_client.scan_iter("rl:auth_check*"):
        await redis_client.delete(key)

    limit = RateLimit("auth_check", limit=240, window=600).limit
    busy = f"busy-{uuid.uuid4().hex}"
    quiet = f"quiet-{uuid.uuid4().hex}"

    last = None
    for _ in range(limit + 1):
        last = await client.get(f"/api/v1/auth/check?session_id={busy}")
    assert last is not None and last.status_code == 429, "a session does hit its own ceiling"

    other = await client.get(f"/api/v1/auth/check?session_id={quiet}")
    assert other.status_code == 200, "and it is its own — the next phone is untouched"


async def test_the_login_budget_is_counted_per_qr_session_too(client):
    """/auth/login and /auth/identify carry the code in the BODY, so they could
    not reuse `qr_session_subject` and were left counting the whole plant as one
    caller. Thirty logins in ten minutes is an ordinary shift change (audit
    26.08.2026, finding M-5)."""
    from api.routers.auth import body_session_subject

    async def asked(body: bytes) -> str:
        request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/auth/login",
                "headers": [(b"content-type", b"application/json")],
                "query_string": b"",
                "client": ("203.0.113.9", 4242),
            }
        )
        request._body = body
        return await body_session_subject(request)

    assert await asked(b'{"session_id": "abc123", "contact_info": "+380501112233"}') == "qr:abc123"
    # /identify may legitimately arrive with no code — a browser away from the
    # tablet — and that is the shape the address ceiling is sized for.
    assert await asked(b'{"contact": "+380501112233"}') == "203.0.113.9"
    # A body the route itself will reject must not become a 500 from the
    # limiter, which runs first.
    assert await asked(b"not json at all") == "203.0.113.9"
    assert await asked(b'["a", "list"]') == "203.0.113.9"


async def test_one_tablet_running_out_of_login_tries_does_not_lock_the_shift_out(
    client, make_worker
):
    """The same promise as /auth/check, on the route that actually signs people
    in. The tablet mints a fresh session per scan, so at shift change fifty
    workers are fifty counters rather than one."""
    import uuid

    from core.ratelimit import RateLimit
    from core.redis_client import redis_client

    async for key in redis_client.scan_iter("rl:auth_login*"):
        await redis_client.delete(key)

    limit = RateLimit("auth_login", limit=30, window=600).limit
    busy = f"busy-{uuid.uuid4().hex}"
    quiet = f"quiet-{uuid.uuid4().hex}"

    # Every one of these fails on the QR session being unknown — a 4xx that is
    # not 429 is what «the limiter let it through» looks like here.
    last = None
    for _ in range(limit + 1):
        last = await client.post(
            "/api/v1/auth/login", json={"session_id": busy, "contact_info": "+380501112233"}
        )
    assert last is not None and last.status_code == 429, "a session does hit its own ceiling"

    other = await client.post(
        "/api/v1/auth/login", json={"session_id": quiet, "contact_info": "+380501112233"}
    )
    assert other.status_code != 429, "and the next worker to scan is untouched"
