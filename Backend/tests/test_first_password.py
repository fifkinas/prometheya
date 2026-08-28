"""A promoted manager invents their own first password.

The road this replaced ran through another person: a director pressed
«Видати тимчасовий пароль», six digits appeared on his screen, and they reached
the promoted manager however they reached them — read aloud across a workshop,
most often. The owner threw it out on 28.08.2026. From then on the promotion
leaves the account credential-less on purpose, and the login form is where the
person repairs that, alone.

A route that writes a credential without one is the sort of thing that has to
be pinned from both ends, so what it refuses is most of this file:

  opens for  a ticket minted minutes ago, for a management account with no
             password of any kind, still employed
  refuses    an expired or invented ticket · an account that already has a
             password · a legacy pin · a QR-only worker · an archived person
  performs   a bcrypt hash · the reset flag cleared · the lockout lifted ·
             a Telegram ticket in the answer and no cookie · a journal line ·
             a message to everybody holding MANAGE_SYSTEM
"""

import os
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

os.environ.setdefault("AUTH_BOT_TOKEN", "123456:TEST-TOKEN")

from core.passwords import hash_secret, verify_secret
from core.redis_client import redis_client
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


async def _ticket_for(client, worker) -> str:
    """The ticket the login screen would be holding, minted the way it is."""
    res = await client.post("/api/v1/auth/identify", json={"contact": worker.phone})
    return res.json()["login_ticket"]


async def _set(client, ticket: str, password: str):
    return await client.post(
        "/api/v1/auth/set-first-password", json={"ticket": ticket, "password": password}
    )


class TestTheHappyRoad:
    async def test_the_password_is_stored_as_bcrypt_and_verifies(self, client, db, make_worker):
        promoted = await make_worker("hr", phone=_phone())
        ticket = await _ticket_for(client, promoted)

        res = await _set(client, ticket, "мій-власний-пароль")

        assert res.status_code == 200, res.text
        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert verify_secret("мій-власний-пароль", fresh.password_hash)

    async def test_the_answer_carries_the_telegram_link_and_no_cookie(self, client, make_worker):
        """The account is not signed in yet and must not be: `get_current_user`
        refuses a management account whose chat is unbound. So what comes back
        is the next step, not a session."""
        promoted = await make_worker("hr", phone=_phone(), tg_chat_id=None)
        ticket = await _ticket_for(client, promoted)

        res = await _set(client, ticket, "мій-власний-пароль")

        assert res.json()["telegram_ticket"]
        assert "worker_code" not in res.cookies

    async def test_a_reset_account_comes_back_off_the_flag(self, client, db, make_worker):
        promoted = await make_worker("hr", phone=_phone(), password_reset_required=True)
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "новий-після-скидання")

        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert fresh.password_reset_required is False

    async def test_the_forced_change_screen_does_not_greet_them_afterwards(
        self, client, db, make_worker
    ):
        """`must_change_password` exists to force out a password somebody else
        knew. Nobody else knows this one — leaving the flag up would send the
        person from one password form straight into another."""
        promoted = await make_worker("hr", phone=_phone(), must_change_password=True)
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "мій-власний-пароль")

        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert fresh.must_change_password is False

    async def test_a_lockout_from_guessing_at_a_password_that_never_existed_is_lifted(
        self, client, make_worker
    ):
        # How people actually arrive here: three attempts at a password they
        # were never given. A new password behind a fifteen-minute wall is not
        # a repair.
        promoted = await make_worker("hr", phone=_phone())
        await redis_client.setex(f"lockout:{promoted.id}", 900, "1")
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "мій-власний-пароль")

        assert await redis_client.get(f"lockout:{promoted.id}") is None

    async def test_the_journal_says_the_person_did_it_themselves(self, client, db, make_worker):
        promoted = await make_worker("hr", phone=_phone(), full_name="Кадровик Ольга")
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

    async def test_a_legacy_pin_counts_as_having_a_password(self, client, db, make_worker):
        # `pin_code` may still hold a plaintext from before bcrypt. It opens
        # the door at /foreman/request-auth, so it is a password here too.
        promoted = await make_worker("hr", phone=_phone())
        ticket = await _ticket_for(client, promoted)
        promoted.pin_code = "1234"
        await db.flush()

        refused = await _set(client, ticket, "чужий-пароль")

        assert refused.status_code == 409, refused.text

    async def test_a_bcrypt_hash_counts_too(self, client, db, make_worker):
        promoted = await make_worker("hr", phone=_phone())
        ticket = await _ticket_for(client, promoted)
        promoted.password_hash = hash_secret("вже-є")
        await db.flush()

        refused = await _set(client, ticket, "чужий-пароль")

        assert refused.status_code == 409, refused.text

    async def test_an_archived_person_does_not_get_a_way_back_in(self, client, db, make_worker):
        from core.timeutils import now_kyiv

        promoted = await make_worker("hr", phone=_phone())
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
        self, client, db, make_worker
    ):
        # Not strictly a second door — the account holds a password now, so the
        # state check would refuse anyway — but the ticket must not outlive its
        # use: it is the only secret standing between a phone number and a
        # credential.
        promoted = await make_worker("hr", phone=_phone())
        ticket = await _ticket_for(client, promoted)
        first = await _set(client, ticket, "перший-пароль")
        assert first.status_code == 200, first.text

        second = await _set(client, ticket, "другий-пароль")

        assert second.status_code in (403, 409), second.text
        fresh = (await db.execute(select(Worker).where(Worker.id == promoted.id))).scalar_one()
        assert verify_secret("перший-пароль", fresh.password_hash)

    async def test_a_password_under_the_floor_never_reaches_the_row(self, client, make_worker):
        promoted = await make_worker("hr", phone=_phone())
        ticket = await _ticket_for(client, promoted)

        refused = await _set(client, ticket, "123")

        assert refused.status_code == 422, refused.text


class TestManagementIsTold:
    async def test_everybody_holding_manage_system_hears_about_it(
        self, client, make_worker, monkeypatch
    ):
        """The one credential in the system nobody in management authorised.
        The compensating control for that is that they find out immediately —
        and the message names the repair, which is «Скинути пароль»."""
        sent: list[tuple[str, str]] = []

        async def _record(chat_id, text, **kwargs):
            sent.append((str(chat_id), text))

        monkeypatch.setattr(auth_service.telegram_service, "send_message", _record)

        director = await make_worker("super_admin", tg_chat_id="555000111")
        promoted = await make_worker("hr", phone=_phone(), full_name="Кадровик Ольга")
        ticket = await _ticket_for(client, promoted)

        await _set(client, ticket, "мій-власний-пароль")

        told = [text for chat, text in sent if chat == str(director.tg_chat_id)]
        assert told, "the people who could undo this were not told it happened"
        assert "Кадровик Ольга" in told[0]
        assert "мій-власний-пароль" not in told[0]
