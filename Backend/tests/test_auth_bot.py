"""
The Telegram bot's handlers, exercised without Telegram.

auth_bot.py is the factory's second factor: it confirms a manager's sign-in,
binds a Telegram by the site's ticket («СК-53»: it takes no password), lets the
top roles send a closed report back to draft, and lets a foreman confirm
receiving material. None of it had a
test — the process only ever ran against the live bot.

Two substitutions make it safe:
- `bot` is replaced with a recorder, so nothing can reach api.telegram.org
  (the container's AUTH_BOT_TOKEN is the factory's LIVE bot);
- the handlers open their own sessions and commit, so AsyncSessionLocal is
  rebound to the test's connection — every write rolls back with the test.
"""

import json
import os
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio

# auth_bot refuses to import without a token; in the container the real one is
# in the environment already and setdefault leaves it alone. The fake bot below
# guarantees it is never used either way.
os.environ.setdefault("AUTH_BOT_TOKEN", "123456:TEST-TOKEN")

from sqlalchemy.ext.asyncio import AsyncSession
from stock_helpers import default_warehouse_id

import auth_bot
from core.permissions import Permission
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.timeutils import now_kyiv
from database.models import Material, MaterialTransaction, Role, RolePermission

pytestmark = pytest.mark.db


def _chat_id() -> int:
    # Distinct per test: handlers look workers up by tg_chat_id with
    # scalar_one_or_none, and the dev database already holds real people.
    return 2_000_000_000 + uuid.uuid4().int % 1_000_000_000


def _message(chat_id: int, text: str) -> SimpleNamespace:
    return SimpleNamespace(chat=SimpleNamespace(id=chat_id), text=text)


def _callback(chat_id: int, data: str, text: str = "Звіт зміни") -> SimpleNamespace:
    # A private chat: Telegram's user id and chat id are the same number.
    return SimpleNamespace(
        id="cb-test",
        data=data,
        from_user=SimpleNamespace(id=chat_id),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=chat_id), message_id=77, html_text=text, text=text
        ),
    )


class FakeBot:
    """Records everything auth_bot would have sent to Telegram.

    Deliberately does NOT implement register_next_step_handler: AsyncTeleBot
    has no such method (it is a sync-TeleBot feature), and an earlier version
    of this fake provided it — so the tests passed while every real /start
    died with AttributeError and «Системна помилка». The fake must fail
    exactly where the real bot fails.
    """

    def __init__(self):
        self.sent: list[tuple[str, str]] = []  # (chat_id, text)
        self.answered: list[str | None] = []
        self.edited: list[str | None] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((str(chat_id), text))
        return SimpleNamespace(chat=SimpleNamespace(id=chat_id), message_id=1)

    async def answer_callback_query(self, callback_id, text=None, show_alert=False):
        self.answered.append(text)

    async def edit_message_text(self, chat_id=None, message_id=None, text=None, **kwargs):
        self.edited.append(text)

    async def edit_message_reply_markup(self, chat_id, message_id, reply_markup=None):
        self.edited.append(reply_markup)

    def texts_for(self, chat_id) -> str:
        return "\n".join(text for cid, text in self.sent if cid == str(chat_id))


@pytest.fixture(autouse=True)
def fake_bot(monkeypatch):
    fake = FakeBot()
    monkeypatch.setattr(auth_bot, "bot", fake)
    auth_bot.user_states.clear()
    yield fake
    auth_bot.user_states.clear()


@pytest.fixture(autouse=True)
def bot_sessions(db, monkeypatch):
    def factory() -> AsyncSession:
        return AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

    monkeypatch.setattr(auth_bot, "AsyncSessionLocal", factory)


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """
    Each test runs in its own event loop, but the module-level redis client
    pools connections bound to whichever loop used them first — reusing one
    across loops raises «attached to a different loop». Dropping the pool's
    connections makes every test dial Redis on its own loop.

    Autouse: the confirmation buttons and the bind ticket live in Redis, so
    most of this file touches it.
    """
    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


# --------------------------------------------------------------------------
# Linking: the site's button binds, the bot asks nothing («СК-53»)
# --------------------------------------------------------------------------
# The ticket's own road (single use, expiry, a foreign chat, the old chat's
# say) lives in tests/test_bind_ticket.py; here is what is left of the bot's
# side: a plain /start opens no dialog, and `_bind_chat` writes one chat.


async def test_start_greets_and_asks_for_nothing(fake_bot):
    chat = _chat_id()
    await auth_bot.handle_start(_message(chat, "/start"))

    said = fake_bot.texts_for(chat)
    assert "Вітаємо в Prometheya" in said
    assert "увійдіть на сайті" in said
    assert "табельний" not in said
    assert chat not in auth_bot.user_states


async def test_the_password_dialog_is_gone():
    for retired in ("process_id_step", "process_pin_step", "_ask_for_payroll_number"):
        assert not hasattr(auth_bot, retired), retired


async def test_binding_links_the_telegram_chat(db, fake_bot, make_worker):
    worker = await make_worker("sub_admin", tg_chat_id=None)
    chat = _chat_id()

    assert await auth_bot._bind_chat(db, worker, chat, tg_name="@boss")

    await db.refresh(worker)
    assert worker.tg_chat_id == str(chat)
    assert "Успішно прив'язано" in fake_bot.texts_for(chat)


async def test_a_relink_moves_the_chat_off_the_previous_account(db, fake_bot, make_worker):
    # Handlers resolve the sender by tg_chat_id with scalar_one_or_none; two
    # rows holding the same chat would crash every one of them.
    chat = _chat_id()
    old = await make_worker("super_admin", tg_chat_id=str(chat))
    new = await make_worker("super_admin", tg_chat_id=None)

    assert await auth_bot._bind_chat(db, new, chat, tg_name="@boss")

    await db.refresh(old)
    await db.refresh(new)
    assert new.tg_chat_id == str(chat)
    assert old.tg_chat_id is None, "the chat must back exactly one account"


async def test_a_refused_congratulation_button_does_not_undo_the_link(
    db, fake_bot, make_worker, monkeypatch
):
    # Telegram refuses inline-button URLs it cannot validate (BUTTON_URL_INVALID
    # when FRONTEND_URL is a LAN address). The link is already committed by
    # then: the person must hear «Успішно прив'язано», not a storage error.
    worker = await make_worker("sub_admin", tg_chat_id=None)
    chat = _chat_id()
    plain_send = fake_bot.send_message

    async def refuse_buttons(chat_id, text, reply_markup=None, **kwargs):
        if reply_markup is not None:
            raise RuntimeError("Bad Request: BUTTON_URL_INVALID")
        return await plain_send(chat_id, text, **kwargs)

    monkeypatch.setattr(fake_bot, "send_message", refuse_buttons)

    assert await auth_bot._bind_chat(db, worker, chat, tg_name="@boss")

    await db.refresh(worker)
    assert worker.tg_chat_id == str(chat)
    assert "Успішно прив'язано" in fake_bot.texts_for(chat)


# --------------------------------------------------------------------------
# Login confirmation buttons — the second factor itself
# --------------------------------------------------------------------------


async def _seed_pending_login(foreman_id: int) -> tuple[str, str]:
    """The two Redis keys exactly as process_auth_request writes them.

    The confirm token deliberately contains «_» and «-»: that is the
    token_urlsafe alphabet, and a parser splitting on the first underscore
    would truncate it and answer «запит не знайдено» for every real login.
    """
    poll_token = f"test-poll-{uuid.uuid4().hex}"
    confirm_token = f"test_confirm-{uuid.uuid4().hex}_x"
    await redis_client.setex(
        f"auth_session:{poll_token}",
        60,
        json.dumps({"foreman_id": foreman_id, "status": "pending"}),
    )
    await redis_client.setex(f"auth_confirm:{confirm_token}", 60, poll_token)
    return poll_token, confirm_token


async def _session_status(poll_token: str) -> str | None:
    data = await redis_client.get(f"auth_session:{poll_token}")
    return json.loads(data)["status"] if data else None


async def test_the_confirm_button_approves_the_login(fake_bot, make_worker):
    chat = _chat_id()
    boss = await make_worker("super_admin", tg_chat_id=str(chat))
    poll_token, confirm_token = await _seed_pending_login(boss.id)

    await auth_bot.callback_login_2fa(_callback(chat, f"tg2fa_ok_{confirm_token}"))

    assert await _session_status(poll_token) == "approved"
    # Single-use: the token is burnt, so the message cannot approve twice.
    assert await redis_client.get(f"auth_confirm:{confirm_token}") is None
    assert any("ПІДТВЕРДЖЕНО" in (t or "") for t in fake_bot.edited)


async def test_the_deny_button_burns_the_request(fake_bot, make_worker):
    chat = _chat_id()
    boss = await make_worker("super_admin", tg_chat_id=str(chat))
    poll_token, confirm_token = await _seed_pending_login(boss.id)

    await auth_bot.callback_login_2fa(_callback(chat, f"tg2fa_no_{confirm_token}"))

    assert await _session_status(poll_token) == "denied"
    assert await redis_client.get(f"auth_confirm:{confirm_token}") is None
    assert any("ВІДХИЛЕНО" in (t or "") for t in fake_bot.edited)


async def test_a_press_from_another_chat_changes_nothing(fake_bot, make_worker):
    # The HTTP route trusts the token's secrecy alone; the bot knows which chat
    # the token was delivered to, so a forwarded message must approve nothing.
    boss = await make_worker("super_admin", tg_chat_id=str(_chat_id()))
    poll_token, confirm_token = await _seed_pending_login(boss.id)
    stranger = _chat_id()

    await auth_bot.callback_login_2fa(_callback(stranger, f"tg2fa_ok_{confirm_token}"))

    assert await _session_status(poll_token) == "pending"
    assert await redis_client.get(f"auth_confirm:{confirm_token}") == poll_token
    assert any("іншому акаунту" in (t or "") for t in fake_bot.answered)


async def test_an_expired_request_says_the_window_passed(fake_bot):
    await auth_bot.callback_login_2fa(_callback(_chat_id(), f"tg2fa_ok_gone-{uuid.uuid4().hex}"))

    assert any("час підтвердження минув" in (t or "") for t in fake_bot.answered)
    assert not fake_bot.edited, "nothing was decided, so nothing may be restyled"


async def test_an_unknown_action_is_refused(fake_bot):
    await auth_bot.callback_login_2fa(_callback(_chat_id(), "tg2fa_maybe_whatever"))

    assert any("Невідома дія" in (t or "") for t in fake_bot.answered)


# --------------------------------------------------------------------------
# Report rejection button
# --------------------------------------------------------------------------


async def test_reject_shift_requires_a_top_role(db, fake_bot, make_worker, make_shift):
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="closed")
    presser_chat = _chat_id()
    # A foreman (sub_admin) is management, but sending a report back belongs to
    # «Директор» alone -- it undoes a submission the whole shift depends on.
    await make_worker("sub_admin", tg_chat_id=str(presser_chat))

    await auth_bot.callback_reject_shift(_callback(presser_chat, f"reject_shift_{shift.id}"))

    await db.refresh(shift)
    assert shift.status == "closed"
    assert any("Тільки Директор" in (t or "") for t in fake_bot.answered)


async def test_reject_returns_a_closed_shift_to_draft_and_tells_the_foreman(
    db, fake_bot, make_worker, make_shift
):
    foreman_chat = _chat_id()
    foreman = await make_worker("sub_admin", tg_chat_id=str(foreman_chat))
    shift = await make_shift(foreman, status="closed")
    admin_chat = _chat_id()
    await make_worker("super_admin", tg_chat_id=str(admin_chat))

    await auth_bot.callback_reject_shift(_callback(admin_chat, f"reject_shift_{shift.id}"))

    await db.refresh(shift)
    assert shift.status == "draft"
    assert any("ВІДХИЛЕНО" in (t or "") for t in fake_bot.edited)
    assert "відхилило ваш звіт" in fake_bot.texts_for(foreman_chat)


async def test_reject_refuses_an_exported_shift(db, fake_bot, make_worker, make_shift):
    # An exported shift is already a report on Drive; the bot button must not
    # become a back door around exported-shift immutability.
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="exported")
    admin_chat = _chat_id()
    await make_worker("super_admin", tg_chat_id=str(admin_chat))

    await auth_bot.callback_reject_shift(_callback(admin_chat, f"reject_shift_{shift.id}"))

    await db.refresh(shift)
    assert shift.status == "exported"
    assert any("вже оброблено" in (t or "") for t in fake_bot.answered)


# --------------------------------------------------------------------------
# Material receipt confirmation
# --------------------------------------------------------------------------


async def _issue(db, *, actor=None, counterparty=None, tx_type="OUT") -> MaterialTransaction:
    """A ledger row as the storekeeper's issue or the foreman's phone writes it."""
    mat = Material(name=f"Мідь {uuid.uuid4().hex[:6]}", unit="кг", current_stock=Decimal("10"))
    db.add(mat)
    await db.flush()
    tx = MaterialTransaction(
        material_id=mat.id,
        warehouse_id=await default_warehouse_id(db),
        amount=Decimal("-2") if tx_type == "OUT" else Decimal("2"),
        tx_type=tx_type,
        comment="стіл 3",
        actor_id=actor.id if actor else None,
        actor_name=actor.full_name if actor else "Комірник",
        counterparty_id=counterparty.id if counterparty else None,
        counterparty_name=counterparty.full_name if counterparty else None,
    )
    db.add(tx)
    await db.flush()
    return tx


async def _press(db, chat: int, tx: MaterialTransaction) -> MaterialTransaction:
    await auth_bot.callback_confirm_tx(_callback(chat, f"confirm_tx_{tx.id}"))
    await db.refresh(tx)
    return tx


async def test_confirm_tx_stamps_the_receipt_exactly_once(db, fake_bot, make_worker):
    keeper = await make_worker("shift_lead", tg_chat_id=str(_chat_id()))
    chat = _chat_id()
    foreman = await make_worker("sub_admin", tg_chat_id=str(chat))
    tx = await _issue(db, actor=keeper, counterparty=foreman)

    await _press(db, chat, tx)
    tx = await _press(db, chat, tx)

    assert tx.comment == "[ПІДТВЕРДЖЕНО] стіл 3", "a second press must not stamp twice"
    assert fake_bot.answered[-1] == auth_bot.CONFIRM_ALREADY
    assert len(fake_bot.edited) == 1, "the second press edits nothing"


async def test_a_stranger_cannot_confirm_somebody_elses_issue(db, fake_bot, make_worker):
    # The callback's data is the client's to write: any Telegram user who has
    # one message from this bot can send «confirm_tx_<any id>».
    keeper = await make_worker("shift_lead", tg_chat_id=str(_chat_id()))
    foreman = await make_worker("sub_admin", tg_chat_id=str(_chat_id()))
    tx = await _issue(db, actor=keeper, counterparty=foreman)
    nobody = _chat_id()
    colleague = _chat_id()
    await make_worker("sub_admin", tg_chat_id=str(colleague))

    assert (await _press(db, nobody, tx)).comment == "стіл 3"
    assert (await _press(db, colleague, tx)).comment == "стіл 3"

    assert fake_bot.answered == [auth_bot.CONFIRM_NOT_YOURS] * 2
    assert fake_bot.edited == []


async def test_a_phone_move_is_confirmed_by_a_storekeeper_and_never_by_its_author(
    db, fake_bot, make_worker
):
    # «Ж-4b»: the foreman's own take — actor and counterparty the same person.
    author = _chat_id()
    foreman = await make_worker("sub_admin", tg_chat_id=str(author))
    tx = await _issue(db, actor=foreman, counterparty=foreman)
    plain = _chat_id()
    await make_worker("senior", tg_chat_id=str(plain))  # no MANAGE_WAREHOUSE
    keeper_chat = _chat_id()
    await make_worker("shift_lead", tg_chat_id=str(keeper_chat))

    assert (await _press(db, author, tx)).comment == "стіл 3", "his own take"
    assert (await _press(db, plain, tx)).comment == "стіл 3", "not a storekeeper"
    assert (await _press(db, keeper_chat, tx)).comment == "[ПІДТВЕРДЖЕНО] стіл 3"

    assert fake_bot.answered[:2] == [auth_bot.CONFIRM_NOT_YOURS] * 2
    (edit,) = fake_bot.edited
    assert "ВИ ПІДТВЕРДИЛИ ЦЕЙ РУХ" in edit


async def test_a_storekeeper_who_takes_for_himself_needs_another_storekeeper(
    db, fake_bot, make_worker
):
    # MANAGE_WAREHOUSE is not a licence to confirm one's own movement.
    chat = _chat_id()
    keeper = await make_worker("shift_lead", tg_chat_id=str(chat))
    tx = await _issue(db, actor=keeper, counterparty=keeper, tx_type="RETURN")

    assert (await _press(db, chat, tx)).comment == "стіл 3"
    assert fake_bot.answered == [auth_bot.CONFIRM_NOT_YOURS]


# --------------------------------------------------------------------------
# Appeals and the factory loudspeaker
# --------------------------------------------------------------------------


async def test_appeal_reaches_the_management(fake_bot, make_worker):
    sender_chat = _chat_id()
    await make_worker("sub_admin", tg_chat_id=str(sender_chat))
    admin_chat = _chat_id()
    await make_worker("super_admin", tg_chat_id=str(admin_chat))
    auth_bot.user_states[sender_chat] = {"stage": "appeal", "shift_id": "123"}

    await auth_bot.process_appeal_step(_message(sender_chat, "Незгоден із виробітком"))

    assert "АПЕЛЯЦІЯ ВІД" in fake_bot.texts_for(admin_chat)
    assert "успішно надіслано" in fake_bot.texts_for(sender_chat)
    assert sender_chat not in auth_bot.user_states


async def test_a_deep_link_appeal_needs_a_brigade_to_run(fake_bot, make_worker):
    # «/start appeal_5» is typed by hand and used to open the appeal stage for
    # whoever typed it. The chat here belongs to a real person — a plain worker
    # — which is the shape that shows the gate reads the right and not merely
    # «is this chat somebody».
    chat = _chat_id()
    await make_worker("worker", tg_chat_id=str(chat))

    await auth_bot.handle_start(_message(chat, "/start appeal_123"))

    assert chat not in auth_bot.user_states, "жодної стадії апеляції"
    assert "лише бригадир" in fake_bot.texts_for(chat)


async def test_a_deep_link_appeal_from_a_foreman_still_opens_the_stage(fake_bot, make_worker):
    # Gated, not deleted: the link may be in circulation outside this
    # repository, and it has to keep working for the person it was built for.
    chat = _chat_id()
    await make_worker("sub_admin", tg_chat_id=str(chat))

    await auth_bot.handle_start(_message(chat, "/start appeal_123"))

    assert auth_bot.user_states[chat] == {"stage": "appeal", "shift_id": "123"}
    assert "Подання апеляції" in fake_bot.texts_for(chat)


async def test_the_appeal_button_refuses_a_chat_that_is_nobody(fake_bot):
    chat = _chat_id()

    await auth_bot.callback_appeal(_callback(chat, "appeal_123"))

    assert chat not in auth_bot.user_states
    assert any("лише бригадир" in (t or "") for t in fake_bot.answered)


async def test_an_appeal_from_a_chat_that_is_nobody_is_not_broadcast(fake_bot, make_worker):
    """The broadcast is the thing worth refusing.

    It goes to every foreman in the plant over somebody's name, and an
    unresolved chat used to be given one: «АПЕЛЯЦІЯ ВІД НЕВІДОМИЙ БРИГАДИР».
    Both doors into the stage are gated now, so this is the belt to their
    braces — and the place a third door added later would be caught.
    """
    admin_chat = _chat_id()
    await make_worker("super_admin", tg_chat_id=str(admin_chat))
    stranger = _chat_id()
    auth_bot.user_states[stranger] = {"stage": "appeal", "shift_id": "123"}

    await auth_bot.process_appeal_step(_message(stranger, "Незгоден із виробітком"))

    assert fake_bot.texts_for(admin_chat) == "", "нічого не пішло бригадирам"
    assert "лише бригадир" in fake_bot.texts_for(stranger)
    assert stranger not in auth_bot.user_states


async def test_shout_denies_a_worker(fake_bot, make_worker):
    chat = _chat_id()
    await make_worker("worker", tg_chat_id=str(chat))

    await auth_bot.handle_shout(_message(chat, "/shout Перерва"))

    assert "Відмова в доступі" in fake_bot.texts_for(chat)


async def test_shout_reaches_the_speakers_for_management(fake_bot, make_worker, monkeypatch):
    chat = _chat_id()
    await make_worker("super_admin", tg_chat_id=str(chat))
    spawned = []

    def record(coro):
        spawned.append(coro)
        coro.close()  # never started, close() silences the un-awaited warning

    monkeypatch.setattr(auth_bot, "_spawn_background", record)

    await auth_bot.handle_shout(_message(chat, "/shout Збір на складі"))

    assert "Відправлено на колонки" in fake_bot.texts_for(chat)
    assert len(spawned) == 1, "speech synthesis must be scheduled exactly once"


# --------------------------------------------------------------------------
# Who the bot answers to: the right, not the role code
#
# Audit 26.08.2026, finding M-8. Three places in this file decided who may act
# by comparing `system_role` against a literal list -- the loudspeaker, the
# reject button, and the appeal recipients. In a system whose whole point is
# that a director builds permission bundles at runtime, a hand-kept list is a
# guess about the access map rather than a reading of it: a bundle holding
# every right a foreman holds could not use the loudspeaker, and a legacy
# holder of `sub_admin` stripped of every right still could.
#
# The tests below build exactly that bundle -- one a director could have made
# this morning -- and every one of them fails against the code they replace.
# --------------------------------------------------------------------------


async def _bundle(db, code: str, *permissions) -> None:
    """A permission bundle straight into the tables, then into the registry.

    Written directly rather than through the endpoint because these tests are
    about a bundle that already exists; the endpoint has its own file.
    """
    db.add(
        Role(
            code=code,
            label_uk=f"Тест {code}",
            rank=5,
            display_order=90,
            is_builtin=False,
            is_management=True,
            long_session=False,
        )
    )
    for permission in permissions:
        db.add(RolePermission(role_code=code, permission_code=permission.value))
    await db.flush()
    await refresh_roles(db)


async def test_the_loudspeaker_answers_to_the_right_not_to_the_role_code(
    db, fake_bot, make_worker, monkeypatch
):
    """A bundle nobody had heard of when this line was written can still shout."""
    monkeypatch.setattr(auth_bot, "_spawn_background", lambda coro: coro.close())
    code = f"disp{uuid.uuid4().hex[:6]}"
    await _bundle(db, code, Permission.SUBMIT_REPORTS)
    chat = _chat_id()
    await make_worker(code, tg_chat_id=str(chat))

    await auth_bot.handle_shout(_message(chat, "/shout Збір на складі"))

    assert "Відправлено на колонки" in fake_bot.texts_for(chat)


async def test_a_bundle_without_the_right_cannot_reach_the_speakers(db, fake_bot, make_worker):
    """And the other direction, which is the one that matters for a loudspeaker:
    management rank alone is not permission to address the whole plant."""
    code = f"obs{uuid.uuid4().hex[:6]}"
    await _bundle(db, code, Permission.VIEW_ALL_LOGS)
    chat = _chat_id()
    await make_worker(code, tg_chat_id=str(chat))

    await auth_bot.handle_shout(_message(chat, "/shout Перерва"))

    assert "Відмова в доступі" in fake_bot.texts_for(chat)


async def test_rejecting_a_report_answers_to_the_right_not_to_the_role_code(
    db, fake_bot, make_worker, make_shift
):
    """Sending a report back is the bot's twin of reopening an exported day,
    which the API gates on MANAGE_SYSTEM. Here it was gated on the name of the
    one bundle that holds it."""
    code = f"chief{uuid.uuid4().hex[:6]}"
    await _bundle(db, code, Permission.MANAGE_SYSTEM, Permission.SUBMIT_REPORTS)
    foreman_chat = _chat_id()
    foreman = await make_worker("sub_admin", tg_chat_id=str(foreman_chat))
    shift = await make_shift(foreman, status="closed")
    presser_chat = _chat_id()
    await make_worker(code, tg_chat_id=str(presser_chat))

    await auth_bot.callback_reject_shift(_callback(presser_chat, f"reject_shift_{shift.id}"))

    await db.refresh(shift)
    assert shift.status == "draft"
    assert "відхилило ваш звіт" in fake_bot.texts_for(foreman_chat)


async def test_an_appeal_is_not_posted_to_people_who_have_left(db, fake_bot, make_worker):
    """The appeal recipients were the third hand-kept list, and the only one
    that also never filtered `archived_at` or `is_hidden` -- so an appeal about
    today's shift was mailed to a foreman who left in March, and to one the
    plant had been told was in stealth."""
    sender_chat = _chat_id()
    await make_worker("sub_admin", tg_chat_id=str(sender_chat))
    gone_chat, hidden_chat, live_chat = _chat_id(), _chat_id(), _chat_id()
    await make_worker("sub_admin", tg_chat_id=str(gone_chat), archived_at=now_kyiv())
    await make_worker("sub_admin", tg_chat_id=str(hidden_chat), is_hidden=True)
    await make_worker("super_admin", tg_chat_id=str(live_chat))
    auth_bot.user_states[sender_chat] = {"stage": "appeal", "shift_id": "123"}

    await auth_bot.process_appeal_step(_message(sender_chat, "Незгоден із виробітком"))

    assert "АПЕЛЯЦІЯ ВІД" in fake_bot.texts_for(live_chat)
    assert fake_bot.texts_for(gone_chat) == "", "той, хто звільнився, більше не в списку"
    assert fake_bot.texts_for(hidden_chat) == "", "стелс обіцяє «розсилки» серед того, що ховає"
    assert "АПЕЛЯЦІЯ" not in fake_bot.texts_for(sender_chat), "автор не оповіщає сам себе"


async def test_an_appeal_skips_a_foreman_who_switched_appeals_off(db, fake_bot, make_worker):
    """«К-N17»: the right still says who MAY be told, the preference removes
    whoever asked not to be.

    This fan-out is the one the first audit of the emitters missed. It sends
    through telebot as `bot.send_message` rather than through
    `telegram_service`, so a grep for `send_message(` never reached it — and a
    message to every foreman in the plant, over one foreman's name, is exactly
    the noise «К-N17» exists to let somebody decline."""
    from database.models import WorkerNotificationPrefs

    sender_chat = _chat_id()
    await make_worker("sub_admin", tg_chat_id=str(sender_chat))
    quiet_chat, live_chat = _chat_id(), _chat_id()
    quiet = await make_worker("sub_admin", tg_chat_id=str(quiet_chat))
    await make_worker("super_admin", tg_chat_id=str(live_chat))
    db.add(WorkerNotificationPrefs(worker_id=quiet.id, mode="all", muted_kinds=["appeal"]))
    await db.flush()
    auth_bot.user_states[sender_chat] = {"stage": "appeal", "shift_id": "123"}

    await auth_bot.process_appeal_step(_message(sender_chat, "Незгоден із виробітком"))

    assert "АПЕЛЯЦІЯ ВІД" in fake_bot.texts_for(live_chat)
    assert fake_bot.texts_for(quiet_chat) == "", "хто вимкнув апеляції, той їх не отримує"


def test_the_bot_no_longer_picks_its_audience_from_a_role_list():
    """Structural, for the same reason the twin check in test_notifications.py
    is: a stale list looks exactly like a correct one from outside, so nothing
    but reading the source catches the next one being added."""
    import inspect

    source = inspect.getsource(auth_bot)
    assert 'Worker.system_role.in_(["' not in source, (
        "auth_bot is choosing who may act, or who is told, from a literal role "
        "list again -- ask for the right with permissions_for() or "
        "workers_with_permission(), which read the access map instead of "
        "guessing at it"
    )
    assert 'Worker.system_role == "' not in source, (
        "same defect, singular form -- a bundle built next month holds the "
        "right without holding the name"
    )
