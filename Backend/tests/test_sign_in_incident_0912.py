"""The 09.12.2026 incident as one test (plan P-187.7).

On 09.12.2026 an HR manager in another building could not sign in for about
two hours: her password was reset twice, she met a table's code she could not
scan, then the bot, then a lock. This walks that day in order against the API
and asserts what the person and the keeper READ at every step. Each wave flips
its own steps:

- «СК-52»: the card's lines, the second reset's confirm, the lift;
- «СК-54»: the code in the reset's answer, and the road from outside;
- «СК-53»: the binding. Until it lands, the step records today's road by name
  (the bot's typed dialog, payroll number and password).

Nothing reaches Telegram: a recorder over `send_message`. People are fictional.
"""

import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from core import door_budget
from core.passwords import hash_secret, verify_secret
from core.redis_client import redis_client
from database.models import Worker
from services import sign_in_standing as sis
from services import telegram_service
from services.auth_service import (
    FIRST_WINDOW_CODE_FAILS_PREFIX,
    FIRST_WINDOW_CODE_PREFIX,
    RESET_BY_A_CODE,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

OUTSIDE = {"X-Forwarded-For": "203.0.113.91"}
HOME = "198.51.100.91"
NEW_PASSWORD = "інша-будівля-2026"


@pytest_asyncio.fixture(autouse=True)
async def clean_redis():
    await redis_client.connection_pool.disconnect()
    for pattern in (
        "rl:*",
        "fails:*",
        "rate:*",
        "lockout:*",
        "lockout_alert:*",
        "lifts:day:*",
        f"{FIRST_WINDOW_CODE_PREFIX}*",
        f"{FIRST_WINDOW_CODE_FAILS_PREFIX}*",
    ):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


@pytest.fixture
def outbox(monkeypatch):
    box = SimpleNamespace(sent=[])

    async def record(chat_id, text_, *args, **kwargs):
        box.sent.append((str(chat_id), text_))
        return True

    monkeypatch.setattr(telegram_service, "send_message", record)
    return box


def _chat() -> str:
    return str(3_300_000_000 + uuid.uuid4().int % 1_000_000_000)


async def _reload(db, worker_id: int) -> Worker:
    return (
        await db.execute(
            select(Worker).where(Worker.id == worker_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _card(client, keeper_cookie, worker: Worker) -> dict:
    resp = await client.get(f"/api/v1/admin/worker/{worker.id}/permissions", headers=keeper_cookie)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["sign_in"]


async def _door(client, worker: Worker, password: str):
    return await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": worker.unique_code, "pin_code": password},
        headers={"X-Forwarded-For": HOME},
    )


async def test_the_day_from_the_reset_to_the_sign_in(client, db, make_worker, auth_cookie, outbox):
    # A ready office account, in another building.
    phone = f"+38066{uuid.uuid4().int % 10_000_000:07d}"
    person = await make_worker(
        "hr", phone=phone, tg_chat_id=_chat(), password_hash=hash_secret("забутий-пароль")
    )
    keeper_a = await make_worker("shift_lead", tg_chat_id=_chat())
    keeper_b = await make_worker("super_admin", tg_chat_id=_chat())
    assert (await _card(client, auth_cookie(keeper_b), person))["line"] == sis.READY

    # Keeper A resets. «СК-54»: the answer carries the code, and the card
    # reads it out; the person's chat is told the code road, never the hall.
    reset = await client.post(
        f"/api/v1/admin/worker/{person.id}/reset-password", headers=auth_cookie(keeper_a)
    )
    assert reset.status_code == 200, reset.text
    code = reset.json()["data"]["code"]
    assert len(code) == 6 and code.isdigit()
    assert any(chat == person.tg_chat_id and RESET_BY_A_CODE in body for chat, body in outbox.sent)
    standing = await _card(client, auth_cookie(keeper_b), person)
    assert (standing["kind"], standing["road"]) == ("no_password", "code_live")
    assert standing["next_step"]["actor"] == "person"

    # The person, outside the plant, types her number. «СК-54»: the road from
    # outside is open to a plant account; on 09.12 it was a table's code.
    seen = await client.post("/api/v1/auth/identify", json={"contact": phone}, headers=OUTSIDE)
    assert seen.status_code == 200, seen.text
    assert seen.json()["outcome"] == "promoted"
    assert seen.json()["password_reset"] is True
    ticket = seen.json()["login_ticket"]
    assert ticket

    # She sets a password with the code keeper A read to her.
    made = await client.post(
        "/api/v1/auth/set-first-password",
        json={"ticket": ticket, "password": NEW_PASSWORD, "code": code},
        headers=OUTSIDE,
    )
    assert made.status_code == 200, made.text
    row = await _reload(db, person.id)
    assert verify_secret(NEW_PASSWORD, row.password_hash)
    assert row.tg_chat_id is None, "a chat bound before this password is no factor for it"

    # Keeper B opens the card and reaches for the reset again. «СК-52»: the
    # confirm's first sentence says what the reset would destroy.
    standing = await _card(client, auth_cookie(keeper_b), row)
    assert standing["kind"] == "needs_telegram"
    assert standing["reset_warning"] == sis.RESET_WARNING_NEEDS_TELEGRAM
    assert standing["next_step"] == {
        "actor": "person",
        "text": sis.STEP_NEEDS_TELEGRAM.format(code=row.unique_code),
    }

    # She meets the bot. «СК-53» turns this into a button; today the bot's
    # typed dialog binds the chat, recorded here as the column it writes.
    row.tg_chat_id = _chat()
    await db.flush()
    assert (await _card(client, auth_cookie(keeper_b), row))["line"] == sis.READY

    # Three wrong passwords: the third answers with the lock and its minute.
    for _ in range(door_budget.MAX_DOOR_FAILS):
        last = await _door(client, row, "не-той-пароль")
    assert last.status_code == 429, last.text
    standing = await _card(client, auth_cookie(keeper_b), row)
    assert standing["kind"] == "ready"
    assert standing["locks"] and standing["locks"][0]["cause"] == "fails"
    assert standing["lift"]["can"] is True

    # A keeper helps: the lift, and her right password goes through.
    lifted = await client.post(
        f"/api/v1/admin/worker/{row.id}/lift-locks", headers=auth_cookie(keeper_b)
    )
    assert lifted.status_code == 200, lifted.text
    assert lifted.json()["data"]["sign_in"]["locks"] == []
    inside = await _door(client, row, NEW_PASSWORD)
    assert inside.status_code == 200, inside.text
    assert inside.json()["poll_token"]
