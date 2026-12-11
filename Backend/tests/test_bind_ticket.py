"""The site's button binds Telegram; the bot takes no password («СК-53», plan P-187.3).

The bot's typed dialog asked a chat for a payroll number and a password, so the
password lived in a chat's history and every chat bought fresh guesses. Now the
management door checks the password first, and only a right one with no chat
bound mints a `tg:bind:` ticket: ten minutes, one use. The chat that opens
`t.me/{bot}?start=bind_{ticket}` is bound and the waiting sign-in is approved,
exactly as «Підтвердити вхід» approves it.

Every Telegram here goes through the recording fake bot or the conftest stub,
and one test proves that nothing reaches the network at all.
"""

import json
import os
import uuid
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# Imported for real, so it needs a token in the environment; nothing here
# reaches Telegram, the fake bot below replaces the client.
os.environ.setdefault("AUTH_BOT_TOKEN", "123456:TEST-TOKEN")

import auth_bot
from core import e2e_two_factor
from core.passwords import hash_secret
from core.redis_client import redis_client
from database.models import AdminActionLog, Worker, WorkerJournalEntry
from services import foreman_service, power_watch, telegram_binding
from services.telegram_service import wait_for_detached_sends

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

LOGIN = "/api/v1/foreman/request-auth"
PASSWORD = "вірний-пароль-1"
WRONG_ANSWER = {"detail": "Невірний номер або пароль"}


def _chat() -> int:
    return 2_000_000_000 + uuid.uuid4().int % 1_000_000_000


def _start(chat_id: int, payload: str, username: str | None = "new_phone") -> SimpleNamespace:
    return SimpleNamespace(
        chat=SimpleNamespace(id=chat_id),
        text=f"/start {payload}",
        from_user=SimpleNamespace(
            id=chat_id, username=username, first_name="Олена", last_name="Коваль"
        ),
    )


def _press(chat_id: int, data: str) -> SimpleNamespace:
    return SimpleNamespace(
        id="cb-test",
        data=data,
        from_user=SimpleNamespace(id=chat_id),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=chat_id), message_id=7, html_text="Запит", text="Запит"
        ),
    )


class _FakeBot:
    def __init__(self):
        self.sent: list[tuple[str, str, object]] = []
        self.answered: list[str | None] = []

    async def send_message(self, chat_id, text_, reply_markup=None, **kwargs):
        self.sent.append((str(chat_id), text_, reply_markup))
        return SimpleNamespace(chat=SimpleNamespace(id=chat_id), message_id=1)

    async def answer_callback_query(self, callback_id, text=None, show_alert=False):
        self.answered.append(text)

    async def edit_message_text(self, **kwargs):
        return None

    def texts_for(self, chat_id) -> list[str]:
        return [text_ for cid, text_, _ in self.sent if cid == str(chat_id)]

    def button_of(self, chat_id) -> str:
        markups = [m for cid, _, m in self.sent if cid == str(chat_id) and m is not None]
        return markups[-1].keyboard[0][0].callback_data


@pytest.fixture
def fake_bot(monkeypatch):
    fake = _FakeBot()
    monkeypatch.setattr(auth_bot, "bot", fake)
    auth_bot.user_states.clear()
    yield fake
    auth_bot.user_states.clear()


@pytest.fixture(autouse=True)
def bot_sessions(db, monkeypatch):
    """The handlers commit through sessions of their own; these roll back with the test."""

    def factory() -> AsyncSession:
        return AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

    monkeypatch.setattr(auth_bot, "AsyncSessionLocal", factory)


@pytest.fixture
def announced(monkeypatch):
    """What `power_watch.announce` was asked to say, in place of the keepers' chats."""
    said: list[tuple[object, str]] = []

    async def record(db, actor, act):
        said.append((actor, act))

    monkeypatch.setattr(power_watch, "announce", record)
    return said


@pytest_asyncio.fixture(autouse=True)
async def clean_door():
    await redis_client.connection_pool.disconnect()
    for pattern in (
        "rl:auth_request:*",
        "fails:number:*",
        "rate:number:*",
        "lockout:number:*",
        "fails:day:*",
        f"{telegram_binding.BIND_PREFIX}*",
    ):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


async def _unbound(make_worker, **kwargs) -> Worker:
    return await make_worker(
        "super_admin", password_hash=hash_secret(PASSWORD), tg_chat_id=None, **kwargs
    )


async def _sign_in(client, code: str, password: str = PASSWORD):
    return await client.post(LOGIN, json={"foreman_code": code, "pin_code": password})


def _ticket_of(link: str) -> str:
    prefix = (
        f"https://t.me/{telegram_binding.BOT_USERNAME}?start={telegram_binding.BIND_START_PREFIX}"
    )
    assert link.startswith(prefix)
    return link.removeprefix(prefix)


async def _reload(db, worker_id: int) -> Worker:
    return (
        await db.execute(
            select(Worker).where(Worker.id == worker_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


class TestTheDoorChecksThePasswordFirst:
    async def test_a_wrong_password_mints_nothing_and_reads_like_an_unknown_number(
        self, client, make_worker
    ):
        person = await _unbound(make_worker)

        wrong = await _sign_in(client, person.unique_code, "навмання")
        unknown = await _sign_in(client, "NO-SUCH-NUMBER", "навмання")

        assert wrong.status_code == unknown.status_code == 404
        assert wrong.content == unknown.content
        assert wrong.json() == WRONG_ANSWER
        assert [k async for k in redis_client.scan_iter(f"{telegram_binding.BIND_PREFIX}*")] == []

    async def test_the_right_password_with_no_chat_answers_the_bind_link(self, client, make_worker):
        person = await _unbound(make_worker)

        answer = await _sign_in(client, person.unique_code)

        assert answer.status_code == 200, answer.text
        body = answer.json()
        assert body["status"] == "bind_telegram"
        assert set(body) == {"status", "link", "expires_at", "poll"}
        ticket = _ticket_of(body["link"])
        stored = json.loads(await redis_client.get(f"{telegram_binding.BIND_PREFIX}{ticket}"))
        assert stored == {"worker_id": person.id, "poll": body["poll"]}
        ttl = await redis_client.ttl(f"{telegram_binding.BIND_PREFIX}{ticket}")
        assert 590 <= ttl <= telegram_binding.BIND_TTL_SECONDS
        # 32 random bytes; the deep link's payload stays inside Telegram's 64.
        assert len(ticket) == 43
        assert len(f"{telegram_binding.BIND_START_PREFIX}{ticket}") <= 64

    async def test_a_bound_account_still_gets_the_confirmation(self, client, make_worker):
        person = await make_worker("super_admin", password_hash=hash_secret(PASSWORD))

        answer = await _sign_in(client, person.unique_code)

        assert answer.status_code == 200, answer.text
        assert answer.json()["status"] == "pending"
        assert "poll_token" in answer.json() and "expires_at" in answer.json()


class TestTheBotRedeemsTheTicket:
    async def test_the_chat_is_bound_and_the_sign_in_approved(
        self, client, db, make_worker, fake_bot, announced
    ):
        person = await _unbound(make_worker)
        body = (await _sign_in(client, person.unique_code)).json()
        chat = _chat()

        await auth_bot.handle_start(_start(chat, f"bind_{_ticket_of(body['link'])}"))

        assert fake_bot.texts_for(chat) == [auth_bot.BIND_DONE]
        bound = await _reload(db, person.id)
        assert bound.tg_chat_id == str(chat)
        assert bound.tg_bound_at is not None
        status = await client.post(f"/api/v1/foreman/auth-status/{body['poll']}")
        assert status.status_code == 200, status.text
        assert status.json() == {"status": "approved", "telegram": "@new_phone"}
        assert "worker_code=" in status.headers.get("set-cookie", "")

        line = f"До запису {person.full_name} підключено Telegram @new_phone"
        assert announced == [(None, line)]
        audit = (
            (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Паролі")))
            .scalars()
            .all()
        )
        assert any(row.description.startswith(line) for row in audit)
        journal = (
            (
                await db.execute(
                    select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == person.id)
                )
            )
            .scalars()
            .all()
        )
        assert [row.details for row in journal] == ["Підключено Telegram @new_phone"]

    async def test_a_ticket_binds_once(self, client, db, make_worker, fake_bot, announced):
        person = await _unbound(make_worker)
        ticket = _ticket_of((await _sign_in(client, person.unique_code)).json()["link"])
        first, second = _chat(), _chat()

        await auth_bot.handle_start(_start(first, f"bind_{ticket}"))
        await auth_bot.handle_start(_start(second, f"bind_{ticket}"))

        assert fake_bot.texts_for(second) == [auth_bot.BIND_DEAD]
        assert (await _reload(db, person.id)).tg_chat_id == str(first)

    async def test_an_expired_ticket_is_the_dead_link(
        self, client, db, make_worker, fake_bot, announced
    ):
        person = await _unbound(make_worker)
        ticket = _ticket_of((await _sign_in(client, person.unique_code)).json()["link"])
        # Expiry is Redis's TTL; its end is the key gone.
        await redis_client.delete(f"{telegram_binding.BIND_PREFIX}{ticket}")
        chat = _chat()

        await auth_bot.handle_start(_start(chat, f"bind_{ticket}"))

        assert fake_bot.texts_for(chat) == [auth_bot.BIND_DEAD]
        assert (await _reload(db, person.id)).tg_chat_id is None
        assert announced == []

    async def test_a_chat_bound_to_another_account_is_refused(
        self, client, db, make_worker, fake_bot, announced
    ):
        chat = _chat()
        other = await make_worker("super_admin", tg_chat_id=str(chat))
        person = await _unbound(make_worker)
        ticket = _ticket_of((await _sign_in(client, person.unique_code)).json()["link"])

        await auth_bot.handle_start(_start(chat, f"bind_{ticket}"))

        assert fake_bot.texts_for(chat) == [auth_bot.BIND_FOREIGN_CHAT]
        assert (await _reload(db, person.id)).tg_chat_id is None
        assert (await _reload(db, other.id)).tg_chat_id == str(chat)
        assert announced == []

    async def test_the_old_chat_is_asked_first_and_its_yes_approves_the_sign_in(
        self, client, db, make_worker, fake_bot, announced
    ):
        old, new = _chat(), _chat()
        person = await _unbound(make_worker)
        await telegram_binding.remember_previous_chat(person.id, str(old))
        body = (await _sign_in(client, person.unique_code)).json()

        await auth_bot.handle_start(_start(new, f"bind_{_ticket_of(body['link'])}"))

        assert fake_bot.texts_for(new) == [auth_bot.BIND_OLD_CHAT_ASKED]
        assert telegram_binding.REBIND_QUESTION in fake_bot.texts_for(old)[0]
        assert (await _reload(db, person.id)).tg_chat_id is None
        pending = await client.post(f"/api/v1/foreman/auth-status/{body['poll']}")
        assert pending.json() == {"status": "pending"}

        await auth_bot.callback_allow_rebind(_press(old, fake_bot.button_of(old)))

        assert (await _reload(db, person.id)).tg_chat_id == str(new)
        assert fake_bot.texts_for(new)[-1] == auth_bot.BIND_DONE
        approved = await client.post(f"/api/v1/foreman/auth-status/{body['poll']}")
        assert approved.json() == {"status": "approved", "telegram": "@new_phone"}
        assert announced == [(None, f"До запису {person.full_name} підключено Telegram @new_phone")]

    async def test_a_name_without_a_handle_is_the_profiles(
        self, client, db, make_worker, fake_bot, announced
    ):
        person = await _unbound(make_worker)
        body = (await _sign_in(client, person.unique_code)).json()

        await auth_bot.handle_start(
            _start(_chat(), f"bind_{_ticket_of(body['link'])}", username=None)
        )

        status = await client.post(f"/api/v1/foreman/auth-status/{body['poll']}")
        assert status.json()["telegram"] == "Олена Коваль"


class TestTheBotAsksNothing:
    async def test_a_plain_start_from_a_stranger_names_the_site_and_opens_no_dialog(self, fake_bot):
        chat = _chat()

        await auth_bot.handle_start(
            SimpleNamespace(chat=SimpleNamespace(id=chat), text="/start", from_user=None)
        )

        assert fake_bot.texts_for(chat) == [auth_bot.GREETING.format(url=auth_bot.FRONTEND_URL)]
        # The router listens only to chats in `user_states`: a number typed
        # next is nobody's answer, and no password step exists to reach.
        assert chat not in auth_bot.user_states
        assert not hasattr(auth_bot, "process_pin_step")
        assert not hasattr(auth_bot, "process_id_step")

    async def test_a_bound_chat_hears_whose_it_is(self, make_worker, fake_bot):
        chat = _chat()
        person = await make_worker("super_admin", tg_chat_id=str(chat))

        await auth_bot.handle_start(
            SimpleNamespace(chat=SimpleNamespace(id=chat), text="/start", from_user=None)
        )

        assert fake_bot.texts_for(chat) == [auth_bot.GREETING_BOUND.format(name=person.full_name)]


async def test_nothing_reaches_api_telegram_org(client, db, make_worker, fake_bot, monkeypatch):
    """The whole road, with httpx itself refusing to send: the stub and the fake bot hold."""
    reached: list[str] = []
    real_send = httpx.AsyncClient.send

    async def refuse(self, request, *args, **kwargs):
        # The test client is an httpx client too: its own ASGI host passes.
        if request.url.host == "test":
            return await real_send(self, request, *args, **kwargs)
        reached.append(str(request.url))
        raise AssertionError(f"a request left the test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    person = await _unbound(make_worker)
    body = (await _sign_in(client, person.unique_code)).json()

    await auth_bot.handle_start(_start(_chat(), f"bind_{_ticket_of(body['link'])}"))
    await power_watch.wait_for_deliveries()
    await wait_for_detached_sends()

    assert (await _reload(db, person.id)).tg_chat_id is not None
    assert [url for url in reached if "api.telegram.org" in url] == []


async def test_the_e2e_stack_logs_the_bind_link(make_worker, monkeypatch, caplog):
    """`E2E_2FA_TO_LOG`: a spec on the stack with no bot finds the link by the marker."""
    monkeypatch.setattr(e2e_two_factor, "enabled", lambda: True)
    person = await _unbound(make_worker)

    with caplog.at_level("WARNING"):
        answer = await foreman_service.start_telegram_binding(person)

    assert f"{e2e_two_factor.LOG_MARKER} worker={person.id} bind_link={answer['link']}" in (
        caplog.text
    )
