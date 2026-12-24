"""A worker signs in from a known phone («СК-30», P-58, M2-21 F1, CWE-1390).

The phone is a little object that keeps the one cookie a real phone keeps across
sessions: `client` forgets every Set-Cookie between requests, so what travels is
exactly what is asserted here. Three channels can vouch for a new phone; each one
has its own block, and the blocks at the end are the things that outlive a login.
"""

import ast
import html
import json
import os
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio

# auth_bot refuses to import without a token; the fake bot below never uses it.
os.environ.setdefault("AUTH_BOT_TOKEN", "123456:TEST-TOKEN")

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import auth_bot
import services.telegram_service as tg
from core.permissions import Permission
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    Role,
    RolePermission,
    Worker,
    WorkerDevice,
    WorkerJournalEntry,
    WorkerSession,
    Workplace,
)
from main import CONSTRAINT_MESSAGES
from services import power_watch, telegram_binding, worker_devices
from services.auth_service import PROMOTED_BY_A_CODE
from services.spec_order import spec_priority_map, spec_rank
from services.ws_manager import manager

pytestmark = pytest.mark.db

LOGIN = "/api/v1/auth/login"
STATUS = "/api/v1/auth/device-status"
DEVICES = "/api/v1/auth/devices"
PROFILE = "/api/v1/auth/profile"
PIN = "/api/v1/auth/station-pin"
PHONES = "/api/v1/admin/devices/phones"
PANEL = "/api/v1/foreman/device-requests"
TELEGRAM_LINK = "/api/v1/auth/profile/telegram-link"
SCREEN = "station-sk30"
WALL = "wall-sk30"
ANDROID = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/120 Mobile"


class Screen:
    def __init__(self) -> None:
        self.frames: list[dict] = []

    async def send_json(self, data: dict) -> None:
        self.frames.append(data)


class Phone:
    """What one handset holds: its device cookie, and its session while it has one."""

    def __init__(self) -> None:
        self.device: str | None = None
        self.session: str | None = None

    def headers(self) -> dict:
        jar = {"worker_device": self.device, "worker_code": self.session}
        cookie = "; ".join(f"{k}={v}" for k, v in jar.items() if v)
        return {"Cookie": cookie, "User-Agent": ANDROID} if cookie else {"User-Agent": ANDROID}

    def keep(self, resp) -> None:
        self.device = resp.cookies.get("worker_device") or self.device
        self.session = resp.cookies.get("worker_code") or self.session


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture
def screen(monkeypatch) -> Screen:
    live = Screen()
    monkeypatch.setitem(manager.screen_to_ws, SCREEN, live)
    monkeypatch.setitem(manager.screen_to_ws, WALL, live)
    return live


@pytest.fixture
def telegram(monkeypatch) -> list[tuple[str, str, dict | None]]:
    sent: list[tuple[str, str, dict | None]] = []

    async def record(chat_id, text, **kwargs):
        sent.append((str(chat_id), text, kwargs.get("reply_markup")))
        return True

    monkeypatch.setattr(tg, "send_message", record)
    return sent


@pytest.fixture(autouse=True)
def bot_sessions(db, monkeypatch):
    def factory() -> AsyncSession:
        return AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

    monkeypatch.setattr(auth_bot, "AsyncSessionLocal", factory)


class FakeBot:
    def __init__(self) -> None:
        self.answered: list[tuple[str | None, bool]] = []
        self.edited: list[str | None] = []
        self.markups: list = []
        self.sent: list[tuple[str, str]] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((str(chat_id), text))
        return SimpleNamespace(chat=SimpleNamespace(id=chat_id), message_id=1)

    async def answer_callback_query(self, callback_id, text=None, show_alert=False):
        self.answered.append((text, show_alert))

    async def edit_message_text(self, chat_id=None, message_id=None, text=None, **kwargs):
        self.edited.append(text)

    async def edit_message_reply_markup(self, chat_id=None, message_id=None, reply_markup=None):
        self.markups.append(reply_markup)


@pytest.fixture
def fake_bot(monkeypatch) -> FakeBot:
    fake = FakeBot()
    monkeypatch.setattr(auth_bot, "bot", fake)
    return fake


@pytest_asyncio.fixture(autouse=True)
async def clean_limits():
    """The limits this file runs into on purpose; conftest clears `rl:*` once a session."""
    for pattern in ("rl:device_status*", "rl:auth_login*", "rl:telegram_link:*", "dev:flood:*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)


def _contact() -> str:
    return f"+38067{uuid.uuid4().int % 10_000_000:07d}"


def _chat() -> str:
    return str(2_000_000_000 + uuid.uuid4().int % 1_000_000_000)


def _press(chat: str, data: str) -> SimpleNamespace:
    text = "Хтось входить у ваш кабінет"
    return SimpleNamespace(
        id="cb",
        data=data,
        message=SimpleNamespace(
            chat=SimpleNamespace(id=int(chat)), message_id=7, html_text=text, text=text
        ),
    )


async def _table(db) -> Workplace:
    table = Workplace(
        code=f"t_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(table)
    await db.flush()
    return table


async def _wall_code() -> str:
    session_id = f"wq-{uuid.uuid4().hex[:12]}"
    await manager.sessions.assign(session_id, WALL)
    return session_id


async def _table_code(table: Workplace) -> str:
    session_id = f"tq-{uuid.uuid4().hex[:12]}"
    await manager.sessions.assign(session_id, SCREEN, workplace_code=table.code)
    return session_id


async def _login(client, phone: Phone, contact: str, code: str, **body):
    resp = await client.post(
        LOGIN, json={"session_id": code, "contact_info": contact, **body}, headers=phone.headers()
    )
    phone.keep(resp)
    return resp


async def _signed_in(client, contact: str, phone: Phone | None = None) -> Phone:
    """A phone that has just logged in as this person: their first, or a trusted one."""
    phone = phone or Phone()
    resp = await _login(client, phone, contact, await _wall_code())
    assert resp.json()["status"] == "success", resp.text
    return phone


async def _rows(db, worker_id: int) -> list[WorkerDevice]:
    return list(
        (
            await db.execute(
                select(WorkerDevice)
                .where(WorkerDevice.worker_id == worker_id)
                .order_by(WorkerDevice.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def _sessions(db, worker_id: int) -> list[WorkerSession]:
    return list(
        (
            await db.execute(
                select(WorkerSession)
                .where(WorkerSession.worker_id == worker_id)
                .order_by(WorkerSession.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def _journal(db, worker_id: int) -> list[str]:
    return list(
        (
            await db.execute(
                select(WorkerJournalEntry.details)
                .where(WorkerJournalEntry.worker_id == worker_id)
                .order_by(WorkerJournalEntry.id)
            )
        )
        .scalars()
        .all()
    )


async def _asks(client, contact: str) -> tuple[Phone, str, str]:
    """A person's new phone asking for access: (phone, request id, the held code)."""
    phone = Phone()
    code = await _wall_code()
    resp = await _login(client, phone, contact, code)
    assert resp.json()["status"] == "confirm_device", resp.text
    return phone, resp.json()["request_id"], code


async def _bundle(db, code: str, rights: list[Permission], rank: int) -> str:
    db.add(
        Role(
            code=code,
            label_uk="Старший",
            rank=rank,
            display_order=941,
            is_builtin=False,
            is_management=False,
            long_session=False,
            is_post_base=True,
        )
    )
    for right in rights:
        db.add(RolePermission(role_code=code, permission_code=right.value))
    await db.flush()
    await refresh_roles(db)
    return code


# ---------------------------------------------------------------------------
# (ii) The first phone, and (i) coming back on it
# ---------------------------------------------------------------------------


async def test_the_first_phone_is_trusted_with_no_extra_step(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    table = await _table(db)
    phone = Phone()

    resp = await _login(client, phone, contact, await _table_code(table))

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "success"
    assert resp.json()["seated"] is True
    assert "worker_code" in resp.cookies
    [row] = await _rows(db, welder.id)
    assert row.trusted_by == "first"
    assert row.trusted_at is not None
    assert row.label == "Chrome на Android"
    assert row.place == f"стіл {table.code}"
    [session] = await _sessions(db, welder.id)
    assert session.device_id == row.id
    assert await _journal(db, welder.id) == [
        f"Перший телефон прив'язано: Chrome на Android, стіл {table.code}"
    ]


async def test_the_device_cookie_is_long_lived_and_out_of_reach_of_a_page(
    client, make_worker, screen
):
    contact = _contact()
    await make_worker("worker", specialization="welder", phone=contact)

    resp = await _login(client, Phone(), contact, await _wall_code())

    [cookie] = [c for c in resp.headers.get_list("set-cookie") if c.startswith("worker_device=")]
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    assert f"Max-Age={400 * 24 * 60 * 60}" in cookie
    # 128 random bits, and only their hash is on the row.
    token = cookie.split(";")[0].split("=", 1)[1]
    assert worker_devices.readable_token(token) == token


async def test_only_the_hash_is_stored_and_it_names_the_person(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    phone = await _signed_in(client, contact)

    [row] = await _rows(db, welder.id)

    assert phone.device is not None
    assert phone.device not in row.token_hash
    assert row.token_hash == worker_devices.token_hash(welder.id, phone.device)


async def test_a_known_phone_logs_in_as_before_and_is_stamped(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    phone = await _signed_in(client, contact)
    [row] = await _rows(db, welder.id)
    earlier = now_kyiv() - timedelta(days=2)
    await db.execute(
        update(WorkerDevice).where(WorkerDevice.id == row.id).values(last_seen_at=earlier)
    )

    resp = await _login(client, phone, contact, await _wall_code())

    assert resp.json()["status"] == "success"
    [row] = await _rows(db, welder.id)
    assert row.last_seen_at > earlier
    assert len(await _sessions(db, welder.id)) == 2
    # Each login gives the cookie another 400 days.
    assert resp.cookies.get("worker_device") == phone.device


async def test_a_lent_phone_keeps_its_owners_trust(client, db, make_worker, screen):
    """One phone, one cookie, whoever signs in on it: a colleague's phone that
    lent itself for a morning must not become a stranger to its owner."""
    owner_contact, borrower_contact = _contact(), _contact()
    owner = await make_worker("worker", specialization="welder", phone=owner_contact)
    await make_worker("worker", specialization="welder", phone=borrower_contact)
    await _signed_in(client, borrower_contact)  # the borrower's own phone, at home today
    phone = await _signed_in(client, owner_contact)
    cookie = phone.device

    lent = await _login(client, phone, borrower_contact, await _wall_code())
    assert lent.json()["status"] == "confirm_device"
    assert phone.device == cookie

    back = await _login(client, phone, owner_contact, await _wall_code())
    assert back.json()["status"] == "success"
    assert len(await _rows(db, owner.id)) == 1


async def test_a_management_login_writes_no_phone(client, db, make_worker, screen):
    contact = _contact()
    boss = await make_worker("super_admin", phone=contact, password_hash="x" * 60)

    resp = await _login(client, Phone(), contact, await _wall_code())

    assert resp.status_code == 403, resp.text
    assert await _rows(db, boss.id) == []


# ---------------------------------------------------------------------------
# (iii) A new phone gets no session
# ---------------------------------------------------------------------------


async def test_a_new_phone_gets_no_session_and_spends_no_code(
    client, db, make_worker, screen, telegram
):
    """F1 itself: a number and a live code are no longer somebody."""
    contact, chat = _contact(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    await _signed_in(client, contact)
    sessions_before = len(await _sessions(db, welder.id))
    code = await _wall_code()
    frames_before = len(screen.frames)
    stranger = Phone()

    resp = await _login(client, stranger, contact, code)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "confirm_device"
    assert body["via"] == "telegram"
    assert body["title"] == "Новий телефон - потрібне підтвердження"
    assert "Telegram" in body["line"]
    assert "worker_code" not in resp.cookies
    assert resp.cookies.get("worker_device") == stranger.device
    assert len(await _sessions(db, welder.id)) == sessions_before
    assert await manager.sessions.get(code) is not None
    assert len(screen.frames) == frames_before
    rows = await _rows(db, welder.id)
    assert [r.trusted_by for r in rows] == ["first", None]
    # The request holds the code and the contact, for ten minutes.
    key = f"dev:confirm:{body['request_id']}"
    held = json.loads(await redis_client.get(key))
    assert held["s"] == code
    assert held["c"] == contact
    assert 0 < await redis_client.ttl(key) <= 600
    # The chat is asked in the design's words.
    [(sent_to, text, markup)] = telegram
    assert sent_to == chat
    assert text == (
        "Хтось входить у ваш кабінет з нового телефону (Chrome на Android, екран у цеху). Це ви?"
    )
    words = [b["text"] for row in markup["inline_keyboard"] for b in row]
    assert words == ["Так, це я", "Ні"]


async def test_a_person_with_no_chat_is_pointed_at_the_old_phone(
    client, make_worker, screen, telegram
):
    contact = _contact()
    await make_worker("worker", specialization="welder", phone=contact)
    await _signed_in(client, contact)

    resp = await _login(client, Phone(), contact, await _wall_code())

    assert resp.json()["via"] == "device"
    assert "Пристрої" in resp.json()["line"]
    assert telegram == []


async def test_a_chat_that_stayed_empty_is_not_named_to_the_phone(
    client, make_worker, screen, monkeypatch
):
    contact = _contact()
    await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=_chat())
    await _signed_in(client, contact)

    async def refuses(*args, **kwargs):
        return False

    monkeypatch.setattr(tg, "send_message", refuses)
    phone = Phone()
    resp = await _login(client, phone, contact, await _wall_code())
    assert resp.json()["via"] == "device"

    polled = await client.get(f"{STATUS}/{resp.json()['request_id']}", headers=phone.headers())
    assert polled.json()["via"] == "device"


async def test_a_rescan_keeps_one_question_with_the_fresh_code_in_it(
    client, db, make_worker, screen, telegram
):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=_chat())
    await _signed_in(client, contact)
    phone, request_id, _ = await _asks(client, contact)
    fresh = await _wall_code()

    again = await _login(client, phone, contact, fresh)

    assert again.json()["request_id"] == request_id
    assert len(telegram) == 1
    assert len(await _rows(db, welder.id)) == 2
    held = await worker_devices.load_request(request_id)
    assert held is not None
    assert held.session_id == fresh


async def test_a_password_account_without_a_password_is_no_table_login(
    client, db, make_worker, screen
):
    # «СК-54» retired the keeper's stamp that let such an account in at a
    # table: the table refuses it with the code road and leaves the hour alone.
    contact = _contact()
    promoted = await make_worker("sub_admin", phone=contact, password_hash=None, tg_chat_id=None)
    stamp = now_kyiv() + timedelta(minutes=15)
    promoted.first_password_open_until = stamp
    await db.flush()

    resp = await _login(client, Phone(), contact, await _wall_code())

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == PROMOTED_BY_A_CODE
    await db.refresh(promoted)
    assert promoted.first_password_open_until is not None


async def test_redis_down_refuses_a_new_phone_and_says_so(client, make_worker, screen, monkeypatch):
    contact = _contact()
    await make_worker("worker", specialization="welder", phone=contact)
    await _signed_in(client, contact)

    async def down(*args, **kwargs):
        raise ConnectionError("redis")

    monkeypatch.setattr(worker_devices.redis_client, "incr", down)

    resp = await _login(client, Phone(), contact, await _wall_code())

    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"] == worker_devices.NO_CONFIRMATION


# ---------------------------------------------------------------------------
# The poll
# ---------------------------------------------------------------------------


async def test_the_poll_waits_and_keeps_the_code_alive(client, make_worker, screen, monkeypatch):
    contact = _contact()
    await make_worker("worker", specialization="welder", phone=contact)
    await _signed_in(client, contact)
    phone, request_id, code = await _asks(client, contact)
    claimed: list[str] = []
    real = manager.claim_session

    async def spy(session_id: str) -> bool:
        claimed.append(session_id)
        return await real(session_id)

    monkeypatch.setattr(manager, "claim_session", spy)

    resp = await client.get(f"{STATUS}/{request_id}", headers=phone.headers())

    assert resp.status_code == 200
    assert resp.json()["status"] == "pending"
    assert resp.json()["via"] == "device"
    assert claimed == [code]
    assert "worker_code" not in resp.cookies


async def test_only_the_phone_that_asked_can_complete_the_login(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)
    await _age(db, welder.id)
    done = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=old.headers()
    )
    assert done.status_code == 200, done.text
    before = len(await _sessions(db, welder.id))
    thief = Phone()
    thief.device = worker_devices.new_token()

    for headers in ({}, thief.headers()):
        resp = await client.get(f"{STATUS}/{request_id}", headers=headers)
        assert resp.json() == {
            "status": "expired",
            "detail": "Відскануйте код ще раз",
            "trusted": False,
        }
        assert "worker_code" not in resp.cookies
    assert len(await _sessions(db, welder.id)) == before


async def test_an_unknown_request_sounds_like_a_dead_one(client):
    for request_id in ("nonsense", worker_devices.new_token()):
        resp = await client.get(f"{STATUS}/{request_id}")
        assert resp.status_code == 200
        assert resp.json()["status"] == "expired"
        assert resp.json()["trusted"] is False


async def test_a_yes_after_the_code_died_means_the_next_scan_logs_in_at_once(
    client, db, make_worker, screen
):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    phone, request_id, code = await _asks(client, contact)
    await _age(db, welder.id)
    await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=old.headers()
    )
    await manager.sessions.consume(code)

    resp = await client.get(f"{STATUS}/{request_id}", headers=phone.headers())

    assert resp.json() == {
        "status": "expired",
        "detail": "Відскануйте код ще раз",
        "trusted": True,
    }
    assert "worker_code" not in resp.cookies
    assert phone.device is not None

    rescan = await _login(client, phone, contact, await _wall_code())
    assert rescan.json()["status"] == "success"
    assert len(await _rows(db, welder.id)) == 2


async def test_a_confirmed_poll_completes_once(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    phone, request_id, _ = await _asks(client, contact)
    await _age(db, welder.id)
    await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=old.headers()
    )
    before = len(await _sessions(db, welder.id))

    first = await client.get(f"{STATUS}/{request_id}", headers=phone.headers())
    second = await client.get(f"{STATUS}/{request_id}", headers=phone.headers())

    assert first.json()["status"] == "success"
    assert "worker_code" in first.cookies
    assert second.json()["status"] == "expired"
    sessions = await _sessions(db, welder.id)
    assert len(sessions) == before + 1
    rows = await _rows(db, welder.id)
    assert sessions[-1].device_id == rows[-1].id
    assert sessions[-1].proved_at is not None


async def test_a_refused_person_cannot_complete_after_the_yes(client, db, make_worker, screen):
    """Between the yes and the poll the person may have been archived."""
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    phone, request_id, _ = await _asks(client, contact)
    await _age(db, welder.id)
    await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=old.headers()
    )
    welder_id = welder.id
    before = len(await _sessions(db, welder_id))
    welder.archived_at = now_kyiv()
    await db.flush()

    resp = await client.get(f"{STATUS}/{request_id}", headers=phone.headers())

    assert resp.json()["status"] == "expired"
    assert "worker_code" not in resp.cookies
    assert len(await _sessions(db, welder_id)) == before


async def test_the_table_code_held_through_a_wait_seats_the_person(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    await _age(db, welder.id)
    table = await _table(db)
    phone = Phone()
    asked = await _login(client, phone, contact, await _table_code(table))
    assert asked.json()["status"] == "confirm_device"
    await client.post(
        f"{DEVICES}/requests/{asked.json()['request_id']}",
        json={"answer": "add"},
        headers=old.headers(),
    )

    resp = await client.get(f"{STATUS}/{asked.json()['request_id']}", headers=phone.headers())

    assert resp.json()["status"] == "success"
    assert resp.json()["seated"] is True


# ---------------------------------------------------------------------------
# Channel one: the bound chat
# ---------------------------------------------------------------------------


async def test_the_chat_says_yes_then_replaces_the_old_phone(
    client, db, make_worker, screen, telegram, fake_bot
):
    contact, chat = _contact(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    old = await _signed_in(client, contact)
    phone, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(chat, f"devc:yes:{request_id}"))

    # «Так, це я» alone trusts nothing: it opens the two ways of saying yes.
    assert [r.trusted_by for r in await _rows(db, welder.id)] == ["first", None]
    [markup] = fake_bot.markups
    words = [b.text for row in markup.keyboard for b in row]
    assert words == ["Замінити телефон", "Додати другий", "Ні"]

    await auth_bot.callback_device_request(_press(chat, f"devc:rep:{request_id}"))

    first, second = await _rows(db, welder.id)
    assert second.trusted_by == "telegram"
    assert first.revoked_reason == "Замінено новим телефоном"
    assert any("Телефон замінено, старий забуто." in (t or "") for t in fake_bot.edited)
    # The old phone's session ended with it.
    gone = await client.get("/api/v1/auth/sessions", headers=old.headers())
    assert gone.status_code == 401
    # The new phone completes the login.
    resp = await client.get(f"{STATUS}/{request_id}", headers=phone.headers())
    assert resp.json()["status"] == "success"
    assert "worker_code" in resp.cookies


async def test_the_chat_adds_a_second_phone(client, db, make_worker, screen, telegram, fake_bot):
    contact, chat = _contact(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    old = await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(chat, f"devc:add:{request_id}"))

    first, second = await _rows(db, welder.id)
    assert second.trusted_by == "telegram"
    assert first.revoked_at is None
    still = await client.get("/api/v1/auth/sessions", headers=old.headers())
    assert still.status_code == 200


async def test_the_chat_says_no_and_the_chief_is_told(
    client, db, make_worker, screen, telegram, fake_bot
):
    contact, chat, chief_chat = _contact(), _chat(), _chat()
    welder = await make_worker(
        "worker",
        specialization="welder",
        phone=contact,
        tg_chat_id=chat,
        full_name="Зварник Сидоренко",
    )
    await make_worker("super_admin", tg_chat_id=chief_chat)
    await _signed_in(client, contact)
    phone, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(chat, f"devc:no:{request_id}"))

    _, second = await _rows(db, welder.id)
    assert second.revoked_reason == "Вхід відхилено"
    assert second.trusted_at is None
    assert any("Вхід з нового телефону відхилено" in line for line in await _journal(db, welder.id))
    told = [text for to, text, _ in telegram if to == chief_chat]
    assert told == ["Хтось намагався увійти як Зварник Сидоренко з нового телефону - відхилено"]
    # The phone hears it on its next poll.
    resp = await client.get(f"{STATUS}/{request_id}", headers=phone.headers())
    assert resp.json()["status"] == "denied"
    assert "відхилено" in resp.json()["detail"]
    assert "worker_code" not in resp.cookies


async def test_a_press_from_another_chat_changes_nothing(
    client, db, make_worker, screen, telegram, fake_bot
):
    contact, chat = _contact(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(_chat(), f"devc:rep:{request_id}"))

    assert [r.trusted_by for r in await _rows(db, welder.id)] == ["first", None]
    assert fake_bot.answered == [("Цей запит належить іншому акаунту.", True)]


async def test_a_second_press_is_told_it_was_answered(
    client, make_worker, screen, telegram, fake_bot
):
    contact, chat = _contact(), _chat()
    await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(chat, f"devc:add:{request_id}"))
    await auth_bot.callback_device_request(_press(chat, f"devc:no:{request_id}"))

    assert fake_bot.answered[-1] == ("На цей запит уже відповіли", True)


async def test_an_unknown_action_and_a_dead_request_are_said(
    client, make_worker, screen, telegram, fake_bot
):
    await auth_bot.callback_device_request(_press(_chat(), "devc:maybe:x"))
    assert fake_bot.answered[-1] == ("Невідома дія.", True)

    gone = worker_devices.new_token()
    await auth_bot.callback_device_request(_press(_chat(), f"devc:yes:{gone}"))
    assert fake_bot.answered[-1] == (worker_devices.REQUEST_GONE, True)


# ---------------------------------------------------------------------------
# Channel two: the old phone
# ---------------------------------------------------------------------------


async def test_the_old_phone_sees_the_request_and_adds(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)
    await _age(db, welder.id)

    listed = await client.get(DEVICES, headers=old.headers())

    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["can_answer"] is True
    [asked] = body["requests"]
    assert asked["request_id"] == request_id
    assert asked["label"] == "Chrome на Android"
    assert asked["place"] == "екран у цеху"

    done = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=old.headers()
    )

    assert done.json() == {
        "status": "success",
        "result": "trusted",
        "replaced": 0,
        "ended_self": False,
        "chat_gone": False,
    }
    assert (await _rows(db, welder.id))[1].trusted_by == "device"
    assert (await client.get(DEVICES, headers=old.headers())).json()["requests"] == []


async def test_replacing_from_the_old_phone_ends_the_old_phone(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)
    await _age(db, welder.id)

    done = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "replace"}, headers=old.headers()
    )

    assert done.json()["replaced"] == 1
    assert done.json()["ended_self"] is True
    cleared = [c for c in done.headers.get_list("set-cookie") if c.startswith("worker_code=")]
    assert cleared and "Max-Age=0" in cleared[0]
    first, second = await _rows(db, welder.id)
    assert first.revoked_at is not None
    assert second.trusted_by == "device"
    assert (await client.get(DEVICES, headers=old.headers())).status_code == 401


async def test_a_session_with_no_known_phone_cannot_answer(
    client, make_worker, device_cookie, screen
):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)
    # What a pre-deploy cookie is: a live session with no phone behind it.
    legacy = await device_cookie(welder)

    listed = await client.get(DEVICES, headers=legacy)
    assert listed.json()["can_answer"] is False
    assert listed.json()["requests"] == []

    resp = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=legacy
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "Це можна зробити лише зі знайомого телефону"


async def test_a_nobody_elses_request_is_answered_from_the_cabinet(client, db, make_worker, screen):
    contact, other_contact = _contact(), _contact()
    await make_worker("worker", specialization="welder", phone=contact)
    stranger = await make_worker("worker", specialization="welder", phone=other_contact)
    await _signed_in(client, contact)
    other = await _signed_in(client, other_contact)
    await _age(db, stranger.id)
    _, request_id, _ = await _asks(client, contact)

    resp = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=other.headers()
    )

    assert resp.status_code == 404, resp.text


# ---------------------------------------------------------------------------
# Channel three: the chief, and the foreman within his reach
# ---------------------------------------------------------------------------


async def test_the_chief_vouches_and_the_row_names_him(
    client, db, make_worker, auth_cookie, screen
):
    contact = _contact()
    welder = await make_worker(
        "worker", specialization="welder", phone=contact, full_name="Зварник Коваль"
    )
    boss = await make_worker("super_admin")
    await _signed_in(client, contact)
    phone, request_id, _ = await _asks(client, contact)

    listed = await client.get(PHONES, headers=auth_cookie(boss))

    assert listed.status_code == 200, listed.text
    [asked] = [r for r in listed.json()["requests"] if r["worker_id"] == welder.id]
    assert asked["worker_name"] == "Зварник Коваль"
    assert asked["request_id"] == request_id
    known = [p for p in listed.json()["phones"] if p["worker_id"] == welder.id]
    assert [p["trusted_word"] for p in known] == ["перший вхід"]

    done = await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "replace"}, headers=auth_cookie(boss)
    )

    assert done.status_code == 200, done.text
    assert done.json() == {"status": "success", "result": "trusted", "replaced": 1}
    first, second = await _rows(db, welder.id)
    assert second.trusted_by == f"chief:{boss.id}"
    assert first.revoked_at is not None
    resp = await client.get(f"{STATUS}/{request_id}", headers=phone.headers())
    assert resp.json()["status"] == "success"


async def test_the_chiefs_routes_need_the_right(client, make_worker, auth_cookie, screen):
    contact = _contact()
    await make_worker("worker", specialization="welder", phone=contact)
    bystander = await make_worker("worker", specialization="welder")
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)
    headers = auth_cookie(bystander)

    assert (await client.get(PHONES, headers=headers)).status_code == 403
    answered = await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "add"}, headers=headers
    )
    assert answered.status_code == 403
    assert (await client.delete(f"{PHONES}/1", headers=headers)).status_code == 403


async def test_the_chiefs_refusal_tells_the_others_not_himself(
    client, db, make_worker, auth_cookie, screen, telegram
):
    contact, own_chat, other_chat = _contact(), _chat(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    boss = await make_worker("super_admin", tg_chat_id=own_chat)
    await make_worker("super_admin", tg_chat_id=other_chat)
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    done = await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "deny"}, headers=auth_cookie(boss)
    )

    assert done.json()["result"] == "denied"
    assert (await _rows(db, welder.id))[1].revoked_at is not None
    assert own_chat not in {to for to, _, _ in telegram}
    assert other_chat in {to for to, _, _ in telegram}


async def test_a_request_and_a_phone_carry_the_rank_of_the_post(client, db, make_worker, screen):
    """«посада → прізвище → id»: the screens cannot keep that order without the post."""
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    code = await _bundle(db, "post_sk30_rank", [Permission.MANAGE_DEVICES], rank=4)
    keeper = await make_worker(code, tg_chat_id=_chat())
    await _signed_in(client, contact)
    await _asks(client, contact)

    rank = spec_rank(await spec_priority_map(db), welder)
    assert [row["spec_order"] for row in await worker_devices.chief_requests(db, keeper)] == [rank]
    assert [
        row["spec_order"] for row in await worker_devices.plant_phones(db, keeper, welder.id)
    ] == [rank]


def test_the_old_phone_is_sent_to_the_button_that_exists():
    """The dashboard's button reads «Мій профіль», and a worker looks for those words."""
    assert "«Мій профіль» → «Пристрої»" in worker_devices.VIA_LINES[worker_devices.VIA_DEVICE]


async def test_a_hidden_person_stays_hidden_from_a_chief_below_the_stealth_gate(
    client, db, make_worker, screen
):
    """The sibling write's two gates: the stealth rule answers as a dead id does."""
    contact = _contact()
    hidden = await make_worker("worker", specialization="welder", phone=contact, is_hidden=True)
    code = await _bundle(db, "post_sk30_a", [Permission.MANAGE_DEVICES], rank=4)
    keeper = await make_worker(code, tg_chat_id=_chat())
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    assert await worker_devices.chief_requests(db, keeper) == []
    assert await worker_devices.plant_phones(db, keeper, hidden.id) == []
    with pytest.raises(worker_devices.HTTPException) as refused:
        await worker_devices.load_for_chief(db, keeper, request_id, None)
    assert refused.value.status_code == 404


async def test_a_request_from_above_the_chiefs_rank_is_refused(client, db, make_worker, screen):
    contact = _contact()
    # Rank 3 on a QR bundle: since «СК-54» a password account never signs in
    # at a table, so the person above the chief is a QR post of higher rank.
    above = await _bundle(db, "post_sk30_b_above", [], rank=3)
    await make_worker(above, phone=contact, tg_chat_id=_chat())
    code = await _bundle(db, "post_sk30_b", [Permission.MANAGE_DEVICES], rank=2)
    keeper = await make_worker(code, tg_chat_id=_chat())
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    assert await worker_devices.chief_requests(db, keeper) == []
    with pytest.raises(worker_devices.HTTPException) as refused:
        await worker_devices.load_for_chief(db, keeper, request_id, None)
    assert refused.value.status_code == 403


async def test_nobody_vouches_for_their_own_new_phone_as_a_chief(client, db, make_worker, screen):
    contact = _contact()
    code = await _bundle(db, "post_sk30_c", [Permission.MANAGE_DEVICES], rank=1)
    keeper = await make_worker(code, phone=contact)
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    assert await worker_devices.chief_requests(db, keeper) == []
    with pytest.raises(worker_devices.HTTPException) as refused:
        await worker_devices.load_for_chief(db, keeper, request_id, None)
    assert refused.value.status_code == 403
    assert refused.value.detail == worker_devices.OWN_REQUEST


async def test_the_foreman_answers_for_his_own_people_only(
    client, db, make_worker, auth_cookie, screen
):
    contact, other_contact = _contact(), _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    await make_worker("worker", specialization="solderer", phone=other_contact)
    plant_code = await _bundle(
        db, "post_sk30_d", [Permission.SUBMIT_REPORTS, Permission.LEAD_EVERYONE], rank=3
    )
    lead = await make_worker(plant_code)
    narrow_code = await _bundle(db, "post_sk30_e", [Permission.SUBMIT_REPORTS], rank=3)
    narrow = await make_worker(narrow_code)
    await _signed_in(client, contact)
    phone, request_id, _ = await _asks(client, contact)

    # A holder of the panel with no people of his own sees nobody and answers nobody.
    assert (await client.get(PANEL, headers=auth_cookie(narrow))).json()["requests"] == []
    out_of_reach = await client.post(
        f"{PANEL}/{request_id}", json={"answer": "add"}, headers=auth_cookie(narrow)
    )
    assert out_of_reach.status_code == 404, out_of_reach.text

    listed = await client.get(PANEL, headers=auth_cookie(lead))
    assert [r["request_id"] for r in listed.json()["requests"]] == [request_id]

    done = await client.post(
        f"{PANEL}/{request_id}", json={"answer": "add"}, headers=auth_cookie(lead)
    )

    assert done.status_code == 200, done.text
    assert (await _rows(db, welder.id))[1].trusted_by == f"chief:{lead.id}"
    resp = await client.get(f"{STATUS}/{request_id}", headers=phone.headers())
    assert resp.json()["status"] == "success"


async def test_the_panel_needs_its_right(client, make_worker, auth_cookie):
    bystander = await make_worker("worker", specialization="welder")

    assert (await client.get(PANEL, headers=auth_cookie(bystander))).status_code == 403


# ---------------------------------------------------------------------------
# The list and «Забути пристрій»
# ---------------------------------------------------------------------------


async def test_the_cabinet_lists_the_phones_the_one_in_hand_first(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    phone, request_id, _ = await _asks(client, contact)
    await _age(db, welder.id)
    await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=old.headers()
    )
    await client.get(f"{STATUS}/{request_id}", headers=phone.headers())
    resp = await client.get(f"{STATUS}/{request_id}", headers=phone.headers())
    assert resp.json()["status"] == "expired"
    signed = await _login(client, phone, contact, await _wall_code())
    assert signed.json()["status"] == "success"

    listed = (await client.get(DEVICES, headers=phone.headers())).json()["devices"]

    assert listed[0]["is_current"] is True
    assert listed[0]["trusted_word"] == "зі старого телефону"
    assert listed[1]["trusted_word"] == "перший вхід"
    assert {"label", "place", "first_seen_at", "last_seen_at", "state"} <= set(listed[0])


async def test_forgetting_a_phone_ends_its_sessions(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    first = await _signed_in(client, contact)
    second, request_id, _ = await _asks(client, contact)
    await _age(db, welder.id)
    await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=first.headers()
    )
    polled = await client.get(f"{STATUS}/{request_id}", headers=second.headers())
    second.keep(polled)
    assert (await client.get(DEVICES, headers=first.headers())).status_code == 200

    first_row, _ = await _rows(db, welder.id)
    resp = await client.delete(f"{DEVICES}/{first_row.id}", headers=second.headers())

    assert resp.json() == {"status": "success", "ended_self": False, "chat_gone": False}
    first_row, _ = await _rows(db, welder.id)
    assert first_row.revoked_reason == "Ви забули цей пристрій"
    assert (await client.get(DEVICES, headers=first.headers())).status_code == 401
    assert (await client.get(DEVICES, headers=second.headers())).status_code == 200
    assert any("Пристрій забуто" in line for line in await _journal(db, welder.id))
    ended = [s for s in await _sessions(db, welder.id) if s.device_id == first_row.id]
    assert ended and all(s.revoked_reason == "Пристрій забуто" for s in ended)


async def test_forgetting_the_phone_in_hand_says_so_and_clears_the_session(
    client, db, make_worker, screen
):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    phone = await _signed_in(client, contact)
    [row] = await _rows(db, welder.id)

    resp = await client.delete(f"{DEVICES}/{row.id}", headers=phone.headers())

    assert resp.json()["ended_self"] is True
    cleared = [c for c in resp.headers.get_list("set-cookie") if c.startswith("worker_code=")]
    assert cleared and "Max-Age=0" in cleared[0]
    # The person has no phone left, so the same handset is a first use again and
    # the forgotten row stays as the record.
    phone.session = None
    again = await _login(client, phone, contact, await _wall_code())
    assert again.json()["status"] == "success"
    old, new = await _rows(db, welder.id)
    assert old.revoked_at is not None
    assert new.trusted_by == "first"


async def test_a_forgotten_phone_that_asks_again_is_a_new_request(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    phone, request_id, _ = await _asks(client, contact)
    await _age(db, welder.id)
    await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "deny"}, headers=old.headers()
    )

    again = await _login(client, phone, contact, await _wall_code())

    assert again.json()["status"] == "confirm_device"
    assert again.json()["request_id"] != request_id
    rows = await _rows(db, welder.id)
    assert len(rows) == 3
    assert rows[1].revoked_at is not None
    assert rows[2].token_hash == rows[1].token_hash


async def test_somebody_elses_phone_is_not_found_from_the_cabinet(client, db, make_worker, screen):
    contact, other_contact = _contact(), _contact()
    await make_worker("worker", specialization="welder", phone=contact)
    other = await make_worker("worker", specialization="welder", phone=other_contact)
    phone = await _signed_in(client, contact)
    await _signed_in(client, other_contact)
    [row] = await _rows(db, other.id)

    resp = await client.delete(f"{DEVICES}/{row.id}", headers=phone.headers())

    assert resp.status_code == 404
    assert (await _rows(db, other.id))[0].revoked_at is None


async def test_a_session_with_no_phone_cannot_forget_the_real_one(
    client, db, make_worker, device_cookie, screen
):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    await _signed_in(client, contact)
    [row] = await _rows(db, welder.id)

    resp = await client.delete(f"{DEVICES}/{row.id}", headers=await device_cookie(welder))

    assert resp.status_code == 403
    assert (await _rows(db, welder.id))[0].revoked_at is None


@pytest.mark.parametrize(
    "stored,read",
    [
        ("Забуто: Директор Іваненко", "Забуто керівництвом"),
        ("Забуто: Директор Гладчук-Переяславський Олександр", "Забуто керівництвом"),
        ("Ви забули цей пристрій", "Ви забули цей пристрій"),
        ("Замінено новим телефоном", "Замінено новим телефоном"),
    ],
)
async def test_a_phone_forgotten_before_the_sentence_names_nobody(
    client, db, make_worker, device_cookie, screen, stored, read
):
    """«Ж-15c»: a chief's forget used to store his full name. The rows stay as
    they are; the list reads them as the sentence stored today, for everybody."""
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    cookie = await device_cookie(welder)
    await _signed_in(client, contact)
    [row] = await _rows(db, welder.id)
    row.revoked_at, row.revoked_reason = now_kyiv(), stored
    await db.commit()

    resp = await client.get(DEVICES, headers=cookie)

    assert resp.status_code == 200, resp.text
    assert read in resp.text
    assert "Забуто: " not in resp.text and "Директор" not in resp.text


async def test_the_chief_forgets_a_phone_within_both_gates(
    client, db, make_worker, auth_cookie, screen
):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    boss = await make_worker("super_admin", full_name="Директор Іваненко")
    phone = await _signed_in(client, contact)
    [row] = await _rows(db, welder.id)

    resp = await client.delete(f"{PHONES}/{row.id}", headers=auth_cookie(boss))

    assert resp.status_code == 200, resp.text
    [row] = await _rows(db, welder.id)
    assert row.revoked_reason == worker_devices.REASON_FORGOTTEN_BY_CHIEF
    assert (await client.get(DEVICES, headers=phone.headers())).status_code == 401
    assert (
        await client.delete(f"{PHONES}/999999999", headers=auth_cookie(boss))
    ).status_code == 404
    logged = (
        (
            await db.execute(
                select(AdminActionLog.description).where(AdminActionLog.action_type == "Пристрої")
            )
        )
        .scalars()
        .all()
    )
    assert any(welder.full_name in line and "забуто" in line for line in logged)


async def test_a_list_is_for_the_owner_of_a_session_not_a_table(client, db, make_worker):
    welder = await make_worker("worker", specialization="welder")
    jti = WorkerSession(
        worker_id=welder.id,
        jti=uuid.uuid4().hex[:32],
        device_label="Стіл",
        station_code="w1_0",
        expires_at=now_kyiv() + timedelta(hours=1),
    )
    db.add(jti)
    await db.flush()
    from core.security import create_session_token

    token = create_session_token(welder, timedelta(hours=1), session_id=jti.jti)

    resp = await client.get(DEVICES, headers={"Cookie": f"worker_code={token}"})

    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# The morning race
# ---------------------------------------------------------------------------


async def test_the_morning_race_is_seen_and_undone_by_the_first_confirmation(
    client, db, make_worker, screen, telegram, fake_bot
):
    """The accepted residual, named: somebody signs in as X before X does. The
    journal shows it, and X's first confirmation forgets the phone that got in."""
    contact, chat = _contact(), _chat()
    x = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    early_bird = await _signed_in(client, contact)
    assert any("Перший телефон" in line for line in await _journal(db, x.id))

    real, request_id, _ = await _asks(client, contact)
    assert telegram[0][0] == chat
    await auth_bot.callback_device_request(_press(chat, f"devc:rep:{request_id}"))

    assert (await client.get(DEVICES, headers=early_bird.headers())).status_code == 401
    resp = await client.get(f"{STATUS}/{request_id}", headers=real.headers())
    assert resp.json()["status"] == "success"
    again = await _login(client, early_bird, contact, await _wall_code())
    assert again.json()["status"] == "confirm_device"


async def test_two_logins_racing_for_the_first_phone_leave_one(
    client, db, make_worker, screen, monkeypatch
):
    """The loser read «no trusted phone» before the winner committed."""
    contact = _contact()
    x = await make_worker("worker", specialization="welder", phone=contact)
    await _signed_in(client, contact)

    async def stale(*args) -> bool:
        return False

    monkeypatch.setattr(worker_devices, "_has_trusted", stale)

    resp = await _login(client, Phone(), contact, await _wall_code())

    assert resp.json()["status"] == "confirm_device"
    assert [r.trusted_by for r in await _rows(db, x.id)] == ["first", None]


async def test_the_second_tab_of_the_first_phone_is_not_a_new_phone(
    client, db, make_worker, screen, monkeypatch
):
    contact = _contact()
    x = await make_worker("worker", specialization="welder", phone=contact)
    phone = await _signed_in(client, contact)
    real = worker_devices._live_row
    reads = {"n": 0}

    async def racing(db_, digest):
        reads["n"] += 1
        return None if reads["n"] == 1 else await real(db_, digest)

    async def stale(*args) -> bool:
        return False

    monkeypatch.setattr(worker_devices, "_live_row", racing)
    monkeypatch.setattr(worker_devices, "_has_trusted", stale)

    resp = await _login(client, phone, contact, await _wall_code())

    assert resp.json()["status"] == "success"
    assert len(await _rows(db, x.id)) == 1


async def test_a_waiting_phone_is_the_first_when_the_rest_are_forgotten(
    client, db, make_worker, screen
):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    phone, _, _ = await _asks(client, contact)
    first_row, _ = await _rows(db, welder.id)
    await client.delete(f"{DEVICES}/{first_row.id}", headers=old.headers())

    resp = await _login(client, phone, contact, await _wall_code())

    assert resp.json()["status"] == "success"
    _, row = await _rows(db, welder.id)
    assert row.trusted_by == "first"


async def test_a_stale_waiting_row_is_closed_by_the_next_request(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    await _signed_in(client, contact)
    await _asks(client, contact)
    _, stale = await _rows(db, welder.id)
    await db.execute(
        update(WorkerDevice)
        .where(WorkerDevice.id == stale.id)
        .values(last_seen_at=now_kyiv() - timedelta(minutes=11))
    )

    await _asks(client, contact)

    _, stale, fresh = await _rows(db, welder.id)
    assert stale.revoked_reason == "Запит застарів"
    assert fresh.revoked_at is None


# ---------------------------------------------------------------------------
# The rate limits
# ---------------------------------------------------------------------------


async def test_the_poll_is_limited_per_request(client):
    limited, other = worker_devices.new_token(), worker_devices.new_token()
    await redis_client.set(f"rl:device_status:req:{limited}", 240, ex=600)

    assert (await client.get(f"{STATUS}/{limited}")).status_code == 429
    assert (await client.get(f"{STATUS}/{other}")).status_code == 200


async def test_new_requests_are_limited_per_person(client, make_worker, screen, telegram):
    contact = _contact()
    x = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=_chat())
    await _signed_in(client, contact)
    await redis_client.set(f"dev:flood:{x.id}", worker_devices.FLOOD_LIMIT, ex=600)

    resp = await _login(client, Phone(), contact, await _wall_code())

    assert resp.status_code == 429, resp.text
    assert resp.json()["detail"] == "Забагато запитів на новий телефон - спробуйте за 10 хвилин"
    assert telegram == []


async def test_a_waiting_phone_rescanning_does_not_spend_the_limit(
    client, make_worker, screen, telegram
):
    contact = _contact()
    x = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=_chat())
    await _signed_in(client, contact)
    phone, _, _ = await _asks(client, contact)
    await redis_client.set(f"dev:flood:{x.id}", worker_devices.FLOOD_LIMIT, ex=600)

    resp = await _login(client, phone, contact, await _wall_code())

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "confirm_device"


# ---------------------------------------------------------------------------
# The belt: F1's minimum
# ---------------------------------------------------------------------------


async def test_the_belt_holds_a_first_use_session_on_the_contacts_and_the_pin(
    client, db, make_worker, screen
):
    """A contact and a PIN outlive the session: the phone number alone must not buy them."""
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    phone = await _signed_in(client, contact)

    edit = await client.patch(PROFILE, json={"email": "x@example.com"}, headers=phone.headers())
    pin = await client.put(PIN, json={"pin": "4321"}, headers=phone.headers())

    assert edit.status_code == 403, edit.text
    assert edit.json()["detail"] == worker_devices.BELT_REFUSAL
    assert pin.status_code == 403, pin.text
    await db.refresh(welder)
    assert welder.email is None


async def test_the_belt_lets_go_after_two_hours(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    phone = await _signed_in(client, contact)
    past = now_kyiv() - timedelta(hours=2, minutes=1)
    await db.execute(
        update(WorkerSession).where(WorkerSession.worker_id == welder.id).values(created_at=past)
    )

    edit = await client.patch(PROFILE, json={"email": "y@example.com"}, headers=phone.headers())

    assert edit.status_code == 200, edit.text


async def test_a_first_phone_two_hours_old_opens_a_fresh_session(client, db, make_worker, screen):
    """Tomorrow's morning session on yesterday's first phone is not held."""
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    phone = await _signed_in(client, contact)
    await db.execute(
        update(WorkerDevice)
        .where(WorkerDevice.worker_id == welder.id)
        .values(trusted_at=now_kyiv() - timedelta(days=1))
    )

    edit = await client.put(PIN, json={"pin": "4321"}, headers=phone.headers())

    assert edit.status_code == 200, edit.text


async def test_a_vouched_phone_is_not_held_by_the_belt(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    old = await _signed_in(client, contact)
    phone, request_id, _ = await _asks(client, contact)
    await _age(db, welder.id)
    await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=old.headers()
    )
    phone.keep(await client.get(f"{STATUS}/{request_id}", headers=phone.headers()))

    edit = await client.patch(PROFILE, json={"email": "z@example.com"}, headers=phone.headers())

    assert edit.status_code == 200, edit.text


async def test_a_fresh_session_with_no_phone_behind_it_is_held(client, make_worker, device_cookie):
    welder = await make_worker("worker", specialization="welder")

    edit = await client.patch(
        PROFILE, json={"email": "w@example.com"}, headers=await device_cookie(welder)
    )

    assert edit.status_code == 403, edit.text


async def test_management_is_not_held_by_the_belt(client, make_worker, device_cookie):
    boss = await make_worker("super_admin")

    edit = await client.patch(
        PROFILE, json={"email": "b@example.com"}, headers=await device_cookie(boss)
    )

    assert edit.status_code == 200, edit.text


async def test_a_cookie_from_before_the_device_list_is_not_held(client, make_worker, auth_cookie):
    welder = await make_worker("worker", specialization="welder")

    edit = await client.patch(PROFILE, json={"email": "l@example.com"}, headers=auth_cookie(welder))

    assert edit.status_code == 200, edit.text


# ---------------------------------------------------------------------------
# The bot link asks for a known phone («СК-32» left the place for it)
# ---------------------------------------------------------------------------


async def test_a_known_phone_gets_the_bot_link(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    phone = await _signed_in(client, contact)
    await _age(db, welder.id)

    resp = await client.post(TELEGRAM_LINK, headers=phone.headers())

    assert resp.status_code == 200, resp.text
    assert resp.json()["ticket"]


async def test_a_session_with_no_known_phone_gets_no_bot_link(client, make_worker, device_cookie):
    welder = await make_worker("worker", specialization="welder")

    resp = await client.post(TELEGRAM_LINK, headers=await device_cookie(welder))

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "Це можна зробити лише зі знайомого телефону"


# ---------------------------------------------------------------------------
# What the data may be
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        {"trusted_at": now_kyiv()},
        {"trusted_by": "first"},
        {"trusted_at": now_kyiv(), "trusted_by": "somebody"},
        {"trusted_at": now_kyiv(), "trusted_by": "chief:abc"},
        {"revoked_at": now_kyiv()},
    ],
)
async def test_the_schema_refuses_a_row_the_rules_do_not_allow(db, make_worker, values):
    welder = await make_worker("worker", specialization="welder")
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            db.add(WorkerDevice(worker_id=welder.id, token_hash="a" * 64, label="x", **values))
            await db.flush()


async def test_the_schema_keeps_one_first_phone_and_one_live_hash(db, make_worker):
    welder = await make_worker("worker", specialization="welder")
    now = now_kyiv()
    db.add(
        WorkerDevice(
            worker_id=welder.id, token_hash="b" * 64, label="x", trusted_at=now, trusted_by="first"
        )
    )
    await db.flush()
    for clash in (
        {"token_hash": "c" * 64, "trusted_at": now, "trusted_by": "first"},
        {"token_hash": "b" * 64},
    ):
        with pytest.raises(IntegrityError):
            async with db.begin_nested():
                db.add(WorkerDevice(worker_id=welder.id, label="x", **clash))
                await db.flush()


def test_every_named_constraint_has_its_sentence():
    for name in (
        "uq_worker_devices_token_hash",
        "uq_worker_devices_one_first",
        "ck_worker_devices_trusted_pair",
        "ck_worker_devices_trusted_by",
        "ck_worker_devices_revoked_pair",
    ):
        assert CONSTRAINT_MESSAGES.get(name), name


def test_the_place_is_read_in_words():
    assert worker_devices.place_of("w1_0", None) == "стіл w1_0"
    assert worker_devices.place_of(None, None) == "екран у цеху"
    denied = worker_devices.Geo("denied")
    assert worker_devices.place_of("w1_0", denied) == "стіл w1_0, геопозиція: відмовлено"
    assert worker_devices.where_of("Chrome на Android", None) == "Chrome на Android"


def test_only_our_own_shape_is_a_cookie():
    assert worker_devices.readable_token(None) is None
    assert worker_devices.readable_token("short") is None
    assert worker_devices.readable_token("x" * 200) is None
    assert worker_devices.readable_token("a" * 22) == "a" * 22


# ---------------------------------------------------------------------------
# P-59: trust on first use is probation, not trust («СК-35», «СК-36»)
# ---------------------------------------------------------------------------
PROBATION_ANSWER = (
    "Цей телефон довірений лише сьогодні - підтвердити інший можна через 2 години "
    "після входу або через керівника"
)
OWN_HAND = "Цей телефон у ваших руках - підтвердити його має сама людина або інший керівник"


async def _age(db, worker_id: int, by: timedelta = timedelta(hours=2)) -> None:
    """Both clocks the belt reads moved back: the phones' trust and the sessions."""
    past = now_kyiv() - by
    await db.execute(
        update(WorkerDevice)
        .where(WorkerDevice.worker_id == worker_id, WorkerDevice.trusted_at.is_not(None))
        .values(trusted_at=past)
    )
    await db.execute(
        update(WorkerSession).where(WorkerSession.worker_id == worker_id).values(created_at=past)
    )
    await db.flush()


async def _bind_from(client, db, worker, phone: Phone, chat: str) -> None:
    """The cabinet's road: the link this phone mints, followed in the bot."""
    resp = await client.post(TELEGRAM_LINK, headers=phone.headers())
    assert resp.status_code == 200, resp.text
    start = SimpleNamespace(
        chat=SimpleNamespace(id=int(chat)), text=f"/start lnk_{resp.json()['ticket']}"
    )
    await auth_bot.handle_start(start)
    await db.refresh(worker)
    assert worker.tg_chat_id == chat


async def test_a_first_use_phone_under_two_hours_answers_no_request(
    client, db, make_worker, screen, telegram
):
    """F2: somebody first through the door vouched for a second phone of theirs at
    once, and that phone then outlived the first one's replacement."""
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    early = await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    for answer in ("add", "replace", "deny"):
        resp = await client.post(
            f"{DEVICES}/requests/{request_id}", json={"answer": answer}, headers=early.headers()
        )
        assert resp.status_code == 403, resp.text
        assert resp.json()["detail"] == PROBATION_ANSWER

    first, second = await _rows(db, welder.id)
    assert first.revoked_at is None
    assert second.trusted_at is None and second.revoked_at is None


async def test_a_first_use_phone_at_two_hours_answers(client, db, make_worker, screen, telegram):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    early = await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)
    await _age(db, welder.id)

    resp = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=early.headers()
    )

    assert resp.status_code == 200, resp.text
    assert (await _rows(db, welder.id))[1].trusted_by == "device"


async def test_a_first_use_phone_under_two_hours_mints_no_bot_link(client, db, make_worker, screen):
    """F3: a chat bound from the first phone through the door answered every later question."""
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    early = await _signed_in(client, contact)
    await _age(db, welder.id, by=timedelta(hours=1, minutes=59))

    resp = await client.post(TELEGRAM_LINK, headers=early.headers())

    assert resp.status_code == 403, resp.text
    assert "2 години" in resp.json()["detail"]
    assert "ticket" not in resp.json()


async def test_a_first_use_phone_at_two_hours_gets_the_bot_link(client, db, make_worker, screen):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    early = await _signed_in(client, contact)
    await _age(db, welder.id)

    resp = await client.post(TELEGRAM_LINK, headers=early.headers())

    assert resp.status_code == 200, resp.text
    assert resp.json()["ticket"]


async def test_a_chiefs_replace_of_the_bound_from_phone_clears_the_chat(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot
):
    """F4: the intruder's chat outlived the phone that bound it, and answered «Так»
    for the next phone of his the morning after."""
    contact, chat = _contact(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=None)
    boss = await make_worker("super_admin")
    early = await _signed_in(client, contact)
    await _age(db, welder.id)
    await _bind_from(client, db, welder, early, chat)
    _, request_id, _ = await _asks(client, contact)

    done = await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "replace"}, headers=auth_cookie(boss)
    )

    assert done.status_code == 200, done.text
    await db.refresh(welder)
    assert welder.tg_chat_id is None
    journal = await _journal(db, welder.id)
    assert any("Telegram відв'язано разом із телефоном" in line for line in journal)


async def test_a_chief_is_refused_the_phone_in_his_own_hand_in_the_office(
    client, db, make_worker, auth_cookie, screen, telegram
):
    """F5: a keeper scanned a code as a subordinate and said yes from the same browser."""
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    boss = await make_worker("super_admin")
    await _signed_in(client, contact)
    held, request_id, _ = await _asks(client, contact)
    own_browser = {"Cookie": f"{auth_cookie(boss)['Cookie']}; worker_device={held.device}"}

    resp = await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "add"}, headers=own_browser
    )

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == OWN_HAND
    assert (await _rows(db, welder.id))[1].trusted_at is None


async def test_a_foreman_is_refused_the_phone_in_his_own_hand_on_the_panel(
    client, db, make_worker, auth_cookie, screen, telegram
):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    code = await _bundle(
        db, "post_sk36_a", [Permission.SUBMIT_REPORTS, Permission.LEAD_EVERYONE], rank=3
    )
    lead = await make_worker(code)
    await _signed_in(client, contact)
    held, request_id, _ = await _asks(client, contact)
    own_browser = {"Cookie": f"{auth_cookie(lead)['Cookie']}; worker_device={held.device}"}

    resp = await client.post(f"{PANEL}/{request_id}", json={"answer": "add"}, headers=own_browser)

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == OWN_HAND
    assert (await _rows(db, welder.id))[1].trusted_at is None


async def test_a_chief_trusted_phone_is_under_the_belt_for_two_hours(
    client, db, make_worker, auth_cookie, screen, telegram
):
    """F5's second half: a phone a keeper vouched for changed the contacts and the
    PIN, bound a chat and vouched for a further phone in its first minute."""
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    boss = await make_worker("super_admin")
    first = await _signed_in(client, contact)
    await _age(db, welder.id)
    phone, request_id, _ = await _asks(client, contact)
    await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "add"}, headers=auth_cookie(boss)
    )
    phone.keep(await client.get(f"{STATUS}/{request_id}", headers=phone.headers()))
    _, third_request, _ = await _asks(client, contact)

    edit = await client.patch(PROFILE, json={"email": "c@example.com"}, headers=phone.headers())
    pin = await client.put(PIN, json={"pin": "4321"}, headers=phone.headers())
    link = await client.post(TELEGRAM_LINK, headers=phone.headers())
    vouch = await client.post(
        f"{DEVICES}/requests/{third_request}", json={"answer": "add"}, headers=phone.headers()
    )

    assert edit.status_code == 403, edit.text
    assert pin.status_code == 403, pin.text
    assert link.status_code == 403, link.text
    assert vouch.status_code == 403, vouch.text
    assert vouch.json()["detail"] == PROBATION_ANSWER
    # The person's own older phone is not on probation and answers at once.
    answered = await client.post(
        f"{DEVICES}/requests/{third_request}", json={"answer": "deny"}, headers=first.headers()
    )
    assert answered.status_code == 200, answered.text

    await _age(db, welder.id)
    assert (
        await client.patch(PROFILE, json={"email": "c@example.com"}, headers=phone.headers())
    ).status_code == 200
    assert (await client.put(PIN, json={"pin": "4321"}, headers=phone.headers())).status_code == 200
    assert (await client.post(TELEGRAM_LINK, headers=phone.headers())).status_code == 200


async def _added(client, contact: str, old: Phone) -> Phone:
    """A further phone of this person, vouched for by `old`, and signed in."""
    phone, request_id, _ = await _asks(client, contact)
    done = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=old.headers()
    )
    assert done.status_code == 200, done.text
    phone.keep(await client.get(f"{STATUS}/{request_id}", headers=phone.headers()))
    return phone


async def _bound_person(client, db, make_worker) -> tuple:
    """A person whose chat their first phone bound, past its 2 h: (person, contact, phone, chat)."""
    contact, chat = _contact(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=None)
    first = await _signed_in(client, contact)
    await _age(db, welder.id)
    await _bind_from(client, db, welder, first, chat)
    return welder, contact, first, chat


async def test_the_cabinet_shows_the_wait_instead_of_buttons_that_fail(
    client, db, make_worker, screen, telegram
):
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    early = await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    waiting = (await client.get(DEVICES, headers=early.headers())).json()

    first, _ = await _rows(db, welder.id)
    assert waiting["can_answer"] is False
    assert [asked["request_id"] for asked in waiting["requests"]] == [request_id]
    lifts = worker_devices.datetime.fromisoformat(waiting["can_answer_at"])
    assert abs(lifts - (first.trusted_at + worker_devices.BELT_WINDOW)) < timedelta(minutes=1)

    await _age(db, welder.id)

    answering = (await client.get(DEVICES, headers=early.headers())).json()
    assert answering["can_answer"] is True
    assert answering["can_answer_at"] is None


async def test_a_session_with_no_known_phone_is_told_no_time(
    client, db, make_worker, device_cookie
):
    """Nothing lifts on its own here: «2 години» would be a promise nobody keeps."""
    welder = await make_worker("worker", specialization="welder")

    listed = (await client.get(DEVICES, headers=await device_cookie(welder))).json()

    assert listed["can_answer"] is False
    assert listed["can_answer_at"] is None
    assert listed["requests"] == []


async def test_another_phones_replace_of_the_bound_from_phone_clears_the_chat(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    _, request_id, _ = await _asks(client, contact)

    done = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "replace"}, headers=second.headers()
    )

    assert done.status_code == 200, done.text
    await db.refresh(welder)
    assert welder.tg_chat_id is None
    assert any("Telegram відв'язано" in line for line in await _journal(db, welder.id))
    assert any(to == chat and "відв'язано" in text for to, text, _ in telegram)


async def test_a_chiefs_forget_of_the_bound_from_phone_clears_the_chat(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot
):
    welder, _, _, _chat = await _bound_person(client, db, make_worker)
    boss = await make_worker("super_admin")
    [row] = await _rows(db, welder.id)

    done = await client.delete(f"{PHONES}/{row.id}", headers=auth_cookie(boss))

    assert done.status_code == 200, done.text
    await db.refresh(welder)
    assert welder.tg_chat_id is None
    assert any("Telegram відв'язано" in line for line in await _journal(db, welder.id))


async def test_forgetting_the_bound_from_phone_from_another_phone_clears_the_chat(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, _chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    first_row, _ = await _rows(db, welder.id)

    done = await client.delete(f"{DEVICES}/{first_row.id}", headers=second.headers())

    assert done.json()["ended_self"] is False
    await db.refresh(welder)
    assert welder.tg_chat_id is None


async def test_forgetting_a_phone_that_bound_nothing_keeps_the_chat(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    await _added(client, contact, first)
    boss = await make_worker("super_admin")
    _, second_row = await _rows(db, welder.id)

    await client.delete(f"{PHONES}/{second_row.id}", headers=auth_cookie(boss))

    await db.refresh(welder)
    assert welder.tg_chat_id == chat


async def test_a_chat_with_no_phone_on_record_never_goes_with_one(
    client, db, make_worker, auth_cookie, screen, telegram
):
    """A chat bound from a password, or before the column: no backfill, nothing guessed."""
    contact, chat = _contact(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    boss = await make_worker("super_admin")
    phone = await _signed_in(client, contact)
    assert (await client.get(PROFILE, headers=phone.headers())).status_code == 200
    [row] = await _rows(db, welder.id)

    await client.delete(f"{PHONES}/{row.id}", headers=auth_cookie(boss))

    await db.refresh(welder)
    assert welder.tg_chat_id == chat


async def test_a_phone_on_probation_cannot_forget_another_but_can_forget_itself(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot
):
    """Otherwise a phone the belt holds could still throw the bound phone, and its
    chat, off the account: the wider door next to the one this batch closes."""
    welder, contact, _first, chat = await _bound_person(client, db, make_worker)
    boss = await make_worker("super_admin")
    vouched, request_id, _ = await _asks(client, contact)
    await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "add"}, headers=auth_cookie(boss)
    )
    vouched.keep(await client.get(f"{STATUS}/{request_id}", headers=vouched.headers()))
    first_row, vouched_row = await _rows(db, welder.id)

    refused = await client.delete(f"{DEVICES}/{first_row.id}", headers=vouched.headers())

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == worker_devices.PROBATION_FORGET
    await db.refresh(welder)
    assert welder.tg_chat_id == chat

    itself = await client.delete(f"{DEVICES}/{vouched_row.id}", headers=vouched.headers())

    assert itself.json() == {"status": "success", "ended_self": True, "chat_gone": False}


async def test_the_cabinet_says_the_chat_went_until_the_person_binds_again(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    first_row, _ = await _rows(db, welder.id)
    await client.delete(f"{DEVICES}/{first_row.id}", headers=second.headers())

    for _ in range(2):
        profile = (await client.get(PROFILE, headers=second.headers())).json()["profile"]
        assert profile["telegram_bound"] is False
        assert profile["telegram_lost_with_phone"] is True

    await _bind_from(client, db, welder, second, chat)

    profile = (await client.get(PROFILE, headers=second.headers())).json()["profile"]
    assert profile["telegram_bound"] is True
    assert profile["telegram_lost_with_phone"] is False


async def test_a_keepers_clear_is_not_the_lost_with_a_phone_line(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot
):
    welder, _, first, _ = await _bound_person(client, db, make_worker)
    boss = await make_worker("super_admin")

    cleared = await client.post(
        f"/api/v1/admin/worker/{welder.id}/clear-telegram", headers=auth_cookie(boss)
    )

    assert cleared.status_code == 200, cleared.text
    await db.refresh(welder)
    assert welder.tg_chat_id is None and welder.tg_bound_device_id is None
    profile = (await client.get(PROFILE, headers=first.headers())).json()["profile"]
    assert profile["telegram_lost_with_phone"] is False


async def test_a_chat_bound_from_a_password_remembers_no_phone(db, make_worker, fake_bot):
    lead = await make_worker("sub_admin", tg_chat_id=None)
    phone = WorkerDevice(
        worker_id=lead.id,
        token_hash=uuid.uuid4().hex,
        label="Телефон",
        trusted_at=now_kyiv(),
        trusted_by="first",
    )
    db.add(phone)
    await db.flush()
    lead.tg_bound_device_id = phone.id
    await db.flush()
    chat = _chat()

    await auth_bot._link_and_congratulate(db, lead, int(chat))

    await db.refresh(lead)
    assert lead.tg_chat_id == chat
    assert lead.tg_bound_device_id is None


async def test_the_chat_remembers_the_phone_whose_link_bound_it(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, _, _, _ = await _bound_person(client, db, make_worker)

    [row] = await _rows(db, welder.id)
    assert welder.tg_bound_device_id == row.id


async def test_a_link_from_a_phone_forgotten_since_binds_nothing(
    client, db, make_worker, screen, telegram, fake_bot
):
    contact, chat = _contact(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=None)
    first = await _signed_in(client, contact)
    await _age(db, welder.id)
    second = await _added(client, contact, first)
    ticket = (await client.post(TELEGRAM_LINK, headers=second.headers())).json()["ticket"]
    _, second_row = await _rows(db, welder.id)
    await client.delete(f"{DEVICES}/{second_row.id}", headers=first.headers())

    start = SimpleNamespace(chat=SimpleNamespace(id=int(chat)), text=f"/start lnk_{ticket}")
    await auth_bot.handle_start(start)

    await db.refresh(welder)
    assert welder.tg_chat_id is None and welder.tg_bound_device_id is None
    assert any(to == chat and "більше не підтверджений" in text for to, text in fake_bot.sent)


async def test_the_person_hears_when_a_chief_trusts_a_phone(
    client, db, make_worker, auth_cookie, screen, telegram
):
    contact, chat = _contact(), _chat()
    await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    boss = await make_worker("super_admin", full_name="Директор Заводу")
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "add"}, headers=auth_cookie(boss)
    )

    [told] = [text for to, text, _ in telegram if to == chat and "підтвердив" in text]
    assert told.startswith(
        "Керівник Директор Заводу підтвердив ваш новий телефон: Chrome на Android, екран у цеху."
    )
    assert "«Забути пристрій»" in told
    assert "відв'язано" not in told


async def test_the_person_hears_the_same_from_the_foremans_panel(
    client, db, make_worker, auth_cookie, screen, telegram
):
    contact, chat = _contact(), _chat()
    await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    code = await _bundle(
        db, "post_sk36_b", [Permission.SUBMIT_REPORTS, Permission.LEAD_EVERYONE], rank=3
    )
    lead = await make_worker(code, full_name="Бригадир Панелі")
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    done = await client.post(
        f"{PANEL}/{request_id}", json={"answer": "add"}, headers=auth_cookie(lead)
    )

    assert done.status_code == 200, done.text
    assert any(
        to == chat and text.startswith("Керівник Бригадир Панелі підтвердив")
        for to, text, _ in telegram
    )


async def test_a_refused_phone_tells_the_person_nothing_of_a_vouch(
    client, db, make_worker, auth_cookie, screen, telegram
):
    contact, chat = _contact(), _chat()
    await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    boss = await make_worker("super_admin")
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "deny"}, headers=auth_cookie(boss)
    )

    assert not [text for to, text, _ in telegram if to == chat and "підтвердив" in text]


async def test_the_chat_a_chiefs_replace_drops_hears_it_first(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot
):
    _, contact, _, chat = await _bound_person(client, db, make_worker)
    boss = await make_worker("super_admin", full_name="Директор Заводу")
    _, request_id, _ = await _asks(client, contact)

    await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "replace"}, headers=auth_cookie(boss)
    )

    [told] = [text for to, text, _ in telegram if to == chat and "підтвердив" in text]
    assert "Попередній телефон забуто." in told
    assert "Цей Telegram відв'язано разом із ним." in told


async def test_a_hidden_chief_is_not_named_to_the_person(
    client, db, make_worker, auth_cookie, screen, telegram
):
    contact, chat = _contact(), _chat()
    await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    boss = await make_worker("super_admin", full_name="Прихований Директор", is_hidden=True)
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "add"}, headers=auth_cookie(boss)
    )

    [told] = [text for to, text, _ in telegram if to == chat and "підтвердив" in text]
    assert told.startswith("Керівник підтвердив ваш новий телефон")
    assert "Прихований" not in told


async def test_a_telegram_that_fails_does_not_fail_the_vouch(
    client, db, make_worker, auth_cookie, screen, telegram, monkeypatch
):
    contact, chat = _contact(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    boss = await make_worker("super_admin")
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    async def down(*args, **kwargs):
        raise RuntimeError("Telegram is down")

    monkeypatch.setattr(tg, "send_message", down)

    done = await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "add"}, headers=auth_cookie(boss)
    )

    assert done.status_code == 200, done.text
    assert (await _rows(db, welder.id))[1].trusted_by == f"chief:{boss.id}"


async def test_a_chief_with_another_browsers_cookie_still_vouches(
    client, db, make_worker, auth_cookie, screen, telegram
):
    """The own-hand check is about one browser, not about a chief who owns a phone."""
    contact = _contact()
    welder = await make_worker("worker", specialization="welder", phone=contact)
    boss = await make_worker("super_admin")
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)
    his_own = {
        "Cookie": f"{auth_cookie(boss)['Cookie']}; worker_device={worker_devices.new_token()}"
    }

    done = await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "add"}, headers=his_own
    )

    assert done.status_code == 200, done.text
    assert (await _rows(db, welder.id))[1].trusted_by == f"chief:{boss.id}"


async def test_a_session_that_cannot_be_found_is_on_probation(db):
    with pytest.raises(worker_devices.HTTPException) as refused:
        await worker_devices.refuse_on_probation(db, "no-such-session", "Слово маршруту")
    assert refused.value.status_code == 403
    assert refused.value.detail == "Слово маршруту"


@pytest.mark.parametrize(
    ("trusted_by", "minutes_old", "refuses"),
    [
        ("first", 119, True),
        ("first", 120, False),
        ("chief:7", 119, True),
        ("chief:7", 120, False),
        ("device", 1, False),
        ("telegram", 1, False),
    ],
)
def test_the_belt_reads_who_vouched_and_how_long_ago(trusted_by, minutes_old, refuses):
    now = now_kyiv()
    session = WorkerSession(created_at=now - timedelta(minutes=1))
    phone = WorkerDevice(trusted_at=now - timedelta(minutes=minutes_old), trusted_by=trusted_by)

    assert worker_devices.belt_refuses(session, phone, now) is refuses
    lifts = worker_devices.belt_lifts_at(session, phone, now)
    if refuses:
        assert lifts == phone.trusted_at + worker_devices.BELT_WINDOW
    else:
        assert lifts is None


async def test_a_phone_row_deleted_leaves_the_chat_and_forgets_the_phone(db, make_worker):
    """ON DELETE SET NULL in the database, not a promise of the service."""
    chat = _chat()
    person = await make_worker("worker", tg_chat_id=chat)
    phone = WorkerDevice(
        worker_id=person.id,
        token_hash=uuid.uuid4().hex,
        label="Телефон",
        trusted_at=now_kyiv(),
        trusted_by="first",
    )
    db.add(phone)
    await db.flush()
    person.tg_bound_device_id = phone.id
    await db.flush()

    await db.execute(delete(WorkerDevice).where(WorkerDevice.id == phone.id))

    await db.refresh(person)
    assert person.tg_chat_id == chat
    assert person.tg_bound_device_id is None


async def test_a_person_whose_chat_remembers_a_phone_can_still_be_deleted(db, make_worker):
    """The two tables point at each other now, and a cycle is what would refuse this."""
    person = await make_worker("worker", tg_chat_id=_chat())
    phone = WorkerDevice(
        worker_id=person.id,
        token_hash=uuid.uuid4().hex,
        label="Телефон",
        trusted_at=now_kyiv(),
        trusted_by="first",
    )
    db.add(phone)
    await db.flush()
    person.tg_bound_device_id = phone.id
    await db.flush()
    person_id, phone_id = person.id, phone.id
    db.expunge(phone)
    db.expunge(person)

    await db.execute(delete(Worker).where(Worker.id == person_id))

    assert (
        await db.execute(select(WorkerDevice).where(WorkerDevice.id == phone_id))
    ).scalar_one_or_none() is None


# «СК-39»: a chat stands on a live trusted phone, or on nothing. One test per row of
# the table in `docs/auth.md`.
@pytest.fixture
def keepers_told(monkeypatch) -> list[str]:
    """What reached the keepers through `power_watch.announce`."""
    lines: list[str] = []

    async def capture(chat_ids, text, *args, **kwargs):
        lines.append(text)

    monkeypatch.setattr(tg, "notify_chats", capture)
    return lines


async def _security_lines(db, needle: str) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(
                    AdminActionLog.action_type == power_watch.JOURNAL_ACTION,
                    AdminActionLog.description.contains(needle),
                )
                .order_by(AdminActionLog.id)
            )
        )
        .scalars()
        .all()
    )


async def _keepers(make_worker):
    """Somebody the alarm reaches, and a chief to do the deed."""
    await make_worker("shift_lead", tg_chat_id=_chat())
    return await make_worker("super_admin", full_name="Директор Заводу")


async def _foreman(db, make_worker):
    code = await _bundle(
        db,
        f"post_sk39_{uuid.uuid4().hex[:6]}",
        [Permission.SUBMIT_REPORTS, Permission.LEAD_EVERYONE],
        rank=3,
    )
    return await make_worker(code, full_name="Бригадир Цеху")


async def _kill_anchor(db, welder, row) -> None:
    """The state a chat from before this fix may be in: bound, on a phone since revoked."""
    row.revoked_at = now_kyiv()
    row.revoked_reason = "Забуто"
    await db.flush()
    await db.refresh(welder)
    assert welder.tg_chat_id and welder.tg_bound_device_id == row.id


async def _dropped_and_remembered(db, welder, chat: str) -> None:
    await db.refresh(welder)
    assert welder.tg_chat_id is None
    assert welder.tg_bound_device_id is not None, "the cabinet reads this pair"
    assert await telegram_binding.previous_chat(welder.id) == chat


async def _moved_to(db, welder, chat: str, row) -> None:
    await db.refresh(welder)
    assert welder.tg_chat_id == chat
    assert welder.tg_bound_device_id == row.id
    assert row.revoked_at is None and row.trusted_at is not None
    assert await telegram_binding.previous_chat(welder.id) is None


async def test_row_the_chats_own_replace_moves_the_chat_to_the_new_phone(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, _, chat = await _bound_person(client, db, make_worker)
    _, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(chat, f"devc:rep:{request_id}"))

    first, second = await _rows(db, welder.id)
    assert first.revoked_at is not None
    await _moved_to(db, welder, chat, second)
    journal = await _journal(db, welder.id)
    assert any(line.startswith("Telegram тепер за телефоном:") for line in journal)
    assert not any("відв'язано" in text for to, text, _ in telegram if to == chat)


async def test_row_the_anchors_own_replace_moves_the_chat_to_the_new_phone(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    _, request_id, _ = await _asks(client, contact)

    done = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "replace"}, headers=first.headers()
    )

    assert done.json()["ended_self"] is True and done.json()["chat_gone"] is False
    _, second = await _rows(db, welder.id)
    await _moved_to(db, welder, chat, second)
    journal = await _journal(db, welder.id)
    assert any(line.startswith("Telegram тепер за телефоном:") for line in journal)


async def test_row_the_chats_add_leaves_a_live_anchor(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, _, chat = await _bound_person(client, db, make_worker)
    _, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(chat, f"devc:add:{request_id}"))

    first, _ = await _rows(db, welder.id)
    await _moved_to(db, welder, chat, first)


async def test_row_the_anchors_add_leaves_it_the_anchor(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    _, request_id, _ = await _asks(client, contact)

    done = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "add"}, headers=first.headers()
    )

    assert done.json()["chat_gone"] is False
    first_row, _ = await _rows(db, welder.id)
    await _moved_to(db, welder, chat, first_row)


async def test_row_the_chats_add_over_a_dead_anchor_moves_it_to_the_phone_just_trusted(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    await _added(client, contact, first)
    row, _ = await _rows(db, welder.id)
    await _kill_anchor(db, welder, row)
    _, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(chat, f"devc:add:{request_id}"))

    *_, newest = await _rows(db, welder.id)
    await _moved_to(db, welder, chat, newest)


async def test_row_the_chats_replace_over_a_dead_anchor_moves_it_too(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    await _added(client, contact, first)
    row, _ = await _rows(db, welder.id)
    await _kill_anchor(db, welder, row)
    _, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(chat, f"devc:rep:{request_id}"))

    *_, newest = await _rows(db, welder.id)
    await _moved_to(db, welder, chat, newest)


async def test_the_residual_anybody_elses_add_over_a_dead_anchor_changes_nothing(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot
):
    """Named in `docs/auth.md`: no such row exists on the plant, «СК-35» was never deployed."""
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    boss = await make_worker("super_admin")
    first_row, _ = await _rows(db, welder.id)
    await _kill_anchor(db, welder, first_row)

    _, phone_request, _ = await _asks(client, contact)
    done = await client.post(
        f"{DEVICES}/requests/{phone_request}", json={"answer": "add"}, headers=second.headers()
    )
    assert done.json()["chat_gone"] is False
    await db.refresh(welder)
    assert welder.tg_chat_id == chat and welder.tg_bound_device_id == first_row.id

    _, chief_request, _ = await _asks(client, contact)
    await client.post(
        f"{PHONES}/requests/{chief_request}", json={"answer": "add"}, headers=auth_cookie(boss)
    )
    await db.refresh(welder)
    assert welder.tg_chat_id == chat and welder.tg_bound_device_id == first_row.id


async def test_row_the_anchor_forgetting_itself_takes_the_chat_with_it(
    client, db, make_worker, screen, telegram, fake_bot
):
    """The strict reading: a chat must not outlive every phone it stood on."""
    welder, _, first, chat = await _bound_person(client, db, make_worker)
    [row] = await _rows(db, welder.id)

    done = await client.delete(f"{DEVICES}/{row.id}", headers=first.headers())

    assert done.json() == {"status": "success", "ended_self": True, "chat_gone": True}
    await _dropped_and_remembered(db, welder, chat)
    [told] = [text for to, text, _ in telegram if to == chat and "відв'язано" in text]
    assert told.startswith("Ви забули телефон ")
    assert "Telegram відв'язано разом із ним" in told
    assert "якому система довіряє" in told
    assert "негайно повідомте" not in told


async def test_row_another_phones_replace_drops_and_remembers(
    client, db, make_worker, screen, telegram, fake_bot, keepers_told
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    await _keepers(make_worker)
    second = await _added(client, contact, first)
    _, request_id, _ = await _asks(client, contact)

    done = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "replace"}, headers=second.headers()
    )

    assert done.json()["chat_gone"] is True
    await _dropped_and_remembered(db, welder, chat)
    [told] = [text for to, text, _ in telegram if to == chat and "відв'язано" in text]
    assert "негайно повідомте керівництво" in told
    await power_watch.wait_for_deliveries()
    assert keepers_told == [], "the person's own other phone: the dropped chat is the person"


async def test_row_another_phones_forget_drops_and_remembers(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    first_row, _ = await _rows(db, welder.id)

    done = await client.delete(f"{DEVICES}/{first_row.id}", headers=second.headers())

    assert done.json() == {"status": "success", "ended_self": False, "chat_gone": True}
    await _dropped_and_remembered(db, welder, chat)


async def test_row_a_foremans_replace_drops_remembers_and_reaches_the_keepers(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot, keepers_told
):
    welder, contact, _, chat = await _bound_person(client, db, make_worker)
    await make_worker("shift_lead", tg_chat_id=_chat())
    lead = await _foreman(db, make_worker)
    _, request_id, _ = await _asks(client, contact)

    done = await client.post(
        f"{PANEL}/{request_id}", json={"answer": "replace"}, headers=auth_cookie(lead)
    )

    assert done.status_code == 200, done.text
    await _dropped_and_remembered(db, welder, chat)
    [told] = [text for to, text, _ in telegram if to == chat and "підтвердив" in text]
    assert "Цей Telegram відв'язано разом із ним." in told
    await power_watch.wait_for_deliveries()
    [line] = keepers_told
    assert "<b>Безпека</b>" in line
    assert f"Бригадир Цеху відв'язав Telegram «{welder.full_name}»" in html.unescape(line)
    assert f"(№{welder.unique_code}) разом із телефоном " in line
    assert await _security_lines(db, f"відв'язав Telegram «{welder.full_name}»")


async def test_row_a_keepers_replace_drops_remembers_and_reaches_the_keepers(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot, keepers_told
):
    welder, contact, _, chat = await _bound_person(client, db, make_worker)
    boss = await _keepers(make_worker)
    _, request_id, _ = await _asks(client, contact)

    await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "replace"}, headers=auth_cookie(boss)
    )

    await _dropped_and_remembered(db, welder, chat)
    await power_watch.wait_for_deliveries()
    [line] = keepers_told
    assert f"Директор Заводу відв'язав Telegram «{welder.full_name}»" in html.unescape(line)


async def test_row_a_chiefs_forget_drops_remembers_and_reaches_the_keepers(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot, keepers_told
):
    welder, _, _, chat = await _bound_person(client, db, make_worker)
    boss = await _keepers(make_worker)
    [row] = await _rows(db, welder.id)

    await client.delete(f"{PHONES}/{row.id}", headers=auth_cookie(boss))

    await _dropped_and_remembered(db, welder, chat)
    [told] = [text for to, text, _ in telegram if to == chat and "відв'язано" in text]
    assert "негайно повідомте керівництво" in told
    await power_watch.wait_for_deliveries()
    [line] = keepers_told
    assert f"Директор Заводу відв'язав Telegram «{welder.full_name}»" in html.unescape(line)
    assert await _security_lines(db, f"відв'язав Telegram «{welder.full_name}»")


async def test_a_chiefs_add_over_a_live_anchor_says_nothing_to_the_keepers(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot, keepers_told
):
    welder, contact, _, chat = await _bound_person(client, db, make_worker)
    boss = await _keepers(make_worker)
    _, request_id, _ = await _asks(client, contact)

    await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "add"}, headers=auth_cookie(boss)
    )

    await db.refresh(welder)
    assert welder.tg_chat_id == chat
    await power_watch.wait_for_deliveries()
    assert keepers_told == []


async def test_row_a_dead_anchor_on_a_chiefs_replace_is_dropped(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    await _added(client, contact, first)
    boss = await make_worker("super_admin")
    row, _ = await _rows(db, welder.id)
    await _kill_anchor(db, welder, row)
    _, request_id, _ = await _asks(client, contact)

    await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "replace"}, headers=auth_cookie(boss)
    )

    await _dropped_and_remembered(db, welder, chat)


async def test_row_a_dead_anchor_on_another_phones_replace_is_dropped(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    first_row, _ = await _rows(db, welder.id)
    await _kill_anchor(db, welder, first_row)
    _, request_id, _ = await _asks(client, contact)

    done = await client.post(
        f"{DEVICES}/requests/{request_id}", json={"answer": "replace"}, headers=second.headers()
    )

    assert done.json()["chat_gone"] is True
    await _dropped_and_remembered(db, welder, chat)


async def test_row_a_dead_anchor_on_a_forget_of_some_other_phone_is_dropped(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    third = await _added(client, contact, second)
    first_row, second_row, _ = await _rows(db, welder.id)
    await _kill_anchor(db, welder, first_row)

    done = await client.delete(f"{DEVICES}/{second_row.id}", headers=third.headers())

    assert done.json()["chat_gone"] is True
    await _dropped_and_remembered(db, welder, chat)
    [told] = [text for to, text, _ in telegram if to == chat and "відв'язано" in text]
    assert "негайно повідомте керівництво" in told


async def test_a_null_anchor_is_never_moved_by_the_chats_own_replace(
    client, db, make_worker, screen, telegram, fake_bot
):
    """A password's chat, or an older one: it never goes with a phone and never moves."""
    contact, chat = _contact(), _chat()
    welder = await make_worker("worker", specialization="welder", phone=contact, tg_chat_id=chat)
    await _signed_in(client, contact)
    _, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(chat, f"devc:rep:{request_id}"))

    await db.refresh(welder)
    assert welder.tg_chat_id == chat and welder.tg_bound_device_id is None
    journal = await _journal(db, welder.id)
    assert not any("Telegram тепер за телефоном" in line for line in journal)


async def test_a_redis_failure_fails_the_whole_answer_not_only_the_memory(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot, monkeypatch
):
    """A drop without its memory is the regression: the next chat would bind unasked."""
    welder, contact, _, chat = await _bound_person(client, db, make_worker)
    boss = await make_worker("super_admin")
    _, request_id, _ = await _asks(client, contact)

    async def down(worker_id: int, chat: str) -> None:
        raise ConnectionError("redis is down")

    monkeypatch.setattr(telegram_binding, "remember_previous_chat", down)
    refused = await client.post(
        f"{PHONES}/requests/{request_id}", json={"answer": "replace"}, headers=auth_cookie(boss)
    )

    assert refused.status_code == 503, refused.text
    assert refused.json()["detail"] == worker_devices.CHAT_NOT_REMEMBERED
    await db.refresh(welder)
    assert welder.tg_chat_id == chat
    first, second = await _rows(db, welder.id)
    assert first.revoked_at is None, "the old phone stands"
    assert second.trusted_at is None, "the new phone still waits"
    assert not any("підтвердив" in text for _, text, _ in telegram)

    monkeypatch.undo()
    assert await worker_devices.load_request(request_id) is not None


async def test_a_dropped_chat_is_asked_before_another_chat_binds(
    client, db, make_worker, screen, telegram, fake_bot
):
    """F1: a stolen second phone can end the chat but cannot replace it."""
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    first_row, _ = await _rows(db, welder.id)
    await client.delete(f"{DEVICES}/{first_row.id}", headers=second.headers())
    fake_bot.sent.clear()

    intruder = _chat()
    ticket = (await client.post(TELEGRAM_LINK, headers=second.headers())).json()["ticket"]
    start = SimpleNamespace(chat=SimpleNamespace(id=int(intruder)), text=f"/start lnk_{ticket}")
    await auth_bot.handle_start(start)

    await db.refresh(welder)
    assert welder.tg_chat_id is None
    assert any(
        to == chat and telegram_binding.REBIND_QUESTION in text for to, text in fake_bot.sent
    )


async def test_the_same_chat_binds_again_with_no_question(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    first_row, second_row = await _rows(db, welder.id)
    await client.delete(f"{DEVICES}/{first_row.id}", headers=second.headers())
    fake_bot.sent.clear()

    await _bind_from(client, db, welder, second, chat)

    assert welder.tg_bound_device_id == second_row.id
    assert await telegram_binding.previous_chat(welder.id) is None
    assert not any(telegram_binding.REBIND_QUESTION in text for _, text in fake_bot.sent)


async def test_a_dropped_chat_answers_no_device_request(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    first_row, _ = await _rows(db, welder.id)
    await client.delete(f"{DEVICES}/{first_row.id}", headers=second.headers())
    _, request_id, _ = await _asks(client, contact)

    await auth_bot.callback_device_request(_press(chat, f"devc:rep:{request_id}"))

    *_, newest = await _rows(db, welder.id)
    assert newest.trusted_at is None
    assert fake_bot.answered[-1] == ("Цей запит належить іншому акаунту.", True)


async def test_a_keepers_clear_forgets_the_dropped_chats_say(
    client, db, make_worker, auth_cookie, screen, telegram, fake_bot
):
    """The repair for the cost named: an intruder's dropped chat holds the rebind for a week."""
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    boss = await make_worker("super_admin")
    first_row, _ = await _rows(db, welder.id)
    await client.delete(f"{DEVICES}/{first_row.id}", headers=second.headers())
    assert await telegram_binding.previous_chat(welder.id) == chat

    cleared = await client.post(
        f"/api/v1/admin/worker/{welder.id}/clear-telegram", headers=auth_cookie(boss)
    )

    assert cleared.status_code == 200, cleared.text
    assert await telegram_binding.previous_chat(welder.id) is None
    await db.refresh(welder)
    assert welder.tg_bound_device_id is None


async def test_the_list_marks_the_phone_the_chat_stands_on(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, _ = await _bound_person(client, db, make_worker)
    second = await _added(client, contact, first)
    first_row, second_row = await _rows(db, welder.id)

    listed = (await client.get(DEVICES, headers=first.headers())).json()["devices"]
    assert {row["id"]: row["binds_telegram"] for row in listed} == {
        first_row.id: True,
        second_row.id: False,
    }

    await client.delete(f"{DEVICES}/{first_row.id}", headers=second.headers())

    listed = (await client.get(DEVICES, headers=second.headers())).json()["devices"]
    assert not any(row["binds_telegram"] for row in listed), "the chat is gone: nothing to warn of"


async def test_the_answer_says_when_the_chat_stayed(
    client, db, make_worker, screen, telegram, fake_bot
):
    welder, contact, first, chat = await _bound_person(client, db, make_worker)
    await _added(client, contact, first)
    _, second_row = await _rows(db, welder.id)

    done = await client.delete(f"{DEVICES}/{second_row.id}", headers=first.headers())

    assert done.json() == {"status": "success", "ended_self": False, "chat_gone": False}
    await db.refresh(welder)
    assert welder.tg_chat_id == chat


# Structural: the guards above hold only while every road goes through them.
BACKEND = Path(__file__).resolve().parent.parent
_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


def _functions_in(rel: str) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    tree = ast.parse((BACKEND / rel).read_text(encoding="utf-8"))
    return {node.name: node for node in ast.walk(tree) if isinstance(node, _FUNCTION)}


def _calls_to(function: ast.AST, name: str) -> list[ast.Call]:
    found = []
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            called = node.func
            short = called.attr if isinstance(called, ast.Attribute) else getattr(called, "id", "")
            if short == name:
                found.append(node)
    return found


def _backend_sources() -> list[Path]:
    return [
        path
        for path in BACKEND.rglob("*.py")
        if not {"tests", "alembic", "__pycache__", ".venv", "venv"} & set(path.parts)
    ]


def test_both_chief_routes_go_through_the_own_hand_check():
    """A third road to `answer_request(by="chief:…")` must fail here, not in a scan."""
    roads = {
        ("api/routers/devices.py", "answer_phone_request"): "load_for_chief",
        ("api/routers/foreman.py", "foreman_answer_device_request"): "load_for_foreman",
    }
    for (rel, route), loader in roads.items():
        [call] = _calls_to(_functions_in(rel)[route], loader)
        assert len(call.args) == 4, f"{route} does not hand the loader the actor's cookie"
        assert _calls_to(call.args[3], "cookie_of"), f"{route}: the fourth argument is the cookie"

    service = _functions_in("services/worker_devices.py")
    assert _calls_to(service["load_for_foreman"], "load_for_chief")
    assert _calls_to(service["load_for_chief"], "_refuse_own_hand")

    chief_answers = []
    for path in _backend_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in (node for node in ast.walk(tree) if isinstance(node, _FUNCTION)):
            for call in _calls_to(function, "answer_request"):
                for keyword in call.keywords:
                    if keyword.arg == "by" and isinstance(keyword.value, ast.JoinedStr):
                        chief_answers.append(function.name)
    assert sorted(chief_answers) == sorted(route for _, route in roads)


def test_every_clear_of_a_chat_empties_the_phone_it_remembers():
    """Only `_settle_chat` leaves the column filled, because only that clear has a
    sentence for the cabinet. Any other clear left standing would say it wrongly."""
    offenders = []
    for path in _backend_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in (node for node in ast.walk(tree) if isinstance(node, _FUNCTION)):
            if function.name == "_settle_chat":
                continue
            assigned = {
                target.attr
                for node in ast.walk(function)
                if isinstance(node, ast.Assign)
                for target in node.targets
                if isinstance(target, ast.Attribute)
            }
            clears = any(
                isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Constant)
                and node.value.value is None
                and any(
                    isinstance(target, ast.Attribute) and target.attr == "tg_chat_id"
                    for target in node.targets
                )
                for node in ast.walk(function)
            )
            if clears and "tg_bound_device_id" not in assigned:
                offenders.append(f"{path.name}:{function.name}")
            for call in _calls_to(function, "values"):
                words = {keyword.arg for keyword in call.keywords}
                if "tg_chat_id" in words and "tg_bound_device_id" not in words:
                    offenders.append(f"{path.name}:{function.name} .values()")
    assert offenders == []


def _writes_revoked_at(function: ast.AST) -> bool:
    for node in ast.walk(function):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Attribute) and target.attr == "revoked_at"
            for target in node.targets
        ):
            return True
        if isinstance(node, ast.Call) and any(k.arg == "revoked_at" for k in node.keywords):
            return True
        # A dict of values to write, not a row read out for a screen (`_phone`).
        if isinstance(node, ast.Dict) and any(
            isinstance(key, ast.Constant)
            and key.value == "revoked_at"
            and not isinstance(value, ast.IfExp)
            for key, value in zip(node.keys, node.values, strict=True)
        ):
            return True
    return False


def _names_the_phone_table(function: ast.AST) -> bool:
    return any(
        (isinstance(node, ast.Name) and node.id == "WorkerDevice")
        or (isinstance(node, ast.Constant) and node.value == "WorkerDevice")
        for node in ast.walk(function)
    )


def test_every_revoke_of_a_phone_row_settles_the_chat():
    """«СК-39»: two tables, so no CHECK can say that a chat stands on a live phone or on
    nothing. A new road that revokes a phone must fail here, not in a scan.

    `_sweep_stale` is the one exception and it says why in its WHERE: it closes waiting
    rows, and a waiting row was never anybody's anchor. `answer_request` closes one too
    when it refuses, under the same guard.
    """
    roads = set()
    for path in _backend_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in (node for node in ast.walk(tree) if isinstance(node, _FUNCTION)):
            if _writes_revoked_at(function) and _names_the_phone_table(function):
                roads.add(f"{path.name}:{function.name}")
    assert roads == {
        "worker_devices.py:_sweep_stale",
        "worker_devices.py:answer_request",
        "worker_devices.py:forget_device",
    }

    service = _functions_in("services/worker_devices.py")
    for settled in ("answer_request", "forget_device"):
        assert _calls_to(service[settled], "_settle_chat"), f"{settled} revokes and settles nothing"
    assert not _calls_to(service["_sweep_stale"], "_settle_chat")
    guard = ast.dump(service["_sweep_stale"])
    assert "trusted_at" in guard and "is_" in guard, "_sweep_stale must stay on waiting rows"


def test_the_chief_routes_keep_their_gates():
    """Parity: this batch moved who hears of a drop, never who may cause one («В-83»)."""
    gates = {
        ("api/routers/foreman.py", "foreman_answer_device_request"): "SUBMIT_REPORTS",
        ("api/routers/devices.py", "answer_phone_request"): "MANAGE_DEVICES",
        ("api/routers/devices.py", "forget_phone"): "MANAGE_DEVICES",
    }
    for (rel, route), right in gates.items():
        [gate] = _calls_to(_functions_in(rel)[route], "RequirePermission")
        assert gate.args[0].attr == right, route

    forget = _functions_in("api/routers/devices.py")["forget_phone"]
    assert _calls_to(forget, "assert_can_manage") and _calls_to(forget, "is_masked_for")
