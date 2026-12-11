"""The door from home: a worker reads his own pay and output by a password («СК-45»).

P-125's eleven tests and P-151 A1's four, each name the claim. The door is a
second door (D1): its own cookie under a derived key, its own session rows,
its own router of reads; every condition is asked at every request (D3, D8).

Nothing here reaches Telegram: the conftest stub, a recorder over the same
`send_message`, or the fake bot below. People are fictional.
"""

import inspect
import os
import re
import uuid
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

import api.routers.auth as auth_router_module
import api.routers.home as home_router_module
from core import e2e_two_factor
from core import home_session as hs
from core.passwords import drop_password, hash_secret
from core.ratelimit import RateLimit
from core.redis_client import redis_client
from core.security import (
    FLOOR_PROOF_REFUSAL,
    TABLE_SESSION_NO_PROFILE,
    create_session_token,
    get_current_user,
    promotion_step,
    verify_token,
    verify_token_safe,
)
from core.sessions import open_session
from core.timeutils import now_kyiv
from database.config import get_db
from database.models import (
    AdminActionLog,
    Attendance,
    HomeSession,
    Shift,
    Worker,
    WorkerDevice,
    WorkerSession,
)
from main import app
from services import home_login, telegram_binding, telegram_service, worker_devices

# Imported for real, so it needs a token in the environment; nothing here
# reaches Telegram, the fake bot below replaces the client.
os.environ.setdefault("AUTH_BOT_TOKEN", "123456:TEST-TOKEN")
import auth_bot

pytestmark = pytest.mark.db

HOME_PASSWORD = "сонячний-ранок-42"
HOME_HASH = hash_secret(HOME_PASSWORD)
UA = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/124.0 Mobile Safari/537.36"

LOGIN = "/api/v1/home/login"
STATUS = "/api/v1/home/login-status/{}"
CHECK = "/api/v1/home/check"
PROFILE_BLOCK = "/api/v1/auth/profile/home-login"
SWITCH = "/api/v1/admin/home-login"


def _phone() -> str:
    return f"+38067{uuid.uuid4().int % 10_000_000:07d}"


def _chat() -> str:
    return str(2_000_000_000 + uuid.uuid4().int % 1_000_000_000)


def _request(ip: str = "203.0.113.7") -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "query_string": b"",
            "headers": [(b"user-agent", UA.encode())],
            "client": (ip, 4321),
        }
    )


def _press(chat: str, data: str, presser: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id="cb-home",
        data=data,
        from_user=SimpleNamespace(id=int(presser or chat)),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=int(chat)), message_id=9, html_text="Запит", text="Запит"
        ),
    )


class _FakeBot:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []
        self.answered: list[str | None] = []

    async def send_message(self, chat_id, text_, **kwargs):
        self.sent.append((str(chat_id), text_))

    async def answer_callback_query(self, callback_id, text=None, show_alert=False):
        self.answered.append(text)

    async def edit_message_text(self, **kwargs):
        return None


@pytest.fixture
def fake_bot(monkeypatch):
    fake = _FakeBot()
    monkeypatch.setattr(auth_bot, "bot", fake)
    return fake


@pytest.fixture(autouse=True)
def bot_sessions(db, monkeypatch):
    """The handlers commit through sessions of their own; these roll back with the test."""

    def factory() -> AsyncSession:
        return AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

    monkeypatch.setattr(auth_bot, "AsyncSessionLocal", factory)
    monkeypatch.setattr(telegram_service, "AsyncSessionLocal", factory)


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis():
    await redis_client.connection_pool.disconnect()
    for pattern in ("home:*", "fails:home:*", "rate:home:*", "lockout:home:*", "rl:home*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


@pytest.fixture
def outbox(monkeypatch):
    """Every Telegram message the door sends, and whether it «went»."""
    box = SimpleNamespace(sent=[], deliver=True)

    async def record(chat_id, text_, reply_markup=None, **kwargs):
        box.sent.append((str(chat_id), text_, reply_markup))
        return box.deliver

    monkeypatch.setattr(telegram_service, "send_message", record)
    return box


async def _switch(db, on: bool = True) -> None:
    await db.execute(
        text(
            "INSERT INTO auth_settings (id, home_login_enabled) VALUES (1, :on) "
            "ON CONFLICT (id) DO UPDATE SET home_login_enabled = :on"
        ),
        {"on": on},
    )


@pytest_asyncio.fixture
async def switch_on(db):
    await _switch(db, True)


async def _armed(make_worker, db, **kwargs) -> Worker:
    """A worker with the home password set from his bound chat a minute ago."""
    chat = kwargs.pop("tg_chat_id", _chat())
    worker = await make_worker(
        kwargs.pop("role", "worker"),
        phone=kwargs.pop("phone", _phone()),
        tg_chat_id=chat,
        home_password_hash=HOME_HASH,
        home_password_set_at=now_kyiv() - timedelta(minutes=1),
        home_password_chat_id=chat,
        **kwargs,
    )
    await db.flush()
    return worker


async def _home_cookie(db, worker: Worker) -> dict:
    opened = await hs.open_home_session(db, worker, _request())
    await db.flush()
    return {"Cookie": f"home_code={opened.token}"}


async def _reload(db, worker_id: int) -> Worker:
    return (
        await db.execute(
            select(Worker).where(Worker.id == worker_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _rows(db, worker_id: int) -> list[HomeSession]:
    return list(
        (
            await db.execute(
                select(HomeSession)
                .where(HomeSession.worker_id == worker_id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


def _confirm_token(outbox) -> str:
    markup = outbox.sent[-1][2]
    return markup["inline_keyboard"][0][0]["callback_data"].removeprefix(home_login.CALLBACK_OK)


async def _poll(client, started, nonce_of=None):
    """Poll as the browser that got `started` (its nonce cookie), or as `nonce_of`'s."""
    nonce = (nonce_of or started).cookies.get(hs.HOME_NONCE_COOKIE)
    headers = {"user-agent": UA}
    if nonce:
        headers["Cookie"] = f"{hs.HOME_NONCE_COOKIE}={nonce}"
    return await client.post(STATUS.format(started.json()["poll_token"]), headers=headers)


async def _login(client, worker: Worker, password: str = HOME_PASSWORD, ip: str = "198.51.100.4"):
    return await client.post(
        LOGIN,
        json={"contact": worker.phone, "password": password},
        headers={"user-agent": UA, "x-forwarded-for": ip},
    )


@pytest.fixture
def known_phone_cookie(db, device_cookie):
    """A proved session on a phone trusted on first use more than 2 h ago («СК-30», «СК-35»)."""

    async def _headers(worker, trusted_hours_ago: float = 2.5) -> dict:
        headers = await device_cookie(worker)
        phone = WorkerDevice(
            worker_id=worker.id,
            token_hash=uuid.uuid4().hex,
            label="Телефон",
            trusted_at=now_kyiv() - timedelta(hours=trusted_hours_ago),
            trusted_by="first",
        )
        db.add(phone)
        await db.flush()
        await db.execute(
            update(WorkerSession)
            .where(WorkerSession.worker_id == worker.id)
            .values(device_id=phone.id)
        )
        await db.flush()
        return headers

    return _headers


# ---------------------------------------------------------------------------
# A1: the PUT signs this phone in; ninety days; a new password ends the rest
# ---------------------------------------------------------------------------


async def test_setting_the_password_signs_this_phone_in(
    client, db, make_worker, known_phone_cookie, switch_on, outbox
):
    chat = _chat()
    worker = await make_worker("worker", phone=_phone(), tg_chat_id=chat)
    headers = await known_phone_cookie(worker)

    resp = await client.put(PROFILE_BLOCK, json={"password": HOME_PASSWORD}, headers=headers)

    assert resp.status_code == 200, resp.text
    assert resp.json()["enabled"] is True
    token = resp.cookies.get(hs.HOME_COOKIE)
    assert token, "the PUT's answer carries home_code"
    assert "Path=/api/v1/home" in resp.headers["set-cookie"]
    check = await client.get(CHECK, headers={"Cookie": f"home_code={token}"})
    assert check.status_code == 200, check.text
    assert check.json()["home"] is True
    assert [k async for k in redis_client.scan_iter("home:confirm:*")] == []
    assert [m for m in outbox.sent if m[0] == chat] == [
        (chat, home_login.ENABLED_NOTICE.format(label="Chrome на Android"), outbox.sent[0][2])
    ] or len([m for m in outbox.sent if m[0] == chat]) == 1
    [notice] = [m for m in outbox.sent if m[0] == chat]
    assert "Цей телефон пам'ятає вхід 90 днів" in notice[1]
    assert notice[2]["inline_keyboard"][0][0]["callback_data"].startswith(home_login.CALLBACK_OFF)
    row = await _reload(db, worker.id)
    [session] = await _rows(db, worker.id)
    assert session.created_at == row.home_password_set_at, "one clock value stamps both"
    assert row.home_password_chat_id == chat
    journal = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == worker.full_name
                )
            )
        )
        .scalars()
        .all()
    )
    assert any(line.startswith("Увімкнув вхід з дому") for line in journal)


async def test_a_home_session_lives_ninety_days_and_not_a_day_more(
    client, db, make_worker, switch_on
):
    worker = await _armed(make_worker, db)
    headers = await _home_cookie(db, worker)
    [row] = await _rows(db, worker.id)
    assert row.expires_at - row.created_at == timedelta(days=90)
    assert hs.HOME_SESSION_DAYS == 90

    # Day 89: alive, and a read does not move the end.
    row.created_at = now_kyiv() - timedelta(days=89)
    row.last_seen_at = row.created_at
    row.expires_at = row.created_at + timedelta(days=90)
    worker.home_password_set_at = row.created_at - timedelta(minutes=1)
    await db.flush()
    end = row.expires_at
    assert (await client.get(CHECK, headers=headers)).status_code == 200
    assert (await _rows(db, worker.id))[0].expires_at == end, "never renewed by use"

    # Day 90 and a second: dead, with the sentence that names the ninety days.
    row.created_at = now_kyiv() - timedelta(days=90, seconds=1)
    row.expires_at = row.created_at + timedelta(days=90)
    worker.home_password_set_at = row.created_at - timedelta(minutes=1)
    await db.flush()
    resp = await client.get(CHECK, headers=headers)
    assert resp.status_code == 401
    assert resp.json()["detail"] == hs.HOME_SESSION_EXPIRED


@pytest.mark.parametrize(
    ("age", "alive"), [(timedelta(days=89), True), (timedelta(days=90), False)]
)
async def test_a_token_minted_ninety_days_ago_reads_the_ninety_day_sentence(
    client, db, make_worker, switch_on, monkeypatch, age, alive
):
    """The real cookie, minted on a frozen clock: the row decides, not the JWT's `exp`.

    The token's `exp` is the row's `expires_at`; a verifier that enforced it
    would refuse the day-90 cookie before the row is read, and the person would
    get the generic sentence instead of «діяв 90 днів».
    """
    born = now_kyiv() - age - timedelta(seconds=1)
    worker = await _armed(make_worker, db)
    worker.home_password_set_at = born - timedelta(minutes=1)
    await db.flush()
    real_clock = hs.now_kyiv
    monkeypatch.setattr(hs, "now_kyiv", lambda: born)
    opened = await hs.open_home_session(db, worker, _request())
    await db.flush()
    monkeypatch.setattr(hs, "now_kyiv", real_clock)

    resp = await client.get(CHECK, headers={"Cookie": f"home_code={opened.token}"})

    if alive:
        assert resp.status_code == 200, resp.text
    else:
        assert resp.status_code == 401
        assert resp.json()["detail"] == hs.HOME_SESSION_EXPIRED
    # A token whose signature is not the home key's is still nobody's.
    forged = opened.token[:-4] + ("AAAA" if not opened.token.endswith("AAAA") else "BBBB")
    assert hs.verify_home_token(forged) is None


async def test_a_new_password_ends_the_older_sessions_and_keeps_the_one_it_made(
    client, db, make_worker, known_phone_cookie, switch_on, outbox
):
    worker = await _armed(make_worker, db)
    older = await _home_cookie(db, worker)
    assert (await client.get(CHECK, headers=older)).status_code == 200

    resp = await client.put(
        PROFILE_BLOCK,
        json={"password": "інший-пароль-77"},
        headers=await known_phone_cookie(worker),
    )

    assert resp.status_code == 200, resp.text
    newer = {"Cookie": f"home_code={resp.cookies[hs.HOME_COOKIE]}"}
    assert (await client.get(CHECK, headers=older)).status_code == 401
    assert (await client.get(CHECK, headers=newer)).status_code == 200
    rows = await _rows(db, worker.id)
    assert sorted(r.revoked_at is None for r in rows) == [False, True]


async def test_at_most_three_home_sessions_live_and_the_oldest_ends(db, make_worker, switch_on):
    worker = await _armed(make_worker, db)
    for _ in range(4):
        await _home_cookie(db, worker)
    rows = sorted(await _rows(db, worker.id), key=lambda r: r.id)
    assert [r.revoked_at is None for r in rows] == [False, True, True, True]
    assert rows[0].revoked_reason == hs.REASON_TRIMMED


# ---------------------------------------------------------------------------
# 1-3: the two doors never meet; the home router only reads
# ---------------------------------------------------------------------------


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def _http_routes(routes=None, prefix: str = "", outer: tuple = ()):
    """(full path, route, include-level dependencies) for every HTTP route.

    This FastAPI keeps an included router as one entry with its include context
    (the same walk as `tests/test_route_gates.py`).
    """
    for route in app.routes if routes is None else routes:
        context = getattr(route, "include_context", None)
        if context is not None:
            yield from _http_routes(
                context.included_router.routes,
                prefix + context.prefix,
                outer + tuple(dep.dependency for dep in context.dependencies),
            )
        elif isinstance(route, APIRoute):
            yield prefix + route.path, route, outer


async def test_a_home_cookie_opens_no_route_outside_the_home_router(
    db, make_worker, switch_on, monkeypatch
):
    """Every route outside `/api/v1/home`, with a valid home token under BOTH cookie
    names, answers the status it answers with no cookie or a forged one."""
    worker = await _armed(make_worker, db)
    opened = await hs.open_home_session(db, worker, _request())
    await db.flush()

    async def no_limit(self, request):
        return None

    monkeypatch.setattr(RateLimit, "__call__", no_limit)

    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    differences = []
    walked = 0
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            for path, route, _outer in _http_routes():
                if path.startswith("/api/v1/home"):
                    continue
                for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                    walked += 1
                    url = _concrete(path)
                    answers = []
                    # Pairs: no cookie vs the home cookie under its own name (the
                    # path scope keeps a browser from sending it, this sends it
                    # anyway); a forged worker cookie vs the home token under
                    # the worker cookie's name. A route that checks a cookie may
                    # answer 401 before 422, so each pair has its own baseline.
                    for cookie in (
                        None,
                        f"home_code={opened.token}",
                        "worker_code=not-a-token",
                        f"worker_code={opened.token}",
                    ):
                        ac.cookies.clear()
                        headers = {"Cookie": cookie} if cookie else {}
                        resp = await ac.request(method, url, headers=headers)
                        answers.append(resp.status_code)
                    if answers[0] != answers[1] or answers[2] != answers[3]:
                        differences.append((method, path, answers))
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert walked > 250, f"the walk found {walked} routes -- the app holds ~300"
    assert differences == []


async def test_a_home_token_is_no_worker_token(db, client, make_worker, switch_on):
    """Neither house verifier reads it: `get_current_user`, the `/ws` handshake and
    `/foreman/check-session` all read the worker cookie through these two."""
    worker = await _armed(make_worker, db)
    opened = await hs.open_home_session(db, worker, _request())
    await db.flush()

    assert verify_token_safe(opened.token) is None
    with pytest.raises(HTTPException) as refused:
        verify_token(opened.token)
    assert refused.value.status_code == 401
    as_worker = {"Cookie": f"worker_code={opened.token}"}
    # The home token reads exactly like a forged one: no person behind it.
    forged = {"Cookie": "worker_code=not-a-token"}
    nobody = await client.get("/api/v1/foreman/check-session", headers=forged)
    seen = await client.get("/api/v1/foreman/check-session", headers=as_worker)
    assert (seen.status_code, seen.json()) == (nobody.status_code, nobody.json())
    assert (await client.get("/api/v1/auth/profile", headers=as_worker)).status_code == 401
    import api.routers.websocket as ws_module

    assert "verify_token_safe(" in inspect.getsource(ws_module)


async def test_a_worker_token_is_no_home_token(client, db, make_worker, device_cookie, switch_on):
    worker = await _armed(make_worker, db)
    jti = await open_session(db, worker, None, timedelta(hours=12), proved=True)
    await db.flush()
    worker_token = create_session_token(worker, timedelta(hours=12), session_id=jti)

    assert hs.verify_home_token(worker_token) is None
    resp = await client.get(CHECK, headers={"Cookie": f"home_code={worker_token}"})
    assert resp.status_code == 401
    floor = await client.get(CHECK, headers=await device_cookie(worker))
    assert floor.status_code == 401


def test_the_home_router_only_reads():
    routes = [(p, r, o) for p, r, o in _http_routes() if p.startswith("/api/v1/home")]
    writers = {
        "/api/v1/home/login",
        "/api/v1/home/login-status/{poll_token}",
        "/api/v1/home/logout",
    }
    assert {p for p, _r, _o in routes} >= writers | {"/api/v1/home/check", "/api/v1/home/pay"}
    for path, route, _outer in routes:
        if path not in writers:
            assert route.methods == {"GET"}, path

    source = inspect.getsource(home_router_module)
    for forbidden in ("db.add", "update(", "delete(", "get_current_user", ".commit("):
        assert forbidden not in source, forbidden

    def calls(dependant):
        for sub in dependant.dependencies:
            yield sub.call
            yield from calls(sub)

    for path, route, outer in routes:
        assert get_current_user not in set(calls(route.dependant)) | set(outer), path


# ---------------------------------------------------------------------------
# 4: every closed reason reads like a wrong password
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reason",
    [
        "wrong_password",
        "unknown_contact",
        "switch_off",
        "archived",
        "management",
        "promotion",
        "no_password",
        "no_chat",
        "chat_changed",
        "chat_rebound",
        "closed_for_the_day",
    ],
)
async def test_every_closed_reason_reads_like_a_wrong_password(
    client, db, make_worker, switch_on, outbox, monkeypatch, reason
):
    burned: list[str] = []
    real_burn = home_login.burn_verification_time

    def watch(plain):
        burned.append(plain)
        return real_burn(plain)

    monkeypatch.setattr(home_login, "burn_verification_time", watch)
    role = {"management": "sub_admin", "promotion": "senior"}.get(reason, "worker")
    worker = await _armed(make_worker, db, role=role)
    password = HOME_PASSWORD
    if reason == "wrong_password":
        password = "не-той-пароль"
    elif reason == "unknown_contact":
        worker.phone = _phone()
        await db.flush()
        worker = SimpleNamespace(phone=_phone())
    elif reason == "switch_off":
        await _switch(db, False)
    elif reason == "archived":
        worker.archived_at = now_kyiv()
    elif reason == "no_password":
        worker.home_password_hash = None
        worker.home_password_set_at = None
        worker.home_password_chat_id = None
    elif reason == "no_chat":
        worker.tg_chat_id = None
    elif reason == "promotion":
        # Promoted into a password bundle and not through the screen yet.
        worker.password_hash = None
        worker.pin_code = None
    elif reason == "chat_changed":
        worker.tg_chat_id = _chat()
    elif reason == "chat_rebound":
        # The same chat id bound again after the password was set.
        worker.tg_bound_at = now_kyiv()
    elif reason == "closed_for_the_day":
        await redis_client.set(f"home:day:{worker.id}", home_login.MAX_MISSES_PER_DAY, ex=600)
    await db.flush()

    resp = await _login(client, worker, password)

    assert resp.status_code == 404
    assert (
        resp.content
        == b'{"detail":"\xd0\x9d\xd0\xb5\xd0\xb2\xd1\x96\xd1\x80\xd0\xbd\xd0\xb8\xd0\xb9 \xd0\xbd\xd0\xbe\xd0\xbc\xd0\xb5\xd1\x80 \xd0\xb0\xd0\xb1\xd0\xbe \xd0\xbf\xd0\xb0\xd1\x80\xd0\xbe\xd0\xbb\xd1\x8c"}'
    )
    assert resp.json()["detail"] == home_login.REFUSED
    assert outbox.sent == [], "a refused door sends nothing"
    if reason != "wrong_password":
        assert burned == [password], "a path that verifies nothing burns bcrypt's time"


async def test_the_spent_budget_answers_429_for_a_number_that_opens_nothing(client, switch_on):
    stranger = SimpleNamespace(phone=_phone())
    answers = [(await _login(client, stranger, "навмання-123")).status_code for _ in range(4)]
    assert answers == [404, 404, 404, 429]


# ---------------------------------------------------------------------------
# 5: the press — another chat, two polls, «Ні»
# ---------------------------------------------------------------------------


async def test_the_press_from_another_chat_confirms_nothing(
    client, db, make_worker, switch_on, outbox, fake_bot
):
    worker = await _armed(make_worker, db)
    resp = await _login(client, worker)
    assert resp.status_code == 200, resp.text
    poll = resp.json()["poll_token"]
    token = _confirm_token(outbox)
    stranger = _chat()

    await auth_bot.callback_home_login(_press(stranger, home_login.CALLBACK_OK + token))
    # A forwarded message pressed by somebody else in the owner's chat counts no more.
    await auth_bot.callback_home_login(
        _press(worker.tg_chat_id, home_login.CALLBACK_OK + token, presser=stranger)
    )

    assert fake_bot.answered == [auth_bot.CONFIRM_NOT_YOURS, auth_bot.CONFIRM_NOT_YOURS]
    assert (await _poll(client, resp)).json()["status"] == "pending"
    assert poll == resp.json()["poll_token"]
    # The button stays live for its owner.
    await auth_bot.callback_home_login(_press(worker.tg_chat_id, home_login.CALLBACK_OK + token))
    done = await _poll(client, resp)
    assert done.json()["status"] == "success"


async def test_two_polls_mint_one_cookie(client, db, make_worker, switch_on, outbox, fake_bot):
    worker = await _armed(make_worker, db)
    started = await _login(client, worker)
    await auth_bot.callback_home_login(
        _press(worker.tg_chat_id, home_login.CALLBACK_OK + _confirm_token(outbox))
    )

    first = await _poll(client, started)
    second = await _poll(client, started)

    assert first.json()["status"] == "success"
    assert hs.HOME_COOKIE in first.cookies
    assert second.json()["status"] == "expired"
    assert hs.HOME_COOKIE not in second.cookies
    assert len(await _rows(db, worker.id)) == 1
    cookie = {"Cookie": f"home_code={first.cookies[hs.HOME_COOKIE]}"}
    assert (await client.get(CHECK, headers=cookie)).status_code == 200


async def test_no_burns_the_password(client, db, make_worker, switch_on, outbox, fake_bot):
    worker = await _armed(make_worker, db)
    standing = await _home_cookie(db, worker)
    started = await _login(client, worker)

    await auth_bot.callback_home_login(
        _press(worker.tg_chat_id, home_login.CALLBACK_NO + _confirm_token(outbox))
    )

    row = await _reload(db, worker.id)
    assert (row.home_password_hash, row.home_password_set_at, row.home_password_chat_id) == (
        None,
        None,
        None,
    )
    assert (await _poll(client, started)).json()["status"] == "denied"
    assert (await client.get(CHECK, headers=standing)).status_code == 401
    assert all(r.revoked_at is not None for r in await _rows(db, worker.id))
    assert (worker.tg_chat_id, home_login.BURNED_NOTICE) in fake_bot.sent
    lines = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == worker.full_name
                )
            )
        )
        .scalars()
        .all()
    )
    assert any("«Ні, це не я»" in line for line in lines)


@pytest.mark.parametrize(
    "change",
    ["nothing", "new_password", "chat_lost", "chat_rebound", "switch_off", "no_on_another_prompt"],
)
async def test_a_change_between_the_press_and_the_poll_wins(
    client, db, make_worker, switch_on, outbox, fake_bot, change
):
    """The two guards after the GETDEL (reviewer's PROBE-2): the password the press
    was about is still the one in force, and the door is still open.

    `db.expire_all()` before the poll: the `client` fixture shares this session,
    and a stale identity map would read the worker as he was at the press, the
    way no production request (a fresh session each) ever could.
    """
    worker = await _armed(make_worker, db)
    started = await _login(client, worker)
    ok = home_login.CALLBACK_OK + _confirm_token(outbox)
    if change == "no_on_another_prompt":
        await _login(client, worker, ip="198.51.100.5")
        no = home_login.CALLBACK_NO + _confirm_token(outbox)
        await auth_bot.callback_home_login(_press(worker.tg_chat_id, ok))
        await auth_bot.callback_home_login(_press(worker.tg_chat_id, no))
    else:
        await auth_bot.callback_home_login(_press(worker.tg_chat_id, ok))
        fresh = await _reload(db, worker.id)
        if change == "new_password":
            fresh.home_password_set_at = now_kyiv()
        elif change == "chat_lost":
            fresh.tg_chat_id = None
        elif change == "chat_rebound":
            chat = fresh.tg_chat_id
            fresh.tg_chat_id = None
            await db.flush()
            await auth_bot._bind_chat(db, fresh, int(chat))
        elif change == "switch_off":
            await _switch(db, False)
        await db.flush()
    db.expire_all()

    answer = await _poll(client, started)

    if change == "nothing":
        assert answer.json()["status"] == "success"
        assert hs.HOME_COOKIE in answer.cookies
        return
    assert answer.json()["status"] == "expired"
    assert hs.HOME_COOKIE not in answer.cookies
    assert all(r.revoked_at is not None for r in await _rows(db, worker.id))


async def test_a_second_right_password_gets_its_own_request_and_prompt(
    client, db, make_worker, switch_on, outbox, fake_bot
):
    """The 2FA bypass of 16.11.2026: the password alone must never be enough.

    A second caller who knows the password gets a poll of its own and a prompt
    of its own; the owner's «Так» under the first prompt admits only the first.
    """
    worker = await _armed(make_worker, db)
    owner = await _login(client, worker)
    owner_confirm = _confirm_token(outbox)
    intruder = await _login(client, worker, ip="203.0.113.99")
    intruder_confirm = _confirm_token(outbox)

    assert owner.json()["poll_token"] != intruder.json()["poll_token"]
    assert owner_confirm != intruder_confirm
    assert len(outbox.sent) == 2
    for _chat_id, text_, _markup in outbox.sent:
        assert re.search(r"\d{2}:\d{2}:\d{2}", text_), "the prompt names the time of the request"

    await auth_bot.callback_home_login(
        _press(worker.tg_chat_id, home_login.CALLBACK_OK + owner_confirm)
    )

    assert (await _poll(client, intruder)).json()["status"] == "pending"
    assert (await _poll(client, owner)).json()["status"] == "success"
    assert (await _poll(client, intruder)).json()["status"] == "pending"
    assert len(await _rows(db, worker.id)) == 1


async def test_the_poll_answers_only_the_browser_that_typed_the_password(
    client, db, make_worker, switch_on, outbox, fake_bot
):
    worker = await _armed(make_worker, db)
    owner = await _login(client, worker)
    other = await _login(client, worker)
    await auth_bot.callback_home_login(
        _press(worker.tg_chat_id, home_login.CALLBACK_OK + _confirm_token(outbox))
    )
    approved = other  # the second prompt was the one pressed
    poll = STATUS.format(approved.json()["poll_token"])
    unknown = await client.post(STATUS.format("no-such-token"), headers={"user-agent": UA})

    without = await client.post(poll, headers={"user-agent": UA})
    stranger = await client.post(
        poll, headers={"user-agent": UA, "Cookie": f"{hs.HOME_NONCE_COOKIE}=forged"}
    )
    another_browser = await _poll(client, approved, nonce_of=owner)

    for refused in (without, stranger, another_browser):
        assert (refused.status_code, refused.json()) == (unknown.status_code, unknown.json())
        assert hs.HOME_COOKIE not in refused.cookies
    assert await _rows(db, worker.id) == []

    done = await _poll(client, approved)
    assert done.json()["status"] == "success"
    assert hs.HOME_COOKIE in done.cookies
    assert f'{hs.HOME_NONCE_COOKIE}=""' in done.headers.get("set-cookie", "") or (
        f"{hs.HOME_NONCE_COOKIE}=;" in done.headers.get("set-cookie", "")
    ), "the nonce is cleared with the session cookie"

    replay = await _poll(client, approved)
    assert replay.json()["status"] == "expired"
    assert hs.HOME_COOKIE not in replay.cookies
    assert len(await _rows(db, worker.id)) == 1


class _Browser:
    """One browser's `home_login_nonce`: what every answer's Set-Cookie leaves in its jar."""

    def __init__(self) -> None:
        self.nonce: str | None = None

    def take(self, resp):
        for header in resp.headers.get_list("set-cookie"):
            name, _, rest = header.partition("=")
            if name.strip() != hs.HOME_NONCE_COOKIE:
                continue
            value = rest.split(";", 1)[0].strip().strip('"')
            self.nonce = None if not value or "max-age=0" in rest.lower() else value
        return resp

    async def poll(self, client, started):
        headers = {"user-agent": UA}
        if self.nonce:
            headers["Cookie"] = f"{hs.HOME_NONCE_COOKIE}={self.nonce}"
        url = STATUS.format(started.json()["poll_token"])
        return self.take(await client.post(url, headers=headers))


async def test_a_stale_poll_leaves_the_newer_logins_nonce_alone(
    client, db, make_worker, switch_on, outbox, fake_bot
):
    """P-154 A1: only `success` and `denied` clear the cookie; `expired` proves nothing."""
    worker = await _armed(make_worker, db)
    browser = _Browser()
    older = browser.take(await _login(client, worker))
    newer = browser.take(await _login(client, worker))
    newer_nonce = newer.cookies[hs.HOME_NONCE_COOKIE]
    assert browser.nonce == newer_nonce

    stale = await browser.poll(client, older)
    assert stale.json()["status"] == "expired"
    assert hs.HOME_NONCE_COOKIE not in stale.headers.get("set-cookie", "")
    assert browser.nonce == newer_nonce, "an expired answer clears nothing"

    await auth_bot.callback_home_login(
        _press(worker.tg_chat_id, home_login.CALLBACK_OK + _confirm_token(outbox))
    )
    done = await browser.poll(client, newer)
    assert done.json()["status"] == "success"
    assert hs.HOME_COOKIE in done.cookies
    assert browser.nonce is None, "success clears the nonce"
    assert len(await _rows(db, worker.id)) == 1


async def test_a_denied_poll_clears_the_nonce(client, db, make_worker, switch_on, outbox, fake_bot):
    worker = await _armed(make_worker, db)
    browser = _Browser()
    started = browser.take(await _login(client, worker))
    await auth_bot.callback_home_login(
        _press(worker.tg_chat_id, home_login.CALLBACK_NO + _confirm_token(outbox))
    )
    assert (await browser.poll(client, started)).json()["status"] == "denied"
    assert browser.nonce is None


def test_the_nonce_cookie_is_strict_http_only_and_scoped_to_the_home_door(monkeypatch):
    from starlette.responses import Response as StarletteResponse

    monkeypatch.setattr(hs.security, "COOKIE_SECURE", True)
    response = StarletteResponse()
    hs.set_login_nonce_cookie(response, "n", 300)
    header = response.headers["set-cookie"]
    for part in ("HttpOnly", "SameSite=strict", "Secure", "Path=/api/v1/home", "Max-Age=300"):
        assert part.lower() in header.lower(), part


async def test_the_record_keeps_the_nonce_hash_never_the_nonce(
    client, db, make_worker, switch_on, outbox
):
    worker = await _armed(make_worker, db)
    started = await _login(client, worker)
    nonce = started.cookies[hs.HOME_NONCE_COOKIE]
    raw = await redis_client.get(f"home:poll:{started.json()['poll_token']}")
    assert nonce not in raw
    assert home_login.nonce_hash(nonce) in raw


async def test_a_failed_send_answers_502_and_burns_both_tokens(
    client, db, make_worker, switch_on, outbox
):
    worker = await _armed(make_worker, db)
    outbox.deliver = False
    resp = await _login(client, worker)
    assert resp.status_code == 502
    assert resp.json()["detail"] == home_login.SEND_FAILED
    assert [k async for k in redis_client.scan_iter("home:poll:*")] == []
    assert [k async for k in redis_client.scan_iter("home:confirm:*")] == []


async def test_at_most_six_prompts_an_hour(client, db, make_worker, switch_on, outbox):
    worker = await _armed(make_worker, db)
    await redis_client.set(f"home:prompts:{worker.id}", home_login.MAX_PROMPTS_PER_HOUR, ex=600)
    resp = await _login(client, worker)
    assert resp.status_code == 429
    assert resp.json()["detail"] == home_login.TOO_MANY_PROMPTS
    assert outbox.sent == []


# ---------------------------------------------------------------------------
# 6: a changed chat closes the door and every session, through the real paths
# ---------------------------------------------------------------------------


async def _two_sessions(db, worker) -> list[dict]:
    return [await _home_cookie(db, worker), await _home_cookie(db, worker)]


async def _all_dead(client, cookies) -> bool:
    answers = [(await client.get(CHECK, headers=c)).status_code for c in cookies]
    return all(code == 401 for code in answers)


async def test_a_changed_chat_closes_the_door_and_every_session_forget_phone(
    client, db, make_worker, switch_on
):
    """Path 1, `worker_devices._settle_chat`: the phone the chat stands on is forgotten."""
    worker = await _armed(make_worker, db)
    phone = WorkerDevice(
        worker_id=worker.id,
        token_hash=uuid.uuid4().hex,
        label="Телефон",
        trusted_at=now_kyiv() - timedelta(days=3),
        trusted_by="first",
    )
    db.add(phone)
    await db.flush()
    worker.tg_bound_device_id = phone.id
    await db.flush()
    cookies = await _two_sessions(db, worker)
    assert not await _all_dead(client, cookies)

    went = await worker_devices.forget_device(
        db, phone, worker, reason="Втрачено", actor_name=worker.full_name, acting_device_id=None
    )

    assert went is True
    assert (await _reload(db, worker.id)).tg_chat_id is None
    assert await _all_dead(client, cookies)


async def test_a_changed_chat_closes_the_door_and_every_session_keepers_clear(
    client, db, make_worker, auth_cookie, switch_on
):
    """Path 2, the keeper's clear-telegram route."""
    worker = await _armed(make_worker, db)
    cookies = await _two_sessions(db, worker)
    director = await make_worker("super_admin")

    resp = await client.post(
        f"/api/v1/admin/worker/{worker.id}/clear-telegram", headers=auth_cookie(director)
    )

    assert resp.status_code == 200, resp.text
    assert await _all_dead(client, cookies)


async def test_a_changed_chat_closes_the_door_and_every_session_promotion_password(
    client, db, make_worker, auth_cookie, device_cookie, switch_on
):
    """Paths 3-4, the first-password routes: reached only after a promotion. Driven
    here through the promotion and the promotion screen's password route."""
    worker = await _armed(make_worker, db)
    cookies = await _two_sessions(db, worker)
    phone = await device_cookie(worker)
    director = await make_worker("super_admin")
    promoted = await client.put(
        f"/api/v1/admin/worker/{worker.id}/role",
        json={"system_role": "senior"},
        headers=auth_cookie(director),
    )
    assert promoted.status_code == 200, promoted.text
    assert await _all_dead(client, cookies), "the bundle alone already closes the door"

    resp = await client.post(
        "/api/v1/auth/profile/promotion/password",
        json={
            "new_password": "новий-пароль-керівника-1",
            # The keeper's six digits the promotion answered («СК-54»).
            "code": promoted.json()["first_password"]["code"],
        },
        headers=phone,
    )
    assert resp.status_code == 200, resp.text
    assert (await _reload(db, worker.id)).tg_chat_id is None
    assert await _all_dead(client, cookies)


async def test_a_changed_chat_closes_the_door_and_every_session_blocked_bot(
    client, db, make_worker, switch_on
):
    """Path 5, the sender's unlink on a Telegram 403."""
    worker = await _armed(make_worker, db)
    cookies = await _two_sessions(db, worker)
    forbidden = httpx.HTTPStatusError(
        "403",
        request=httpx.Request("POST", "https://example.invalid"),
        response=httpx.Response(403),
    )

    await telegram_service.handle_tg_error(forbidden, worker.tg_chat_id)

    assert (await _reload(db, worker.id)).tg_chat_id is None
    assert await _all_dead(client, cookies)


async def test_a_changed_chat_closes_the_door_and_every_session_neighbour_binds(
    client, db, make_worker, switch_on, fake_bot
):
    """Path 6, `auth_bot._bind_chat`: the same chat binds a neighbouring account."""
    worker = await _armed(make_worker, db)
    cookies = await _two_sessions(db, worker)
    neighbour = await make_worker("worker")

    await auth_bot._bind_chat(db, neighbour, int(worker.tg_chat_id))

    assert (await _reload(db, worker.id)).tg_chat_id is None
    assert await _all_dead(client, cookies)


async def test_a_changed_chat_closes_the_door_and_every_session_undo_promotion(
    client, db, make_worker, switch_on
):
    """Path 7, `foreman_service.undo_promotion_password`: a neighbour takes the chat back."""
    from services.foreman_service import undo_promotion_password

    worker = await _armed(make_worker, db)
    cookies = await _two_sessions(db, worker)
    neighbour = await make_worker("senior", tg_chat_id=None)
    await telegram_binding.remember_previous_chat(neighbour.id, worker.tg_chat_id)

    assert await undo_promotion_password(db, neighbour.id, worker.tg_chat_id) is True
    await db.flush()

    assert (await _reload(db, worker.id)).tg_chat_id is None
    assert await _all_dead(client, cookies)
    await telegram_binding.forget_previous_chat(neighbour.id)


async def _lose_the_chat(path, client, db, make_worker, worker, auth_cookie, device_cookie):
    """Take the chat off `worker` by one of the seven paths, the way test 6 does."""
    from services.foreman_service import undo_promotion_password

    chat = worker.tg_chat_id
    if path == "forget_phone":
        phone = WorkerDevice(
            worker_id=worker.id,
            token_hash=uuid.uuid4().hex,
            label="Телефон",
            trusted_at=now_kyiv() - timedelta(days=3),
            trusted_by="first",
        )
        db.add(phone)
        await db.flush()
        worker.tg_bound_device_id = phone.id
        await db.flush()
        await worker_devices.forget_device(
            db, phone, worker, reason="Втрачено", actor_name=worker.full_name, acting_device_id=None
        )
    elif path == "keepers_clear":
        director = await make_worker("super_admin")
        resp = await client.post(
            f"/api/v1/admin/worker/{worker.id}/clear-telegram", headers=auth_cookie(director)
        )
        assert resp.status_code == 200, resp.text
    elif path == "promotion_password":
        phone = await device_cookie(worker)
        director = await make_worker("super_admin")
        promoted = await client.put(
            f"/api/v1/admin/worker/{worker.id}/role",
            json={"system_role": "senior"},
            headers=auth_cookie(director),
        )
        assert promoted.status_code == 200, promoted.text
        resp = await client.post(
            "/api/v1/auth/profile/promotion/password",
            json={
                "new_password": "новий-пароль-керівника-1",
                # The keeper's six digits the promotion answered («СК-54»).
                "code": promoted.json()["first_password"]["code"],
            },
            headers=phone,
        )
        assert resp.status_code == 200, resp.text
        # Back on the floor without a token bump, so only the chat can end the door.
        fresh = await _reload(db, worker.id)
        fresh.system_role = "worker"
        # The date goes with the password («СК-52»), or the CHECK refuses the row.
        drop_password(fresh)
        await db.flush()
    elif path == "blocked_bot":
        forbidden = httpx.HTTPStatusError(
            "403",
            request=httpx.Request("POST", "https://example.invalid"),
            response=httpx.Response(403),
        )
        await telegram_service.handle_tg_error(forbidden, chat)
    elif path == "neighbour_binds":
        await auth_bot._bind_chat(db, await make_worker("worker"), int(chat))
    elif path == "undo_promotion":
        neighbour = await make_worker("senior", tg_chat_id=None)
        await telegram_binding.remember_previous_chat(neighbour.id, chat)
        assert await undo_promotion_password(db, neighbour.id, chat) is True
        await db.flush()
        await telegram_binding.forget_previous_chat(neighbour.id)
    assert (await _reload(db, worker.id)).tg_chat_id is None


@pytest.mark.parametrize(
    "path",
    [
        "forget_phone",
        "keepers_clear",
        "promotion_password",
        "blocked_bot",
        "neighbour_binds",
        "undo_promotion",
    ],
)
async def test_the_same_chat_bound_again_revives_no_session_and_no_password(
    client,
    db,
    make_worker,
    auth_cookie,
    device_cookie,
    known_phone_cookie,
    switch_on,
    outbox,
    fake_bot,
    path,
):
    """A private chat's id is the person's own, so after a lost phone the SAME id
    binds again (reviewer's PROBE-1). Equal ids are a new binding: every session
    and the password from before it stay dead (D8, A1), until a new password is
    set after the rebind. Paths 3 and 4 are the one promotion route, as in test 6.
    """
    worker = await _armed(make_worker, db)
    chat = worker.tg_chat_id
    cookies = await _two_sessions(db, worker)
    assert not await _all_dead(client, cookies)

    await _lose_the_chat(path, client, db, make_worker, worker, auth_cookie, device_cookie)
    await auth_bot._bind_chat(db, await _reload(db, worker.id), int(chat))
    await db.flush()

    back = await _reload(db, worker.id)
    assert back.tg_chat_id == back.home_password_chat_id == chat
    assert back.tg_bound_at is not None
    assert await _all_dead(client, cookies), "a session from before the chat left lives again"
    old = await _login(client, back)
    assert (old.status_code, old.json()["detail"]) == (404, home_login.REFUSED)

    resp = await client.put(
        PROFILE_BLOCK,
        json={"password": "новий-ранок-після-втрати"},
        headers=await known_phone_cookie(back),
    )
    assert resp.status_code == 200, resp.text
    newer = {"Cookie": f"home_code={resp.cookies[hs.HOME_COOKIE]}"}
    assert (await client.get(CHECK, headers=newer)).status_code == 200
    assert await _all_dead(client, cookies)


async def test_a_binding_from_before_the_column_keeps_the_door(client, db, make_worker, switch_on):
    """`tg_bound_at` NULL: bound before the column existed, and the door stays open."""
    worker = await _armed(make_worker, db)
    assert worker.tg_bound_at is None
    headers = await _home_cookie(db, worker)
    assert (await client.get(CHECK, headers=headers)).status_code == 200


async def test_a_rebind_to_the_chat_already_held_stamps_nothing(
    client, db, make_worker, switch_on, fake_bot
):
    """`_bind_chat` for the chat the account already has is no new binding."""
    worker = await _armed(make_worker, db)
    headers = await _home_cookie(db, worker)

    await auth_bot._bind_chat(db, worker, int(worker.tg_chat_id))

    assert (await _reload(db, worker.id)).tg_bound_at is None
    assert (await client.get(CHECK, headers=headers)).status_code == 200


# ---------------------------------------------------------------------------
# 7: setting it — every gate refused with its sentence, and no session minted
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "gate",
    [
        "table_session",
        "no_floor_proof",
        "unknown_phone",
        "under_the_belt",
        "management",
        "switch_off",
        "no_chat",
        "too_short",
        "own_phone",
        "payroll_number",
        "own_name",
    ],
)
async def test_setting_it_refuses_each_gate_and_mints_no_session(
    client, db, make_worker, device_cookie, unproved_cookie, auth_cookie, known_phone_cookie, gate
):
    await _switch(db, gate != "switch_off")
    chat = None if gate == "no_chat" else _chat()
    worker = await make_worker(
        "sub_admin" if gate == "management" else "worker",
        phone="+380671234567",
        tg_chat_id=chat,
        full_name="Ковальчук Остап",
        unique_code=f"H{uuid.uuid4().hex[:9]}",
    )
    password = HOME_PASSWORD
    expected = {
        "table_session": (403, TABLE_SESSION_NO_PROFILE),
        "no_floor_proof": (403, FLOOR_PROOF_REFUSAL),
        "unknown_phone": (403, worker_devices.NOT_A_KNOWN_PHONE),
        "under_the_belt": (403, home_login.PROBATION_HOME),
        "management": (403, home_login.MANAGEMENT_DOOR),
        "switch_off": (403, home_login.SWITCH_OFF),
        "no_chat": (409, home_login.NEEDS_TELEGRAM_PUT),
        "too_short": (422, None),
        "own_phone": (422, home_login.PASSWORD_IS_YOURS),
        "payroll_number": (422, home_login.PASSWORD_IS_YOURS),
        "own_name": (422, home_login.PASSWORD_IS_YOURS),
    }[gate]
    if gate == "table_session":
        headers = await known_phone_cookie(worker)
        await db.execute(
            update(WorkerSession)
            .where(WorkerSession.worker_id == worker.id)
            .values(station_code="w1_0")
        )
        await db.flush()
    elif gate == "no_floor_proof":
        headers = await unproved_cookie(worker)
    elif gate == "unknown_phone":
        headers = await device_cookie(worker)
    elif gate == "under_the_belt":
        headers = await known_phone_cookie(worker, trusted_hours_ago=0.1)
        await db.execute(
            update(WorkerSession)
            .where(WorkerSession.worker_id == worker.id)
            .values(created_at=now_kyiv() - timedelta(minutes=5))
        )
        await db.flush()
    elif gate == "management":
        headers = auth_cookie(worker)
    else:
        headers = await known_phone_cookie(worker)
        password = {
            "too_short": "1234",
            "own_phone": "0671234567",
            "payroll_number": worker.unique_code,
            "own_name": "Ковальчук Остап",
        }.get(gate, HOME_PASSWORD)

    resp = await client.put(PROFILE_BLOCK, json={"password": password}, headers=headers)

    assert resp.status_code == expected[0], resp.text
    if expected[1] is not None:
        assert resp.json()["detail"] == expected[1]
    assert hs.HOME_COOKIE not in resp.cookies
    assert await _rows(db, worker.id) == []
    assert (await _reload(db, worker.id)).home_password_hash is None


async def test_the_old_password_is_not_asked(
    client, db, make_worker, known_phone_cookie, switch_on, outbox
):
    worker = await _armed(make_worker, db)
    resp = await client.put(
        PROFILE_BLOCK, json={"password": "зовсім-новий-9"}, headers=await known_phone_cookie(worker)
    )
    assert resp.status_code == 200, resp.text
    lines = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == worker.full_name
                )
            )
        )
        .scalars()
        .all()
    )
    assert any(line.startswith("Змінив пароль для входу з дому") for line in lines)


async def test_the_block_says_why_instead_of_a_button(
    client, db, make_worker, known_phone_cookie, unproved_cookie, switch_on
):
    plain = await make_worker("worker")
    state = (await client.get(PROFILE_BLOCK, headers=await known_phone_cookie(plain))).json()
    assert (state["available"], state["reason"]) == (False, home_login.NEEDS_TELEGRAM)

    bound = await make_worker("worker", tg_chat_id=_chat())
    state = (await client.get(PROFILE_BLOCK, headers=await unproved_cookie(bound))).json()
    assert (state["available"], state["reason"]) == (False, home_login.NEEDS_FLOOR_PROOF)

    moved = await _armed(make_worker, db)
    moved.tg_chat_id = _chat()
    await db.flush()
    state = (await client.get(PROFILE_BLOCK, headers=await known_phone_cookie(moved))).json()
    assert (state["enabled"], state["reason"]) == (False, home_login.CHAT_CHANGED)


async def test_the_block_state_carries_the_switch_and_the_belt_for_the_cabinet_card(
    client, db, make_worker, known_phone_cookie, device_cookie
):
    """«СК-50»: the card reads the plant's switch and this phone's belt from the block's own read."""
    await _switch(db, False)
    old = await make_worker("worker", phone=_phone())
    known = await known_phone_cookie(old)
    state = (await client.get(PROFILE_BLOCK, headers=known)).json()
    assert (state["switch_on"], state["belt_lifts_at"]) == (False, None)

    await _switch(db, True)
    state = (await client.get(PROFILE_BLOCK, headers=known)).json()
    assert (state["switch_on"], state["belt_lifts_at"]) == (True, None), "past the belt"

    fresh = await make_worker("worker", phone=_phone())
    headers = await known_phone_cookie(fresh, trusted_hours_ago=0.25)
    await db.execute(
        update(WorkerSession)
        .where(WorkerSession.worker_id == fresh.id)
        .values(created_at=now_kyiv() - timedelta(minutes=5))
    )
    await db.flush()
    state = (await client.get(PROFILE_BLOCK, headers=headers)).json()
    trusted_at = (
        await db.execute(select(WorkerDevice.trusted_at).where(WorkerDevice.worker_id == fresh.id))
    ).scalar_one()
    assert state["belt_lifts_at"] == (trusted_at + worker_devices.BELT_WINDOW).isoformat()

    stranger = await make_worker("worker", phone=_phone())
    state = (await client.get(PROFILE_BLOCK, headers=await device_cookie(stranger))).json()
    assert state["belt_lifts_at"] is None, (
        "a phone the plant does not know is no «щойно прив'язано»"
    )


async def test_a_pending_promotion_reads_the_promotion_sentence_then_the_management_one(
    client, db, make_worker, auth_cookie, device_cookie, switch_on, outbox
):
    """P-154 A3: the promotion is asked before the bundle, in the state read and the PUT.

    Over HTTP `get_current_user` answers `promotion_pending` in front of both
    routes, so their handlers are called with the person directly; the login
    from home keeps its one refusal for every reason.
    """
    worker = await _armed(make_worker, db)
    unknown = await _login(client, SimpleNamespace(phone=_phone()), ip="198.51.100.9")
    director = await make_worker("super_admin")
    moved = await client.put(
        f"/api/v1/admin/worker/{worker.id}/role",
        json={"system_role": "senior"},
        headers=auth_cookie(director),
    )
    assert moved.status_code == 200, moved.text
    worker = await _reload(db, worker.id)
    assert promotion_step(worker) == "password"
    assert hs.home_door_open(worker, await hs.read_auth_settings(db)) == "promotion"
    notices = len(outbox.sent)  # the role notice; no login prompt may follow it

    state = await auth_router_module.home_login_state(_request(), current_user=worker, db=db)
    assert (state["available"], state["reason"]) == (False, home_login.PROMOTION_FIRST)
    with pytest.raises(HTTPException) as put:
        await auth_router_module.set_home_login(
            auth_router_module.HomePasswordBody(password="новий-пароль-вдома-7"),
            _request(),
            Response(),
            current_user=worker,
            db=db,
        )
    assert (put.value.status_code, put.value.detail) == (403, home_login.PROMOTION_FIRST)
    assert (await client.get(PROFILE_BLOCK, headers=await device_cookie(worker))).json()[
        "code"
    ] == "promotion_pending"
    refused = await _login(client, worker)
    assert (refused.status_code, refused.content) == (unknown.status_code, unknown.content)

    worker.password_hash = hash_secret("пароль-керівника-42")
    worker.tg_chat_id = worker.tg_chat_id or _chat()
    await db.flush()
    assert promotion_step(worker) is None
    headers = await device_cookie(worker)
    state = (await client.get(PROFILE_BLOCK, headers=headers)).json()
    assert (state["available"], state["reason"]) == (False, home_login.MANAGEMENT_DOOR)
    resp = await client.put(
        PROFILE_BLOCK, json={"password": "новий-пароль-вдома-7"}, headers=headers
    )
    assert (resp.status_code, resp.json()["detail"]) == (403, home_login.MANAGEMENT_DOOR)
    refused = await _login(client, worker)
    assert (refused.status_code, refused.content) == (unknown.status_code, unknown.content)
    assert len(outbox.sent) == notices
    assert await _rows(db, worker.id) == []

    # A manager of long standing who unlinked the bot reads the same sentence,
    # so it may not say «you were promoted».
    worker.tg_chat_id = None
    await db.flush()
    assert promotion_step(worker) == "telegram"
    state = await auth_router_module.home_login_state(_request(), current_user=worker, db=db)
    assert state["reason"] == home_login.PROMOTION_FIRST
    assert "підвищено" not in home_login.PROMOTION_FIRST


async def test_switching_off_and_ending_one_session(
    client, db, make_worker, known_phone_cookie, switch_on
):
    worker = await _armed(make_worker, db)
    first, second = await _two_sessions(db, worker)
    headers = await known_phone_cookie(worker)
    [one, _] = sorted(await _rows(db, worker.id), key=lambda r: r.id)

    ended = await client.delete(f"{PROFILE_BLOCK}/sessions/{one.id}", headers=headers)
    assert ended.status_code == 200, ended.text
    assert (await client.get(CHECK, headers=first)).status_code == 401
    assert (await client.get(CHECK, headers=second)).status_code == 200

    off = await client.delete(PROFILE_BLOCK, headers=headers)
    assert off.status_code == 200, off.text
    assert off.json()["enabled"] is False
    assert (await client.get(CHECK, headers=second)).status_code == 401
    assert (await _reload(db, worker.id)).home_password_hash is None


async def test_the_switch_off_button_works_once_and_from_that_chat_only(
    client, db, make_worker, known_phone_cookie, switch_on, outbox, fake_bot
):
    chat = _chat()
    worker = await make_worker("worker", tg_chat_id=chat)
    resp = await client.put(
        PROFILE_BLOCK, json={"password": HOME_PASSWORD}, headers=await known_phone_cookie(worker)
    )
    cookie = {"Cookie": f"home_code={resp.cookies[hs.HOME_COOKIE]}"}
    data = outbox.sent[-1][2]["inline_keyboard"][0][0]["callback_data"]

    await auth_bot.callback_home_off(_press(_chat(), data))
    assert fake_bot.answered[-1] == auth_bot.CONFIRM_NOT_YOURS
    assert (await client.get(CHECK, headers=cookie)).status_code == 200

    await auth_bot.callback_home_off(_press(chat, data))
    assert (await client.get(CHECK, headers=cookie)).status_code == 401
    assert (await _reload(db, worker.id)).home_password_hash is None

    await auth_bot.callback_home_off(_press(chat, data))
    assert fake_bot.answered[-1] == auth_bot.HOME_STALE


# ---------------------------------------------------------------------------
# 8: a session older than the password, token_version, archive, promotion
# ---------------------------------------------------------------------------


async def test_a_session_older_than_the_password_is_dead(client, db, make_worker, switch_on):
    worker = await _armed(make_worker, db)
    headers = await _home_cookie(db, worker)
    assert (await client.get(CHECK, headers=headers)).status_code == 200
    worker.home_password_set_at = now_kyiv() + timedelta(seconds=1)
    await db.flush()
    assert (await client.get(CHECK, headers=headers)).status_code == 401


async def test_a_home_session_dies_with_token_version(client, db, make_worker, switch_on):
    worker = await _armed(make_worker, db)
    headers = await _home_cookie(db, worker)
    worker.token_version = (worker.token_version or 0) + 1
    await db.flush()
    assert (await client.get(CHECK, headers=headers)).status_code == 401


@pytest.mark.parametrize("change", ["archive", "promotion", "switch_off"])
async def test_archive_promotion_and_the_switch_end_home_sessions(
    client, db, make_worker, switch_on, change
):
    worker = await _armed(make_worker, db)
    headers = await _home_cookie(db, worker)
    if change == "archive":
        worker.archived_at = now_kyiv()
    elif change == "promotion":
        worker.system_role = "senior"
    else:
        await _switch(db, False)
    await db.flush()
    resp = await client.get(CHECK, headers=headers)
    assert resp.status_code == 401
    assert resp.json()["detail"] == hs.HOME_SESSION_ENDED


# ---------------------------------------------------------------------------
# 9: a home read names only the caller
# ---------------------------------------------------------------------------


async def test_home_reads_name_only_the_caller(client, db, make_worker, switch_on, monkeypatch):
    worker = await _armed(make_worker, db, full_name="Мельник Тарас")
    neighbour = await make_worker("sub_admin", full_name="Гнатюк Ярина")
    day = now_kyiv().date() - timedelta(days=2)
    shift = Shift(foreman_id=neighbour.id, date=day, status="closed", submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=worker.id,
            is_present=True,
            hours=8,
            minutes=0,
            spec_code=worker.specialization,
        )
    )
    await db.flush()
    from services import production_reads

    async def defect_found_by_neighbour(db_, worker_id, start, end):
        return [{"serial": "PB-0001", "found_by_name": neighbour.full_name, "made_by_name": None}]

    monkeypatch.setattr(production_reads, "defects_made_by", defect_found_by_neighbour)
    headers = await _home_cookie(db, worker)
    cabinet_pay = await home_login.payments.worker_payments(db, worker.id, now_kyiv().date())
    assert neighbour.full_name in str(cabinet_pay), "the fixture really names the neighbour"

    for path in (CHECK, "/api/v1/home/profile", "/api/v1/home/pay", "/api/v1/home/production"):
        resp = await client.get(path, headers=headers)
        assert resp.status_code == 200, (path, resp.text)
        assert neighbour.full_name not in resp.text, path
    assert worker.full_name in (await client.get(CHECK, headers=headers)).text
    days = await client.get("/api/v1/home/production/days", headers=headers)
    assert days.status_code == 200, days.text


async def test_home_reads_its_own_requests_with_a_file_count_only(
    client, db, make_worker, switch_on
):
    """«ЗК-2» D3: from home the person reads their «Звернення» and the answers;
    a file is a count (it opens at the plant), and who answered is dropped."""
    from database.models import WorkerRequest, WorkerRequestFile
    from services import worker_requests

    worker = await _armed(make_worker, db, full_name="Бондар Звернення")
    boss = await make_worker("super_admin", full_name="Відповідач Удома")
    created = await worker_requests.create_request(
        db, worker, kind="other", work_date=None, message="Прошу змінити графік"
    )
    db.add(
        WorkerRequestFile(
            request_id=created["id"],
            kind="photo",
            content_type="image/webp",
            byte_count=10,
            sha256="0" * 64,
            storage_path=f"{created['id']}/a.webp",
            filename="фото.webp",
            uploaded_by_name=worker.full_name,
        )
    )
    await db.flush()
    await worker_requests.resolve_request(
        db, created["id"], action="resolve", comment="Погоджено з понеділка", actor=boss
    )
    await worker_requests.wait_for_notifications()
    headers = await _home_cookie(db, worker)

    resp = await client.get("/api/v1/home/requests", headers=headers)

    assert resp.status_code == 200, resp.text
    row = next(r for r in resp.json()["requests"] if r["id"] == created["id"])
    assert row["file_count"] == 1
    assert "files" not in row
    assert row["resolution_comment"] == "Погоджено з понеділка"
    assert boss.full_name not in resp.text
    assert (await db.get(WorkerRequest, created["id"])).status == "resolved"


async def test_home_pay_names_owed_days_only(client, db, make_worker, switch_on):
    """«БХ-5»: with no «Виплати ведуться з» the cabinet at home is told of no
    debt; with one, of the days on or after it."""
    worker = await _armed(make_worker, db, full_name="Коваль Остап")
    foreman = await make_worker("sub_admin")
    for back in (5, 2):
        shift = Shift(
            foreman_id=foreman.id,
            date=now_kyiv().date() - timedelta(days=back),
            status="closed",
            submitted_at=now_kyiv(),
        )
        db.add(shift)
        await db.flush()
        db.add(
            Attendance(
                shift_id=shift.id,
                worker_id=worker.id,
                is_present=True,
                hours=8,
                minutes=0,
                spec_code=worker.specialization,
            )
        )
    settings = await home_login.payments.payroll_settings(db)
    settings.payouts_from = None
    await db.flush()
    headers = await _home_cookie(db, worker)

    off = (await client.get("/api/v1/home/pay", headers=headers)).json()["data"]
    assert (off["unpaid"], off["debt"]["days"], off["payouts_from"]) == ([], 0, None)

    settings.payouts_from = now_kyiv().date() - timedelta(days=3)
    await db.flush()
    on = (await client.get("/api/v1/home/pay", headers=headers)).json()["data"]
    assert [d["date"] for d in on["unpaid"]] == [
        (now_kyiv().date() - timedelta(days=2)).isoformat()
    ]
    assert on["debt"]["days"] == 1


# ---------------------------------------------------------------------------
# 10: fails closed; the day's ceiling
# ---------------------------------------------------------------------------


async def test_the_home_door_fails_closed_without_redis(
    client, db, make_worker, switch_on, outbox, monkeypatch
):
    worker = await _armed(make_worker, db)
    read: list[str] = []
    real_find = home_login._find_by_contact

    async def watch(contact, db_):
        read.append(contact)
        return await real_find(contact, db_)

    async def down():
        raise ConnectionError("redis is down")

    monkeypatch.setattr(home_login, "_find_by_contact", watch)
    monkeypatch.setattr(home_login.redis_client, "ping", down)

    resp = await _login(client, worker)

    assert resp.status_code == 503
    assert resp.json()["detail"] == home_login.UNAVAILABLE
    assert read == [], "the account is not read before Redis answers"
    assert outbox.sent == []


async def test_the_home_door_fails_closed_when_redis_dies_mid_login(
    client, db, make_worker, switch_on, outbox, monkeypatch
):
    """The ping answered, the password was right, and the poll record cannot be written."""
    worker = await _armed(make_worker, db)
    real_set = home_login.redis_client.set

    async def poll_record_fails(name, *args, **kwargs):
        if str(name).startswith("home:poll:"):
            raise RedisConnectionError("redis went away")
        return await real_set(name, *args, **kwargs)

    monkeypatch.setattr(home_login.redis_client, "set", poll_record_fails)

    resp = await _login(client, worker)

    assert resp.status_code == 503
    assert resp.json()["detail"] == home_login.UNAVAILABLE
    assert hs.HOME_NONCE_COOKIE not in resp.cookies
    assert outbox.sent == [], "no prompt for a request that cannot be confirmed"
    monkeypatch.setattr(home_login.redis_client, "set", real_set)
    assert [k async for k in redis_client.scan_iter("home:confirm:*")] == []


@pytest.mark.parametrize("step", ["read", "claim"])
async def test_the_login_status_fails_closed_without_redis(
    client, db, make_worker, switch_on, outbox, fake_bot, monkeypatch, step
):
    """Redis gone at the poll: 503, no cookie, no session row — at the first read
    and at the GETDEL that would spend an approved request."""
    worker = await _armed(make_worker, db)
    started = await _login(client, worker)
    await auth_bot.callback_home_login(
        _press(worker.tg_chat_id, home_login.CALLBACK_OK + _confirm_token(outbox))
    )

    async def down(*args, **kwargs):
        raise RedisConnectionError("redis went away")

    if step == "read":
        monkeypatch.setattr(home_login, "redis_get_str", down)
    else:
        monkeypatch.setattr(home_login.redis_client, "getdel", down)

    answer = await _poll(client, started)

    assert answer.status_code == 503
    assert answer.json()["detail"] == home_login.UNAVAILABLE
    assert hs.HOME_COOKIE not in answer.cookies
    assert await _rows(db, worker.id) == []


async def test_ten_misses_from_ten_addresses_close_the_account_for_the_day(
    client, db, make_worker, switch_on, outbox
):
    worker = await _armed(make_worker, db)
    for n in range(home_login.MAX_MISSES_PER_DAY):
        resp = await _login(client, worker, "не-вгадав", ip=f"192.0.2.{n + 10}")
        assert resp.status_code == 404
    await telegram_service.wait_for_detached_sends()

    right = await _login(client, worker, HOME_PASSWORD, ip="192.0.2.200")

    assert right.status_code == 404, "closed until midnight, even with the right password"
    told = [m for m in outbox.sent if m[0] == worker.tg_chat_id]
    assert len(told) == 1 and "закрито до півночі" in told[0][1]
    assert 0 < await redis_client.ttl(f"home:day:{worker.id}") <= 24 * 3600


# ---------------------------------------------------------------------------
# 11 and the rest: no api.telegram.org; the e2e log; the switch; /auth/identify
# ---------------------------------------------------------------------------


async def test_the_e2e_stack_delivers_the_home_confirm_to_the_log_only(
    client, db, make_worker, switch_on, outbox, monkeypatch
):
    delivered: list[tuple[str, str]] = []
    monkeypatch.setattr(e2e_two_factor, "enabled", lambda: True)
    monkeypatch.setattr(
        e2e_two_factor, "deliver", lambda chat, token: delivered.append((chat, token)) or True
    )
    worker = await _armed(make_worker, db)

    resp = await _login(client, worker)

    assert resp.status_code == 200, resp.text
    assert outbox.sent == []
    [(chat, token)] = delivered
    assert chat == worker.tg_chat_id
    assert await redis_client.get(f"home:confirm:{token}") == resp.json()["poll_token"]


async def test_the_switch_on_system_is_manage_system_and_journalled(
    client, db, make_worker, auth_cookie
):
    await _switch(db, False)
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")

    refused = await client.put(SWITCH, json={"enabled": True}, headers=auth_cookie(foreman))
    assert refused.status_code == 403

    resp = await client.put(SWITCH, json={"enabled": True}, headers=auth_cookie(director))
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["enabled"] is True
    assert resp.json()["data"]["updated_by"] == director.full_name
    state = await client.get(SWITCH, headers=auth_cookie(director))
    assert state.json()["data"]["enabled"] is True
    line = (
        await db.execute(
            select(AdminActionLog).where(
                AdminActionLog.admin_name == director.full_name,
                AdminActionLog.action_type == home_login.SWITCH_JOURNAL,
            )
        )
    ).scalar_one()
    assert line.description == "Увімкнув вхід з дому для працівників"


@pytest.mark.parametrize("on", [True, False])
async def test_identify_ships_the_plants_flag_on_every_answer(client, db, make_worker, on):
    await _switch(db, on)
    worker = await make_worker("worker", phone=_phone())
    boss = await make_worker("sub_admin", phone=_phone())
    for contact in (worker.phone, boss.phone, _phone()):
        resp = await client.post("/api/v1/auth/identify", json={"contact": contact})
        assert resp.status_code == 200, resp.text
        assert resp.json()["home_login"] is on


async def test_logout_ends_this_session_only(client, db, make_worker, switch_on):
    worker = await _armed(make_worker, db)
    leaving, staying = await _two_sessions(db, worker)
    resp = await client.post("/api/v1/home/logout", headers=leaving)
    assert resp.status_code == 200
    assert "home_code=" in resp.headers.get("set-cookie", "")
    assert (await client.get(CHECK, headers=leaving)).status_code == 401
    assert (await client.get(CHECK, headers=staying)).status_code == 200
