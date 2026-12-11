"""«Зняти блокування»: `POST /admin/worker/{id}/lift-locks` («СК-52», plan P-187.2).

The refusals in the brief's order (the right, the rank, yourself, the ladder,
a password account, a live lock, three a day), then the act: both key families
gone, the day counted with an expiry, the «Паролі» line, the person's journal,
the message to the bound chat and the announcement.

Nothing reaches Telegram: a recorder over `telegram_service.send_message`.
People are fictional.
"""

import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from core import door_budget
from core.redis_client import redis_client
from database.models import AdminActionLog, Worker, WorkerJournalEntry
from services import power_watch, sign_in_standing, telegram_service

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

HOME = "198.51.100.53"
LOGIN = "/api/v1/foreman/request-auth"


@pytest_asyncio.fixture(autouse=True)
async def clean_door():
    await redis_client.connection_pool.disconnect()
    for pattern in (
        "rl:auth_request:*",
        "rl:worker_password*",
        "fails:*",
        "rate:*",
        "lockout:*",
        "lockout_alert:*",
        "lifts:day:*",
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


@pytest.fixture
def announced(monkeypatch):
    acts: list[str] = []

    async def record(db, actor, act):
        acts.append(act)

    monkeypatch.setattr(power_watch, "announce", record)
    return acts


def _chat() -> str:
    return str(3_200_000_000 + uuid.uuid4().int % 1_000_000_000)


def _url(worker: Worker) -> str:
    return f"/api/v1/admin/worker/{worker.id}/lift-locks"


async def _locked(client, make_worker, role: str = "hr") -> Worker:
    """An account the door shut after three wrong passwords.

    The bot's own pair (`lockout:{id}`, `fails:{id}`) went with its password
    dialog («СК-53»), so the site's door is the only lock left to lift.
    """
    person = await make_worker(role, tg_chat_id=_chat())
    for _ in range(door_budget.MAX_DOOR_FAILS):
        await client.post(
            LOGIN,
            json={"foreman_code": person.unique_code, "pin_code": "навмання-не-той"},
            headers={"X-Forwarded-For": HOME},
        )
    return person


def _site_lock(person: Worker) -> str:
    """The site's lockout of this account from the home address, as the door writes it."""
    return f"lockout:{door_budget.account_subject(person.unique_code)}:{HOME}"


async def _keys(person: Worker) -> list[str]:
    found: list[str] = []
    for subject in (person.id, door_budget.account_subject(person.unique_code)):
        for kind in ("lockout", "fails", "rate"):
            found += [k async for k in redis_client.scan_iter(match=f"{kind}:{subject}:*")]
    return found


async def test_a_keeper_lifts_every_lock(client, db, make_worker, auth_cookie, outbox, announced):
    keeper = await make_worker("shift_lead", tg_chat_id=_chat())
    person = await _locked(client, make_worker)
    assert await _keys(person)

    answer = await client.post(_url(person), headers=auth_cookie(keeper))

    assert answer.status_code == 200, answer.text
    sign_in = answer.json()["data"]["sign_in"]
    assert sign_in["locks"] == [] and sign_in["kind"] == "ready"
    assert sign_in["lift"]["left_today"] == 2
    assert await _keys(person) == []
    assert await redis_client.get(door_budget.lifts_key(person.id)) == "1"
    assert 0 < await redis_client.ttl(door_budget.lifts_key(person.id)) <= 86400

    journal = (
        (
            await db.execute(
                select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == person.id)
            )
        )
        .scalars()
        .all()
    )
    assert sign_in_standing.JOURNAL_LIFT in journal
    act = f"зняв блокування входу «{person.full_name}» (№{person.unique_code})"
    logged = (
        await db.execute(
            select(AdminActionLog).where(
                AdminActionLog.action_type == "Паролі",
                AdminActionLog.admin_name == keeper.full_name,
            )
        )
    ).scalar_one()
    assert logged.description == act[0].upper() + act[1:]
    # The door's own lock warning went first; the lift's message is the last.
    assert outbox.sent[-1] == (
        person.tg_chat_id,
        sign_in_standing.LIFT_MESSAGE.format(keeper=keeper.full_name),
    )
    assert announced == [act]

    door = await client.post(
        LOGIN,
        json={"foreman_code": person.unique_code, "pin_code": "fixture-password"},
        headers={"X-Forwarded-For": HOME},
    )
    assert door.status_code == 200, door.text


async def test_a_failed_message_never_fails_the_lift(
    client, make_worker, auth_cookie, monkeypatch, announced
):
    keeper = await make_worker("shift_lead", tg_chat_id=_chat())
    person = await _locked(client, make_worker)

    async def broken(*args, **kwargs):
        raise RuntimeError("Telegram is down")

    monkeypatch.setattr(telegram_service, "send_message", broken)
    answer = await client.post(_url(person), headers=auth_cookie(keeper))
    assert answer.status_code == 200, answer.text
    assert await _keys(person) == []


async def test_without_the_right_the_route_refuses(client, make_worker, auth_cookie):
    reader = await make_worker(
        "shift_lead", tg_chat_id=_chat(), revoked_permissions=["manage_system"]
    )
    person = await _locked(client, make_worker)
    answer = await client.post(_url(person), headers=auth_cookie(reader))
    assert answer.status_code == 403
    assert await _keys(person)


async def test_below_rank_five_is_refused_with_the_sentence(client, make_worker, auth_cookie):
    hr = await make_worker("hr", tg_chat_id=_chat(), granted_permissions=["manage_system"])
    person = await _locked(client, make_worker, role="senior")
    answer = await client.post(_url(person), headers=auth_cookie(hr))
    assert answer.status_code == 403
    assert answer.json()["detail"] == sign_in_standing.LIFT_RANK_REFUSAL
    assert await _keys(person)


async def test_never_your_own_lock(client, make_worker, auth_cookie):
    keeper = await make_worker("shift_lead", tg_chat_id=_chat())
    await redis_client.set(_site_lock(keeper), "1", ex=900)
    answer = await client.post(_url(keeper), headers=auth_cookie(keeper))
    assert answer.status_code == 400
    assert answer.json()["detail"] == sign_in_standing.LIFT_SELF_REFUSAL


async def test_the_ladder_holds(client, make_worker, auth_cookie):
    keeper = await make_worker("shift_lead", tg_chat_id=_chat())
    peer = await _locked(client, make_worker, role="shift_lead")
    answer = await client.post(_url(peer), headers=auth_cookie(keeper))
    assert answer.status_code == 403
    assert await _keys(peer)


async def test_a_qr_account_has_nothing_to_lift(client, make_worker, auth_cookie):
    keeper = await make_worker("shift_lead", tg_chat_id=_chat())
    floor = await make_worker("worker")
    answer = await client.post(_url(floor), headers=auth_cookie(keeper))
    assert answer.status_code == 409


async def test_no_lock_is_refused_and_not_counted(client, make_worker, auth_cookie):
    keeper = await make_worker("shift_lead", tg_chat_id=_chat())
    person = await make_worker("hr", tg_chat_id=_chat())
    answer = await client.post(_url(person), headers=auth_cookie(keeper))
    assert answer.status_code == 409
    assert answer.json()["detail"] == sign_in_standing.NOTHING_TO_LIFT
    assert await redis_client.get(door_budget.lifts_key(person.id)) is None


async def test_the_fourth_lift_of_a_day_is_refused(
    client, make_worker, auth_cookie, outbox, announced
):
    keeper = await make_worker("shift_lead", tg_chat_id=_chat())
    person = await make_worker("hr", tg_chat_id=_chat())
    for _ in range(door_budget.MAX_LIFTS_PER_DAY):
        await redis_client.set(_site_lock(person), "1", ex=900)
        answer = await client.post(_url(person), headers=auth_cookie(keeper))
        assert answer.status_code == 200, answer.text
    assert answer.json()["data"]["sign_in"]["lift"]["left_today"] == 0

    await redis_client.set(_site_lock(person), "1", ex=900)
    until = await door_budget.lock_clock(_site_lock(person), 900)
    fourth = await client.post(_url(person), headers=auth_cookie(keeper))

    assert fourth.status_code == 409
    assert fourth.json()["detail"] == sign_in_standing.LIFT_CAP_REFUSAL.format(t=until)
    assert await redis_client.exists(_site_lock(person))
    assert await redis_client.get(door_budget.lifts_key(person.id)) == "3"
