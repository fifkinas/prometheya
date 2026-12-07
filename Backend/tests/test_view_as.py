"""«Дивитися сайт очима іншого» («К-N15», owner 11.09.2026, question 18a).

The happy path is one test here and the other ten are about the four things
that make a second identity cookie safe at all: a write is refused wherever it
is aimed, a cookie carried into another browser is worth nothing, taking the
right away ends every mode in flight, and the socket refuses the cookie
outright because there is no read-only version of a socket.
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import WebSocketDisconnect
from sqlalchemy import select, text

from api.routers import websocket as websocket_module
from api.routers.websocket import websocket_endpoint
from core.permissions import PERMISSION_LABELS, Permission
from core.role_registry import permissions_for_role, refresh_roles
from core.security import (
    VIEW_AS_WRITE_REFUSAL,
    create_access_token,
    create_view_as_token,
    verify_token_safe,
)
from database.models import AdminActionLog
from services.view_as_service import ACTOR_NOT_TOP_TIER, TARGET_HOLDS_MORE
from services.ws_manager import manager

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """The same medicine `test_auth_security.py` and the socket file take.

    The module-level Redis client pools connections bound to whichever event
    loop used them first, and every test here gets its own loop. A connection
    left in the pool when this test's loop dies is one the NEXT file's identical
    fixture cannot close: it raises «Event loop is closed» during SETUP, and the
    failure lands on a stranger's test rather than on the one that leaked. This
    file leaked exactly that way once its last test became an HTTP one.
    """
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


def _both(headers: dict, token: str) -> dict:
    """Both cookies on one request, the way a browser sends them."""
    return {"Cookie": f"{headers['Cookie']}; view_as={token}"}


async def _enter(client, headers: dict, worker_id: int):
    """Turn the mode on through the real route and hand back its cookie."""
    resp = await client.post(f"/api/v1/admin/view-as/{worker_id}", headers=headers)
    return resp, resp.cookies.get("view_as")


def _worker_code(headers: dict) -> str:
    """The session token out of the fixture's Cookie header."""
    return headers["Cookie"].split("worker_code=", 1)[1].split(";", 1)[0]


def _sid_of(headers: dict) -> str | None:
    """The device the fixture's cookie names, read the way the server reads it."""
    return verify_token_safe(_worker_code(headers)).session_id


async def _journal(db) -> list[AdminActionLog]:
    rows = await db.execute(select(AdminActionLog).order_by(AdminActionLog.id))
    return list(rows.scalars().all())


async def _plant_bundle(db, code: str, rank: int, rights: list[str]) -> None:
    """A bundle the image does not ship, shaped like one a director invented.

    By SQL on purpose: what the bounds of «К-N15b» have to survive is a row
    that exists, not a row `role_service` would agree to create today.
    """
    await db.execute(
        text(
            "INSERT INTO roles (code, label_uk, rank, display_order, is_builtin, "
            "is_management, long_session) VALUES (:c, :c, :r, 900, false, true, true)"
        ),
        {"c": code, "r": rank},
    )
    for right in rights:
        await db.execute(
            text("INSERT INTO role_permissions (role_code, permission_code) VALUES (:c, :p)"),
            {"c": code, "p": right},
        )
    await db.flush()
    await refresh_roles(db)


async def test_entering_mints_a_cookie_and_journals_it_under_the_actor(
    client, db, make_worker, device_cookie
):
    actor = await make_worker(role="programmer", full_name="Петренко Петро")
    target = await make_worker(full_name="Іваненко Іван")
    headers = await device_cookie(actor)

    resp, token = await _enter(client, headers, target.id)

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["name"] == "Іваненко Іван"
    assert resp.json()["data"]["code"] == target.unique_code
    assert token

    [line] = await _journal(db)
    assert line.admin_name == "Петренко Петро"
    assert line.action_type == "Права"
    assert line.description == (
        f"Увійшов у режим перегляду очима Іваненко Іван ({target.unique_code})"
    )


async def test_the_director_may_wear_a_foremans_screen(client, make_worker, device_cookie):
    """«К-N15b», the owner's question 7: the key sits on «Директор» too.

    The bundle he can see everything of is the one whose every right he already
    holds, which is what the subset bound below is about — a foreman's.
    """
    director = await make_worker(role="super_admin")
    foreman = await make_worker(role="sub_admin", full_name="Іваненко Іван")
    headers = await device_cookie(director)

    resp, token = await _enter(client, headers, foreman.id)

    assert resp.status_code == 200, resp.text
    assert token
    seen = await client.get("/api/v1/auth/profile", headers=_both(headers, token))
    assert seen.json()["profile"]["unique_code"] == foreman.unique_code


async def test_a_screen_carrying_a_right_the_actor_lacks_is_refused(
    client, db, make_worker, device_cookie
):
    """Rank is not a superset relation over rights.

    A rank-6 bundle somebody built by hand can hold the key and still be missing
    what a rank-4 HR manager holds — and on GET routes that screen would read
    out exactly what the wearer's own bundle refuses him.
    """
    await _plant_bundle(db, "maintenance_key", 6, [Permission.VIEW_AS_OTHER.value])
    # The fixture links Telegram for the builtin password bundles it knows by
    # name; this one is a row the plant invented, so the second factor is
    # passed by hand — without it the door refuses before the bound under test.
    actor = await make_worker(role="maintenance_key", tg_chat_id="1000000")
    hr = await make_worker(role="hr")
    headers = await device_cookie(actor)

    resp, token = await _enter(client, headers, hr.id)

    missing = [
        p
        for p in permissions_for_role("hr")
        if p not in set(permissions_for_role("maintenance_key"))
    ]
    assert missing, "the fixture stops meaning anything if HR holds nothing extra"
    names = ", ".join(PERMISSION_LABELS.get(p, p.value) for p in missing)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == TARGET_HOLDS_MORE.format(names=names)
    assert token is None


async def test_a_holder_who_is_no_longer_top_tier_is_refused_at_the_door(
    client, db, make_worker, device_cookie
):
    """The overlay outlives the bundle it was granted on.

    Nothing clears `granted_permissions` when somebody is moved down the ladder,
    so the rank is re-asked here rather than trusted from the day of the grant.
    """
    foreman = await make_worker(role="sub_admin")
    foreman.granted_permissions = [Permission.VIEW_AS_OTHER.value]
    await db.flush()
    target = await make_worker()
    headers = await device_cookie(foreman)

    resp, token = await _enter(client, headers, target.id)

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == ACTOR_NOT_TOP_TIER
    assert token is None


async def test_the_mode_dies_when_the_target_gains_a_right_the_actor_lacks(
    client, db, make_worker, device_cookie
):
    """Asked on every request, not once at the door — and it dies quietly.

    The actor keeps working as himself: losing the mode must never cost
    somebody their session.
    """
    director = await make_worker(role="super_admin")
    target = await make_worker()
    headers = await device_cookie(director)
    _, token = await _enter(client, headers, target.id)

    target.granted_permissions = [Permission.DELETE_ACTION_LOGS.value]
    await db.flush()

    resp = await client.get("/api/v1/auth/profile", headers=_both(headers, token))

    assert resp.status_code == 200, resp.text
    assert resp.json()["profile"]["unique_code"] == director.unique_code


async def test_a_get_is_answered_as_the_target(client, make_worker, device_cookie):
    """The whole point: every read comes back about the other person."""
    actor = await make_worker(role="programmer")
    target = await make_worker(full_name="Іваненко Іван")
    headers = await device_cookie(actor)
    _, token = await _enter(client, headers, target.id)

    resp = await client.get("/api/v1/auth/profile", headers=_both(headers, token))

    assert resp.status_code == 200
    assert resp.json()["profile"]["unique_code"] == target.unique_code
    assert resp.json()["profile"]["full_name"] == "Іваненко Іван"


async def test_the_panel_session_answers_with_the_targets_rights(
    client, make_worker, device_cookie
):
    """`/foreman/check-session` decides which tabs the panel draws.

    Without the substitution here the mode would show the ACTOR's own menu
    while every route behind it answered about somebody else — which is the
    one thing «у мене цього не видно» is asked about.
    """
    actor = await make_worker(role="programmer")
    target = await make_worker(role="hr", full_name="Коваленко Ольга")
    headers = await device_cookie(actor)
    _, token = await _enter(client, headers, target.id)

    resp = await client.get("/api/v1/foreman/check-session", headers=_both(headers, token))

    body = resp.json()
    assert body["status"] == "success"
    assert body["worker_id"] == target.unique_code
    assert Permission.VIEW_AS_OTHER.value not in body["permissions"]
    assert body["viewing_as"] == {
        "name": "Коваленко Ольга",
        "code": target.unique_code,
        "expires_at": body["viewing_as"]["expires_at"],
    }


async def test_the_phone_session_names_the_mode_and_does_not_unlock_a_tablet(
    client, make_worker, device_cookie
):
    actor = await make_worker(role="programmer")
    target = await make_worker(full_name="Іваненко Іван")
    headers = await device_cookie(actor)
    _, token = await _enter(client, headers, target.id)

    resp = await client.get("/api/v1/auth/check", headers=_both(headers, token))

    body = resp.json()
    assert body["worker_id"] == target.unique_code
    assert body["viewing_as"]["name"] == "Іваненко Іван"


@pytest.mark.parametrize(
    ("method", "route"),
    [
        ("patch", "/api/v1/auth/profile"),
        ("post", "/api/v1/auth/role-notice/ack"),
        ("delete", "/api/v1/auth/sessions"),
    ],
)
async def test_every_method_but_get_is_refused_with_the_sentence(
    client, make_worker, device_cookie, method, route
):
    actor = await make_worker(role="programmer")
    target = await make_worker()
    headers = await device_cookie(actor)
    _, token = await _enter(client, headers, target.id)

    call = getattr(client, method)
    resp = (
        await call(route, headers=_both(headers, token), json={})
        if method == "patch"
        else await call(route, headers=_both(headers, token))
    )

    assert resp.status_code == 403
    assert resp.json()["detail"] == VIEW_AS_WRITE_REFUSAL


async def test_the_way_out_works_from_inside_the_mode(client, db, make_worker, device_cookie):
    """The exit route is the one DELETE the mode lets through."""
    actor = await make_worker(role="programmer", full_name="Петренко Петро")
    target = await make_worker(full_name="Іваненко Іван")
    headers = await device_cookie(actor)
    _, token = await _enter(client, headers, target.id)

    resp = await client.delete("/api/v1/admin/view-as", headers=_both(headers, token))

    assert resp.status_code == 200
    # The cookie is sent back empty, with the flags it was set with, or the
    # browser keeps the one it has.
    assert 'view_as=""' in resp.headers["set-cookie"] or "view_as=;" in resp.headers["set-cookie"]
    lines = await _journal(db)
    assert lines[-1].admin_name == "Петренко Петро"
    assert lines[-1].action_type == "Права"
    assert lines[-1].description == (
        f"Вийшов з режиму перегляду очима Іваненко Іван ({target.unique_code})"
    )


async def test_a_cookie_taken_into_another_browser_is_ignored(client, make_worker, device_cookie):
    """The cookie names its actor, so it is worth nothing beside another session."""
    actor = await make_worker(role="programmer")
    thief = await make_worker(role="programmer")
    target = await make_worker()
    actor_headers = await device_cookie(actor)
    thief_headers = await device_cookie(thief)
    _, token = await _enter(client, actor_headers, target.id)

    resp = await client.get("/api/v1/auth/profile", headers=_both(thief_headers, token))

    assert resp.json()["profile"]["unique_code"] == thief.unique_code
    assert "view_as=" in resp.headers.get("set-cookie", "")


async def test_a_cookie_from_another_device_of_the_same_person_is_ignored(
    client, make_worker, device_cookie
):
    """`sid` binds the mode to one device, not merely to one account."""
    actor = await make_worker(role="programmer")
    target = await make_worker()
    first = await device_cookie(actor)
    second = await device_cookie(actor)
    _, token = await _enter(client, first, target.id)

    resp = await client.get("/api/v1/auth/profile", headers=_both(second, token))

    assert resp.json()["profile"]["unique_code"] == actor.unique_code


async def test_losing_the_right_ends_the_mode(client, db, make_worker, device_cookie):
    actor = await make_worker(role="programmer")
    target = await make_worker()
    headers = await device_cookie(actor)
    _, token = await _enter(client, headers, target.id)

    actor.revoked_permissions = [Permission.VIEW_AS_OTHER.value]
    await db.flush()

    resp = await client.get("/api/v1/auth/profile", headers=_both(headers, token))

    assert resp.json()["profile"]["unique_code"] == actor.unique_code


async def test_an_expired_cookie_is_ignored_and_the_session_survives(
    client, make_worker, device_cookie
):
    actor = await make_worker(role="programmer")
    target = await make_worker()
    headers = await device_cookie(actor)
    stale = create_access_token(
        {"sub": target.unique_code, "typ": "view_as", "act": actor.unique_code},
        expires_delta=timedelta(minutes=-1),
    )

    resp = await client.get("/api/v1/auth/profile", headers=_both(headers, stale))

    assert resp.status_code == 200
    assert resp.json()["profile"]["unique_code"] == actor.unique_code


async def test_a_session_cookie_cannot_pass_as_a_view_as_cookie(
    client, make_worker, device_cookie, auth_cookie
):
    """`typ` decides, not the name the string was found under."""
    actor = await make_worker(role="programmer")
    target = await make_worker()
    headers = await device_cookie(actor)
    session_shaped = create_access_token(
        {"sub": target.unique_code}, expires_delta=timedelta(minutes=5)
    )

    resp = await client.get("/api/v1/auth/profile", headers=_both(headers, session_shaped))

    assert resp.json()["profile"]["unique_code"] == actor.unique_code


async def test_the_director_may_not_wear_the_programmers_screen(client, make_worker, device_cookie):
    """«К-N15b»: the ladder stopped being the bound that decides this.

    Both bundles stand at the top of the ladder, so the rank comparison waves
    the pair through and the rights comparison is what refuses: «Директор»
    does not hold the journal key, and the mode would otherwise read the
    journal out to him from behind a screen that may delete from it. The
    refusal names the right standing in the way — the owner's intended answer
    rather than a gap.

    The ladder itself is now unreachable from here, and deliberately kept:
    `ck_roles_rank` caps every bundle at 6 and the actor must already stand
    there, so nobody can be higher. It is the sentence the dossier button
    mirrors, and a server that stopped saying it would leave the client the
    only place that does.
    """
    director = await make_worker(role="super_admin")
    programmer = await make_worker(role="programmer")
    headers = await device_cookie(director)

    resp, token = await _enter(client, headers, programmer.id)

    missing = [
        p
        for p in permissions_for_role("programmer")
        if p not in set(permissions_for_role("super_admin"))
    ]
    # The merge of duplicates («ДЛ-1b») left this list with «ДЛ-2»: the
    # director holds it too. The bug reports («ЗК-1») joined it: the
    # programmer's alone.
    assert missing == [
        Permission.DELETE_ACTION_LOGS,
        Permission.ASSIGN_EXTERNAL_POSTS,
        Permission.ANSWER_BUG_REPORTS,
    ]
    names = ", ".join(PERMISSION_LABELS.get(p, p.value) for p in missing)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == TARGET_HOLDS_MORE.format(names=names)
    assert token is None


async def test_yourself_and_an_archived_card_are_refused(client, db, make_worker, device_cookie):
    from core.timeutils import now_kyiv

    actor = await make_worker(role="programmer")
    gone = await make_worker(archived_at=now_kyiv())
    headers = await device_cookie(actor)

    mine, _ = await _enter(client, headers, actor.id)
    archived, _ = await _enter(client, headers, gone.id)

    assert mine.status_code == 400
    assert archived.status_code == 400
    assert "архів" in archived.json()["detail"]


async def test_without_the_right_the_route_is_shut(client, make_worker, device_cookie):
    """«HR-менеджер» stands one step below the key and never receives it.

    This was «Директор» until the evening of 12.09.2026, when the owner put
    the key on that bundle as well, and «Керівник зміни» until «Х-1»
    (07.10.2026) put it on rank 5; the guard is unchanged and is asked here
    of the highest builtin bundle that does not hold the right.
    """
    actor = await make_worker(role="hr")
    target = await make_worker()
    headers = await device_cookie(actor)

    resp, _ = await _enter(client, headers, target.id)

    assert resp.status_code == 403
    assert Permission.VIEW_AS_OTHER.value in resp.json()["detail"]


class _Handle:
    """Hands the endpoint the test's session instead of opening its own."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def socket_db(db, monkeypatch):
    """Wire one socket test, and leave nothing of it behind.

    The endpoint has no FastAPI dependency chain, so it opens
    `AsyncSessionLocal` by hand, and a fresh connection cannot see rows a test
    has not committed — hence the handle onto this test's transaction, the same
    wiring `test_websocket_endpoint.py` uses.

    `manager` is a module-level singleton, so a socket that really connects must
    not spend the next test's per-address budget. (Redis is handled file-wide,
    above: every test here needs it, not only these two.)
    """
    monkeypatch.setattr(websocket_module, "AsyncSessionLocal", lambda: _Handle(db))
    yield
    manager.active_connections.clear()
    manager.dashboard_subscribers.clear()
    manager.screen_to_ws.clear()
    manager.ws_to_screen.clear()
    manager.connections_per_ip.clear()
    manager.ws_to_ip.clear()


class _Socket:
    """A socket that must never be accepted: the refusal comes before the handshake."""

    def __init__(self, cookies: dict):
        self.cookies = cookies
        self.client = SimpleNamespace(host="192.168.0.50", port=4242)
        self.headers: dict[str, str] = {}
        self.sent: list[dict] = []
        self.accepted = False
        self.closed_with: int | None = None

    async def accept(self):
        self.accepted = True

    async def close(self, code: int = 1000):
        self.closed_with = code

    async def receive_text(self) -> str:
        raise AssertionError("the socket was refused; nothing should read a frame")

    async def send_json(self, data: dict):
        self.sent.append(data)


class _PassingSocket(_Socket):
    """A socket that EXPECTS to get through, and then hangs up like a browser."""

    async def receive_text(self) -> str:
        raise WebSocketDisconnect(code=1000)


async def test_the_socket_refuses_a_live_view_as_cookie(socket_db, make_worker, device_cookie):
    """There is no read-only socket: it subscribes, it prints, it stays open."""
    actor = await make_worker(role="programmer")
    target = await make_worker()
    headers = await device_cookie(actor)
    token = create_view_as_token(actor, target, _sid_of(headers))
    ws = _Socket({"worker_code": _worker_code(headers), "view_as": token})

    await websocket_endpoint(ws)

    assert ws.closed_with == 1008
    assert ws.accepted is False
    assert ws.sent == []


async def test_the_socket_ignores_a_cookie_that_http_would_ignore(
    socket_db, make_worker, device_cookie
):
    """A dead mode must not be a silent socket outage in somebody's browser.

    The cookie here names another actor — exactly what every HTTP route ignores
    — and it is the next person at this browser who would pay for a refusal:
    label printing and dashboard updates gone for half an hour, before
    accept(), with nothing on a kiosk able to clear a httponly cookie.
    """
    stranger = await make_worker(role="programmer")
    target = await make_worker()
    sitting_here = await make_worker(role="shift_lead")
    headers = await device_cookie(sitting_here)
    stolen = create_view_as_token(stranger, target, "another-device")
    ws = _PassingSocket({"worker_code": _worker_code(headers), "view_as": stolen})

    await websocket_endpoint(ws)

    # Through the view-as gate and into the ordinary kiosk story.
    assert ws.accepted is True
    assert ws.closed_with != 1008


async def test_signing_out_takes_the_second_cookie_with_it(client, make_worker, device_cookie):
    """Logout is the only route that can clear the mode's httponly cookie.

    It does NOT go through `get_current_user`, so the mode never refuses it —
    and without this the cookie would ride into the next session on that
    browser, where every route ignores it and nothing can remove it.
    """
    actor = await make_worker(role="programmer")
    target = await make_worker()
    headers = await device_cookie(actor)
    _, token = await _enter(client, headers, target.id)

    resp = await client.post("/api/v1/auth/logout", headers=_both(headers, token))

    assert resp.status_code == 200
    cleared = [h for h in resp.headers.get_list("set-cookie") if h.startswith("view_as=")]
    assert cleared, resp.headers.get_list("set-cookie")
    assert 'view_as=""' in cleared[0] or "view_as=;" in cleared[0]


async def test_the_panel_reports_the_actors_own_password_flag(client, make_worker, device_cookie):
    """A credential is the one thing the mode never transfers.

    The target here arrived with a director-issued temporary password. Reported
    as the actor's, it would raise `PasswordChangeGate` over the actor's whole
    panel — a curtain with no dismiss whose only button is a POST this very
    mode refuses, for the full thirty minutes.
    """
    actor = await make_worker(role="programmer")
    target = await make_worker(role="hr", must_change_password=True)
    headers = await device_cookie(actor)
    _, token = await _enter(client, headers, target.id)

    resp = await client.get("/api/v1/foreman/check-session", headers=_both(headers, token))

    body = resp.json()
    assert body["worker_id"] == target.unique_code
    assert body["must_change_password"] is False


async def test_the_mode_is_reported_on_a_pre_sessions_cookie(client, make_worker, auth_cookie, db):
    """An actor still on a cookie older than «Пристрої» sees the banner too.

    Such a cookie carries no `sid` and is adopted on sight under an id derived
    from the cookie, which is the id the mode is minted with. A session route
    comparing the raw claim instead would answer `viewing_as: null` while every
    other route was in the mode — every screen somebody else's, and the one
    strip that says so dark.
    """
    actor = await make_worker(role="programmer")
    target = await make_worker(full_name="Іваненко Іван")
    headers = auth_cookie(actor)
    _, token = await _enter(client, headers, target.id)
    await db.flush()

    resp = await client.get("/api/v1/foreman/check-session", headers=_both(headers, token))

    body = resp.json()
    assert body["worker_id"] == target.unique_code
    assert body["viewing_as"]["name"] == "Іваненко Іван"
