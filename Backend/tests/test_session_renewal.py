"""
The management session is a week long AND it slides.

Owner decision, 22.08.2026. Thirty days was the number, and while the plant
runs on plain HTTP a copy of that cookie was worth a month. A week alone would
have been paid for by the director: signed out every Monday for a reason
nobody at the plant can see. The two together cost nothing — anybody who opens
the panel during the second half of the week never reaches the limit, and what
actually got shorter is how long a login FORGOTTEN on a tablet keeps working.

So there are two things to hold here, and they are separate tests: the lifetime
a fresh cookie is given, and the rule that decides when an old one is re-minted.
"""

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from core import security
from core.security import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    ALGORITHM,
    MANAGEMENT_SESSION_EXPIRE_MINUTES,
    SECRET_KEY,
    create_access_token,
    session_expire_minutes,
    session_renewal,
)

pytestmark = pytest.mark.asyncio


def _cookie_with(worker, *, minutes_left: float) -> str:
    """A session cookie that has exactly this much life left in it."""
    return create_access_token(
        {"sub": worker.unique_code}, expires_delta=timedelta(minutes=minutes_left)
    )


def _remaining_minutes(token: str) -> float:
    payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    exp = datetime.fromtimestamp(float(payload["exp"]), UTC)
    return (exp - datetime.now(UTC)).total_seconds() / 60


# ---------------------------------------------------------------------------
# The number itself


def test_the_management_session_is_a_week():
    """The owner's decision, pinned so an idle edit cannot walk it back."""
    assert MANAGEMENT_SESSION_EXPIRE_MINUTES == 60 * 24 * 7
    assert MANAGEMENT_SESSION_EXPIRE_MINUTES > ACCESS_TOKEN_EXPIRE_MINUTES


# ---------------------------------------------------------------------------
# The rule


async def test_a_cookie_minted_a_moment_ago_is_left_alone(make_worker):
    """Renewing on every request would put a Set-Cookie on every answer."""
    boss = await make_worker("super_admin")

    fresh = _cookie_with(boss, minutes_left=MANAGEMENT_SESSION_EXPIRE_MINUTES)

    assert session_renewal(boss, fresh) is None


async def test_a_cookie_past_halfway_is_pushed_back_to_a_full_week(make_worker):
    boss = await make_worker("super_admin")

    tired = _cookie_with(boss, minutes_left=MANAGEMENT_SESSION_EXPIRE_MINUTES * 0.4)
    renewed = session_renewal(boss, tired)

    assert renewed is not None
    token, minutes = renewed
    assert minutes == MANAGEMENT_SESSION_EXPIRE_MINUTES
    # The cookie and the token have to agree about when the login dies, so the
    # minutes handed back are the ones baked into the token, not a second guess.
    assert _remaining_minutes(token) == pytest.approx(MANAGEMENT_SESSION_EXPIRE_MINUTES, abs=1)


async def test_a_cookie_from_the_thirty_day_era_is_trimmed_rather_than_honoured(make_worker):
    """
    The fleet already holds month-long cookies. Left alone they would each
    outlive this decision by three weeks; a renewal that only ever extends
    would never touch them, because they are nowhere near halfway.
    """
    boss = await make_worker("super_admin")

    old = _cookie_with(boss, minutes_left=60 * 24 * 30)
    renewed = session_renewal(boss, old)

    assert renewed is not None
    assert _remaining_minutes(renewed[0]) == pytest.approx(MANAGEMENT_SESSION_EXPIRE_MINUTES, abs=1)


async def test_a_plain_workers_session_never_slides(make_worker):
    """
    Twelve hours, then scan the QR again. A worker's only credential is that
    scan, and the tablet they scan at is shared: a session that kept sliding
    forward would end the shift belonging to whoever touched it last.
    """
    worker = await make_worker("worker")

    nearly_gone = _cookie_with(worker, minutes_left=1)

    assert session_expire_minutes("worker") == ACCESS_TOKEN_EXPIRE_MINUTES
    assert session_renewal(worker, nearly_gone) is None


async def test_a_forged_cookie_is_not_renewed(make_worker):
    """Renewal reads the expiry out of the token; a token it cannot read is
    not a session to extend, it is something for verify_token to refuse."""
    boss = await make_worker("super_admin")

    assert session_renewal(boss, "not-a-token") is None


# ---------------------------------------------------------------------------
# End to end: activity is what renews it


async def test_working_in_the_panel_pushes_the_session_back(client, make_worker):
    boss = await make_worker("super_admin")
    tired = _cookie_with(boss, minutes_left=MANAGEMENT_SESSION_EXPIRE_MINUTES * 0.1)

    resp = await client.get("/api/v1/auth/role-notice", headers={"Cookie": f"worker_code={tired}"})

    assert resp.status_code == 200, resp.text
    raw = "; ".join(resp.headers.get_list("set-cookie"))
    assert f"Max-Age={MANAGEMENT_SESSION_EXPIRE_MINUTES * 60}" in raw, raw
    assert "httponly" in raw.lower()


async def test_a_revoked_session_is_not_handed_a_fresh_cookie(client, db, make_worker):
    """
    A role change bumps token_version and every outstanding cookie dies. The
    renewal must not undo that on the way out: it runs after the checks, so a
    demoted director leaves with a 401 and not with a fresh week of the role
    they just lost.
    """
    boss = await make_worker("super_admin")
    boss.token_version = 3
    await db.flush()

    tired = _cookie_with(boss, minutes_left=MANAGEMENT_SESSION_EXPIRE_MINUTES * 0.1)
    resp = await client.get("/api/v1/auth/role-notice", headers={"Cookie": f"worker_code={tired}"})

    assert resp.status_code == 401
    assert "set-cookie" not in resp.headers


# ---------------------------------------------------------------------------
# What the deploy log says about it


def test_a_week_no_longer_earns_the_long_session_warning(monkeypatch):
    """
    The warning fires above LONG_SESSION_WARNING_DAYS, and the default now sits
    exactly on it. A line that fired at the shipped value would be read once
    and then ignored forever, including on the day it means something.
    """
    monkeypatch.setattr(security, "COOKIE_SECURE", False)

    lines = security.session_security_warnings()

    assert len(lines) == 1
    assert "COOKIE_SECURE" in lines[0]
