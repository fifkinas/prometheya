"""One door instead of three.

The plant used to ask the person to know which of them they were before they
had said anything: a QR code for a worker, a «Вхід для керівництва» button for
management, and a plaque telling everybody else to find a foreman. Somebody
promoted overnight met all three and could act on none. The owner, 21.08.2026:
one field, and the system works out the rest.

What that field must not become is a directory of the plant. These tests pin
the line: `management` and `promoted` are distinguishable — phone numbers do
not run in sequence the way payroll numbers 001, 002, 003 do — while a worker
and a stranger get one answer, field for field. And the payroll number itself
never leaves the server: what the browser holds is a ticket.
"""

import os
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio

os.environ.setdefault("AUTH_BOT_TOKEN", "123456:TEST-TOKEN")

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import api.routers.auth as auth_router
import auth_bot
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.timeutils import now_kyiv
from services import auth_service
from services.presence import BY_DOOR, Presence
from services.ws_manager import manager

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

WAN_ADDRESS = "203.0.113.7"


def _phone() -> str:
    """A number nobody else in the dev database holds."""
    return f"+38050{uuid.uuid4().int % 10_000_000:07d}"


async def _identify(client, contact: str, session_id: str | None = None, wan: bool = False):
    body: dict = {"contact": contact}
    if session_id is not None:
        body["session_id"] = session_id
    headers = {"X-Forwarded-For": WAN_ADDRESS} if wan else {}
    return await client.post("/api/v1/auth/identify", json=body, headers=headers)


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    # Tickets live in Redis, and each test runs on its own event loop.
    #
    # The budget reset is a second, quieter problem: Redis is not rolled back
    # between tests, /auth/identify allows 20 per address per ten minutes, and
    # every test in the suite arrives from 127.0.0.1 — so this file shares one
    # budget with every other file that identifies somebody, and the tests at
    # the end collected a 429 that belongs to nobody.
    await redis_client.connection_pool.disconnect()
    async for key in redis_client.scan_iter("rl:auth_identify:*"):
        await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


@pytest_asyncio.fixture
async def promote(db, make_worker):
    """A partner promoted a moment ago: «Менеджер замовлень», no credential, the hour open.

    Since «Х-4» (08.10.2026) the partner is the only person `/auth/identify`
    answers «promoted» with a login ticket. A plant worker promoted into a
    password post sets the password on the phone he is signed in on; his bare
    number is answered as a worker's (the last test of this block), and he
    hears «promoted» at the tablet alone, without a ticket, and only behind a
    bound chat or a keeper's fifteen minutes («Х-4b», test_promotion_pending.py).
    """
    bundle = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)

    async def _make(phone: str, **kwargs):
        kwargs.setdefault("specialization", "order_manager")
        kwargs.setdefault("password_hash", None)
        return await make_worker(bundle, phone=phone, **kwargs)

    return _make


# ---------------------------------------------------------------------------
# Who the contact belongs to
# ---------------------------------------------------------------------------


async def test_a_managers_phone_is_answered_with_a_ticket_not_a_payroll_number(client, make_worker):
    phone = _phone()
    director = await make_worker("super_admin", phone=phone, pin_code="1234")

    res = await _identify(client, phone)

    assert res.status_code == 200, res.text
    data = res.json()
    assert data["outcome"] == "management"
    assert data["login_ticket"]
    # The whole reason the ticket exists. A phone number is not secret; the
    # payroll number behind it is what /start and the password form take, and
    # what walking 001, 002, 003 would otherwise hand anybody.
    assert director.unique_code not in res.text


async def test_a_promoted_manager_is_told_so_by_name_of_the_role(client, promote):
    # No password yet — which since 28.08.2026 is a step rather than the dead
    # end the plant kept reporting. Every screen this person knew used to
    # answer «спробуйте ще раз» or «зверніться до керівника».
    #
    # Since d1a8c5f2b703 the step is also an hour long. The fixture opens the
    # window for management rows, which is what a promoted person's row looks
    # like a minute after the promotion; the two tests below are the same
    # account once the hour has run out.
    phone = _phone()
    await promote(phone)

    res = await _identify(client, phone)

    assert res.status_code == 200, res.text
    data = res.json()
    assert data["outcome"] == "promoted"
    assert data["role_label"] == "Менеджер замовлень"
    # The ticket /auth/set-first-password takes. Still no payroll number.
    assert data["login_ticket"]
    # No bot link, though: redeeming one makes the bot ask for a password this
    # person does not have. It is minted once the password exists.
    assert data["telegram_ticket"] is None
    assert data["password_reset"] is False


async def test_a_reset_account_is_told_apart_from_a_fresh_promotion(client, promote):
    # Identical in the columns — no hash, no pin — and they need two different
    # sentences on screen. The flag is the only thing that knows.
    phone = _phone()
    await promote(phone, password_reset_required=True)

    data = (await _identify(client, phone)).json()

    assert data["outcome"] == "promoted"
    assert data["password_reset"] is True


async def test_a_worker_and_a_stranger_are_answered_identically(client, make_worker):
    worker_phone = _phone()
    await make_worker("worker", phone=worker_phone)

    known = await _identify(client, worker_phone)
    unknown = await _identify(client, _phone())

    assert known.status_code == 200, known.text
    assert unknown.status_code == 200, unknown.text
    # Field for field, or the login form becomes a way to ask whether somebody
    # works at this plant, answerable for any number in the country.
    assert known.json() == unknown.json()
    assert known.json()["outcome"] == "telegram"


async def test_a_manager_whose_window_never_opened_is_answered_like_a_stranger(client, promote):
    # The whole point of folding a shut window back into this answer instead of
    # giving it a sentence of its own. A «вікно зачинено» answer would tell
    # somebody holding a phone number both that it belongs to management and
    # that the account is standing there with no password on it — which is
    # exactly the directory question the outcome above exists to refuse.
    phone = _phone()
    await promote(phone, first_password_open_until=None)

    shut = await _identify(client, phone)
    unknown = await _identify(client, _phone())

    assert shut.status_code == 200, shut.text
    assert shut.json() == unknown.json()
    assert shut.json()["outcome"] == "telegram"
    assert shut.json()["login_ticket"] is None


async def test_a_manager_whose_window_ran_out_a_minute_ago_is_too(client, promote):
    # A minute, not a month: the boundary is what a clock-comparison bug lands
    # on, and «still open six months later» was the bug this replaced.
    phone = _phone()
    await promote(phone, first_password_open_until=now_kyiv() - timedelta(minutes=1))


async def test_a_promoted_plant_worker_is_answered_like_a_stranger_by_number_alone(
    client, make_worker
):
    # «Х-4»: the hour is the partner's. A plant worker promoted into a password
    # post with the hour wide open is still answered as a worker from a bare
    # number — the password is set on the phone he is signed in on, or at the
    # tablet when his chat or a keeper opens it («Х-4b») — so the directory
    # question stays refused for him as well.
    phone = _phone()
    await make_worker(
        "hr",
        phone=phone,
        password_hash=None,
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )

    promoted = await _identify(client, phone)
    unknown = await _identify(client, _phone())

    assert promoted.json() == unknown.json()
    assert promoted.json()["login_ticket"] is None

    expired = await _identify(client, phone)
    unknown = await _identify(client, _phone())

    assert expired.json() == unknown.json()
    assert expired.json()["login_ticket"] is None


async def test_a_number_typed_the_way_people_type_it_still_finds_them(client, make_worker):
    # Half the plant writes 067…, the column holds +38067…. Both doors run the
    # same normaliser, so a contact that identifies here is the contact
    # /auth/login then finds.
    await make_worker("super_admin", phone="+380671234567", pin_code="1234")

    res = await _identify(client, "(067) 123-45-67")

    assert res.json()["outcome"] == "management"


async def test_a_row_written_in_the_local_form_is_still_found(client, make_worker):
    # And the other direction: the column is not normalised either, because
    # registration has written down whatever the foreman typed since the plant
    # opened. Normalising only the input would answer «unknown» to a director
    # whose row says 0509876543, and the password field would never appear.
    await make_worker("super_admin", phone="0509876543", pin_code="1234")

    res = await _identify(client, "+380509876543")

    assert res.json()["outcome"] == "management"


# ---------------------------------------------------------------------------
# The Telegram link, and when a worker may have one
# ---------------------------------------------------------------------------


async def test_a_worker_at_the_tablet_gets_a_bot_link(client, make_worker):
    phone = _phone()
    await make_worker("worker", phone=phone)
    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")

    res = await _identify(client, phone, session_id=session_id)

    assert res.json()["telegram_ticket"]


async def test_the_same_worker_from_the_internet_gets_nothing(client, make_worker, monkeypatch):
    # Redeeming the link binds a Telegram chat to the account and greets it by
    # name, payroll number and post. Handed out on a phone number alone, that
    # is a lookup service for anybody holding somebody else's number — so it
    # is issued exactly where a worker already proves themselves: at a screen
    # with a scanned code, and present today. Until «СК-24» the second half
    # was the plant LAN; the phones are off it now, and a photo of a screen
    # sent home within its minute must not be enough on its own.
    phone = _phone()
    await make_worker("worker", phone=phone)
    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")

    async def nobody_saw_him(db, worker, at=None):
        return Presence(False, None)

    monkeypatch.setattr(auth_router, "present_today", nobody_saw_him)
    res = await _identify(client, phone, session_id=session_id, wan=True)

    assert res.json()["telegram_ticket"] is None


async def test_a_worker_the_plant_saw_today_gets_it_from_his_own_phone_network(
    client, make_worker, monkeypatch
):
    """«СК-24»: the network is no longer the key -- the code and «present today» are."""
    phone = _phone()
    await make_worker("worker", phone=phone)
    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")

    async def at_the_door(db, worker, at=None):
        return Presence(True, BY_DOOR)

    monkeypatch.setattr(auth_router, "present_today", at_the_door)
    res = await _identify(client, phone, session_id=session_id, wan=True)

    assert res.json()["telegram_ticket"]


async def test_a_stale_code_buys_a_worker_nothing_either(client, make_worker):
    phone = _phone()
    await make_worker("worker", phone=phone)

    res = await _identify(client, phone, session_id="long-gone-session")

    assert res.json()["telegram_ticket"] is None


# ---------------------------------------------------------------------------
# The ticket at the password door
# ---------------------------------------------------------------------------


async def test_the_ticket_stands_in_for_the_payroll_number(client, make_worker):
    phone = _phone()
    await make_worker("super_admin", phone=phone, pin_code="1234")
    ticket = (await _identify(client, phone)).json()["login_ticket"]

    res = await client.post(
        "/api/v1/foreman/request-auth", json={"ticket": ticket, "pin_code": "1234"}
    )

    assert res.status_code == 200, res.text
    assert res.json()["poll_token"]


async def test_a_wrong_password_does_not_burn_the_ticket(client, make_worker):
    # A typo is the ordinary case. Burning the ticket on the first wrong
    # password would send the person back to re-enter their phone number every
    # time, and would protect nothing: the ticket alone opens no door.
    phone = _phone()
    await make_worker("super_admin", phone=phone, pin_code="1234")
    ticket = (await _identify(client, phone)).json()["login_ticket"]

    wrong = await client.post(
        "/api/v1/foreman/request-auth", json={"ticket": ticket, "pin_code": "0000"}
    )
    assert wrong.status_code == 404, wrong.text

    right = await client.post(
        "/api/v1/foreman/request-auth", json={"ticket": ticket, "pin_code": "1234"}
    )
    assert right.status_code == 200, right.text


async def test_a_ticket_that_was_never_issued_is_just_a_wrong_number(client):
    res = await client.post(
        "/api/v1/foreman/request-auth",
        json={"ticket": "not-a-real-ticket", "pin_code": "1234"},
    )

    assert res.status_code == 404, res.text
    # The same sentence an unknown payroll number earns — a distinguishable one
    # would say whether the contact behind the ticket was ever an account.
    assert res.json()["detail"] == "Невірний номер або пароль"


async def test_the_wall_tablet_still_signs_in_by_payroll_number(client, make_worker):
    foreman = await make_worker("sub_admin", pin_code="1234")

    res = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": foreman.unique_code, "pin_code": "1234"},
    )

    assert res.status_code == 200, res.text


# ---------------------------------------------------------------------------
# The bot end of the link
# ---------------------------------------------------------------------------


def _message(chat_id: int, text: str) -> SimpleNamespace:
    return SimpleNamespace(chat=SimpleNamespace(id=chat_id), text=text)


def _chat_id() -> int:
    return 2_000_000_000 + uuid.uuid4().int % 1_000_000_000


class _FakeBot:
    """Records what the bot would have sent. AUTH_BOT_TOKEN here is the
    factory's live token, so nothing may reach api.telegram.org."""

    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((str(chat_id), text))
        return SimpleNamespace(chat=SimpleNamespace(id=chat_id), message_id=1)

    def texts_for(self, chat_id) -> str:
        return "\n".join(text for cid, text in self.sent if cid == str(chat_id))


@pytest.fixture
def fake_bot(monkeypatch):
    fake = _FakeBot()
    monkeypatch.setattr(auth_bot, "bot", fake)
    auth_bot.user_states.clear()
    yield fake
    auth_bot.user_states.clear()


@pytest.fixture(autouse=True)
def bot_sessions(db, monkeypatch):
    """The handlers open their own sessions and commit; bind them to the
    test's connection so every write rolls back with the test."""

    def factory() -> AsyncSession:
        return AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

    monkeypatch.setattr(auth_bot, "AsyncSessionLocal", factory)


async def test_the_link_binds_a_worker_on_the_spot(db, fake_bot, make_worker):
    # The owner's «все данные передаются автоматически»: the worker taps the
    # button and the bot already knows who they are.
    worker = await make_worker("worker", tg_chat_id=None)
    ticket = await auth_service.issue_telegram_ticket(worker)
    chat = _chat_id()

    await auth_bot.handle_start(_message(chat, f"/start lnk_{ticket}"))

    # The handler wrote through a session of its own, so this one still holds
    # the value it loaded. Without the refresh the assertion below reads the
    # fixture's copy and would pass for a bot that did nothing.
    await db.refresh(worker)
    assert worker.tg_chat_id == str(chat)
    assert "Успішно прив'язано" in fake_bot.texts_for(chat)


async def test_the_link_never_binds_a_manager_by_itself(db, fake_bot, make_worker):
    # A manager's phone number is in every workers export. A second factor that
    # binds itself to whoever follows a link built from one is not a second
    # factor. The ticket saves them typing a payroll number; the password step
    # happens exactly as it would after «/start 007».
    director = await make_worker("super_admin", tg_chat_id=None, pin_code="1234")
    ticket = await auth_service.issue_telegram_ticket(director)
    chat = _chat_id()

    await auth_bot.handle_start(_message(chat, f"/start lnk_{ticket}"))

    await db.refresh(director)
    assert director.tg_chat_id is None
    assert auth_bot.user_states[chat]["stage"] == "pin"
    assert auth_bot.user_states[chat]["unique_code"] == director.unique_code
    assert "пароль" in fake_bot.texts_for(chat).lower()


async def test_the_link_no_longer_says_whether_a_password_exists(fake_bot, make_worker):
    """
    This branch used to answer «Пароля ще немає» out loud, so that three
    inevitable wrong guesses could not lock the account of somebody who was
    never given anything to type. It bought that with the one bit
    `process_id_step` refuses to hand out at the other door — and this door is
    opened with a phone number, which is in every workers export. Since
    04.09.2026 both kinds of account reach the password step, and what protects
    the passwordless one is that nothing is charged to it (M2-19-2).
    """
    promoted = await make_worker("hr", tg_chat_id=None, password_hash=None)
    ready = await make_worker("hr", tg_chat_id=None, pin_code="1234")
    chats = []
    for worker in (promoted, ready):
        ticket = await auth_service.issue_telegram_ticket(worker)
        chat = _chat_id()
        chats.append(chat)
        await auth_bot.handle_start(_message(chat, f"/start lnk_{ticket}"))

    assert fake_bot.texts_for(chats[0]) == fake_bot.texts_for(chats[1])
    assert auth_bot.user_states[chats[0]]["stage"] == "pin"

    for _ in range(3):
        await auth_bot.process_pin_step(_message(chats[0], "0000"))

    assert await redis_client.get(f"fails:{promoted.id}") is None
    assert await redis_client.get(f"lockout:{promoted.id}") is None


async def test_the_link_never_binds_a_promoted_person_with_no_password(db, fake_bot, make_worker):
    # «Х-4b» (08.10.2026): `/auth/identify` hands a promoted plant worker with
    # no password a worker's bot link when the QR is live, exactly as it hands
    # one to any worker. The link must bind nothing: whoever typed the number
    # at the tablet has no password to give the bot, and a guess cannot become
    # one because nothing is looked up for an account that has never had one.
    promoted = await make_worker("hr", tg_chat_id=None, password_hash=None, pin_code=None)
    ticket = await auth_service.issue_telegram_ticket(promoted)
    chat = _chat_id()

    await auth_bot.handle_start(_message(chat, f"/start lnk_{ticket}"))
    for guess in ("1234", "0000", "password1"):
        await auth_bot.process_pin_step(_message(chat, guess))

    await db.refresh(promoted)
    assert promoted.tg_chat_id is None
    assert "Успішно прив'язано" not in fake_bot.texts_for(chat)


async def test_the_link_is_single_use(fake_bot, make_worker):
    worker = await make_worker("worker", tg_chat_id=None)
    ticket = await auth_service.issue_telegram_ticket(worker)

    await auth_bot.handle_start(_message(_chat_id(), f"/start lnk_{ticket}"))
    second = _chat_id()
    await auth_bot.handle_start(_message(second, f"/start lnk_{ticket}"))

    # A spent link is an ordinary /start, which is also what an expired one and
    # one minted for a contact belonging to nobody both are.
    assert "табельний номер" in fake_bot.texts_for(second)
    assert auth_bot.user_states[second] == {"stage": "id", "attempts": 0}


async def test_a_link_that_leads_nowhere_is_an_ordinary_start(fake_bot):
    chat = _chat_id()

    await auth_bot.handle_start(_message(chat, "/start lnk_nothing-here"))

    assert "табельний номер" in fake_bot.texts_for(chat)


# ---------------------------------------------------------------------------
# The code left in the address bar
# ---------------------------------------------------------------------------
#
# A QR id survives in history, in a bookmark and on a home-screen icon long
# after its minute is up. The next person to open that browser — days later, on
# a shared laptop — was handed a login form still wired to it: they typed their
# phone number, pressed «Продовжити», and «QR-код застарів» came back at them
# for something they had never done (owner report, 26.08.2026). /auth/check is
# asked before anybody types, so it is where the screen can find out.


async def test_check_calls_a_dead_code_dead(client):
    res = await client.get("/api/v1/auth/check", params={"session_id": "long-gone-session"})

    assert res.status_code == 200
    assert res.json()["qr_valid"] is False


async def test_check_honours_a_code_the_tablet_is_still_showing(client):
    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")

    res = await client.get("/api/v1/auth/check", params={"session_id": session_id})

    assert res.json()["qr_valid"] is True


async def test_a_browser_with_no_code_at_all_is_not_told_one_died(client):
    # A phone opened from its home-screen icon never scanned anything. There is
    # nothing to invalidate, and nothing to apologise for -- «no answer» is the
    # only honest answer, and the screen reads it as «leave the code alone».
    res = await client.get("/api/v1/auth/check")

    assert res.json()["qr_valid"] is None
    assert res.json()["status"] == "not_authorized"
