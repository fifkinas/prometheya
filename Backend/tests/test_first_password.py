"""A promoted manager invents their own first password.

Since «Х-4» (08.10.2026) this road is the partner's alone. A plant worker
promoted into a password post keeps the phone they were signed in on and sets
the password there (`/auth/profile/promotion/password`, test_promotion_pending.py);
`/auth/identify` stopped answering «promoted» for them, so nobody who merely
knows the number reaches this route. The Dnipro partner cannot stand at the
plant's tablet, and the hour below is still how he gets in — which is why every
promoted person in this file wears «Менеджер замовлень».

The road this replaced ran through another person: a director pressed
«Видати тимчасовий пароль», six digits appeared on his screen, and they reached
the promoted manager however they reached them — read aloud across a workshop,
most often. The owner threw it out on 28.08.2026. From then on the promotion
leaves the account credential-less on purpose, and the login form is where the
person repairs that, alone.

A route that writes a credential without one is the sort of thing that has to
be pinned from both ends, so what it refuses is most of this file:

  opens for  a ticket minted minutes ago, for a management account with no
             password of any kind, still employed, inside the hour its
             promotion opened
  refuses    an expired or invented ticket · a spent one · a shut or expired
             window · an account that already has a password · a legacy pin ·
             a QR-only worker · an archived person
  performs   a bcrypt hash · the reset flag cleared · the window closed behind
             them · the lockout lifted · no cookie and no Telegram ticket ·
             a journal line · a message to everybody holding MANAGE_SYSTEM
"""

import os
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, text

os.environ.setdefault("AUTH_BOT_TOKEN", "123456:TEST-TOKEN")

from core import door_budget
from core.passwords import hash_secret, verify_secret
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Worker
from services import auth_service

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


def _phone() -> str:
    return f"+38050{uuid.uuid4().int % 10_000_000:07d}"


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """Tickets live in Redis, and each test runs on its own event loop.

    The budget reset is the same problem test_role_changes.py has: Redis is NOT
    rolled back between tests, the route allows ten calls per address per ten
    minutes, and every test here arrives from 127.0.0.1 — so the file would
    spend one shared budget and the tests at the end would collect a 429 that
    belongs to nobody.
    """
    await redis_client.connection_pool.disconnect()
    # Both limiters this file spends: the route's own, and /auth/identify's,
    # which every test here goes through to get a ticket the honest way.
    for prefix in ("rl:set_first_password:*", "rl:auth_identify:*"):
        async for key in redis_client.scan_iter(prefix):
            await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


@pytest.fixture(autouse=True)
def the_keepers_code_is_right(monkeypatch):
    """This file is about everything else the route guards; the code («СК-32») is
    `test_telegram_binding.py`'s."""

    async def right(worker_id, given):
        return True

    monkeypatch.setattr("services.auth_service.spend_first_password_code", right)


@pytest_asyncio.fixture
async def promote(db, make_worker):
    """A partner promoted a moment ago: the external bundle, no credential, the hour open."""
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


async def _ticket_for(client, worker) -> str:
    """The ticket the login screen would be holding, minted the way it is."""
    res = await client.post("/api/v1/auth/identify", json={"contact": worker.phone})
    return res.json()["login_ticket"]


async def _set(client, ticket: str, password: str):
    return await client.post(
        "/api/v1/auth/set-first-password", json={"ticket": ticket, "password": password}
    )


class TestTheHappyRoad:
    async def test_the_password_is_stored_as_bcrypt_and_verifies(
        self, promote, client, db, make_worker
    ):
        promoted = await promote()
        ticket = await _ticket_for(client, promoted)

        res = await _set(client, ticket, "мій-власний-пароль")

        assert res.status_code == 200, res.text
        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert verify_secret("мій-власний-пароль", fresh.password_hash)

    async def test_the_answer_carries_neither_a_cookie_nor_the_binding_link(
        self, promote, client, make_worker
    ):
        """The account is not signed in yet and must not be: `get_current_user`
        refuses a management account whose chat is unbound.

        Nor does the binding link come back any more. It used to, so the person
        went password → Telegram → in without an errand. But the only thing
        this route knows about its caller is that they held a ticket minted for
        a phone number, and if that was not the number's owner then returning
        the link hands the same stranger the second factor in the same breath.
        The screen sends them to the bot with their payroll number instead —
        which the account's owner knows and a stranger does not."""
        promoted = await promote(tg_chat_id=None)
        ticket = await _ticket_for(client, promoted)

        res = await _set(client, ticket, "мій-власний-пароль")

        assert res.status_code == 200, res.text
        assert "telegram_ticket" not in res.json()
        assert "worker_code" not in res.cookies

    async def test_a_reset_account_comes_back_off_the_flag(self, promote, client, db, make_worker):
        promoted = await promote(password_reset_required=True)
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "новий-після-скидання")

        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert fresh.password_reset_required is False

    async def test_the_forced_change_screen_does_not_greet_them_afterwards(
        self, promote, client, db, make_worker
    ):
        """`must_change_password` exists to force out a password somebody else
        knew. Nobody else knows this one — leaving the flag up would send the
        person from one password form straight into another."""
        promoted = await promote(must_change_password=True)
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "мій-власний-пароль")

        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert fresh.must_change_password is False

    async def test_a_lockout_from_guessing_at_a_password_that_never_existed_is_lifted(
        self, promote, client, make_worker
    ):
        # How people actually arrive here: three attempts at a password they
        # were never given. A new password behind a fifteen-minute wall is not
        # a repair.
        promoted = await promote()
        lock = f"lockout:{door_budget.account_subject(promoted.unique_code)}:198.51.100.7"
        await redis_client.setex(lock, 900, "1")
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "мій-власний-пароль")

        assert await redis_client.get(lock) is None

    async def test_the_journal_says_the_person_did_it_themselves(
        self, promote, client, db, make_worker
    ):
        promoted = await promote(full_name="Кадровик Ольга")
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "мій-власний-пароль")

        rows = await db.execute(select(AdminActionLog.description, AdminActionLog.admin_name))
        lines = list(rows.all())
        written = [line for line in lines if "Встановлено перший пароль" in line[0]]
        assert written, "the journal must record a credential appearing"
        # The author is the person, not a director — nobody in management
        # authorised this one, and the line has to be honest about that.
        assert written[0][1] == "Кадровик Ольга"
        assert all("мій-власний-пароль" not in line[0] for line in lines)


class TestWhatItRefuses:
    async def test_an_account_that_already_has_a_password_is_sent_to_change_it(
        self, client, db, make_worker
    ):
        """Otherwise the route is a way to take over any management account
        whose phone number you know."""
        director = await make_worker("super_admin", phone=_phone(), pin_code="1234")
        res = await client.post("/api/v1/auth/identify", json={"contact": director.phone})
        ticket = res.json()["login_ticket"]

        refused = await _set(client, ticket, "чужий-пароль")

        assert refused.status_code == 409, refused.text
        fresh = (await db.execute(select(Worker).where(Worker.id == director.id))).scalar_one()
        assert fresh.pin_code == "1234"

    async def test_a_legacy_pin_counts_as_having_a_password(self, promote, client, db, make_worker):
        # `pin_code` may still hold a plaintext from before bcrypt. It opens
        # the door at /foreman/request-auth, so it is a password here too.
        promoted = await promote()
        ticket = await _ticket_for(client, promoted)
        promoted.pin_code = "1234"
        await db.flush()

        refused = await _set(client, ticket, "чужий-пароль")

        assert refused.status_code == 409, refused.text

    async def test_a_bcrypt_hash_counts_too(self, promote, client, db, make_worker):
        promoted = await promote()
        ticket = await _ticket_for(client, promoted)
        promoted.password_hash = hash_secret("вже-є")
        await db.flush()

        refused = await _set(client, ticket, "чужий-пароль")

        assert refused.status_code == 409, refused.text

    async def test_an_archived_person_does_not_get_a_way_back_in(
        self, promote, client, db, make_worker
    ):
        promoted = await promote()
        ticket = await _ticket_for(client, promoted)
        promoted.archived_at = now_kyiv()
        await db.flush()

        refused = await _set(client, ticket, "мій-власний-пароль")

        assert refused.status_code == 409, refused.text
        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert fresh.password_hash is None

    async def test_a_qr_only_worker_gets_no_password_login(self, client, db, make_worker):
        """A plain worker scans the tablet. A password on that row is a
        credential nothing ever checks — and `identify` hands them no ticket in
        the first place, so this needs one built by hand to test at all."""
        worker = await make_worker("worker", phone=_phone())
        ticket = await auth_service.issue_login_ticket(worker)

        refused = await _set(client, ticket, "мій-власний-пароль")

        assert refused.status_code == 409, refused.text
        fresh = (await db.execute(select(Worker).where(Worker.id == worker.id))).scalar_one()
        assert fresh.password_hash is None

    async def test_an_invented_ticket_opens_nothing(self, client):
        refused = await _set(client, "not-a-real-ticket", "мій-власний-пароль")

        assert refused.status_code == 403, refused.text

    async def test_the_ticket_is_spent_and_will_not_set_a_second_password(
        self, promote, client, db, make_worker
    ):
        # The name always claimed this and the assertion used to hedge, because
        # nothing spent the ticket: the second call was refused by the state
        # check, at 409, having read a ticket that was still perfectly good for
        # another nine minutes. `spend_login_ticket` is what makes the name
        # true, and 403 rather than 409 is how you can tell which of the two
        # refused — so the hedge is gone deliberately.
        promoted = await promote()
        ticket = await _ticket_for(client, promoted)
        first = await _set(client, ticket, "перший-пароль")
        assert first.status_code == 200, first.text

        second = await _set(client, ticket, "другий-пароль")

        assert second.status_code == 403, second.text
        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert verify_secret("перший-пароль", fresh.password_hash)

    async def test_a_password_under_the_floor_never_reaches_the_row(
        self, promote, client, make_worker
    ):
        promoted = await promote()
        ticket = await _ticket_for(client, promoted)

        refused = await _set(client, ticket, "1234567")

        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"] == "Пароль має містити щонайменше 8 символів."

    async def test_a_short_password_leaves_the_ticket_unspent(
        self, promote, client, db, make_worker
    ):
        """«M2-20k»: the length is read before the ticket is spent, so a retype
        is enough -- the person does not go back through «Увійти»."""
        promoted = await promote()
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "коротко")
        res = await _set(client, ticket, "мій-власний-пароль")

        assert res.status_code == 200, res.text


class TestTheWindow:
    """The hour, which is the whole of what d1a8c5f2b703 added.

    Before it, the route's test was a state and states do not expire: «no hash,
    no pin, a management bundle» is as true six months after a promotion as it
    is on the morning of one. Anybody who knew the phone number of an account
    that had never been used could set its password whenever they liked.
    """

    async def test_inside_the_hour_the_person_sets_their_password(
        self, promote, client, db, make_worker
    ):
        promoted = await promote(first_password_open_until=now_kyiv() + timedelta(minutes=30))
        ticket = await _ticket_for(client, promoted)

        res = await _set(client, ticket, "встиг-за-півгодини")

        assert res.status_code == 200, res.text
        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert verify_secret("встиг-за-півгодини", fresh.password_hash)

    async def test_a_shut_window_is_refused_in_its_own_words(
        self, promote, client, db, make_worker
    ):
        """And NOT with the four-state sentence above it, which is the point.

        «Ви вже маєте пароль» and «вас звільнено» share one sentence because
        neither is something this screen can act on. A shut window is the
        opposite: somebody with «Права доступу» can open it again, and the
        person reading this can go and ask. Folding it into the shared sentence
        would quietly reverse the reasoning that put the four together.
        """
        promoted = await promote(first_password_open_until=None)
        # By hand: with the window shut, /auth/identify answers this account
        # exactly as it answers a stranger and hands out no ticket at all.
        ticket = await auth_service.issue_login_ticket(promoted)

        refused = await _set(client, ticket, "пізно-прийшов")

        assert refused.status_code == 403, refused.text
        detail = refused.json()["detail"]
        assert detail == auth_service.WINDOW_SHUT_REFUSAL
        assert "уже має пароль" not in detail
        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert fresh.password_hash is None

    async def test_one_minute_past_the_stamp_is_already_too_late(
        self, promote, client, db, make_worker
    ):
        promoted = await promote(first_password_open_until=now_kyiv() - timedelta(minutes=1))
        ticket = await auth_service.issue_login_ticket(promoted)

        refused = await _set(client, ticket, "на-хвилину-пізніше")

        assert refused.status_code == 403, refused.text
        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert fresh.password_hash is None

    async def test_setting_the_password_closes_the_window_behind_them(
        self, promote, client, db, make_worker
    ):
        # A date left standing on a row that now holds a password is the one
        # thing this column must never mean.
        promoted = await promote()
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "мій-власний-пароль")

        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert fresh.first_password_open_until is None

    async def test_a_refusal_for_a_shut_window_still_spends_the_ticket(
        self, promote, client, make_worker
    ):
        # Every refusal this route can answer is terminal, so there is no
        # ordinary retry to protect — and a ticket that survives a refusal is a
        # ticket somebody can keep trying with for the rest of its ten minutes.
        promoted = await promote(first_password_open_until=None)
        ticket = await auth_service.issue_login_ticket(promoted)

        await _set(client, ticket, "пізно-прийшов")

        assert await auth_service.resolve_login_ticket(ticket) is None


class TestManagementIsTold:
    async def test_everybody_holding_manage_system_hears_about_it(
        self, promote, client, make_worker, monkeypatch
    ):
        """The one credential in the system nobody in management authorised.
        The compensating control for that is that they find out immediately —
        and the message names the repair, which is «Скинути пароль»."""
        sent: list[tuple[str, str]] = []

        async def _record(chat_id, text, **kwargs):
            sent.append((str(chat_id), text))

        monkeypatch.setattr(auth_service.telegram_service, "send_message", _record)

        director = await make_worker("super_admin", tg_chat_id="555000111")
        promoted = await promote(full_name="Кадровик Ольга")
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "мій-власний-пароль")

        told = [text for chat, text in sent if chat == str(director.tg_chat_id)]
        assert told, "the people who could undo this were not told it happened"
        assert "Кадровик Ольга" in told[0]
        assert "мій-власний-пароль" not in told[0]
