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

import asyncio
from datetime import datetime

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core import door_budget
from core.passwords import hash_secret, verify_secret
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ
from database.models import AdminActionLog
from services import telegram_service
from services.telegram_service import wait_for_detached_sends

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

LOGIN = "/api/v1/foreman/request-auth"
HOME = "198.51.100.10"
STRANGER = "203.0.113.66"
WRONG_ANSWER = "Невірний номер або пароль"
SPENT_ANSWER = "Забагато невдалих спроб. Спробуйте ще раз через 15 хвилин."
# «СК-51»: the login door names the minute its lock ends; the clock is frozen
# at 15:32:00 below, so a fresh fifteen-minute lock ends at 15:47.
LOCKED_ANSWER = (
    "Вхід закрито до 15:47: три невдалі спроби. "
    "Зачекайте до цього часу — зараз не спрацює навіть правильний пароль."
)
FROZEN = datetime(2026, 12, 9, 15, 32, 0, tzinfo=KYIV_TZ)


def _from(address: str) -> dict[str, str]:
    """The test client's peer is a trusted proxy, so this is the address read."""
    return {"X-Forwarded-For": address}


def _budget(worker) -> str:
    """The login door's subject for an account: its number as typed («СК-51»)."""
    return door_budget.account_subject(worker.unique_code)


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
        "fails:day:*",
    ):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    """The minute a lock names depends on the clock; two answers compared byte for byte need one."""
    monkeypatch.setattr(door_budget, "now_kyiv", lambda: FROZEN)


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

        # The third miss closes the door and says so at once («СК-51»).
        assert [r.status_code for r in real] == [404, 404, 429, 429, 429]
        assert [(r.status_code, r.content) for r in real] == [
            (r.status_code, r.content) for r in nobody
        ]
        assert real[-1].json() == {"detail": LOCKED_ANSWER}

    async def test_the_count_stays_off_the_wire_and_in_redis(self, client, make_worker):
        boss = await _boss(make_worker)

        for _ in range(2):
            answer = await _try(client, boss.unique_code, "навмання")
            assert not any(digit in answer.text for digit in "0123456789")

        assert await redis_client.get(f"fails:{_budget(boss)}:{HOME}") == "2"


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
        assert at_the_stranger.json() == {"detail": LOCKED_ANSWER}
        assert at_home.status_code == 200, at_home.text
        assert at_home.json()["poll_token"]

    async def test_the_attempt_budget_cannot_be_spent_for_the_owner(self, client, make_worker):
        """The other half of F11: `rate:{id}` answered 429 to a right password."""
        boss = await _boss(make_worker)
        for _ in range(door_budget.MAX_DOOR_ATTEMPTS + 1):
            await door_budget.attempts_spent(_budget(boss), STRANGER)

        at_the_stranger = await _try(client, boss.unique_code, "вірний-пароль", STRANGER)
        at_home = await _try(client, boss.unique_code, "вірний-пароль", HOME)

        assert at_the_stranger.status_code == 429, at_the_stranger.text
        assert at_home.status_code == 200, at_home.text

    async def test_a_success_resets_both_counters(self, client, make_worker):
        boss = await _boss(make_worker)

        await _try(client, boss.unique_code, "навмання")
        await _try(client, boss.unique_code, "навмання")
        assert (await _try(client, boss.unique_code, "вірний-пароль")).status_code == 200

        assert await redis_client.get(f"fails:{_budget(boss)}:{HOME}") is None
        assert await redis_client.get(f"rate:{_budget(boss)}:{HOME}") is None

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
                await door_budget.charge_failure(_budget(boss), address)
                await door_budget.charge_failure(boss.id, address)
            await door_budget.attempts_spent(_budget(boss), address)

        await door_budget.clear_door_counters(boss.id, boss.unique_code)

        for subject in (_budget(boss), boss.id):
            assert not await door_budget.is_locked(subject, HOME)
            assert not await door_budget.is_locked(subject, STRANGER)
        assert await redis_client.get(f"rate:{_budget(boss)}:{HOME}") is None

    async def test_lifting_a_door_with_nothing_on_it_is_quiet(self, make_worker):
        """The bot's pair is gone («СК-53»): with no key at all, the clear deletes nothing."""
        boss = await _boss(make_worker)

        await door_budget.clear_door_counters(boss.id, boss.unique_code)

    async def test_a_reset_lifts_the_lock_from_the_address_the_person_was_at(
        self, client, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("забутий-пароль"))
        for _ in range(3):
            await _try(client, manager.unique_code, "навмання", HOME)
        assert await door_budget.is_locked(_budget(manager), HOME)

        res = await client.post(
            f"/api/v1/admin/worker/{manager.id}/reset-password", headers=auth_cookie(director)
        )

        assert res.status_code == 200, res.text
        assert not await door_budget.is_locked(_budget(manager), HOME)


class TestAnIpv6AddressIsItsPrefix:
    """M2-21c, F7: one home router hands out 2^64 addresses, so a budget per
    address was no budget. Three guesses per address meant three per second."""

    async def test_two_addresses_in_one_64_share_a_budget_and_another_64_does_not(
        self, client, make_worker
    ):
        boss = await _boss(make_worker)

        for host in ("::1", "::2", "::3"):
            await _try(client, boss.unique_code, "навмання", f"2001:db8:1:2{host}")

        same_64 = await _try(client, boss.unique_code, "вірний-пароль", "2001:db8:1:2:ffff::9")
        next_64 = await _try(client, boss.unique_code, "вірний-пароль", "2001:db8:1:3::1")

        assert same_64.status_code == 429, same_64.text
        assert next_64.status_code == 200, next_64.text

    async def test_a_v4_address_stays_whole(self, client, make_worker):
        boss = await _boss(make_worker)

        for _ in range(3):
            await _try(client, boss.unique_code, "навмання", "198.51.100.1")

        same = await _try(client, boss.unique_code, "вірний-пароль", "198.51.100.1")
        neighbour = await _try(client, boss.unique_code, "вірний-пароль", "198.51.100.2")

        assert same.status_code == 429, same.text
        assert neighbour.status_code == 200, neighbour.text

    async def test_a_mapped_v4_is_that_v4_and_not_one_big_prefix(self):
        """All of ::ffff:0:0/96 is one /64: the whole v4 internet would share a budget."""
        subject = "number:mapped"

        for _ in range(door_budget.MAX_DOOR_FAILS):
            await door_budget.charge_failure(subject, "::ffff:198.51.100.7")

        assert await door_budget.is_locked(subject, "198.51.100.7")
        assert not await door_budget.is_locked(subject, "::ffff:198.51.100.8")
        await redis_client.delete(f"lockout:{subject}:198.51.100.7")

    async def test_an_address_nobody_can_read_keeps_a_budget_of_its_own(self):
        """`client_ip` can answer «unknown»; that must not be a door with no counter."""
        subject = "number:unreadable"

        for _ in range(door_budget.MAX_DOOR_FAILS):
            await door_budget.charge_failure(subject, "unknown")

        assert await door_budget.is_locked(subject, "unknown")
        assert not await door_budget.is_locked(subject, "198.51.100.1")
        await redis_client.delete(f"lockout:{subject}:unknown")


class TestADayOfWrongPasswords:
    """M2-21c, F6: three guesses per address per fifteen minutes has no ceiling for
    somebody with many addresses, and nobody heard. Hearing is all this adds: an
    account-wide refusal would be F11 again, the stranger's lockout at a higher price.
    """

    KEEPER_CHAT = "7770501"
    FOREMAN_CHAT = "7770502"
    OWNER_CHAT = "7770503"

    @pytest_asyncio.fixture
    async def told(self, db, monkeypatch):
        """Every message of the day's warning, by chat. The door's other alarms are not."""
        messages: list[tuple[str, str]] = []

        async def record(chat_id, text, **kwargs):
            if "за добу" in text.lower():
                messages.append((str(chat_id), text))
            return True

        def own_session() -> AsyncSession:
            return AsyncSession(
                bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
            )

        monkeypatch.setattr(telegram_service, "send_message", record)
        monkeypatch.setattr(telegram_service, "AsyncSessionLocal", own_session)
        return messages

    @staticmethod
    async def _miss(client, code: str, times: int, start: int = 0) -> None:
        """Wrong passwords spread as an attacker spreads them: three per address."""
        for number in range(start, start + times):
            answer = await _try(client, code, "навмання", f"203.0.113.{number // 3 + 1}")
            # The third at an address closes it and says so («СК-51»); it was checked and counted.
            assert answer.status_code in (404, 429), answer.text
        await wait_for_detached_sends()

    async def _account(self, make_worker):
        await make_worker("super_admin", tg_chat_id=self.KEEPER_CHAT, full_name="Сторож Ганна")
        await make_worker("sub_admin", tg_chat_id=self.FOREMAN_CHAT)
        return await make_worker(
            "hr",
            tg_chat_id=self.OWNER_CHAT,
            full_name="Кадровик Ольга",
            password_hash=hash_secret("вірний-пароль"),
        )

    async def test_the_twenty_first_warns_once_and_refuses_nobody(self, client, make_worker, told):
        account = await self._account(make_worker)

        await self._miss(client, account.unique_code, 20)
        assert told == [], "twenty wrong passwords are still below the line"

        await self._miss(client, account.unique_code, 1, start=20)
        by_chat = dict(told)
        assert set(by_chat) == {self.OWNER_CHAT, self.KEEPER_CHAT}, told
        assert by_chat[self.OWNER_CHAT] == (
            "За добу 21 невірний пароль до вашого акаунта з 7 адрес; "
            "вхід працює, змініть пароль, якщо він простий."
        )
        assert "Кадровик Ольга" in by_chat[self.KEEPER_CHAT]
        assert "вашого" not in by_chat[self.KEEPER_CHAT], "a keeper would read it as their own"
        for text in by_chat.values():
            assert "навмання" not in text and "203.0.113" not in text

        told.clear()
        await self._miss(client, account.unique_code, 3, start=24)
        assert told == [], "once a day, not once per guess past the line"

        # No refusal anywhere in that: the owner's own address still opens.
        home = await _try(client, account.unique_code, "вірний-пароль", HOME)
        assert home.status_code == 200, home.text

    async def test_the_owners_right_password_does_not_wipe_the_count(
        self, client, make_worker, told
    ):
        """An owner signing in every morning must not reset somebody's patient guessing."""
        account = await self._account(make_worker)

        await self._miss(client, account.unique_code, 20)
        home = await _try(client, account.unique_code, "вірний-пароль", HOME)
        assert home.status_code == 200, home.text
        await self._miss(client, account.unique_code, 1, start=20)

        assert {chat for chat, _ in told} == {self.OWNER_CHAT, self.KEEPER_CHAT}

    async def test_one_ipv6_prefix_counts_as_one_address(self, make_worker):
        account = await make_worker("hr", password_hash=hash_secret("вірний-пароль"))

        for host in range(20):
            await door_budget.count_wrong_password_today(account.id, f"2001:db8:1:2::{host + 1:x}")
        tally = await door_budget.count_wrong_password_today(account.id, "2001:db8:1:3::1")

        assert tally == door_budget.DayOfMisses(wrong_passwords=21, addresses=2)

    async def test_concurrent_wrong_passwords_warn_exactly_once(self, make_worker):
        """Read-modify-write would let two of these both see «not told yet»."""
        account = await make_worker("hr", password_hash=hash_secret("вірний-пароль"))

        tallies = await asyncio.gather(
            *(
                door_budget.count_wrong_password_today(account.id, f"203.0.113.{number % 200 + 1}")
                for number in range(60)
            )
        )

        assert await redis_client.get(f"fails:day:{account.id}") == "60"
        assert len([tally for tally in tallies if tally is not None]) == 1

    async def test_the_window_is_a_day_and_it_cannot_outlive_itself(self, make_worker):
        account = await make_worker("hr", password_hash=hash_secret("вірний-пароль"))

        for _ in range(21):
            await door_budget.count_wrong_password_today(account.id, HOME)

        for key in ("", ":addresses", ":told"):
            ttl = await redis_client.ttl(f"fails:day:{account.id}{key}")
            assert 0 < ttl <= 24 * 3600, key

    async def test_a_broken_redis_does_not_change_the_answer(
        self, client, make_worker, told, monkeypatch
    ):
        account = await self._account(make_worker)
        healthy = await _try(client, account.unique_code, "навмання", STRANGER)

        async def down(*args, **kwargs):
            raise ConnectionError("redis is down")

        monkeypatch.setattr(door_budget, "count_wrong_password_today", down)
        broken = await _try(client, account.unique_code, "навмання", STRANGER)
        right = await _try(client, account.unique_code, "вірний-пароль", HOME)

        assert (broken.status_code, broken.content) == (healthy.status_code, healthy.content)
        assert right.status_code == 200, right.text

    async def test_a_broken_telegram_does_not_change_the_answer(
        self, client, make_worker, told, monkeypatch
    ):
        account = await self._account(make_worker)
        await redis_client.set(f"fails:day:{account.id}", 20, ex=60)

        async def refuse(*args, **kwargs):
            raise RuntimeError("Telegram is down")

        monkeypatch.setattr(telegram_service, "send_message", refuse)
        answer = await _try(client, account.unique_code, "навмання", STRANGER)
        await wait_for_detached_sends()

        assert answer.status_code == 404, answer.text
        assert answer.json() == {"detail": WRONG_ANSWER}

    async def test_a_wrong_current_password_on_a_change_counts_as_well(
        self, client, make_worker, auth_cookie, told
    ):
        """The same guess at the same password, and it spends the same budget (F10)."""
        account = await self._account(make_worker)
        director = await make_worker("super_admin", tg_chat_id="7770504")
        await redis_client.set(f"fails:day:{account.id}", 20, ex=60)

        answer = await client.post(
            f"/api/v1/admin/worker/{account.id}/change-password",
            headers={**auth_cookie(director), **_from(STRANGER)},
            json={"current_password": "навмання", "new_password": "новий-пароль"},
        )
        await wait_for_detached_sends()

        assert answer.status_code == 403, answer.text
        assert self.OWNER_CHAT in {chat for chat, _ in told}

    async def test_a_number_that_opens_nothing_counts_for_nobody(self, client, make_worker, told):
        await self._account(make_worker)

        for number in range(23):
            await _try(client, "NO-SUCH-NUMBER", "навмання", f"203.0.113.{number // 3 + 1}")
        await wait_for_detached_sends()

        assert told == []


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
        assert await redis_client.get(f"fails:{_budget(manager)}:{HOME}") is None

    async def test_a_short_new_password_is_refused_before_the_guess_counts(
        self, client, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("вірний-пароль"))

        res = await self._change(client, auth_cookie(director), manager.id, "навмання", "1234567")

        assert res.status_code == 400, res.text
        assert await redis_client.get(f"fails:{_budget(manager)}:{HOME}") is None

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
        assert await redis_client.get(f"fails:{_budget(manager)}:{HOME}") == "1"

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
        assert not await door_budget.is_locked(_budget(manager), STRANGER)


class TestTheLockSaysWhenItEnds:
    """«СК-51» (P-187 wave 1a). On 09.12.2026 HR's password was reset, she typed
    wrong twice, the third miss still read «Невірний номер або пароль», and
    every try after it — her right new password among them — was checked,
    counted, and answered «через 15 хвилин» with no minute named, so the
    fifteen minutes started again each time she looked."""

    async def test_the_09_12_incident_from_the_reset_to_the_sign_in(
        self, client, db, make_worker, auth_cookie, monkeypatch
    ):
        from services import foreman_service

        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("старий-пароль"))
        res = await client.post(
            f"/api/v1/admin/worker/{manager.id}/reset-password", headers=auth_cookie(director)
        )
        assert res.status_code == 200, res.text
        # Her first password after the reset, as /auth/set-first-password leaves it.
        manager.password_hash = hash_secret("новий-пароль")
        manager.password_reset_required = False
        await db.flush()

        for _ in range(2):
            miss = await _try(client, manager.unique_code, "старий-пароль")
            assert miss.json() == {"detail": WRONG_ANSWER}
        third = await _try(client, manager.unique_code, "старий-пароль")
        assert third.status_code == 429
        assert third.json() == {"detail": LOCKED_ANSWER}

        checked: list[str] = []
        real_verify = foreman_service.verify_and_upgrade_secret

        async def record(db, worker, secret):
            checked.append(secret)
            return await real_verify(db, worker, secret)

        monkeypatch.setattr(foreman_service, "verify_and_upgrade_secret", record)
        spent = await redis_client.get(f"rate:{_budget(manager)}:{HOME}")

        inside = await _try(client, manager.unique_code, "новий-пароль")

        assert inside.status_code == 429
        assert inside.json() == {"detail": LOCKED_ANSWER}
        assert checked == [], "a try inside the lock was checked"
        assert await redis_client.get(f"rate:{_budget(manager)}:{HOME}") == spent

        # The minute passes.
        await redis_client.pexpire(f"lockout:{_budget(manager)}:{HOME}", 1)
        await asyncio.sleep(0.01)

        after = await _try(client, manager.unique_code, "новий-пароль")
        assert after.status_code == 200, after.text
        assert after.json()["poll_token"]
        assert checked == ["новий-пароль"]

    async def test_a_known_an_unknown_and_an_archived_number_read_alike_through_the_lock(
        self, client, make_worker, monkeypatch
    ):
        """M2-19-2: the lock is keyed by what was typed, so nobody learns from it
        whether a number has an account behind it — not from the words, not
        from the status, not from how much hashing a try costs."""
        from services import foreman_service

        boss = await _boss(make_worker)
        gone = await _boss(make_worker)
        gone.archived_at = FROZEN

        hashing: list[str] = []
        real_verify = foreman_service.verify_and_upgrade_secret
        real_burn = foreman_service.burn_verification_time

        async def verify(db, worker, secret):
            hashing.append("verify")
            return await real_verify(db, worker, secret)

        def burn(secret):
            hashing.append("burn")
            return real_burn(secret)

        monkeypatch.setattr(foreman_service, "verify_and_upgrade_secret", verify)
        monkeypatch.setattr(foreman_service, "burn_verification_time", burn)

        roads = {}
        costs = {}
        # Each road from its own address, so the per-address route limiter
        # (`auth_request`, 15 per ten minutes) never answers for the door.
        for name, code, address in (
            ("known", boss.unique_code, HOME),
            ("unknown", "NO-SUCH-NUMBER", STRANGER),
            ("archived", gone.unique_code, "192.0.2.77"),
        ):
            answers = []
            per_try = []
            for _ in range(6):
                hashing.clear()
                answer = await _try(client, code, "навмання", address)
                answers.append((answer.status_code, answer.content, _headers(answer)))
                per_try.append(len(hashing))
            roads[name] = answers
            costs[name] = per_try

        assert roads["known"] == roads["unknown"] == roads["archived"]
        assert [status for status, _, _ in roads["known"]] == [404, 404, 429, 429, 429, 429]
        # One hash per checked try, none inside the lock — the same for all three.
        assert costs["known"] == costs["unknown"] == costs["archived"] == [1, 1, 1, 0, 0, 0]

    async def test_the_spent_window_names_when_it_opens(self, client, make_worker):
        boss = await _boss(make_worker)
        for _ in range(door_budget.MAX_DOOR_ATTEMPTS):
            await door_budget.attempts_spent(_budget(boss), STRANGER)
        await redis_client.expire(f"rate:{_budget(boss)}:{STRANGER}", 1200)

        answer = await _try(client, boss.unique_code, "вірний-пароль", STRANGER)

        assert answer.status_code == 429
        assert answer.json() == {
            "detail": "Забагато спроб входу. Спробуйте знову після 15:52 — до цього часу вхід не працює."
        }

    async def test_a_page_older_than_its_ticket_says_so_and_costs_nothing(self, client):
        answer = await client.post(
            LOGIN, json={"ticket": "expired-ticket", "pin_code": "навмання"}, headers=_from(HOME)
        )

        assert answer.status_code == 410
        assert answer.json() == {"detail": "Сторінка застаріла — введіть номер телефону ще раз."}
        assert [key async for key in redis_client.scan_iter("rate:number:*")] == []


# ---------------------------------------------------------------------------
# «СК-51a»: one counter step is one atomic Redis step
# ---------------------------------------------------------------------------


async def test_the_attempt_counter_always_has_a_lifetime_after_the_first_try():
    """INCR and EXPIRE were two round trips: a process that died between them
    left a counter with no TTL, i.e. a door shut for good."""
    subject = door_budget.number_subject("ck51a-ttl")
    key = f"rate:{subject}:{HOME}"

    assert await door_budget.count_attempt(subject, HOME) is True
    assert 0 < await redis_client.ttl(key) <= door_budget.DOOR_ATTEMPTS_WINDOW_SECONDS

    # A key that lost its expiry gets one back on the next step.
    await redis_client.persist(key)
    assert await redis_client.ttl(key) == -1
    assert await door_budget.count_attempt(subject, HOME) is True
    assert 0 < await redis_client.ttl(key) <= door_budget.DOOR_ATTEMPTS_WINDOW_SECONDS

    await door_budget.charge_failure(subject, HOME)
    fails_ttl = await redis_client.ttl(f"fails:{subject}:{HOME}")
    assert 0 < fails_ttl <= door_budget.DOOR_LOCKOUT_SECONDS

    spent = door_budget.number_subject("ck51a-spent")
    await door_budget.attempts_spent(spent, HOME)
    assert await redis_client.ttl(f"rate:{spent}:{HOME}") > 0


async def test_parallel_tries_count_each_and_never_slip_past_the_ceiling():
    """N tries side by side count N while under the window's budget; past it,
    exactly the budget passes and the counter stays at it."""
    under = door_budget.number_subject("ck51a-under")
    n = door_budget.MAX_DOOR_ATTEMPTS
    passed = await asyncio.gather(*(door_budget.count_attempt(under, HOME) for _ in range(n)))
    assert all(passed)
    assert int(await redis_client.get(f"rate:{under}:{HOME}")) == n

    over = door_budget.number_subject("ck51a-over")
    tries = 4 * door_budget.MAX_DOOR_ATTEMPTS
    passed = await asyncio.gather(*(door_budget.count_attempt(over, HOME) for _ in range(tries)))
    assert sum(passed) == door_budget.MAX_DOOR_ATTEMPTS
    assert int(await redis_client.get(f"rate:{over}:{HOME}")) == door_budget.MAX_DOOR_ATTEMPTS

    counted = door_budget.number_subject("ck51a-counted")
    await asyncio.gather(*(door_budget.attempts_spent(counted, HOME) for _ in range(tries)))
    assert int(await redis_client.get(f"rate:{counted}:{HOME}")) == tries
