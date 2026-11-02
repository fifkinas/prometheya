"""
The management door: one refusal, a budget per account and address, no oracle.

M2-21 F8: a wrong password answered 403 «Невірний PIN-код! Залишилось спроб: N»
where an unknown number answered 404, so sequential payroll numbers read out as
a directory of management accounts. F11: the lockout and the attempt counter
were keyed by the account alone, so anybody could keep the director out of the
login with junk passwords from anywhere. F10: the change-password route checked
the guess first and said nothing to anybody, so a right guess sent as its own
new password was a silent 400 — a password test with no lockout and no line.
"""

import pytest
import pytest_asyncio
from sqlalchemy import select

from core import door_budget
from core.passwords import hash_secret, verify_secret
from core.redis_client import redis_client
from database.models import AdminActionLog
from services.telegram_service import wait_for_detached_sends

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

LOGIN = "/api/v1/foreman/request-auth"
HOME = "198.51.100.10"
STRANGER = "203.0.113.66"
WRONG_ANSWER = "Невірний номер або пароль"
SPENT_ANSWER = "Забагато невдалих спроб. Спробуйте ще раз через 15 хвилин."


def _from(address: str) -> dict[str, str]:
    """The test client's peer is a trusted proxy, so this is the address read."""
    return {"X-Forwarded-For": address}


def _headers(response) -> dict[str, str]:
    return {k: v for k, v in response.headers.items() if k != "x-request-id"}


@pytest_asyncio.fixture(autouse=True)
async def clean_door():
    """Redis is not rolled back between tests, and this file's numbers repeat."""
    await redis_client.connection_pool.disconnect()
    for pattern in (
        "rl:auth_request:*",
        "rl:worker_password:*",
        "fails:number:*",
        "rate:number:*",
        "lockout:number:*",
    ):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


async def _try(client, code: str, password: str, address: str = HOME):
    return await client.post(
        LOGIN, json={"foreman_code": code, "pin_code": password}, headers=_from(address)
    )


async def _boss(make_worker):
    return await make_worker("super_admin", password_hash=hash_secret("вірний-пароль"))


class TestOneRefusal:
    async def test_a_wrong_password_and_an_unknown_number_are_the_same_bytes(
        self, client, make_worker
    ):
        boss = await _boss(make_worker)

        wrong = await _try(client, boss.unique_code, "навмання")
        unknown = await _try(client, "NO-SUCH-NUMBER", "навмання")

        assert wrong.status_code == unknown.status_code == 404
        assert wrong.content == unknown.content
        # Every header but the id each request is logged under.
        assert _headers(wrong) == _headers(unknown)
        assert wrong.json() == {"detail": WRONG_ANSWER}

    async def test_a_worker_and_a_legacy_pin_read_the_same_too(self, client, make_worker):
        worker = await make_worker("worker", pin_code="1234")
        legacy = await make_worker("sub_admin", pin_code="1234")

        assert (await _try(client, worker.unique_code, "0000")).json() == {"detail": WRONG_ANSWER}
        assert (await _try(client, legacy.unique_code, "0000")).json() == {"detail": WRONG_ANSWER}

    async def test_the_whole_road_to_the_spent_budget_reads_alike(self, client, make_worker):
        """A lockout only real accounts could reach would be F8 by a longer road."""
        boss = await _boss(make_worker)

        real = [await _try(client, boss.unique_code, "навмання") for _ in range(5)]
        nobody = [await _try(client, "NO-SUCH-NUMBER", "навмання") for _ in range(5)]

        assert [r.status_code for r in real] == [404, 404, 404, 429, 429]
        assert [(r.status_code, r.content) for r in real] == [
            (r.status_code, r.content) for r in nobody
        ]
        assert real[-1].json() == {"detail": SPENT_ANSWER}

    async def test_the_count_stays_off_the_wire_and_in_redis(self, client, make_worker):
        boss = await _boss(make_worker)

        for _ in range(2):
            answer = await _try(client, boss.unique_code, "навмання")
            assert not any(digit in answer.text for digit in "0123456789")

        assert await redis_client.get(f"fails:{boss.id}:{HOME}") == "2"


class TestABudgetBelongsToAnAddress:
    async def test_a_strangers_failures_lock_the_stranger_and_nobody_else(
        self, client, make_worker
    ):
        boss = await _boss(make_worker)

        for _ in range(6):
            await _try(client, boss.unique_code, "навмання", STRANGER)

        at_the_stranger = await _try(client, boss.unique_code, "вірний-пароль", STRANGER)
        at_home = await _try(client, boss.unique_code, "вірний-пароль", HOME)

        assert at_the_stranger.status_code == 429, at_the_stranger.text
        assert at_the_stranger.json() == {"detail": SPENT_ANSWER}
        assert at_home.status_code == 200, at_home.text
        assert at_home.json()["poll_token"]

    async def test_the_attempt_budget_cannot_be_spent_for_the_owner(self, client, make_worker):
        """The other half of F11: `rate:{id}` answered 429 to a right password."""
        boss = await _boss(make_worker)
        for _ in range(door_budget.MAX_DOOR_ATTEMPTS + 1):
            await door_budget.attempts_spent(boss.id, STRANGER)

        at_the_stranger = await _try(client, boss.unique_code, "вірний-пароль", STRANGER)
        at_home = await _try(client, boss.unique_code, "вірний-пароль", HOME)

        assert at_the_stranger.status_code == 429, at_the_stranger.text
        assert at_home.status_code == 200, at_home.text

    async def test_a_success_resets_both_counters(self, client, make_worker):
        boss = await _boss(make_worker)

        await _try(client, boss.unique_code, "навмання")
        await _try(client, boss.unique_code, "навмання")
        assert (await _try(client, boss.unique_code, "вірний-пароль")).status_code == 200

        assert await redis_client.get(f"fails:{boss.id}:{HOME}") is None
        assert await redis_client.get(f"rate:{boss.id}:{HOME}") is None

        # Two more typos are two, not four: the door is still open.
        await _try(client, boss.unique_code, "навмання")
        await _try(client, boss.unique_code, "навмання")
        assert (await _try(client, boss.unique_code, "вірний-пароль")).status_code == 200

    async def test_the_owner_is_warned_once_however_many_addresses_try(
        self, client, make_worker, monkeypatch
    ):
        import services.foreman_service as foreman_service

        told: list[str] = []

        async def record(chat_id):
            told.append(chat_id)

        monkeypatch.setattr(foreman_service, "send_tg_alert", record)
        boss = await _boss(make_worker)

        for address in (STRANGER, "203.0.113.67"):
            for _ in range(3):
                await _try(client, boss.unique_code, "навмання", address)
        await wait_for_detached_sends()

        # Queued on BackgroundTasks before a raise, this list stayed empty:
        # the alarm was dropped with the response the route never returned.
        assert told == [boss.tg_chat_id]

    async def test_the_alarm_does_not_claim_a_lockout_the_owner_is_behind(self, monkeypatch):
        import services.telegram_service as tg

        sent: list[str] = []

        async def record(chat_id, text, **kwargs):
            sent.append(text)
            return True

        monkeypatch.setattr(tg, "send_message", record)

        await tg.send_tg_alert("1000000")

        assert "ваш власний вхід працює" in sent[0]
        assert "PIN" not in sent[0]

    async def test_lifting_the_door_reaches_every_address(self, make_worker):
        boss = await _boss(make_worker)
        for address in (HOME, STRANGER):
            for _ in range(3):
                await door_budget.charge_failure(boss.id, address)
            await door_budget.attempts_spent(boss.id, address)
        await redis_client.setex(f"lockout:{boss.id}", 900, "1")

        await door_budget.clear_door_counters(boss.id)

        assert not await door_budget.is_locked(boss.id, HOME)
        assert not await door_budget.is_locked(boss.id, STRANGER)
        assert await redis_client.get(f"rate:{boss.id}:{HOME}") is None
        assert await redis_client.get(f"lockout:{boss.id}") is None

    async def test_a_reset_lifts_the_lock_from_the_address_the_person_was_at(
        self, client, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("забутий-пароль"))
        for _ in range(3):
            await _try(client, manager.unique_code, "навмання", HOME)
        assert await door_budget.is_locked(manager.id, HOME)

        res = await client.post(
            f"/api/v1/admin/worker/{manager.id}/reset-password", headers=auth_cookie(director)
        )

        assert res.status_code == 200, res.text
        assert not await door_budget.is_locked(manager.id, HOME)


class TestThePasswordChangeIsNoOracle:
    @staticmethod
    async def _change(client, cookie, target_id, current, new, address=HOME):
        return await client.post(
            f"/api/v1/admin/worker/{target_id}/change-password",
            headers={**cookie, **_from(address)},
            json={"current_password": current, "new_password": new},
        )

    @staticmethod
    async def _journal(db) -> list[str]:
        rows = await db.execute(select(AdminActionLog.description))
        return [line for line in rows.scalars() if "Невдала спроба" in line]

    @pytest_asyncio.fixture
    async def sent(self, monkeypatch):
        import services.telegram_service as tg

        messages: list[tuple[str, str]] = []

        async def record(chat_id, text, **kwargs):
            messages.append((chat_id, text))
            return True

        monkeypatch.setattr(tg, "send_message", record)
        return messages

    async def test_a_guess_sent_as_its_own_new_password_says_nothing_about_itself(
        self, client, db, make_worker, auth_cookie
    ):
        """The oracle itself: a right guess answered 400, a wrong one 403."""
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("вірний-пароль"))
        cookie = auth_cookie(director)

        right = await self._change(client, cookie, manager.id, "вірний-пароль", "вірний-пароль")
        wrong = await self._change(client, cookie, manager.id, "навмання-довго", "навмання-довго")

        assert right.status_code == wrong.status_code == 400
        assert right.content == wrong.content
        assert await redis_client.get(f"fails:{manager.id}:{HOME}") is None

    async def test_a_short_new_password_is_refused_before_the_guess_counts(
        self, client, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("вірний-пароль"))

        res = await self._change(client, auth_cookie(director), manager.id, "навмання", "1234567")

        assert res.status_code == 400, res.text
        assert await redis_client.get(f"fails:{manager.id}:{HOME}") is None

    async def test_a_wrong_guess_leaves_a_line_and_a_message_to_the_target(
        self, client, db, make_worker, auth_cookie, sent
    ):
        director = await make_worker("super_admin", full_name="Директор Петро")
        manager = await make_worker(
            "hr",
            full_name="Кадровик Ольга",
            tg_chat_id="7770001",
            password_hash=hash_secret("вірний-пароль"),
        )

        res = await self._change(
            client, auth_cookie(director), manager.id, "навмання", "новий-пароль"
        )

        assert res.status_code == 403, res.text
        assert res.json() == {"detail": "Поточний пароль невірний"}
        await wait_for_detached_sends()
        lines = await self._journal(db)
        assert len(lines) == 1 and "Кадровик Ольга" in lines[0]
        assert "навмання" not in lines[0], "a guess reached the journal"
        chats = [chat for chat, _ in sent]
        assert chats == ["7770001"]
        assert "Директор Петро" in sent[0][1]
        assert "навмання" not in sent[0][1], "a guess reached Telegram"
        assert await redis_client.get(f"fails:{manager.id}:{HOME}") == "1"

    async def test_three_wrong_guesses_refuse_even_the_right_one(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("вірний-пароль"))
        cookie = auth_cookie(director)

        for _ in range(3):
            res = await self._change(client, cookie, manager.id, "навмання", "новий-пароль")
            assert res.status_code == 403, res.text

        locked = await self._change(client, cookie, manager.id, "вірний-пароль", "новий-пароль")

        assert locked.status_code == 429, locked.text
        assert locked.json() == {"detail": SPENT_ANSWER}
        await db.refresh(manager)
        assert verify_secret("вірний-пароль", manager.password_hash)
        assert len(await self._journal(db)) == 3

    async def test_the_guesses_spend_the_logins_budget_from_that_address(
        self, client, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("вірний-пароль"))

        for _ in range(3):
            await self._change(
                client, auth_cookie(director), manager.id, "навмання", "новий-пароль", STRANGER
            )

        there = await _try(client, manager.unique_code, "вірний-пароль", STRANGER)
        here = await _try(client, manager.unique_code, "вірний-пароль", HOME)

        assert there.status_code == 429, there.text
        assert here.status_code == 200, here.text

    async def test_a_change_lifts_the_door_it_opened(self, client, db, make_worker, auth_cookie):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("вірний-пароль"))
        for _ in range(3):
            await _try(client, manager.unique_code, "навмання", STRANGER)

        res = await self._change(
            client, auth_cookie(director), manager.id, "вірний-пароль", "новий-пароль"
        )

        assert res.status_code == 200, res.text
        assert not await door_budget.is_locked(manager.id, STRANGER)
