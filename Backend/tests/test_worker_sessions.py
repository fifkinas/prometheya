"""The devices a person is signed in on, and signing one of them out.

The promise this file exists to hold: **the deploy signs nobody out**. Every
cookie the plant held when `a9f4d21e6b70` shipped was minted without a `sid`
claim, and there is no row here for any of them. Half the suite already proves
that by accident -- `auth_cookie` mints exactly such a cookie -- but accident
is not a guarantee, so it is stated outright below.

Everything else follows from one rule: a row is never deleted to end a session.
`revoked_at` is stamped instead, because «вийшов о 14:20» beside a device is
what somebody asking about a strange login actually needs to read.
"""

import contextlib
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from starlette.requests import Request

from core.security import create_session_token, session_expire_minutes
from core.sessions import (
    MAX_LIVE_SESSIONS,
    SEEN_THROTTLE,
    UNKNOWN_DEVICE,
    _now,
    device_label_from,
    list_for_worker,
    open_session,
    prune_expired,
)
from database.models import Worker, WorkerSession

# `asyncio_mode = auto` already runs the coroutines here; marking them again
# only makes pytest warn about the three plain functions further down.
pytestmark = pytest.mark.db


CHROME_ANDROID = (
    "Mozilla/5.0 (Linux; Android 13; SM-A536B) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Mobile Safari/537.36"
)
EDGE_WINDOWS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0"
)


def fake_request(user_agent: str | None = None, ip: str = "192.168.0.55") -> Request:
    """A real Request, built from a scope rather than mocked.

    `open_session` reads the User-Agent header and goes through `client_ip`,
    which knows about the proxy in front. A hand-rolled stub would have to
    imitate both and would stop imitating them the day either changes.
    """
    headers = [(b"user-agent", user_agent.encode())] if user_agent else []
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/",
            "raw_path": b"/",
            "query_string": b"",
            "root_path": "",
            "headers": headers,
            "client": (ip, 51234),
            "server": ("testserver", 80),
        }
    )


def cookie_for(worker: Worker, session_id: str | None) -> dict:
    """The header a browser would send after logging in on that device."""
    minutes = session_expire_minutes(worker.system_role)
    token = create_session_token(worker, timedelta(minutes=minutes), session_id=session_id)
    return {"Cookie": f"worker_code={token}"}


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """The same medicine as test_ws_manager.py and test_role_changes.py.

    The module-level redis client pools connections bound to whichever event
    loop used them first, and every test gets its own loop. The routes here go
    through the rate limiter, so this file dirties the pool -- and the next
    file alphabetically opens with a `disconnect()` that then raises «Event
    loop is closed» before its first test has run.

    Best-effort in both directions, exactly as `kiosk_budget` in
    test_network_policy.py explains: dropping a connection that belongs to a
    loop which has since closed raises from inside that dead loop, which is the
    very mess this is here to clear. Suppressing it is not hiding a failure —
    every connection reached is still marked disconnected and reopened on the
    live loop. It went unnoticed until the file alphabetically before this one
    grew tests of its own that talk to Redis; the raise was always one
    neighbour away.
    """
    from core.redis_client import redis_client

    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


@pytest_asyncio.fixture
def sign_in(db):
    """Open a device for somebody and hand back its id and its cookie."""

    async def _sign_in(worker: Worker, user_agent: str | None = CHROME_ANDROID, **kwargs):
        minutes = session_expire_minutes(worker.system_role)
        jti = await open_session(
            db, worker, fake_request(user_agent, **kwargs), timedelta(minutes=minutes)
        )
        await db.flush()
        return jti, cookie_for(worker, jti)

    return _sign_in


async def row_for(db, jti: str) -> WorkerSession:
    return (await db.execute(select(WorkerSession).where(WorkerSession.jti == jti))).scalar_one()


# ---------------------------------------------------------------------------
# The label -- the only part of a row a person actually reads
# ---------------------------------------------------------------------------


def test_a_phone_is_named_in_words_somebody_recognises():
    assert device_label_from(CHROME_ANDROID) == "Chrome на Android"


def test_an_edge_is_not_reported_as_chrome():
    """Every Edge also says "Chrome", and every Chrome on Android also says
    "Mobile Safari". The lists are ordered specific-first for exactly this, and
    a reordering that looks harmless would silently mislabel half the plant."""
    assert device_label_from(EDGE_WINDOWS) == "Edge на Windows"


def test_an_unreadable_agent_admits_it_rather_than_guessing():
    assert device_label_from("curl/8.4.0") == UNKNOWN_DEVICE
    assert device_label_from(None) == UNKNOWN_DEVICE
    assert device_label_from("") == UNKNOWN_DEVICE


# ---------------------------------------------------------------------------
# Writing the row
# ---------------------------------------------------------------------------


async def test_a_login_records_the_device_and_where_it_came_from(db, make_worker, sign_in):
    worker = await make_worker("worker")
    jti, _ = await sign_in(worker)

    row = await row_for(db, jti)
    assert row.worker_id == worker.id
    assert row.device_label == "Chrome на Android"
    assert row.ip_address == "192.168.0.55"
    assert row.user_agent == CHROME_ANDROID
    assert row.revoked_at is None


async def test_a_hostile_user_agent_is_cut_to_fit_the_column(db, make_worker, sign_in):
    """The column is 400 wide and the header is whatever the client sends. An
    oversized one used to be a 500 from the database on the login path -- which
    is a login route made unusable by a string a stranger chooses."""
    jti, _ = await sign_in(await make_worker("worker"), user_agent="X" * 5000)

    row = await row_for(db, jti)
    assert len(row.user_agent) == 400
    assert row.device_label == UNKNOWN_DEVICE


async def test_past_the_cap_the_oldest_device_is_ended_not_the_newest(db, make_worker, sign_in):
    worker = await make_worker("worker")

    opened = [(await sign_in(worker))[0] for _ in range(MAX_LIVE_SESSIONS + 1)]

    live = (
        (
            await db.execute(
                select(WorkerSession.jti).where(
                    WorkerSession.worker_id == worker.id, WorkerSession.revoked_at.is_(None)
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(live) == MAX_LIVE_SESSIONS
    # The one just opened is the one the person is holding: ending it to make
    # room would log them out by logging in.
    assert opened[-1] in live


# ---------------------------------------------------------------------------
# The deploy-day promise
# ---------------------------------------------------------------------------


async def test_a_cookie_from_before_the_device_list_still_signs_you_in(
    client, make_worker, auth_cookie
):
    """`auth_cookie` mints a cookie with no `sid` -- which is precisely every
    cookie in the plant on the morning this shipped. Refusing those would have
    signed the whole shift out at 06:00, which is not a security improvement."""
    worker = await make_worker("worker")

    resp = await client.get(f"/api/v1/stats/{worker.unique_code}", headers=auth_cookie(worker))

    assert resp.status_code == 200


async def test_and_now_puts_itself_on_the_list(client, db, make_worker, auth_cookie):
    """It used to show an empty list, which was honest and useless.

    An empty «Пристрої» is the worst answer a screen can give somebody who
    opened it BECAUSE they suspect a session they did not start -- and the
    person most likely to hold a pre-sessions cookie is whoever has not had to
    sign in since, which is the owner. So the cookie is adopted on first sight
    instead. What that costs and what it must not touch is
    tests/test_legacy_cookie_adoption.py; here it is only the promise that the
    list is no longer blank.
    """
    worker = await make_worker("hr")
    await db.commit()

    resp = await client.get("/api/v1/auth/sessions", headers=auth_cookie(worker))

    assert resp.status_code == 200
    sessions = resp.json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["is_current"] is True


# ---------------------------------------------------------------------------
# Reading the list
# ---------------------------------------------------------------------------


async def test_the_list_marks_the_device_you_are_reading_it_on(client, make_worker, sign_in):
    worker = await make_worker("worker")
    here, headers = await sign_in(worker, CHROME_ANDROID)
    await sign_in(worker, EDGE_WINDOWS)

    listed = (await client.get("/api/v1/auth/sessions", headers=headers)).json()["sessions"]

    assert len(listed) == 2
    # First in the list and flagged: the one line the person must be able to
    # find before they end anything.
    assert listed[0]["is_current"] is True
    assert listed[0]["device"] == "Chrome на Android"
    assert [item["is_current"] for item in listed] == [True, False]
    assert all(item["is_live"] for item in listed)
    del here


async def test_a_device_someone_ended_stays_in_the_list_and_says_why(
    client, db, make_worker, sign_in
):
    worker = await make_worker("worker")
    _, headers = await sign_in(worker)
    gone, _ = await sign_in(worker, EDGE_WINDOWS)

    row = await row_for(db, gone)
    await client.delete(f"/api/v1/auth/sessions/{row.id}", headers=headers)

    listed = (await client.get("/api/v1/auth/sessions", headers=headers)).json()["sessions"]
    ended = next(item for item in listed if item["id"] == row.id)
    assert ended["is_live"] is False
    assert ended["ended_at"] is not None
    assert ended["ended_reason"] == "Ви завершили цей сеанс"


async def test_the_list_is_your_own_and_nobody_elses(client, make_worker, sign_in):
    mine = await make_worker("worker")
    theirs = await make_worker("worker")
    _, headers = await sign_in(mine)
    await sign_in(theirs)

    listed = (await client.get("/api/v1/auth/sessions", headers=headers)).json()["sessions"]

    assert len(listed) == 1


# ---------------------------------------------------------------------------
# Ending one
# ---------------------------------------------------------------------------


async def test_ending_another_device_kills_its_cookie_and_leaves_mine(
    client, db, make_worker, sign_in
):
    """The whole point of the table. `token_version` could already do the
    first half; it could not do the second."""
    worker = await make_worker("worker")
    _, mine = await sign_in(worker)
    other_jti, other = await sign_in(worker, EDGE_WINDOWS)
    other_row = await row_for(db, other_jti)

    ended = await client.delete(f"/api/v1/auth/sessions/{other_row.id}", headers=mine)
    assert ended.status_code == 200
    assert ended.json()["ended_self"] is False

    assert (
        await client.get(f"/api/v1/stats/{worker.unique_code}", headers=other)
    ).status_code == 401
    assert (
        await client.get(f"/api/v1/stats/{worker.unique_code}", headers=mine)
    ).status_code == 200


async def test_ending_the_device_you_are_on_clears_the_cookie_in_the_same_answer(
    client, db, make_worker, sign_in
):
    """The ordinary case on a shared tablet. Without the Set-Cookie the browser
    would spend its next request discovering it had been signed out, and the
    person would read a 401 error screen instead of the login form."""
    worker = await make_worker("worker")
    jti, mine = await sign_in(worker)
    row = await row_for(db, jti)

    resp = await client.delete(f"/api/v1/auth/sessions/{row.id}", headers=mine)

    assert resp.json()["ended_self"] is True
    assert 'worker_code=""' in resp.headers["set-cookie"]
    assert (
        await client.get(f"/api/v1/stats/{worker.unique_code}", headers=mine)
    ).status_code == 401


async def test_you_cannot_end_a_session_that_is_not_yours(client, db, make_worker, sign_in):
    """Scoped in the WHERE, not checked after loading: the id comes off a URL,
    and «не знайдено» is the right answer for somebody else's session and for
    one that never existed alike."""
    mine = await make_worker("worker")
    theirs = await make_worker("worker")
    _, headers = await sign_in(mine)
    victim_jti, victim = await sign_in(theirs)
    victim_row = await row_for(db, victim_jti)

    resp = await client.delete(f"/api/v1/auth/sessions/{victim_row.id}", headers=headers)

    assert resp.status_code == 404
    assert (
        await client.get(f"/api/v1/stats/{theirs.unique_code}", headers=victim)
    ).status_code == 200


# ---------------------------------------------------------------------------
# Ending the others
# ---------------------------------------------------------------------------


async def test_signing_out_everywhere_else_leaves_this_browser_working(
    client, make_worker, sign_in
):
    """Both revocations fire and neither is redundant: the rows make the list
    honest, the `token_version` bump reaches the cookies that predate the list.
    The bump would take this browser down with them, so the answer carries a
    replacement cookie minted at the new version."""
    worker = await make_worker("worker")
    _, mine = await sign_in(worker)
    _, phone = await sign_in(worker, EDGE_WINDOWS)

    resp = await client.delete("/api/v1/auth/sessions", headers=mine)
    assert resp.status_code == 200
    assert resp.json()["ended"] == 1

    replacement = {"Cookie": f"worker_code={resp.cookies['worker_code']}"}
    assert (
        await client.get(f"/api/v1/stats/{worker.unique_code}", headers=replacement)
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/stats/{worker.unique_code}", headers=phone)
    ).status_code == 401
    # And the cookie that was sent WITH the request is dead too -- it carries
    # the old version. That is the bump doing its job, not a bug.
    assert (
        await client.get(f"/api/v1/stats/{worker.unique_code}", headers=mine)
    ).status_code == 401


async def test_signing_out_everywhere_else_reaches_a_cookie_with_no_device_row(
    client, make_worker, sign_in, auth_cookie
):
    """The case the `token_version` bump is there for. A session from before
    the device list is invisible in the list -- so somebody worried about one
    cannot end it by name, and pressing «вийти з усіх інших» has to reach it."""
    worker = await make_worker("worker")
    _, mine = await sign_in(worker)
    legacy = auth_cookie(worker)

    await client.delete("/api/v1/auth/sessions", headers=mine)

    assert (
        await client.get(f"/api/v1/stats/{worker.unique_code}", headers=legacy)
    ).status_code == 401


# ---------------------------------------------------------------------------
# Signing out
# ---------------------------------------------------------------------------


async def test_logout_ends_the_row_behind_the_cookie(client, db, make_worker, sign_in):
    worker = await make_worker("worker")
    jti, headers = await sign_in(worker)

    resp = await client.post("/api/v1/auth/logout", headers=headers)
    assert resp.status_code == 200

    row = await row_for(db, jti)
    assert row.revoked_at is not None
    assert row.revoked_reason == "Ви вийшли з цього пристрою"


async def test_logout_still_works_when_the_cookie_is_already_rubbish(client):
    """Signing out has to work from a broken session -- that is often the very
    reason somebody is pressing it."""
    resp = await client.post("/api/v1/auth/logout", headers={"Cookie": "worker_code=not-a-token"})

    assert resp.status_code == 200
    assert resp.json()["status"] == "success"


# ---------------------------------------------------------------------------
# The three routes that read the cookie without get_current_user
# ---------------------------------------------------------------------------


async def test_auth_check_stops_answering_for_an_ended_device(client, db, make_worker, sign_in):
    """It answers name, payroll number, role and the whole permission list, and
    with a QR code it unlocks the tablet. An ended device must not get that."""
    worker = await make_worker("worker", phone="0501110000")
    jti, headers = await sign_in(worker)

    live = await client.get("/api/v1/auth/check", headers=headers)
    assert live.json()["status"] == "success", live.text

    (await row_for(db, jti)).revoked_at = _now()
    await db.flush()

    dead = await client.get("/api/v1/auth/check", headers=headers)
    assert dead.json()["status"] == "not_authorized"


async def test_check_session_stops_answering_for_an_ended_device(client, db, make_worker, sign_in):
    """The panel treats this answer as proof of a live login, so an ended
    device answering «success» would keep a dashboard on screen."""
    boss = await make_worker("super_admin")
    jti, headers = await sign_in(boss)

    live = await client.get("/api/v1/foreman/check-session", headers=headers)
    assert live.json()["status"] == "success", live.text

    (await row_for(db, jti)).revoked_at = _now()
    await db.flush()

    dead = await client.get("/api/v1/foreman/check-session", headers=headers)
    assert dead.json()["status"] == "error"
    assert dead.json()["detail"] == "Сесія недійсна"


async def test_the_dashboard_socket_refuses_an_ended_device(db, make_worker, sign_in, monkeypatch):
    """Not over a real socket: `_may_watch_dashboard` is the whole decision,
    so a scripted handshake here would be testing the transport instead.

    It opens its own database session, which the test's transaction is
    invisible to -- the same reason test_websocket_endpoint keeps a `_Handle`.
    """
    import api.routers.websocket as websocket_module
    from api.routers.websocket import _may_watch_dashboard

    class Handle:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *exc):
            return False

    class FakeSocket:
        def __init__(self, cookie: str):
            self.cookies = {"worker_code": cookie}

    monkeypatch.setattr(websocket_module, "AsyncSessionLocal", Handle)

    boss = await make_worker("super_admin")
    jti, headers = await sign_in(boss)
    token = headers["Cookie"].split("=", 1)[1]

    assert await _may_watch_dashboard(FakeSocket(token)) is True

    (await row_for(db, jti)).revoked_at = _now()
    await db.flush()

    assert await _may_watch_dashboard(FakeSocket(token)) is False


# ---------------------------------------------------------------------------
# Keeping the row honest
# ---------------------------------------------------------------------------


async def test_last_seen_is_not_rewritten_on_every_single_request(client, db, make_worker, sign_in):
    """The panel polls every few seconds. A write per poll, for a field nobody
    reads more precisely than «сьогодні о 14:20», is a cost with no buyer."""
    worker = await make_worker("worker")
    jti, headers = await sign_in(worker)
    await db.commit()

    for _ in range(3):
        await client.get(f"/api/v1/stats/{worker.unique_code}", headers=headers)

    row = await row_for(db, jti)
    await db.refresh(row)
    first = row.last_seen_at

    # Age the row past the throttle and the very next request does write.
    row.last_seen_at = _now() - SEEN_THROTTLE - timedelta(minutes=1)
    await db.commit()

    await client.get(f"/api/v1/stats/{worker.unique_code}", headers=headers)
    await db.refresh(row)
    assert row.last_seen_at > first


async def test_a_role_change_ends_the_other_devices_but_not_the_one_doing_it(
    client, db, make_worker, sign_in
):
    """The bundle change already bumped `token_version`, so those cookies were
    dead either way. What was missing is the list agreeing: four phones still
    labelled «активний» while every one of them 401s is a list that lies.

    A demotion, because since «Х-4» (08.10.2026) only a move that takes
    something away ends anybody's devices — the next test is the promotion."""
    boss = await make_worker("super_admin")
    victim = await make_worker("senior")
    _, mine = await sign_in(boss)
    _, boss_phone = await sign_in(boss, EDGE_WINDOWS)
    victim_jti, _ = await sign_in(victim)

    resp = await client.put(
        f"/api/v1/admin/worker/{victim.id}/role",
        json={"system_role": "worker"},
        headers=mine,
    )
    assert resp.status_code == 200, resp.text

    assert (await row_for(db, victim_jti)).revoked_at is not None
    # The actor's own devices are untouched: they changed somebody else's role.
    assert (await client.get("/api/v1/auth/sessions", headers=boss_phone)).status_code == 200


async def test_a_promotion_leaves_the_persons_devices_listed_as_they_are(
    client, db, make_worker, sign_in
):
    """«Х-4»: a promotion takes nothing away, so the phone the welder is signed
    in on stays signed in and the list keeps it «активний» — it is the device
    that sets his new password (tests/test_promotion_pending.py)."""
    boss = await make_worker("super_admin")
    person = await make_worker("worker")
    _, mine = await sign_in(boss)
    person_jti, _ = await sign_in(person)

    resp = await client.put(
        f"/api/v1/admin/worker/{person.id}/role",
        json={"system_role": "senior"},
        headers=mine,
    )
    assert resp.status_code == 200, resp.text

    assert (await row_for(db, person_jti)).revoked_at is None


async def test_changing_your_own_role_does_not_end_the_browser_doing_it(
    client, db, make_worker, sign_in, peer_bundle
):
    """The owner moved himself between roles and watched every panel empty out
    (19.08.2026). The cookie is re-minted for that reason -- and re-minting it
    onto a row that was just revoked would put the bug straight back.

    Sideways, to a peer at the same rank: lowering or raising your own role is
    refused outright, so that is the only self change there is to test."""
    boss = await make_worker("super_admin")
    jti, mine = await sign_in(boss)

    resp = await client.put(
        f"/api/v1/admin/worker/{boss.id}/role",
        json={"system_role": peer_bundle},
        headers=mine,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["session_refreshed"] is True

    assert (await row_for(db, jti)).revoked_at is None
    replacement = {"Cookie": f"worker_code={resp.cookies['worker_code']}"}
    assert (await client.get("/api/v1/auth/sessions", headers=replacement)).status_code == 200


# ---------------------------------------------------------------------------
# The nightly pass
# ---------------------------------------------------------------------------


async def test_the_prune_keeps_what_somebody_might_still_ask_about(db, make_worker, sign_in):
    """Thirty days of history, counted from the last time the device was used.

    Four rows, one of which goes. The one that stays and matters most is the
    live session that has not been touched in two months: a long management
    cookie renews on activity, and deleting the row under it would sign
    somebody out of a device they are holding."""
    worker = await make_worker("worker")
    quiet_but_live, _ = await sign_in(worker)
    ended_last_week, _ = await sign_in(worker)
    expired_last_month, _ = await sign_in(worker)
    ended_long_ago, _ = await sign_in(worker)

    (await row_for(db, quiet_but_live)).last_seen_at = _now() - timedelta(days=60)

    recent = await row_for(db, ended_last_week)
    recent.revoked_at = _now() - timedelta(days=7)
    recent.last_seen_at = _now() - timedelta(days=7)

    # Dead for a month and a day, but by its own expiry rather than by anybody
    # pressing «Завершити» — that is the same silence to whoever reads the list.
    borderline = await row_for(db, expired_last_month)
    borderline.expires_at = _now() - timedelta(days=31)
    borderline.last_seen_at = _now() - timedelta(days=29)

    stale = await row_for(db, ended_long_ago)
    stale.revoked_at = _now() - timedelta(days=40)
    stale.last_seen_at = _now() - timedelta(days=31)
    await db.flush()

    removed = await prune_expired(db)

    assert removed == 1
    left = (
        (await db.execute(select(WorkerSession.jti).where(WorkerSession.worker_id == worker.id)))
        .scalars()
        .all()
    )
    assert set(left) == {quiet_but_live, ended_last_week, expired_last_month}


async def test_deleting_a_person_takes_their_sessions_with_them(db, make_worker, sign_in):
    """CASCADE, unlike every other foreign key to `workers` in this schema. A
    session is not a fact about the plant's history the way a shift is -- it is
    a live credential, and a deleted person's credentials have no business
    outliving them."""
    worker = await make_worker("worker")
    await sign_in(worker)

    await db.delete(worker)
    await db.flush()

    remaining = (
        await db.execute(
            select(func.count(WorkerSession.id)).where(WorkerSession.worker_id == worker.id)
        )
    ).scalar_one()
    assert remaining == 0


async def test_the_helper_and_the_route_agree_on_what_is_current(db, make_worker, sign_in):
    """`list_for_worker` is called with the cookie's own `sid`; passing None
    (a session from before the list) must not silently mark some other row as
    the one you are reading on."""
    worker = await make_worker("worker")
    await sign_in(worker)
    await sign_in(worker, EDGE_WINDOWS)

    listed = await list_for_worker(db, worker.id, None)

    assert len(listed) == 2
    assert not any(item["is_current"] for item in listed)
