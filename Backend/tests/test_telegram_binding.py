"""A Telegram chat is bound only by somebody who proved who they are («СК-32», F2 F4 F5).

Three findings of the 01.11.2026 scan, one rule. The login screen handed a
worker's binding ticket to anybody with a phone number and a live code (F5). A
password typed in a new chat moved the second factor by itself, and the guesses
behind it cost only the chat (F2). A first password set from a phone number was
followed by a chat the same person bound, and a chat bound under the worker
credential became a management second factor at the promotion (F4).

Every Telegram here goes through a recording fake or the conftest stub.
"""

import os
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

# Imported for real, so it needs a token in the environment; nothing here
# reaches Telegram, the fake bot below replaces the client.
os.environ.setdefault("AUTH_BOT_TOKEN", "123456:TEST-TOKEN")

import api.routers.auth as auth_router
import auth_bot
from core.passwords import hash_secret, verify_secret
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.security import FLOOR_PROOF_REFUSAL
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    Worker,
    WorkerDevice,
    WorkerJournalEntry,
    WorkerSession,
)
from services import auth_service, power_watch, telegram_binding, telegram_service
from services.foreman_service import undo_promotion_password
from services.presence import BY_DOOR, Presence
from services.telegram_service import wait_for_detached_sends
from services.ws_manager import manager

pytestmark = pytest.mark.db

IDENTIFY = "/api/v1/auth/identify"
TELEGRAM_LINK = "/api/v1/auth/profile/telegram-link"
PROMOTION = "/api/v1/auth/profile/promotion"
PROMOTION_PASSWORD = "/api/v1/auth/profile/promotion/password"
SET_FIRST_PASSWORD = "/api/v1/auth/set-first-password"
NEW_PASSWORD = "мій-новий-пароль-1"


def _phone() -> str:
    return f"+38050{uuid.uuid4().int % 10_000_000:07d}"


def _chat() -> int:
    return 2_000_000_000 + uuid.uuid4().int % 1_000_000_000


def _message(chat_id: int, text_: str) -> SimpleNamespace:
    return SimpleNamespace(chat=SimpleNamespace(id=chat_id), text=text_)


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
        if str(chat_id) in self.refuse_chats:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        self.sent.append((str(chat_id), text_, reply_markup))
        return SimpleNamespace(chat=SimpleNamespace(id=chat_id), message_id=1)

    async def answer_callback_query(self, callback_id, text=None, show_alert=False):
        self.answered.append(text)

    async def edit_message_text(self, **kwargs):
        return None

    def texts_for(self, chat_id) -> str:
        return "\n".join(text_ for cid, text_, _ in self.sent if cid == str(chat_id))

    def button_of(self, chat_id) -> str:
        """The callback data of the last button sent to this chat."""
        markups = [m for cid, _, m in self.sent if cid == str(chat_id) and m is not None]
        return markups[-1].keyboard[0][0].callback_data


@pytest.fixture
def fake_bot(monkeypatch):
    fake = _FakeBot()
    monkeypatch.setattr(auth_bot, "bot", fake)
    auth_bot.user_states.clear()
    yield fake
    auth_bot.user_states.clear()


@pytest.fixture
def known_phone_cookie(db, device_cookie):
    """A session on a phone that is this person's first («СК-30») and past its 2 h
    («СК-35»): what the link asks."""

    async def _headers(worker) -> dict:
        headers = await device_cookie(worker)
        phone = WorkerDevice(
            worker_id=worker.id,
            token_hash=uuid.uuid4().hex,
            label="Телефон",
            trusted_at=now_kyiv() - timedelta(hours=2),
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


@pytest.fixture(autouse=True)
def bot_sessions(db, monkeypatch):
    """The handlers commit through sessions of their own; these roll back with the test."""

    def factory() -> AsyncSession:
        return AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

    monkeypatch.setattr(auth_bot, "AsyncSessionLocal", factory)


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis():
    await redis_client.connection_pool.disconnect()
    for pattern in (
        "rl:telegram_link:*",
        "rl:auth_identify*",
        "rl:set_first_password:*",
        "rl:worker_password:*",
        "rl:promotion_password:*",
        "rl:promotion_state:*",
        "rl:auth_login*",
    ):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


@pytest_asyncio.fixture
async def partner(db, make_worker):
    """An outside partner: the external bundle and no credential."""
    bundle = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)

    async def _make(**kwargs):
        kwargs.setdefault("phone", _phone())
        kwargs.setdefault("specialization", "order_manager")
        kwargs.setdefault("password_hash", None)
        return await make_worker(bundle, **kwargs)

    return _make


async def _reload(db, worker_id: int) -> Worker:
    return (
        await db.execute(
            select(Worker).where(Worker.id == worker_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _type_password(chat: int, worker: Worker, secret: str) -> None:
    auth_bot.user_states[chat] = {
        "stage": "pin",
        "unique_code": worker.unique_code,
        "attempts": 0,
    }
    await auth_bot.process_pin_step(_message(chat, secret))


# The keeper's six digits each promotion answered («СК-54»), by worker id: the
# promotion screen wants them with the new password.
_CODES: dict[int, str] = {}


async def _promote(client, auth_cookie, make_worker, worker: Worker) -> Worker:
    director = await make_worker("super_admin")
    resp = await client.put(
        f"/api/v1/admin/worker/{worker.id}/role",
        json={"system_role": "senior"},
        headers=auth_cookie(director),
    )
    assert resp.status_code == 200, resp.text
    _CODES[worker.id] = resp.json()["first_password"]["code"]
    return director


# ---------------------------------------------------------------------------
# F5: the login screen hands out no worker's ticket
# ---------------------------------------------------------------------------


async def test_identify_gives_a_present_worker_and_a_stranger_identical_bodies(
    client, make_worker, monkeypatch
):
    # The old answer: a live code and «present today» earned the binding ticket.
    async def at_the_door(db, worker, at=None):
        return Presence(True, BY_DOOR)

    monkeypatch.setattr(auth_router, "present_today", at_the_door, raising=False)
    phone = _phone()
    await make_worker("worker", phone=phone)
    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")

    worker = await client.post(IDENTIFY, json={"contact": phone, "session_id": session_id})
    stranger = await client.post(IDENTIFY, json={"contact": _phone(), "session_id": session_id})

    assert worker.status_code == 200, worker.text
    assert worker.json()["telegram_ticket"] is None
    assert worker.json() == stranger.json()


async def test_the_cabinet_route_needs_the_floor_proof(client, make_worker, unproved_cookie):
    welder = await make_worker("worker")

    resp = await client.post(TELEGRAM_LINK, headers=await unproved_cookie(welder))

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == FLOOR_PROOF_REFUSAL


async def test_the_cabinet_route_needs_a_session(client):
    assert (await client.post(TELEGRAM_LINK)).status_code == 401


async def test_the_cabinet_route_refuses_a_shared_screen(client, db, make_worker, device_cookie):
    # A table PIN or a badge session carries the proof at birth, and it is the
    # table's: whoever sits there next must not bind a chat to this account.
    welder = await make_worker("worker", tg_chat_id=None)
    cookie = await device_cookie(welder)
    await db.execute(
        update(WorkerSession).where(WorkerSession.worker_id == welder.id).values(station_code="1_1")
    )
    await db.flush()

    resp = await client.post(TELEGRAM_LINK, headers=cookie)

    assert resp.status_code == 403, resp.text


async def test_a_password_account_binds_at_the_bots_door_not_here(
    client, make_worker, device_cookie
):
    foreman = await make_worker("sub_admin")

    resp = await client.post(TELEGRAM_LINK, headers=await device_cookie(foreman))

    assert resp.status_code == 403, resp.text
    assert "табельний номер" in resp.json()["detail"]


async def test_the_link_from_the_cabinet_binds_the_worker(
    client, db, fake_bot, make_worker, known_phone_cookie
):
    welder = await make_worker("worker", tg_chat_id=None)

    resp = await client.post(TELEGRAM_LINK, headers=await known_phone_cookie(welder))

    assert resp.status_code == 200, resp.text
    chat = _chat()
    await auth_bot.handle_start(_message(chat, f"/start lnk_{resp.json()['ticket']}"))
    assert (await _reload(db, welder.id)).tg_chat_id == str(chat)
    assert "Успішно прив'язано" in fake_bot.texts_for(chat)


async def test_a_ticket_not_minted_in_the_cabinet_binds_no_worker(db, fake_bot, make_worker):
    # What `/auth/identify` used to mint, and what a ticket already in Redis at
    # the deploy still is: a bare id.
    welder = await make_worker("worker", tg_chat_id=None)
    ticket = await auth_service.issue_telegram_ticket(welder)
    chat = _chat()

    await auth_bot.handle_start(_message(chat, f"/start lnk_{ticket}"))

    assert (await _reload(db, welder.id)).tg_chat_id is None
    assert auth_bot.user_states[chat]["stage"] == "id"
    assert "Успішно прив'язано" not in fake_bot.texts_for(chat)


# ---------------------------------------------------------------------------
# F2: a rebind waits for the old chat
# ---------------------------------------------------------------------------


async def test_a_rebind_waits_for_the_old_chat_and_nothing_moves_without_it(
    db, fake_bot, make_worker
):
    old_chat, new_chat = _chat(), _chat()
    foreman = await make_worker(
        "sub_admin", tg_chat_id=str(old_chat), password_hash=hash_secret(NEW_PASSWORD)
    )

    await _type_password(new_chat, foreman, NEW_PASSWORD)

    assert (await _reload(db, foreman.id)).tg_chat_id == str(old_chat)
    assert "Хтось прив'язує ваш акаунт до іншого Telegram. Дозволити?" in fake_bot.texts_for(
        old_chat
    )
    told = fake_bot.texts_for(new_chat)
    assert "Успішно прив'язано" not in told
    assert "Попросіть керівника зміни або директора" in told


async def test_the_old_chats_yes_moves_the_binding_once(db, fake_bot, make_worker):
    old_chat, new_chat = _chat(), _chat()
    foreman = await make_worker(
        "sub_admin", tg_chat_id=str(old_chat), password_hash=hash_secret(NEW_PASSWORD)
    )
    await _type_password(new_chat, foreman, NEW_PASSWORD)
    button = fake_bot.button_of(old_chat)

    await auth_bot.callback_allow_rebind(_press(old_chat, button))

    assert (await _reload(db, foreman.id)).tg_chat_id == str(new_chat)
    assert "Успішно прив'язано" in fake_bot.texts_for(new_chat)

    # Single-use: the same button, pressed again, moves nothing.
    third = _chat()
    await _type_password(third, foreman, NEW_PASSWORD)
    await auth_bot.callback_allow_rebind(_press(old_chat, button))
    assert (await _reload(db, foreman.id)).tg_chat_id == str(new_chat)


async def test_a_press_from_another_chat_neither_moves_nor_spends_it(db, fake_bot, make_worker):
    old_chat, new_chat = _chat(), _chat()
    foreman = await make_worker(
        "sub_admin", tg_chat_id=str(old_chat), password_hash=hash_secret(NEW_PASSWORD)
    )
    await _type_password(new_chat, foreman, NEW_PASSWORD)
    button = fake_bot.button_of(old_chat)

    await auth_bot.callback_allow_rebind(_press(new_chat, button))

    assert (await _reload(db, foreman.id)).tg_chat_id == str(old_chat)
    assert fake_bot.answered[-1] == auth_bot.CONFIRM_NOT_YOURS

    await auth_bot.callback_allow_rebind(_press(old_chat, button))
    assert (await _reload(db, foreman.id)).tg_chat_id == str(new_chat)


async def test_an_unreachable_old_chat_moves_nothing_and_names_the_keeper(
    db, fake_bot, make_worker
):
    old_chat, new_chat = _chat(), _chat()
    foreman = await make_worker(
        "sub_admin", tg_chat_id=str(old_chat), password_hash=hash_secret(NEW_PASSWORD)
    )
    fake_bot.refuse_chats.add(str(old_chat))

    await _type_password(new_chat, foreman, NEW_PASSWORD)

    assert (await _reload(db, foreman.id)).tg_chat_id == str(old_chat)
    assert "Попросіть керівника зміни або директора" in fake_bot.texts_for(new_chat)


async def test_a_cabinet_link_on_a_bound_account_asks_the_old_chat_too(
    client, db, fake_bot, make_worker, known_phone_cookie
):
    old_chat, new_chat = _chat(), _chat()
    welder = await make_worker("worker", tg_chat_id=str(old_chat))
    resp = await client.post(TELEGRAM_LINK, headers=await known_phone_cookie(welder))
    assert resp.status_code == 200, resp.text

    await auth_bot.handle_start(_message(new_chat, f"/start lnk_{resp.json()['ticket']}"))

    assert (await _reload(db, welder.id)).tg_chat_id == str(old_chat)
    assert "Дозволити?" in fake_bot.texts_for(old_chat)


async def _the_phone_of(db, worker_id: int) -> WorkerDevice:
    return (
        await db.execute(select(WorkerDevice).where(WorkerDevice.worker_id == worker_id))
    ).scalar_one()


async def test_a_cabinet_rebind_remembers_the_phone_that_asked(
    client, db, fake_bot, make_worker, known_phone_cookie
):
    """«СК-35»: a chat that moved on the old chat's «Так» still goes with the phone
    whose link asked for the move."""
    old_chat, new_chat = _chat(), _chat()
    welder = await make_worker("worker", tg_chat_id=str(old_chat))
    resp = await client.post(TELEGRAM_LINK, headers=await known_phone_cookie(welder))
    await auth_bot.handle_start(_message(new_chat, f"/start lnk_{resp.json()['ticket']}"))

    await auth_bot.callback_allow_rebind(_press(old_chat, fake_bot.button_of(old_chat)))

    moved = await _reload(db, welder.id)
    assert moved.tg_chat_id == str(new_chat)
    assert moved.tg_bound_device_id == (await _the_phone_of(db, welder.id)).id


async def test_a_rebind_for_a_phone_forgotten_meanwhile_moves_nothing(
    client, db, fake_bot, make_worker, known_phone_cookie
):
    old_chat, new_chat = _chat(), _chat()
    welder = await make_worker("worker", tg_chat_id=str(old_chat))
    resp = await client.post(TELEGRAM_LINK, headers=await known_phone_cookie(welder))
    await auth_bot.handle_start(_message(new_chat, f"/start lnk_{resp.json()['ticket']}"))
    phone = await _the_phone_of(db, welder.id)
    phone.revoked_at = now_kyiv()
    phone.revoked_reason = "Забуто"
    await db.flush()

    await auth_bot.callback_allow_rebind(_press(old_chat, fake_bot.button_of(old_chat)))

    still = await _reload(db, welder.id)
    assert still.tg_chat_id == str(old_chat)
    assert still.tg_bound_device_id is None
    assert "більше не підтверджений" in fake_bot.texts_for(new_chat)


async def test_failures_typed_in_the_bot_count_against_the_account(db, fake_bot, make_worker):
    # Three fresh guesses per Telegram account was the hole: the budget lived on
    # the chat alone, with the second factor as the prize.
    owner_chat = _chat()
    foreman = await make_worker(
        "sub_admin", tg_chat_id=str(owner_chat), password_hash=hash_secret(NEW_PASSWORD)
    )
    guesser = _chat()

    for _ in range(3):
        await _type_password(guesser, foreman, "не-той-пароль")

    assert await redis_client.get(f"lockout:{foreman.id}") == "1"
    assert await redis_client.get(f"lockout:chat:{guesser}") == "1"
    assert "заблоковано на 15 хвилин" in fake_bot.texts_for(owner_chat)


async def test_a_fresh_chat_takes_no_guess_at_a_locked_account_and_learns_nothing(
    db, fake_bot, make_worker
):
    foreman = await make_worker(
        "sub_admin", tg_chat_id=str(_chat()), password_hash=hash_secret(NEW_PASSWORD)
    )
    await redis_client.setex(f"lockout:{foreman.id}", 900, "1")
    right_at_locked, wrong_at_nobody = _chat(), _chat()
    nobody = await make_worker("worker", tg_chat_id=None)

    await _type_password(right_at_locked, foreman, NEW_PASSWORD)
    auth_bot.user_states[wrong_at_nobody] = {
        "stage": "pin",
        "unique_code": nobody.unique_code,
        "attempts": 0,
        "real": False,
    }
    await auth_bot.process_pin_step(_message(wrong_at_nobody, "0000"))

    assert "Дозволити?" not in fake_bot.texts_for(foreman.tg_chat_id)
    assert fake_bot.texts_for(right_at_locked) == fake_bot.texts_for(wrong_at_nobody)


# ---------------------------------------------------------------------------
# The lost phone: the dossier's clear
# ---------------------------------------------------------------------------


async def test_the_keeper_clears_a_lost_phone_and_the_new_chat_binds(
    client, db, fake_bot, make_worker, auth_cookie, monkeypatch
):
    announced: list[str] = []

    async def record(db_, actor, act):
        announced.append(act)

    monkeypatch.setattr(power_watch, "announce", record)
    director = await make_worker("super_admin")
    old_chat, new_chat = _chat(), _chat()
    foreman = await make_worker(
        "sub_admin", tg_chat_id=str(old_chat), password_hash=hash_secret(NEW_PASSWORD)
    )

    resp = await client.post(
        f"/api/v1/admin/worker/{foreman.id}/clear-telegram", headers=auth_cookie(director)
    )

    assert resp.status_code == 200, resp.text
    assert (await _reload(db, foreman.id)).tg_chat_id is None
    assert len(announced) == 1 and foreman.full_name in announced[0]
    journal = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == director.full_name,
                    AdminActionLog.description.like("Очистив прив'язку Telegram%"),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(journal) == 1
    person = (
        (
            await db.execute(
                select(WorkerJournalEntry.details).where(
                    WorkerJournalEntry.worker_id == foreman.id,
                    WorkerJournalEntry.details.like("Очистив прив'язку Telegram%"),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(person) == 1

    await _type_password(new_chat, foreman, NEW_PASSWORD)
    assert (await _reload(db, foreman.id)).tg_chat_id == str(new_chat)


async def test_the_clear_has_the_resets_gates(client, db, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    lead = await make_worker("shift_lead", tg_chat_id=str(_chat()))
    target = await make_worker("worker", tg_chat_id=str(_chat()))
    route = f"/api/v1/admin/worker/{target.id}/clear-telegram"

    refused = await client.post(route, headers=auth_cookie(foreman))
    assert refused.status_code == 403, refused.text

    # The ladder, as on the reset: the shift lead never reaches the director.
    director_chat = str(_chat())
    await db.execute(
        update(Worker).where(Worker.id == director.id).values(tg_chat_id=director_chat)
    )
    await db.flush()
    upward = await client.post(
        f"/api/v1/admin/worker/{director.id}/clear-telegram", headers=auth_cookie(lead)
    )
    assert upward.status_code == 403, upward.text

    own = await client.post(
        f"/api/v1/admin/worker/{director.id}/clear-telegram", headers=auth_cookie(director)
    )
    assert own.status_code == 400, own.text

    higher = await make_worker("programmer", tg_chat_id=str(_chat()))
    above = await client.post(
        f"/api/v1/admin/worker/{higher.id}/clear-telegram", headers=auth_cookie(director)
    )
    assert above.status_code == 403, above.text

    assert (await _reload(db, target.id)).tg_chat_id is not None


async def test_clearing_nothing_says_so(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    target = await make_worker("worker", tg_chat_id=None)

    resp = await client.post(
        f"/api/v1/admin/worker/{target.id}/clear-telegram", headers=auth_cookie(director)
    )

    assert resp.status_code == 409, resp.text


# ---------------------------------------------------------------------------
# F4 (a): the partner's window needs the keeper's code
# ---------------------------------------------------------------------------


async def _open_the_window(client, make_worker, auth_cookie, person: Worker) -> str:
    programmer = await make_worker("programmer")
    resp = await client.post(
        f"/api/v1/admin/worker/{person.id}/reopen-first-password",
        headers=auth_cookie(programmer),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["code"]


async def _ticket(client, person: Worker) -> str:
    resp = await client.post(IDENTIFY, json={"contact": person.phone})
    assert resp.json()["outcome"] == "promoted", resp.text
    return resp.json()["login_ticket"]


async def _set_first(client, ticket: str, **extra):
    return await client.post(
        SET_FIRST_PASSWORD, json={"ticket": ticket, "password": NEW_PASSWORD, **extra}
    )


async def test_the_partners_window_gives_the_keeper_six_digits_once(
    client, make_worker, auth_cookie, partner
):
    person = await partner(first_password_open_until=None)

    code = await _open_the_window(client, make_worker, auth_cookie, person)

    assert len(code) == 6 and code.isdigit()


async def test_a_phone_number_alone_sets_no_first_password(client, db, partner):
    # What the hour used to mean: anybody with the number.
    person = await partner()
    ticket = await _ticket(client, person)

    resp = await _set_first(client, ticket)

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == auth_service.FIRST_WINDOW_CODE_REFUSAL
    assert (await _reload(db, person.id)).password_hash is None


async def test_the_code_opens_the_window_once(client, db, make_worker, auth_cookie, partner):
    person = await partner(first_password_open_until=None)
    code = await _open_the_window(client, make_worker, auth_cookie, person)

    resp = await _set_first(client, await _ticket(client, person), code=code)

    assert resp.status_code == 200, resp.text
    assert verify_secret(NEW_PASSWORD, (await _reload(db, person.id)).password_hash)
    assert await auth_service.spend_first_password_code(person.id, code) is False


async def test_a_mistyped_code_costs_a_retype_not_the_ticket(
    client, db, make_worker, auth_cookie, partner
):
    person = await partner(first_password_open_until=None)
    code = await _open_the_window(client, make_worker, auth_cookie, person)
    ticket = await _ticket(client, person)
    wrong = "000000" if code != "000000" else "111111"

    refused = await _set_first(client, ticket, code=wrong)
    assert refused.status_code == 403, refused.text

    resp = await _set_first(client, ticket, code=code)
    assert resp.status_code == 200, resp.text


async def test_five_wrong_codes_kill_the_code(client, make_worker, auth_cookie, partner):
    person = await partner(first_password_open_until=None)
    code = await _open_the_window(client, make_worker, auth_cookie, person)
    wrong = "000000" if code != "000000" else "111111"

    for _ in range(auth_service.FIRST_WINDOW_CODE_MAX_FAILS):
        assert await auth_service.spend_first_password_code(person.id, wrong) is False

    assert await auth_service.spend_first_password_code(person.id, code) is False


async def test_the_plant_account_gets_the_same_hour_and_a_code(client, make_worker, auth_cookie):
    # «СК-54»: one road; the plant's keeper stamp without a code is retired.
    lead = await make_worker("shift_lead")
    foreman = await make_worker(
        "sub_admin", password_hash=None, tg_chat_id=None, first_password_open_until=None
    )

    resp = await client.post(
        f"/api/v1/admin/worker/{foreman.id}/reopen-first-password", headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    assert "tablet" not in resp.json()["data"]
    assert len(resp.json()["data"]["code"]) == 6


async def test_a_first_password_clears_the_chat(
    client, db, make_worker, auth_cookie, partner, monkeypatch
):
    told: list[str] = []

    async def record(chat_id, text_, **kwargs):
        told.append(str(chat_id))
        return True

    monkeypatch.setattr(telegram_service, "send_message", record)
    chat = str(_chat())
    person = await partner(tg_chat_id=chat, first_password_open_until=None)
    code = await _open_the_window(client, make_worker, auth_cookie, person)

    resp = await _set_first(client, await _ticket(client, person), code=code)

    assert resp.status_code == 200, resp.text
    assert (await _reload(db, person.id)).tg_chat_id is None
    assert chat in told


# ---------------------------------------------------------------------------
# F4 (b): a promotion clears the chat, and the chat keeps its say
# ---------------------------------------------------------------------------


async def _set_on_the_promotion_screen(client, cookie, worker: Worker) -> dict:
    resp = await client.post(
        PROMOTION_PASSWORD,
        json={"new_password": NEW_PASSWORD, "code": _CODES[worker.id]},
        headers=cookie,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _record_chat_messages(monkeypatch) -> list[tuple[str, str, dict | None]]:
    sent: list[tuple[str, str, dict | None]] = []

    async def record(chat_id, text_, reply_markup=None, **kwargs):
        sent.append((str(chat_id), text_, reply_markup))
        return True

    monkeypatch.setattr(telegram_service, "send_message", record)
    return sent


async def test_a_promotion_clears_the_chat_and_holds_the_session_at_the_bot(
    client, db, make_worker, auth_cookie, device_cookie, monkeypatch
):
    sent = await _record_chat_messages(monkeypatch)
    chat = str(_chat())
    welder = await make_worker("worker", tg_chat_id=chat)
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    body = await _set_on_the_promotion_screen(client, phone, welder)

    row = await _reload(db, welder.id)
    assert row.tg_chat_id is None, "a binding made under the worker credential is no second factor"
    assert verify_secret(NEW_PASSWORD, row.password_hash)
    assert body["step"] == "telegram"
    assert (await client.get(PROMOTION, headers=phone)).json()["step"] == "telegram"
    told = [m for m in sent if m[0] == chat and "Це не я" in m[1]]
    assert told, "the chat that opened the door hears about the password"


async def test_the_same_chat_binds_again_with_the_new_password(
    client, db, fake_bot, make_worker, auth_cookie, device_cookie
):
    chat = _chat()
    welder = await make_worker("worker", tg_chat_id=str(chat))
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)
    await _set_on_the_promotion_screen(client, phone, welder)

    await _type_password(chat, await _reload(db, welder.id), NEW_PASSWORD)

    assert (await _reload(db, welder.id)).tg_chat_id == str(chat)
    assert (await client.get(PROMOTION, headers=phone)).json()["step"] is None


async def test_another_chat_after_a_promotion_waits_for_the_cleared_one(
    client, db, fake_bot, make_worker, auth_cookie, device_cookie
):
    # Whoever stood at the tablet set the password; the chat that opened the door
    # still decides, or the stranger would hold the second factor as well.
    chat, stranger = _chat(), _chat()
    welder = await make_worker("worker", tg_chat_id=str(chat))
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)
    await _set_on_the_promotion_screen(client, phone, welder)

    await _type_password(stranger, await _reload(db, welder.id), NEW_PASSWORD)

    assert (await _reload(db, welder.id)).tg_chat_id is None
    assert "Дозволити?" in fake_bot.texts_for(chat)
    assert "Успішно прив'язано" not in fake_bot.texts_for(stranger)


async def test_this_is_not_me_takes_the_password_off_and_binds_the_chat_back(
    client, db, fake_bot, make_worker, auth_cookie, device_cookie, monkeypatch
):
    sent = await _record_chat_messages(monkeypatch)
    chat = _chat()
    welder = await make_worker("worker", tg_chat_id=str(chat))
    phone = await device_cookie(welder)
    keeper = await make_worker("super_admin", tg_chat_id=str(_chat()))
    await _promote(client, auth_cookie, make_worker, welder)
    await _set_on_the_promotion_screen(client, phone, welder)
    markup = next(m[2] for m in sent if m[0] == str(chat) and m[2] is not None)
    button = markup["inline_keyboard"][0][0]["callback_data"]

    await auth_bot.callback_undo_promotion_password(_press(chat, button))

    row = await _reload(db, welder.id)
    assert row.password_hash is None
    assert row.tg_chat_id == str(chat)
    assert row.password_reset_required is True
    assert (await client.get(PROMOTION, headers=phone)).status_code == 401
    assert any(c == keeper.tg_chat_id and "Пароль відхилено" in t for c, t, _ in sent)


async def test_this_is_not_me_from_another_chat_changes_nothing(
    client, db, fake_bot, make_worker, auth_cookie, device_cookie, monkeypatch
):
    sent = await _record_chat_messages(monkeypatch)
    chat = _chat()
    welder = await make_worker("worker", tg_chat_id=str(chat))
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)
    await _set_on_the_promotion_screen(client, phone, welder)
    markup = next(m[2] for m in sent if m[0] == str(chat) and m[2] is not None)
    button = markup["inline_keyboard"][0][0]["callback_data"]

    await auth_bot.callback_undo_promotion_password(_press(_chat(), button))

    row = await _reload(db, welder.id)
    assert row.password_hash is not None
    assert row.tg_chat_id is None


async def _a_password_set_on_the_promotion_screen(
    client, make_worker, auth_cookie, device_cookie, sent
) -> tuple[int, Worker, Worker, str]:
    """A promoted person with a password, and the «Це не я» their old chat holds."""
    chat = _chat()
    welder = await make_worker("worker", tg_chat_id=str(chat))
    phone = await device_cookie(welder)
    director = await _promote(client, auth_cookie, make_worker, welder)
    await _set_on_the_promotion_screen(client, phone, welder)
    markup = next(m[2] for m in sent if m[0] == str(chat) and m[2] is not None)
    return chat, welder, director, markup["inline_keyboard"][0][0]["callback_data"]


async def test_a_keepers_clear_ends_every_outstanding_this_is_not_me(
    client, db, fake_bot, make_worker, auth_cookie, device_cookie, monkeypatch
):
    # F1: a lost phone is cleared in the dossier, and the phone in somebody's
    # hands still held a button that took the new password off and bound that
    # very chat back, for a week.
    sent = await _record_chat_messages(monkeypatch)
    chat, welder, director, button = await _a_password_set_on_the_promotion_screen(
        client, make_worker, auth_cookie, device_cookie, sent
    )
    cleared = await client.post(
        f"/api/v1/admin/worker/{welder.id}/clear-telegram", headers=auth_cookie(director)
    )
    assert cleared.status_code == 200, cleared.text

    await auth_bot.callback_undo_promotion_password(_press(chat, button))

    row = await _reload(db, welder.id)
    assert row.password_hash is not None, "the undo took the password off after the clear"
    assert row.tg_chat_id is None, "the undo bound the cleared chat back"
    assert fake_bot.answered[-1] == auth_bot._BINDING_STALE
    assert auth_bot._BINDING_STALE.startswith("Запит застарів")


async def test_the_undo_refuses_a_chat_that_no_longer_has_the_say(db, make_worker):
    # Fail closed: no remembered chat (expired, forgotten or a Redis that lost
    # it), or another chat than the one the button was sent to.
    chat, other = str(_chat()), str(_chat())
    person = await make_worker("senior", tg_chat_id=None, password_hash=hash_secret(NEW_PASSWORD))

    assert await undo_promotion_password(db, person.id, chat) is False

    await telegram_binding.remember_previous_chat(person.id, other)
    assert await undo_promotion_password(db, person.id, chat) is False

    row = await _reload(db, person.id)
    assert row.password_hash is not None
    assert row.tg_chat_id is None
    await telegram_binding.forget_previous_chat(person.id)


async def test_the_clear_forgets_the_chat_before_it_commits(
    client, db, make_worker, auth_cookie, monkeypatch
):
    # In the other order an undo pressed between the two read a cleared row
    # whose chat still had the say, and bound it back under the keeper's hand.
    director = await make_worker("super_admin")
    foreman = await make_worker(
        "sub_admin", tg_chat_id=str(_chat()), password_hash=hash_secret(NEW_PASSWORD)
    )
    order: list[str] = []
    plain_forget = telegram_binding.forget_previous_chat
    plain_commit = db.commit

    async def forget(worker_id):
        order.append("forget")
        await plain_forget(worker_id)

    async def commit():
        order.append("commit")
        await plain_commit()

    monkeypatch.setattr(telegram_binding, "forget_previous_chat", forget)
    monkeypatch.setattr(db, "commit", commit)

    cleared = await client.post(
        f"/api/v1/admin/worker/{foreman.id}/clear-telegram", headers=auth_cookie(director)
    )

    assert cleared.status_code == 200, cleared.text
    assert order[-2:] == ["forget", "commit"]


# ---------------------------------------------------------------------------
# M2-21c: the bot's account lock closing on an account nobody can warn
# ---------------------------------------------------------------------------


@pytest.fixture
def keepers_can_be_found(db, monkeypatch):
    """`management_chat_ids` opens a session of its own, as an alarm has to.

    Here every session shares one connection, so the detached message waits for
    the handler to close its own; two sessions' savepoints cannot interleave.
    """

    def factory() -> AsyncSession:
        return AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

    held: list = []
    monkeypatch.setattr(telegram_service, "AsyncSessionLocal", factory)
    monkeypatch.setattr(auth_bot, "send_detached", held.append)
    return held


async def _three_strangers_guess(worker: Worker, held: list) -> None:
    for _ in range(3):
        await _type_password(_chat(), worker, "навмання")
    for message in held:
        telegram_service.send_detached(message)
    await wait_for_detached_sends()


async def test_the_lock_closing_on_an_account_with_no_chat_tells_the_keepers(
    db, fake_bot, make_worker, monkeypatch, keepers_can_be_found
):
    # F6: `_warn_the_owner` had nobody to warn here, so the one account the hard
    # lock protects could be locked again and again and no person ever heard.
    sent = await _record_chat_messages(monkeypatch)
    keeper_chat = str(_chat())
    await make_worker("super_admin", tg_chat_id=keeper_chat)
    foreman_chat = str(_chat())
    await make_worker("sub_admin", tg_chat_id=foreman_chat)
    unbound = await make_worker(
        "hr",
        tg_chat_id=None,
        full_name="Кадровик Ольга",
        password_hash=hash_secret(NEW_PASSWORD),
    )

    await _three_strangers_guess(unbound, keepers_can_be_found)

    assert await redis_client.get(f"lockout:{unbound.id}") == "1"
    assert [(chat, text_) for chat, text_, _ in sent] == [
        (
            keeper_chat,
            "Хтось тричі ввів невірний пароль до акаунта Кадровик Ольга у боті; "
            "Telegram не прив'язано, тож вхід у бот для нього закрито на 15 хв.",
        )
    ]
    await redis_client.delete(f"lockout:{unbound.id}")


async def test_a_name_in_the_keepers_message_is_escaped(
    db, fake_bot, make_worker, monkeypatch, keepers_can_be_found
):
    sent = await _record_chat_messages(monkeypatch)
    await make_worker("super_admin", tg_chat_id=str(_chat()))
    unbound = await make_worker(
        "hr",
        tg_chat_id=None,
        full_name="Ольга <b>",
        password_hash=hash_secret(NEW_PASSWORD),
    )

    await _three_strangers_guess(unbound, keepers_can_be_found)

    assert "Ольга &lt;b&gt;" in sent[0][1]
    await redis_client.delete(f"lockout:{unbound.id}")


async def test_the_lock_closing_on_a_bound_account_warns_the_person_as_before(
    db, fake_bot, make_worker, monkeypatch, keepers_can_be_found
):
    sent = await _record_chat_messages(monkeypatch)
    await make_worker("super_admin", tg_chat_id=str(_chat()))
    owner_chat = _chat()
    bound = await make_worker(
        "hr", tg_chat_id=str(owner_chat), password_hash=hash_secret(NEW_PASSWORD)
    )

    await _three_strangers_guess(bound, keepers_can_be_found)

    assert "Хтось тричі ввів невірний пароль до вашого" in fake_bot.texts_for(owner_chat)
    assert sent == [], "the keepers hear only about an account nobody else can be told of"
    await redis_client.delete(f"lockout:{bound.id}")


async def test_a_broken_keeper_message_does_not_change_the_strangers_answer(
    db, fake_bot, make_worker, monkeypatch, keepers_can_be_found
):
    async def down(*args, **kwargs):
        raise RuntimeError("Telegram is down")

    monkeypatch.setattr(telegram_service, "send_message", down)
    await make_worker("super_admin", tg_chat_id=str(_chat()))
    unbound = await make_worker("hr", tg_chat_id=None, password_hash=hash_secret(NEW_PASSWORD))
    chat = _chat()

    await _three_strangers_guess(unbound, keepers_can_be_found)
    await _type_password(chat, unbound, "навмання")

    assert "Невірний пароль" in fake_bot.texts_for(chat)
    await redis_client.delete(f"lockout:{unbound.id}")


async def test_a_message_telegram_refuses_saves_nothing(
    client, db, make_worker, auth_cookie, device_cookie, monkeypatch
):
    async def refuse(chat_id, text_, **kwargs):
        return False

    monkeypatch.setattr(telegram_service, "send_message", refuse)
    chat = str(_chat())
    welder = await make_worker("worker", tg_chat_id=chat)
    welder_id = welder.id
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    resp = await client.post(
        PROMOTION_PASSWORD,
        json={"new_password": NEW_PASSWORD, "code": _CODES[welder_id]},
        headers=phone,
    )

    assert resp.status_code == 502, resp.text
    await db.rollback()
    row = await _reload(db, welder_id)
    assert row.password_hash is None
    assert row.tg_chat_id == chat


async def test_after_a_reset_the_code_road_clears_a_bound_chat(
    client, db, make_worker, auth_cookie, monkeypatch
):
    # «СК-54» retired the X4b door (a reset password set at a table): a table
    # login is refused with the code road, and the code road clears the chat
    # the way the door's password did.
    async def unlock(*args, **kwargs):
        return True

    monkeypatch.setattr(manager, "spend_without_unlock", unlock)
    chat = str(_chat())
    phone = _phone()
    senior = await make_worker(
        "senior", phone=phone, tg_chat_id=chat, password_hash=hash_secret("старий-пароль-1")
    )
    director = await make_worker("super_admin")
    reset = await client.post(
        f"/api/v1/admin/worker/{senior.id}/reset-password", headers=auth_cookie(director)
    )
    assert reset.status_code == 200, reset.text
    code = reset.json()["data"]["code"]
    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")

    login = await client.post(
        "/api/v1/auth/login", json={"contact_info": phone, "session_id": session_id}
    )
    assert login.status_code == 403, login.text
    assert login.json()["detail"] == auth_service.RESET_BY_A_CODE

    resp = await _set_first(client, await _ticket(client, senior), code=code)

    assert resp.status_code == 200, resp.text
    assert (await _reload(db, senior.id)).tg_chat_id is None


async def test_a_window_stamp_never_outlives_the_password(
    client, db, make_worker, auth_cookie, partner
):
    person = await partner(first_password_open_until=now_kyiv() + timedelta(minutes=30))
    code = await _open_the_window(client, make_worker, auth_cookie, person)

    resp = await _set_first(client, await _ticket(client, person), code=code)

    assert resp.status_code == 200, resp.text
    assert (await _reload(db, person.id)).first_password_open_until is None
