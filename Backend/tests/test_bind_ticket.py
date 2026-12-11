"""The site's button binds Telegram; the bot takes no password («СК-53», plan P-187.3).

The bot's typed dialog asked a chat for a payroll number and a password, so the
password lived in a chat's history and every chat bought fresh guesses. Now the
management door checks the password first, and only a right one with no chat
bound mints a `tg:bind:` ticket: ten minutes, one use.

Since P-197.1 (D1) the link binds nothing by itself. The chat that opens
`t.me/{bot}?start=bind_{ticket}` is sent four digits; the person types them on
the sign-in screen, and only then does the backend bind the chat and approve the
waiting sign-in, or ask the chat with the say. A photographed or forwarded link
(scenario «b») is worth nothing without the screen.

Every Telegram here goes through the recording fake bot, the recorder below or
the conftest stub, and one test proves that nothing reaches the network at all.
"""

import json
import os
import re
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
from services import bind_code, foreman_service, power_watch, telegram_binding, telegram_service
from services.telegram_service import wait_for_detached_sends

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

LOGIN = "/api/v1/foreman/request-auth"
CODE = "/api/v1/foreman/bind-code"
PASSWORD = "вірний-пароль-1"
WRONG_ANSWER = {"detail": "Невірний номер або пароль"}
EXPIRED = {"detail": "Час підтвердження минув. Спробуйте ще раз."}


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
        self.refuse_chats: set[str] = set()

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
        """The last button sent to this chat, by the bot (telebot) or the backend (a dict)."""
        markups = [m for cid, _, m in self.sent if cid == str(chat_id) and m is not None]
        markup = markups[-1]
        if isinstance(markup, dict):
            return markup["inline_keyboard"][0][0]["callback_data"]
        return markup.keyboard[0][0].callback_data


@pytest.fixture
def fake_bot(monkeypatch):
    """The bot's client and the backend's `telegram_service.send_message`, one record.

    The site's code route speaks through `telegram_service` (P-197.1): the chat's
    «✅» and the old chat's question land here beside what the bot said.
    """
    fake = _FakeBot()
    monkeypatch.setattr(auth_bot, "bot", fake)

    async def record(chat_id, text_, *, reply_markup=None, **kwargs):
        if str(chat_id) in fake.refuse_chats:
            return False
        fake.sent.append((str(chat_id), text_, reply_markup))
        return True

    monkeypatch.setattr(telegram_service, "send_message", record)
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
        "tg:bind_code:*",
        "tg:bind_tries:*",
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


def _code_sent_to(fake_bot: _FakeBot, chat: int) -> str:
    """The four digits of the last code message this chat got."""
    found = re.search(r"Код для сайту: (\d{4})", fake_bot.texts_for(chat)[-1])
    assert found, fake_bot.texts_for(chat)
    return found.group(1)


async def _post_code(client, poll: str, code: str):
    return await client.post(CODE, json={"poll": poll, "code": code})


async def _poll(client, poll: str):
    return await client.post(f"/api/v1/foreman/auth-status/{poll}")


async def _reload(db, worker_id: int) -> Worker:
    return (
        await db.execute(
            select(Worker).where(Worker.id == worker_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _code_for(client, fake_bot, person: Worker, chat: int) -> tuple[str, str]:
    """The door, the chat's «Start» and the digits it was sent: (poll, code)."""
    body = (await _sign_in(client, person.unique_code)).json()
    await auth_bot.handle_start(_start(chat, f"bind_{_ticket_of(body['link'])}"))
    return body["poll"], _code_sent_to(fake_bot, chat)


def _wrong(code: str) -> str:
    return f"{(int(code) + 1) % 10_000:04d}"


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


class TestTheLinkSendsOnlyACode:
    async def test_the_link_alone_binds_nothing(self, client, db, make_worker, fake_bot, announced):
        person = await _unbound(make_worker)
        body = (await _sign_in(client, person.unique_code)).json()
        ttl_before = await redis_client.pttl(f"auth_session:{body['poll']}")
        chat = _chat()

        await auth_bot.handle_start(_start(chat, f"bind_{_ticket_of(body['link'])}"))

        [message] = fake_bot.texts_for(chat)
        code = _code_sent_to(fake_bot, chat)
        assert message.startswith(f"🔒 <b>Код для сайту: {code}</b>")
        assert "Введіть його на сторінці входу, де ви щойно вводили пароль." in message
        assert "Нікому не кажіть цей код." in message
        until = re.search(r"Код діє до (\d\d:\d\d)\.", message)
        assert until, message
        assert (await _reload(db, person.id)).tg_chat_id is None
        assert announced == []
        status = await _poll(client, body["poll"])
        assert status.status_code == 200, status.text
        assert status.json()["status"] == "enter_code"
        assert status.json()["telegram"] == "@new_phone"
        assert status.json()["expires_at"][11:16] == until.group(1)
        assert "set-cookie" not in status.headers
        # The digits are never stored as typed, and the sign-in lives no longer.
        stored = await redis_client.get(f"tg:bind_code:{body['poll']}")
        assert code not in stored
        assert await redis_client.pttl(f"auth_session:{body['poll']}") <= ttl_before

    async def test_a_ticket_works_once(self, client, db, make_worker, fake_bot, announced):
        person = await _unbound(make_worker)
        ticket = _ticket_of((await _sign_in(client, person.unique_code)).json()["link"])
        first, second = _chat(), _chat()

        await auth_bot.handle_start(_start(first, f"bind_{ticket}"))
        await auth_bot.handle_start(_start(second, f"bind_{ticket}"))

        assert fake_bot.texts_for(second) == [auth_bot.BIND_DEAD]
        assert (await _reload(db, person.id)).tg_chat_id is None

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

    async def test_a_sign_in_that_is_gone_is_the_dead_link_too(
        self, client, db, make_worker, fake_bot, announced
    ):
        person = await _unbound(make_worker)
        body = (await _sign_in(client, person.unique_code)).json()
        await redis_client.delete(f"auth_session:{body['poll']}")
        chat = _chat()

        await auth_bot.handle_start(_start(chat, f"bind_{_ticket_of(body['link'])}"))

        assert fake_bot.texts_for(chat) == [auth_bot.BIND_DEAD]
        assert await redis_client.get(f"tg:bind_code:{body['poll']}") is None
        assert await redis_client.get(f"auth_session:{body['poll']}") is None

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

    async def test_a_name_without_a_handle_is_the_profiles(
        self, client, db, make_worker, fake_bot, announced
    ):
        person = await _unbound(make_worker)
        body = (await _sign_in(client, person.unique_code)).json()

        await auth_bot.handle_start(
            _start(_chat(), f"bind_{_ticket_of(body['link'])}", username=None)
        )

        status = await _poll(client, body["poll"])
        assert status.json()["telegram"] == "Олена Коваль"


class TestTheCodeOnTheSiteBinds:
    async def test_the_right_code_binds_writes_the_three_records_and_approves(
        self, client, db, make_worker, fake_bot, announced
    ):
        person = await _unbound(make_worker)
        chat = _chat()
        poll, code = await _code_for(client, fake_bot, person, chat)

        answer = await _post_code(client, poll, code)

        assert answer.status_code == 200, answer.text
        assert answer.json() == {"status": "approved"}
        assert fake_bot.texts_for(chat)[-1] == telegram_binding.BIND_DONE
        bound = await _reload(db, person.id)
        assert bound.tg_chat_id == str(chat)
        assert bound.tg_bound_at is not None
        line = f"До запису {person.full_name} підключено Telegram @new_phone"
        assert announced == [(None, line)]
        audit = (
            (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Паролі")))
            .scalars()
            .all()
        )
        assert [row.description for row in audit if row.description.startswith(line)] == [
            f"{line} (№{person.unique_code})"
        ]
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

        # A second right post binds nothing more.
        again = await _post_code(client, poll, code)
        assert again.status_code == 200, again.text
        assert again.json() == {"status": "approved"}
        assert len(announced) == 1
        assert fake_bot.texts_for(chat).count(telegram_binding.BIND_DONE) == 1

        status = await _poll(client, poll)
        assert status.status_code == 200, status.text
        assert status.json() == {"status": "approved", "telegram": "@new_phone"}
        assert "worker_code=" in status.headers.get("set-cookie", "")

        # The sign-in is claimed: the code is worth nothing after it.
        late = await _post_code(client, poll, code)
        assert late.status_code == 404 and late.json() == EXPIRED

    async def test_a_miss_counts_down_and_binds_nothing(
        self, client, db, make_worker, fake_bot, announced
    ):
        person = await _unbound(make_worker)
        poll, code = await _code_for(client, fake_bot, person, _chat())

        first = await _post_code(client, poll, _wrong(code))
        second = await _post_code(client, poll, "abcd")

        assert first.status_code == 400
        assert first.json() == {"detail": "Код не збігається. Залишилось спроб: 4."}
        assert second.status_code == 400
        assert second.json() == {"detail": "Код не збігається. Залишилось спроб: 3."}
        assert (await _reload(db, person.id)).tg_chat_id is None
        assert announced == []
        assert (await _poll(client, poll)).json()["status"] == "enter_code"

        # Still alive: the right code binds after the misses.
        right = await _post_code(client, poll, code)
        assert right.json() == {"status": "approved"}

    async def test_the_fifth_miss_burns_the_sign_in(
        self, client, db, make_worker, fake_bot, announced
    ):
        person = await _unbound(make_worker)
        poll, code = await _code_for(client, fake_bot, person, _chat())

        answers = [await _post_code(client, poll, _wrong(code)) for _ in range(5)]

        assert [a.status_code for a in answers] == [400, 400, 400, 400, 410]
        assert answers[3].json() == {"detail": "Код не збігається. Залишилось спроб: 1."}
        assert answers[4].json() == {
            "detail": "Код введено неправильно п'ять разів. Почніть вхід ще раз."
        }
        assert (await _poll(client, poll)).status_code == 404
        right = await _post_code(client, poll, code)
        assert right.status_code == 404 and right.json() == EXPIRED
        assert (await _reload(db, person.id)).tg_chat_id is None
        assert announced == []
        assert await redis_client.get(f"tg:bind_tries:{poll}") is None

    async def test_a_code_for_another_poll_is_a_miss(
        self, client, db, make_worker, fake_bot, announced, monkeypatch
    ):
        digits = iter([1234, 5678])
        monkeypatch.setattr(
            bind_code,
            "secrets",
            SimpleNamespace(
                randbelow=lambda _n: next(digits), token_hex=bind_code.secrets.token_hex
            ),
        )
        first, second = await _unbound(make_worker), await _unbound(make_worker)
        first_poll, first_code = await _code_for(client, fake_bot, first, _chat())
        second_poll, second_code = await _code_for(client, fake_bot, second, _chat())
        assert (first_code, second_code) == ("1234", "5678")

        crossed = await _post_code(client, second_poll, first_code)

        assert crossed.status_code == 400
        assert crossed.json() == {"detail": "Код не збігається. Залишилось спроб: 4."}
        assert (await _reload(db, first.id)).tg_chat_id is None
        assert (await _reload(db, second.id)).tg_chat_id is None
        assert (await _poll(client, first_poll)).json()["status"] == "enter_code"

    async def test_an_expired_sign_in_gets_the_expiry_sentence(
        self, client, db, make_worker, fake_bot, announced
    ):
        person = await _unbound(make_worker)
        poll, code = await _code_for(client, fake_bot, person, _chat())
        # Expiry is Redis's TTL; its end is the key gone.
        await redis_client.delete(f"auth_session:{poll}")

        answer = await _post_code(client, poll, code)

        assert answer.status_code == 404
        assert answer.json() == EXPIRED
        assert (await _reload(db, person.id)).tg_chat_id is None
        assert announced == []

    async def test_a_wrong_poll_leaks_nothing(self, client, make_worker, fake_bot, announced):
        unknown = await _post_code(client, "no-such-poll", "1234")
        # A live sign-in that is no binding one: a bound account's confirmation.
        bound = await make_worker("super_admin", password_hash=hash_secret(PASSWORD))
        plain_poll = (await _sign_in(client, bound.unique_code)).json()["poll_token"]
        plain = await _post_code(client, plain_poll, "1234")

        assert unknown.status_code == plain.status_code == 404
        assert unknown.content == plain.content
        assert unknown.json() == EXPIRED
        assert await redis_client.get("tg:bind_tries:no-such-poll") is None
        assert await redis_client.get(f"tg:bind_tries:{plain_poll}") is None
        assert (await _poll(client, plain_poll)).json() == {"status": "pending"}

    async def test_the_chat_that_opened_the_link_first_binds_nothing_without_the_screen(
        self, client, db, make_worker, fake_bot, announced
    ):
        """Scenario «b»: a stranger's chat B opens the photographed link before the person.

        B gets the code; the person at the browser does not have it, and the
        screen names B, so nothing is bound however long they wait.
        """
        person = await _unbound(make_worker)
        body = (await _sign_in(client, person.unique_code)).json()
        stranger = _chat()

        await auth_bot.handle_start(
            _start(stranger, f"bind_{_ticket_of(body['link'])}", username="stranger")
        )
        mine = _chat()
        await auth_bot.handle_start(_start(mine, f"bind_{_ticket_of(body['link'])}"))

        assert fake_bot.texts_for(mine) == [auth_bot.BIND_DEAD]
        status = await _poll(client, body["poll"])
        assert status.json()["status"] == "enter_code"
        assert status.json()["telegram"] == "@stranger"
        assert (await _reload(db, person.id)).tg_chat_id is None
        assert announced == []

    async def test_a_chat_bound_elsewhere_after_the_code_is_refused(
        self, client, db, make_worker, fake_bot, announced
    ):
        person = await _unbound(make_worker)
        chat = _chat()
        poll, code = await _code_for(client, fake_bot, person, chat)
        # Meanwhile the same chat became another account's.
        other = await make_worker("super_admin", tg_chat_id=str(chat))

        answer = await _post_code(client, poll, code)

        assert answer.status_code == 409
        assert answer.json() == {"detail": telegram_binding.BIND_FOREIGN_CHAT}
        assert (await _reload(db, person.id)).tg_chat_id is None
        assert (await _reload(db, other.id)).tg_chat_id == str(chat)
        assert (await _poll(client, poll)).status_code == 404
        assert announced == []


class TestTheOldChatHasTheSay:
    async def test_the_right_code_asks_the_old_chat_and_its_yes_binds_and_approves(
        self, client, db, make_worker, fake_bot, announced
    ):
        old, new = _chat(), _chat()
        person = await _unbound(make_worker)
        await telegram_binding.remember_previous_chat(person.id, str(old))
        poll, code = await _code_for(client, fake_bot, person, new)

        answer = await _post_code(client, poll, code)

        assert answer.status_code == 200, answer.text
        assert answer.json() == {"status": "old_chat_asked"}
        assert fake_bot.texts_for(old) == [telegram_binding.REBIND_QUESTION_TEXT]
        assert fake_bot.button_of(old).startswith(telegram_binding.REBIND_CALLBACK)
        assert (await _reload(db, person.id)).tg_chat_id is None
        assert (await _poll(client, poll)).json() == {"status": "old_chat_asked"}
        # The code is spent: a second post neither asks again nor binds.
        again = await _post_code(client, poll, code)
        assert again.json() == {"status": "old_chat_asked"}
        assert len(fake_bot.texts_for(old)) == 1

        await auth_bot.callback_allow_rebind(_press(old, fake_bot.button_of(old)))

        assert (await _reload(db, person.id)).tg_chat_id == str(new)
        assert fake_bot.texts_for(new)[-1] == auth_bot.BIND_DONE
        approved = await _poll(client, poll)
        assert approved.json() == {"status": "approved", "telegram": "@new_phone"}
        assert announced == [(None, f"До запису {person.full_name} підключено Telegram @new_phone")]

    async def test_an_old_chat_that_cannot_be_asked_ends_the_sign_in(
        self, client, db, make_worker, fake_bot, announced
    ):
        old, new = _chat(), _chat()
        person = await _unbound(make_worker)
        await telegram_binding.remember_previous_chat(person.id, str(old))
        fake_bot.refuse_chats.add(str(old))
        poll, code = await _code_for(client, fake_bot, person, new)

        answer = await _post_code(client, poll, code)

        assert answer.status_code == 409
        assert answer.json() == {"detail": bind_code.OLD_CHAT_SILENT}
        assert (await _reload(db, person.id)).tg_chat_id is None
        assert (await _poll(client, poll)).status_code == 404
        # The question that never went out leaves no «Так» to press later.
        asked = [
            json.loads(await redis_client.get(key) or "{}").get("worker_id")
            async for key in redis_client.scan_iter("tg:rebind:*")
        ]
        assert person.id not in asked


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


async def test_nothing_reaches_api_telegram_org(client, db, make_worker, monkeypatch):
    """The whole road, with httpx itself refusing to send: the stub and the fake bot hold.

    The conftest stub stays on `telegram_service.send_message` here (no `fake_bot`
    recorder): the backend's own messages take the road the plant's would.
    """
    reached: list[str] = []
    real_send = httpx.AsyncClient.send

    async def refuse(self, request, *args, **kwargs):
        # The test client is an httpx client too: its own ASGI host passes.
        if request.url.host == "test":
            return await real_send(self, request, *args, **kwargs)
        reached.append(str(request.url))
        raise AssertionError(f"a request left the test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    bot = _FakeBot()
    monkeypatch.setattr(auth_bot, "bot", bot)
    person = await _unbound(make_worker)
    chat = _chat()
    body = (await _sign_in(client, person.unique_code)).json()

    await auth_bot.handle_start(_start(chat, f"bind_{_ticket_of(body['link'])}"))
    answer = await _post_code(client, body["poll"], _code_sent_to(bot, chat))
    await power_watch.wait_for_deliveries()
    await wait_for_detached_sends()

    assert answer.json() == {"status": "approved"}, answer.text
    assert (await _reload(db, person.id)).tg_chat_id == str(chat)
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


async def test_the_e2e_stack_logs_the_bind_code(make_worker, monkeypatch, caplog):
    """The four digits the chat is sent reach the log the way the link does (P-197.1)."""
    monkeypatch.setattr(e2e_two_factor, "enabled", lambda: True)
    person = await _unbound(make_worker)
    answer = await foreman_service.start_telegram_binding(person)

    with caplog.at_level("WARNING"):
        offer = await bind_code.offer_bind_code(answer["poll"], person.id, _chat(), "@new_phone")

    assert offer is not None
    assert f"{e2e_two_factor.LOG_MARKER} worker={person.id} bind_code={offer.code}" in (caplog.text)
