"""
Negative authentication checks -- one per hole found in Phase 1.

The happy path ("a manager signs in and sees the panel") breaks visibly.
What breaks invisibly is the opposite: a protection quietly stops working and
a stranger starts getting 200 where there should be a 401.
"""

import pytest

from core.security import create_access_token

pytestmark = pytest.mark.db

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


async def test_public_leaderboard_leaks_nothing_but_a_name_and_a_count(client, make_worker):
    """
    `/admin/leaderboard` once returned, anonymously, payroll numbers, every hourly
    rate and the is_hidden flag for the entire staff. That is where the number for
    the admin-code header came from. All that stays public is the leaderboard for
    the shop-floor screen.
    """
    await make_worker(role="worker", full_name="Публічний Тест", hourly_rate=999)

    resp = await client.get("/api/v1/public/leaderboard")
    assert resp.status_code == 200

    rows = resp.json().get("data", [])
    for row in rows:
        assert set(row) <= {"full_name", "today_total"}, f"публічний рейтинг віддав зайве: {row}"


async def test_management_without_telegram_is_locked_out(client, make_worker, auth_cookie):
    """
    The second factor for management is a linked Telegram account. A manager with
    no tg_chat_id must not get through even with a valid token.
    """
    boss = await make_worker(role="super_admin", tg_chat_id=None)
    resp = await client.get("/api/v1/foreman/workers", headers=auth_cookie(boss))
    assert resp.status_code == 403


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
