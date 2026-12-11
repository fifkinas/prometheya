"""The card's sign-in standing against the real door («СК-52», plan P-187.2).

Every kind and road is built in the columns and Redis keys the door reads, and
the management door itself is asked with the right and with a wrong password.
The card may never say «Може входити.» for an account the door refuses, nor
refuse one the door lets through. A live lock is a line of its own and leaves
the kind alone. Both readers are walked: the keeper, who makes the step, and a
reader who is not one, who is told whose step it is.

Nothing reaches Telegram: the conftest stub. People are fictional.
"""

import uuid
from datetime import timedelta

import pytest
import pytest_asyncio

from core import door_budget
from core.redis_client import redis_client
from core.timeutils import now_kyiv
from database.models import Worker, WorkerSession
from services import sign_in_standing as sis
from services import telegram_binding
from services.auth_service import FIRST_WINDOW_CODE_FAILS_PREFIX, FIRST_WINDOW_CODE_PREFIX
from tests.conftest import FIXTURE_PASSWORD

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

LOGIN = "/api/v1/foreman/request-auth"
HOME = "198.51.100.52"


@pytest_asyncio.fixture(autouse=True)
async def clean_door():
    """Redis is not rolled back between tests."""
    await redis_client.connection_pool.disconnect()
    for pattern in (
        "rl:auth_request:*",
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


def _chat() -> str:
    return str(3_100_000_000 + uuid.uuid4().int % 1_000_000_000)


async def _keeper(make_worker) -> Worker:
    return await make_worker("shift_lead", tg_chat_id=_chat())


async def _not_a_keeper(make_worker) -> Worker:
    """Rank 5 with «Система» taken away personally: sees the card, cannot make the step."""
    return await make_worker(
        "shift_lead", tg_chat_id=_chat(), revoked_permissions=["manage_system"]
    )


async def _person(make_worker, road: str) -> Worker:
    """An «hr» account standing in the state the row names."""
    later = now_kyiv() + timedelta(hours=1)
    shapes: dict[str, dict] = {
        "ready": {},
        "needs_telegram": {"tg_chat_id": None},
        "needs_telegram_old_chat": {"tg_chat_id": None},
        "hall_own": {"password_hash": None, "first_password_open_until": None},
        "hall_keeper": {
            "password_hash": None,
            "first_password_open_until": None,
            "tg_chat_id": None,
        },
        "window_shut": {
            "password_hash": None,
            "first_password_open_until": None,
            "entry_without_qr": True,
        },
        "code_live": {
            "password_hash": None,
            "first_password_open_until": later,
            "entry_without_qr": True,
        },
        "code_dead": {
            "password_hash": None,
            "first_password_open_until": later,
            "entry_without_qr": True,
        },
        "code_dead_by_misses": {
            "password_hash": None,
            "first_password_open_until": later,
            "entry_without_qr": True,
        },
        "archived": {"archived_at": now_kyiv() - timedelta(days=1)},
    }
    worker = await make_worker("hr", **shapes[road])
    if road == "needs_telegram_old_chat":
        # A new password took the chat off the card; it keeps its say a week («СК-53»).
        await telegram_binding.remember_previous_chat(worker.id, str(_chat()))
    if road == "code_live":
        await redis_client.set(f"{FIRST_WINDOW_CODE_PREFIX}{worker.id}", "x", ex=3600)
        await redis_client.set(f"{FIRST_WINDOW_CODE_FAILS_PREFIX}{worker.id}", 2, ex=3600)
    if road == "code_dead_by_misses":
        await redis_client.set(f"{FIRST_WINDOW_CODE_FAILS_PREFIX}{worker.id}", 5, ex=3600)
    return worker


async def _door(client, worker: Worker, password: str):
    return await client.post(
        LOGIN,
        json={"foreman_code": worker.unique_code, "pin_code": password},
        headers={"X-Forwarded-For": HOME},
    )


# road -> (kind, road, first line); a {t} is the window's minute.
TABLE = {
    "ready": ("ready", None, sis.READY),
    "needs_telegram": ("needs_telegram", None, sis.NEEDS_TELEGRAM),
    "needs_telegram_old_chat": ("needs_telegram", None, sis.NEEDS_TELEGRAM),
    "hall_own": ("no_password", "hall_own", sis.NO_PASSWORD),
    "hall_keeper": ("no_password", "hall_keeper", sis.NO_PASSWORD),
    "window_shut": ("no_password", "window_shut", sis.WINDOW_SHUT),
    "code_live": ("no_password", "code_live", sis.CODE_LIVE),
    "code_dead": ("no_password", "code_dead", sis.CODE_DEAD),
    "code_dead_by_misses": ("no_password", "code_dead", sis.CODE_DEAD_BY_MISSES),
    "archived": ("archived", None, sis.ARCHIVED),
}


@pytest.mark.parametrize("row", list(TABLE))
@pytest.mark.parametrize("right", [True, False], ids=["right", "wrong"])
async def test_the_card_agrees_with_the_door(client, db, make_worker, row, right):
    person = await _person(make_worker, row)
    keeper = await _keeper(make_worker)
    card = await sis.card(db, person, keeper)
    kind, road, line = TABLE[row]
    assert card is not None
    assert (card["kind"], card["road"]) == (kind, road)
    if row == "code_live":
        assert card["line"] == line.format(t=sis._clock(person.first_password_open_until))
    else:
        assert card["line"] == line

    answer = await _door(client, person, FIXTURE_PASSWORD if right else "навмання-не-той")
    let_through = answer.status_code == 200 and answer.json().get("status") == "pending"
    assert let_through == (card["kind"] == "ready" and right), answer.text
    if card["line"] == sis.READY:
        assert right or not let_through
    # «СК-53»: the card's «Telegram ще не підключено» is the door's bind link,
    # and only for the right password; a wrong one is the one refusal.
    binding = answer.status_code == 200 and answer.json().get("status") == "bind_telegram"
    assert binding == (card["kind"] == "needs_telegram" and right), answer.text
    assert card["old_chat_holds_say"] == (row == "needs_telegram_old_chat")


async def test_a_live_lock_is_a_line_and_leaves_the_kind(client, db, make_worker):
    person = await _person(make_worker, "ready")
    keeper = await _keeper(make_worker)
    for _ in range(door_budget.MAX_DOOR_FAILS):
        await _door(client, person, "навмання-не-той")

    card = await sis.card(db, person, keeper)
    refused = await _door(client, person, FIXTURE_PASSWORD)

    assert refused.status_code == 429
    assert card["kind"] == "ready" and card["line"] == sis.READY
    until = card["locks"][0]["until"]
    assert card["locks"] == [
        {
            "kind": "site",
            "cause": "fails",
            "until": until,
            "line": sis.LOCK_SITE_FAILS.format(t=until),
        }
    ]
    assert until in refused.json()["detail"]
    assert card["failed_today"] == door_budget.MAX_DOOR_FAILS
    assert card["failed_today_line"] == sis.FAILED_TODAY.format(n=door_budget.MAX_DOOR_FAILS)
    assert card["lift"] == {"can": True, "left_today": 3, "refusal": None}


async def test_a_spent_window_counts_only_at_its_cap(db, make_worker):
    person = await _person(make_worker, "ready")
    keeper = await _keeper(make_worker)
    key = f"rate:{door_budget.account_subject(person.unique_code)}:{HOME}"
    await redis_client.set(key, door_budget.MAX_DOOR_ATTEMPTS - 1, ex=1800)
    assert (await sis.card(db, person, keeper))["locks"] == []

    await redis_client.set(key, door_budget.MAX_DOOR_ATTEMPTS, ex=1800)
    locks = (await sis.card(db, person, keeper))["locks"]
    assert [(lock["kind"], lock["cause"]) for lock in locks] == [("site", "rate")]
    assert locks[0]["line"] == sis.LOCK_SITE_RATE.format(t=locks[0]["until"])


async def test_the_bot_keeps_no_lock_of_its_own(db, make_worker):
    """«СК-53»: the bot takes no password, so a stale `lockout:{id}` is nobody's lock."""
    person = await _person(make_worker, "needs_telegram")
    keeper = await _keeper(make_worker)
    await redis_client.set(f"lockout:{person.id}", "1", ex=900)
    card = await sis.card(db, person, keeper)
    assert card["kind"] == "needs_telegram"
    assert card["locks"] == []
    assert not hasattr(sis, "LOCK_BOT")


async def test_a_qr_account_has_no_standing(db, make_worker):
    worker = await make_worker("worker")
    keeper = await _keeper(make_worker)
    assert await sis.card(db, worker, keeper) is None


# road -> (keeper's step, the other reader's step, whose)
STEPS = {
    "code_live": (sis.STEP_CODE_LIVE, sis.STEP_CODE_LIVE, "person"),
    "code_dead": (sis.STEP_CODE_DEAD, sis.STEP_CODE_DEAD_OTHER, "keeper"),
    "window_shut": (sis.STEP_WINDOW_SHUT, sis.STEP_WINDOW_SHUT_OTHER, "keeper"),
    "hall_own": (sis.STEP_HALL_OWN, sis.STEP_HALL_OWN_OTHER, "person"),
    "hall_keeper": (sis.STEP_HALL_KEEPER, sis.STEP_HALL_KEEPER_OTHER, "keeper"),
}


@pytest.mark.parametrize("road", list(STEPS))
async def test_both_readers_are_told_whose_step_it_is(db, make_worker, road):
    person = await _person(make_worker, road)
    keeper = await _keeper(make_worker)
    other = await _not_a_keeper(make_worker)
    for_keeper, for_other, actor = STEPS[road]

    assert (await sis.card(db, person, keeper))["next_step"] == {
        "actor": actor,
        "text": for_keeper,
    }
    assert (await sis.card(db, person, other))["next_step"] == {"actor": actor, "text": for_other}


async def test_the_person_s_own_step_is_the_site_s_button(db, make_worker):
    person = await _person(make_worker, "needs_telegram")
    keeper = await _keeper(make_worker)
    other = await _not_a_keeper(make_worker)
    step = {"actor": "person", "text": sis.STEP_NEEDS_TELEGRAM}
    assert (await sis.card(db, person, keeper))["next_step"] == step
    assert (await sis.card(db, person, other))["next_step"] == step


async def test_ready_and_archived_have_no_step(db, make_worker):
    keeper = await _keeper(make_worker)
    for road in ("ready", "archived"):
        person = await _person(make_worker, road)
        assert (await sis.card(db, person, keeper))["next_step"] is None


async def test_the_facts_are_finished_rows_in_order(db, make_worker):
    keeper = await _keeper(make_worker)
    dated = await _person(make_worker, "ready")
    dated.password_set_at = now_kyiv() - timedelta(days=3)
    dated.tg_bound_at = now_kyiv() - timedelta(days=2)
    db.add(
        WorkerSession(
            worker_id=dated.id,
            jti=uuid.uuid4().hex,
            device_label="Телефон",
            expires_at=now_kyiv() + timedelta(hours=8),
        )
    )
    await db.flush()
    card = await sis.card(db, dated, keeper)
    assert card["facts"][:2] == [
        sis.FACT_PASSWORD_DATED.format(date=sis._when(dated.password_set_at)),
        sis.FACT_TELEGRAM.format(date=sis._when(dated.tg_bound_at)),
    ]
    assert card["facts"][2].startswith("Останній вхід: ")
    assert card["young_password"] is False and card["reset_warning"] is None

    undated = await _person(make_worker, "ready")
    assert (await sis.card(db, undated, keeper))["facts"] == [sis.FACT_PASSWORD]

    counting = await _person(make_worker, "code_live")
    assert (await sis.card(db, counting, keeper))["facts"] == [sis.FACT_CODE_MISSES.format(n=2)]


async def test_the_reset_warning_names_what_a_reset_destroys(db, make_worker):
    keeper = await _keeper(make_worker)
    young = await _person(make_worker, "ready")
    young.password_set_at = now_kyiv() - timedelta(hours=2)
    await db.flush()
    card = await sis.card(db, young, keeper)
    assert card["young_password"] is True
    assert card["reset_warning"] == sis.RESET_WARNING_YOUNG.format(
        date=sis._when(young.password_set_at)
    )

    one_step = await _person(make_worker, "needs_telegram")
    assert (await sis.card(db, one_step, keeper))[
        "reset_warning"
    ] == sis.RESET_WARNING_NEEDS_TELEGRAM


async def test_the_lift_button_says_why_this_reader_cannot_press(db, make_worker):
    person = await _person(make_worker, "ready")
    keeper = await _keeper(make_worker)
    other = await _not_a_keeper(make_worker)
    await redis_client.set(
        f"lockout:{door_budget.account_subject(person.unique_code)}:{HOME}", "1", ex=900
    )

    assert (await sis.card(db, person, other))["lift"] == {
        "can": False,
        "left_today": 3,
        "refusal": sis.LIFT_RANK_REFUSAL,
    }
    assert (await sis.card(db, keeper, keeper))["lift"]["refusal"] == sis.LIFT_SELF_REFUSAL

    await redis_client.set(door_budget.lifts_key(person.id), 3, ex=86400)
    lift = (await sis.card(db, person, keeper))["lift"]
    assert lift["can"] is False and lift["left_today"] == 0
    assert lift["refusal"] == sis.LIFT_CAP_REFUSAL.format(
        t=(await sis.card(db, person, keeper))["locks"][0]["until"]
    )


async def test_the_payload_carries_sign_in(client, make_worker, auth_cookie):
    director = await make_worker("super_admin", tg_chat_id=_chat())
    person = await _person(make_worker, "needs_telegram")
    floor = await make_worker("worker")

    answer = await client.get(
        f"/api/v1/admin/worker/{person.id}/permissions", headers=auth_cookie(director)
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["data"]["sign_in"]["kind"] == "needs_telegram"

    answer = await client.get(
        f"/api/v1/admin/worker/{floor.id}/permissions", headers=auth_cookie(director)
    )
    assert answer.json()["data"]["sign_in"] is None
