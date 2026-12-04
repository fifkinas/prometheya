"""«Вхід без QR-коду»: one switch on the person's card («СК-48», «СК-49», plan P-179).

On a password post the switch lets the keeper's button open the partner's road
for a plant account — the hour and six digits read over the phone (A1). On a
floor post it is the person's own permit for the read-only door from home while
the plant's switch is off (A2). With the switch off every answer is today's,
and nothing here mints a worker session without a table's code (D4).

Nothing reaches Telegram: the conftest stub, or a recorder over the same
`send_message`. People are fictional.
"""

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select, text, update
from starlette.requests import Request

from core import home_session as hs
from core.passwords import hash_secret, verify_secret
from core.permissions import Permission
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.timeutils import now_kyiv
from database.models import AdminActionLog, HomeSession, Worker, WorkerJournalEntry
from services import entry_without_qr, power_watch, telegram_service
from services.admin_rights import apply_post_rights
from services.auth_service import (
    FIRST_WINDOW_CODE_PREFIX,
    FIRST_WINDOW_CODE_REFUSAL,
    PROMOTED_NEEDS_A_KEEPER,
    RESET_NEEDS_A_KEEPER,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

IDENTIFY = "/api/v1/auth/identify"
SET_FIRST = "/api/v1/auth/set-first-password"
HOME_CHECK = "/api/v1/home/check"
HOME_SWITCH = "/api/v1/admin/home-login"
NEW_PASSWORD = "без-заводу-2026"
HOME_PASSWORD = "сонячний-ранок-42"
HOME_HASH = hash_secret(HOME_PASSWORD)
SHUT_WINDOW = "Час на встановлення пароля минув"


def _phone() -> str:
    return f"+38063{uuid.uuid4().int % 10_000_000:07d}"


def _chat() -> str:
    return str(3_000_000_000 + uuid.uuid4().int % 1_000_000_000)


def _switch_url(worker: Worker) -> str:
    return f"/api/v1/admin/worker/{worker.id}/entry-without-qr"


def _reopen_url(worker: Worker) -> str:
    return f"/api/v1/admin/worker/{worker.id}/reopen-first-password"


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "query_string": b"",
            "headers": [(b"user-agent", b"Mozilla/5.0 (Linux; Android 14) Chrome/124.0")],
            "client": ("203.0.113.9", 4321),
        }
    )


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis():
    # Redis is shared across the run and every request here comes from one
    # address: the buckets this file spends would otherwise answer 429 to a
    # test that has nothing to do with them.
    await redis_client.connection_pool.disconnect()
    for pattern in (
        "rl:worker_password*",
        "rl:auth_identify*",
        "rl:set_first_password*",
        "rl:home*",
        "home:*",
    ):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


@pytest.fixture
def outbox(monkeypatch):
    """Every Telegram message sent, by chat."""
    box = SimpleNamespace(sent=[])

    async def record(chat_id, text_, *args, **kwargs):
        box.sent.append((str(chat_id), text_))
        return True

    monkeypatch.setattr(telegram_service, "send_message", record)
    return box


@pytest.fixture
def announced(monkeypatch):
    """What `power_watch.announce` was asked to say, after each commit."""
    acts: list[str] = []

    async def record(db, actor, act):
        acts.append(act)

    monkeypatch.setattr(power_watch, "announce", record)
    return acts


async def _plant_switch(db, on: bool) -> None:
    await db.execute(
        text(
            "INSERT INTO auth_settings (id, home_login_enabled) VALUES (1, :on) "
            "ON CONFLICT (id) DO UPDATE SET home_login_enabled = :on"
        ),
        {"on": on},
    )
    await db.flush()


async def _reload(db, worker_id: int) -> Worker:
    return (
        await db.execute(
            select(Worker).where(Worker.id == worker_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _keeper(make_worker, role: str = "shift_lead", **kwargs) -> Worker:
    return await make_worker(role, tg_chat_id=kwargs.pop("tg_chat_id", _chat()), **kwargs)


async def _switch(client, auth_cookie, keeper: Worker, worker: Worker, enabled: bool = True):
    return await client.put(
        _switch_url(worker), json={"enabled": enabled}, headers=auth_cookie(keeper)
    )


async def _office_person(make_worker, **kwargs) -> Worker:
    """A plant account on a password post with no password yet and no stamp."""
    kwargs.setdefault("phone", _phone())
    kwargs.setdefault("password_hash", None)
    kwargs.setdefault("first_password_open_until", None)
    kwargs.setdefault("tg_chat_id", None)
    return await make_worker("senior", **kwargs)


async def _armed(make_worker, db, role: str = "worker", **kwargs) -> Worker:
    """Somebody with the home password set from his bound chat a minute ago."""
    chat = _chat()
    worker = await make_worker(
        role,
        phone=_phone(),
        tg_chat_id=chat,
        home_password_hash=HOME_HASH,
        home_password_set_at=now_kyiv() - timedelta(minutes=1),
        home_password_chat_id=chat,
        **kwargs,
    )
    await db.flush()
    return worker


async def _home_cookie(db, worker: Worker) -> dict:
    opened = await hs.open_home_session(db, worker, _request())
    await db.flush()
    return {"Cookie": f"home_code={opened.token}"}


async def _identify(client, phone: str):
    resp = await client.post(IDENTIFY, json={"contact": phone})
    assert resp.status_code == 200, resp.text
    return resp


async def _set_first(client, ticket: str, code: str, password: str = NEW_PASSWORD):
    return await client.post(SET_FIRST, json={"ticket": ticket, "password": password, "code": code})


# ---------------------------------------------------------------------------
# The switch off: every answer is today's
# ---------------------------------------------------------------------------


async def test_without_the_switch_an_open_stamp_does_not_promote_a_plant_account(
    client, db, make_worker
):
    # A keeper's fifteen minutes on a plant account with no password: away from
    # a screen the answer is a stranger's, field for field, as before «СК-48».
    person = await _office_person(
        make_worker, first_password_open_until=now_kyiv() + timedelta(minutes=15)
    )

    seen = await _identify(client, person.phone)
    stranger = await _identify(client, _phone())

    assert seen.json() == stranger.json()
    assert seen.json()["outcome"] == "telegram"
    assert seen.json()["login_ticket"] is None


async def test_without_the_switch_the_button_still_opens_the_tablet_and_mints_no_code(
    client, db, make_worker, auth_cookie
):
    person = await _office_person(make_worker)
    keeper = await _keeper(make_worker)

    opened = await client.post(_reopen_url(person), headers=auth_cookie(keeper))

    assert opened.status_code == 200, opened.text
    data = opened.json()["data"]
    assert data["tablet"] is True
    assert set(data) == {"open_until", "tablet"}
    assert await redis_client.get(f"{FIRST_WINDOW_CODE_PREFIX}{person.id}") is None


async def test_without_the_switch_set_first_password_refuses_a_plant_account_as_before(
    client, db, make_worker
):
    # A ticket minted while the account had a password, then the password gone
    # and a keeper's stamp on the row: the bundle refusal answers, as today.
    person = await make_worker("senior", phone=_phone(), tg_chat_id=None)
    ticket = (await _identify(client, person.phone)).json()["login_ticket"]
    assert ticket
    await db.execute(
        update(Worker)
        .where(Worker.id == person.id)
        .values(password_hash=None, first_password_open_until=now_kyiv() + timedelta(minutes=15))
    )
    await db.flush()

    refused = await _set_first(client, ticket, "123456")

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == PROMOTED_NEEDS_A_KEEPER
    assert (await _reload(db, person.id)).password_hash is None


async def test_without_any_switch_the_home_door_is_shut_by_the_plant_switch(
    client, db, make_worker
):
    await _plant_switch(db, False)
    worker = await _armed(make_worker, db)
    headers = await _home_cookie(db, worker)

    assert hs.home_door_open(worker, await hs.read_auth_settings(db)) == "switch_off"
    assert (await client.get(HOME_CHECK, headers=headers)).status_code == 401
    seen = await _identify(client, worker.phone)
    assert seen.json()["home_login"] is False


# ---------------------------------------------------------------------------
# A switched plant account: the keeper's button opens the partner's road
# ---------------------------------------------------------------------------


async def test_a_switched_plant_account_sets_its_first_password_by_the_keepers_code(
    client, db, make_worker, auth_cookie, outbox, announced
):
    old_chat = _chat()
    person = await _office_person(make_worker, tg_chat_id=old_chat, full_name="Кадровик Галина")
    keeper = await _keeper(make_worker)
    assert (await _switch(client, auth_cookie, keeper, person)).status_code == 200

    opened = await client.post(_reopen_url(person), headers=auth_cookie(keeper))
    assert opened.status_code == 200, opened.text
    data = opened.json()["data"]
    assert data["tablet"] is False
    code = data["code"]
    assert len(code) == 6 and code.isdigit()

    seen = await _identify(client, person.phone)
    assert seen.json()["outcome"] == "promoted"
    ticket = seen.json()["login_ticket"]
    assert ticket

    done = await _set_first(client, ticket, code)

    assert done.status_code == 200, done.text
    row = await _reload(db, person.id)
    assert verify_secret(NEW_PASSWORD, row.password_hash)
    assert row.tg_chat_id is None, "a chat bound before the password is no second factor"
    assert row.first_password_open_until is None
    assert any(chat == old_chat for chat, _ in outbox.sent)
    assert any(
        chat == keeper.tg_chat_id and "Встановлено перший пароль" in body
        for chat, body in outbox.sent
    ), "every MANAGE_SYSTEM holder hears of the new password"
    line = (
        f"Відкрив вікно для пароля без заводу для 'Кадровик Галина' (№{person.unique_code}) "
        "на 1 год"
    )
    logged = (await db.execute(select(AdminActionLog.description))).scalars().all()
    assert line in logged
    own = (
        (
            await db.execute(
                select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == person.id)
            )
        )
        .scalars()
        .all()
    )
    assert line in own
    assert any("вікно для пароля без заводу" in act for act in announced)


async def test_no_code_or_a_wrong_code_sets_nothing(client, db, make_worker, auth_cookie):
    person = await _office_person(make_worker)
    keeper = await _keeper(make_worker)
    await _switch(client, auth_cookie, keeper, person)
    code = (await client.post(_reopen_url(person), headers=auth_cookie(keeper))).json()["data"][
        "code"
    ]
    ticket = (await _identify(client, person.phone)).json()["login_ticket"]
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"

    for given in ("", wrong):
        refused = await _set_first(client, ticket, given)
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"] == FIRST_WINDOW_CODE_REFUSAL

    assert (await _reload(db, person.id)).password_hash is None


async def test_a_code_from_before_a_reset_sets_nothing(client, db, make_worker, auth_cookie):
    # A chat makes the reset possible on an account with no password yet.
    person = await _office_person(make_worker, tg_chat_id=_chat())
    keeper = await _keeper(make_worker)
    await _switch(client, auth_cookie, keeper, person)
    old_code = (await client.post(_reopen_url(person), headers=auth_cookie(keeper))).json()["data"][
        "code"
    ]
    old_ticket = (await _identify(client, person.phone)).json()["login_ticket"]
    assert old_ticket

    reset = await client.post(
        f"/api/v1/admin/worker/{person.id}/reset-password", headers=auth_cookie(keeper)
    )
    assert reset.status_code == 200, reset.text

    shut = await _set_first(client, old_ticket, old_code)
    assert shut.status_code == 403, shut.text
    assert shut.json()["detail"].startswith(SHUT_WINDOW)

    new_code = (await client.post(_reopen_url(person), headers=auth_cookie(keeper))).json()["data"][
        "code"
    ]
    ticket = (await _identify(client, person.phone)).json()["login_ticket"]
    if new_code != old_code:
        stale = await _set_first(client, ticket, old_code)
        assert stale.status_code == 403, stale.text
        assert stale.json()["detail"] == FIRST_WINDOW_CODE_REFUSAL
    assert (await _reload(db, person.id)).password_hash is None


async def test_a_ticket_from_before_a_reset_without_the_button_sets_nothing(
    client, db, make_worker, auth_cookie
):
    # The 09.10.2026 finding, on a switched account: a ticket minted while the
    # account still had its password outlives the reset, and without the
    # keeper's button after it there is neither an hour nor a code.
    person = await make_worker("senior", phone=_phone(), tg_chat_id=_chat())
    keeper = await _keeper(make_worker)
    await _switch(client, auth_cookie, keeper, person)
    seen = await _identify(client, person.phone)
    assert seen.json()["outcome"] == "management"
    ticket = seen.json()["login_ticket"]

    reset = await client.post(
        f"/api/v1/admin/worker/{person.id}/reset-password", headers=auth_cookie(keeper)
    )
    assert reset.status_code == 200, reset.text

    refused = await _set_first(client, ticket, "000000")

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"].startswith(SHUT_WINDOW)
    row = await _reload(db, person.id)
    assert row.password_hash is None
    assert row.first_password_open_until is None


async def test_the_four_events_alone_open_nothing_on_a_switched_plant_account(
    client, db, make_worker, auth_cookie
):
    await refresh_roles(db)
    keeper = await _keeper(make_worker, role="super_admin")

    # Switching on stamps nothing: a card born onto a password post and then
    # switched still has no hour (the registration event).
    born = await _office_person(make_worker)
    await _switch(client, auth_cookie, keeper, born)
    assert (await _reload(db, born.id)).first_password_open_until is None

    # A bundle change onto a password post.
    welder = await make_worker("worker", phone=_phone())
    await _switch(client, auth_cookie, keeper, welder)
    moved = await client.put(
        f"/api/v1/admin/worker/{welder.id}/role",
        json={"system_role": "senior"},
        headers=auth_cookie(keeper),
    )
    assert moved.status_code == 200, moved.text
    assert (await _reload(db, welder.id)).first_password_open_until is None

    # A post change onto a password post.
    solderer = await make_worker("worker", phone=_phone(), specialization="solderer")
    await _switch(client, auth_cookie, keeper, solderer)
    solderer = await _reload(db, solderer.id)
    await apply_post_rights(
        db,
        solderer,
        new_spec="senior_welder",
        old_spec_label="Паяльник",
        new_spec_label="Старший зварник",
        actor=keeper,
    )
    await db.flush()
    assert (await _reload(db, solderer.id)).first_password_open_until is None

    # A reset.
    senior = await make_worker("senior", phone=_phone())
    await _switch(client, auth_cookie, keeper, senior)
    reset = await client.post(
        f"/api/v1/admin/worker/{senior.id}/reset-password", headers=auth_cookie(keeper)
    )
    assert reset.status_code == 200, reset.text
    assert (await _reload(db, senior.id)).first_password_open_until is None

    for person in (born, welder, solderer, senior):
        seen = await _identify(client, person.phone)
        assert seen.json()["outcome"] == "telegram", person.unique_code
        assert seen.json()["login_ticket"] is None


async def test_a_switched_account_takes_no_passwordless_scan_from_its_hour(
    client, db, make_worker, auth_cookie
):
    # The hour on a switched plant account is the partner's, guarded by the
    # keeper's code: the table's screen must not read it as fifteen minutes of
    # a passwordless scan, or a live code and the number would set the
    # password without the six digits.
    from services.auth_service import keeper_window_open, screen_opens_for

    person = await _office_person(make_worker)
    keeper = await _keeper(make_worker)
    await _switch(client, auth_cookie, keeper, person)
    await client.post(_reopen_url(person), headers=auth_cookie(keeper))
    row = await _reload(db, person.id)

    assert row.first_password_open_until is not None
    assert keeper_window_open(row) is False
    assert screen_opens_for(row) is False


async def test_switching_off_inside_an_open_hour_shuts_the_road_and_kills_the_code(
    client, db, make_worker, auth_cookie
):
    person = await _office_person(make_worker)
    keeper = await _keeper(make_worker)
    await _switch(client, auth_cookie, keeper, person)
    code = (await client.post(_reopen_url(person), headers=auth_cookie(keeper))).json()["data"][
        "code"
    ]
    ticket = (await _identify(client, person.phone)).json()["login_ticket"]
    assert ticket

    off = await _switch(client, auth_cookie, keeper, person, enabled=False)

    assert off.status_code == 200, off.text
    assert off.json()["data"]["enabled"] is False
    assert await redis_client.get(f"{FIRST_WINDOW_CODE_PREFIX}{person.id}") is None
    assert (await _reload(db, person.id)).first_password_open_until is None
    refused = await _set_first(client, ticket, code)
    assert refused.status_code == 403, refused.text
    assert (await _reload(db, person.id)).password_hash is None
    assert (await _identify(client, person.phone)).json()["outcome"] == "telegram"


async def test_the_switch_is_asked_at_use_not_at_the_button(client, db, make_worker, auth_cookie):
    # The column cleared behind the route's back with the hour still standing:
    # the bundle test reads the switch at the moment of the write.
    person = await _office_person(make_worker)
    keeper = await _keeper(make_worker)
    await _switch(client, auth_cookie, keeper, person)
    code = (await client.post(_reopen_url(person), headers=auth_cookie(keeper))).json()["data"][
        "code"
    ]
    ticket = (await _identify(client, person.phone)).json()["login_ticket"]
    await db.execute(update(Worker).where(Worker.id == person.id).values(entry_without_qr=False))
    await db.flush()

    refused = await _set_first(client, ticket, code)

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] in (PROMOTED_NEEDS_A_KEEPER, RESET_NEEDS_A_KEEPER)
    assert (await _reload(db, person.id)).password_hash is None


# ---------------------------------------------------------------------------
# The gate of «Очистити прив'язку Telegram»
# ---------------------------------------------------------------------------


async def test_the_switch_is_refused_below_rank_five(client, db, make_worker, auth_cookie):
    target = await make_worker("worker")
    hr = await _keeper(make_worker, role="hr")
    hr_with_the_key = await _keeper(
        make_worker, role="hr", granted_permissions=[Permission.MANAGE_SYSTEM.value]
    )

    plain = await _switch(client, auth_cookie, hr, target)
    keyed = await _switch(client, auth_cookie, hr_with_the_key, target)

    assert plain.status_code == 403, plain.text
    assert keyed.status_code == 403, keyed.text
    assert keyed.json()["detail"] == entry_without_qr.RANK_REFUSAL
    assert (await _reload(db, target.id)).entry_without_qr is False


async def test_the_switch_is_refused_on_a_peer_a_superior_and_oneself(
    client, db, make_worker, auth_cookie
):
    lead = await _keeper(make_worker)
    peer = await _keeper(make_worker)
    director = await _keeper(make_worker, role="super_admin")

    on_peer = await _switch(client, auth_cookie, lead, peer)
    on_superior = await _switch(client, auth_cookie, lead, director)
    on_self = await _switch(client, auth_cookie, lead, lead)

    assert on_peer.status_code == 403, on_peer.text
    assert on_superior.status_code == 403, on_superior.text
    assert on_self.status_code == 400, on_self.text
    assert on_self.json()["detail"] == entry_without_qr.SELF_REFUSAL
    for person in (lead, peer, director):
        assert (await _reload(db, person.id)).entry_without_qr is False


async def test_the_switch_is_refused_on_an_archived_person(client, db, make_worker, auth_cookie):
    lead = await _keeper(make_worker)
    gone = await make_worker("worker", archived_at=now_kyiv())

    refused = await _switch(client, auth_cookie, lead, gone)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == entry_without_qr.ARCHIVED_REFUSAL
    assert (await _reload(db, gone.id)).entry_without_qr is False


async def test_every_change_is_journalled_and_announced(
    client, db, make_worker, auth_cookie, announced
):
    lead = await _keeper(make_worker)
    person = await make_worker("worker", full_name="Зварник Остап")

    on = await _switch(client, auth_cookie, lead, person)
    again = await _switch(client, auth_cookie, lead, person)
    off = await _switch(client, auth_cookie, lead, person, enabled=False)

    assert on.status_code == 200 and again.status_code == 200 and off.status_code == 200
    number = person.unique_code
    expected = [
        f"Увімкнув вхід без QR-коду для 'Зварник Остап' (№{number})",
        f"Вимкнув вхід без QR-коду для 'Зварник Остап' (№{number})",
    ]
    logged = (
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Доступ")
                .where(AdminActionLog.description.contains(number))
                .order_by(AdminActionLog.id)
            )
        )
        .scalars()
        .all()
    )
    assert logged == expected, "the same state twice writes nothing"
    own = (
        (
            await db.execute(
                select(WorkerJournalEntry.details)
                .where(WorkerJournalEntry.worker_id == person.id)
                .order_by(WorkerJournalEntry.id)
            )
        )
        .scalars()
        .all()
    )
    assert own == expected
    assert announced == [
        f"увімкнув вхід без QR-коду для «Зварник Остап» (№{number})",
        f"вимкнув вхід без QR-коду для «Зварник Остап» (№{number})",
    ]


# ---------------------------------------------------------------------------
# The door from home: the person's own permit
# ---------------------------------------------------------------------------


async def test_a_floor_persons_switch_opens_the_home_door_for_him_alone(
    client, db, make_worker, auth_cookie
):
    await _plant_switch(db, False)
    lead = await _keeper(make_worker)
    permitted = await _armed(make_worker, db)
    neighbour = await _armed(make_worker, db)
    assert (await _switch(client, auth_cookie, lead, permitted)).status_code == 200
    settings = await hs.read_auth_settings(db)
    permitted = await _reload(db, permitted.id)

    assert hs.home_door_open(permitted, settings) is None
    assert hs.home_door_open(neighbour, settings) == "switch_off"
    assert (
        await client.get(HOME_CHECK, headers=await _home_cookie(db, permitted))
    ).status_code == 200
    assert (
        await client.get(HOME_CHECK, headers=await _home_cookie(db, neighbour))
    ).status_code == 401


async def test_an_archived_switched_person_is_shut_out(db, make_worker):
    await _plant_switch(db, False)
    gone = await _armed(make_worker, db, entry_without_qr=True, archived_at=now_kyiv())

    assert hs.home_door_open(gone, await hs.read_auth_settings(db)) == "archived"


async def test_a_switched_password_post_reads_the_management_sentence(db, make_worker):
    await _plant_switch(db, False)
    manager = await _armed(make_worker, db, role="senior", entry_without_qr=True)

    assert hs.home_door_open(manager, await hs.read_auth_settings(db)) == "management"


async def test_switching_off_ends_the_persons_home_sessions_while_the_plant_is_off(
    client, db, make_worker, auth_cookie
):
    await _plant_switch(db, False)
    lead = await _keeper(make_worker)
    person = await _armed(make_worker, db)
    await _switch(client, auth_cookie, lead, person)
    person = await _reload(db, person.id)
    headers = await _home_cookie(db, person)
    assert (await client.get(HOME_CHECK, headers=headers)).status_code == 200

    off = await _switch(client, auth_cookie, lead, person, enabled=False)

    assert off.status_code == 200, off.text
    rows = (
        (
            await db.execute(
                select(HomeSession)
                .where(HomeSession.worker_id == person.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    assert rows and all(row.revoked_at is not None for row in rows)
    assert {row.revoked_reason for row in rows} == {entry_without_qr.REASON_SWITCHED_OFF}
    assert (await client.get(HOME_CHECK, headers=headers)).status_code == 401


async def test_identify_says_the_same_home_login_for_a_switched_and_an_unswitched_contact(
    client, db, make_worker, auth_cookie
):
    await _plant_switch(db, False)
    lead = await _keeper(make_worker)
    permitted = await _armed(make_worker, db)
    other = await make_worker("worker", phone=_phone())
    office = await make_worker("senior", phone=_phone())

    # A switched password post is no permit for the home door.
    await _switch(client, auth_cookie, lead, office)
    assert (await _identify(client, other.phone)).json()["home_login"] is False

    await _switch(client, auth_cookie, lead, permitted)
    switched = await _identify(client, permitted.phone)
    unswitched = await _identify(client, other.phone)
    stranger = await _identify(client, _phone())

    assert switched.json()["home_login"] is True
    assert switched.json() == unswitched.json() == stranger.json()


async def test_the_system_card_counts_the_personal_permits(client, db, make_worker, auth_cookie):
    await _plant_switch(db, False)
    lead = await _keeper(make_worker)
    director = await _keeper(make_worker, role="super_admin")
    before = (await client.get(HOME_SWITCH, headers=auth_cookie(director))).json()["data"]
    floor = await make_worker("worker")
    office = await make_worker("senior")
    await _switch(client, auth_cookie, lead, floor)
    await _switch(client, auth_cookie, lead, office)

    after = (await client.get(HOME_SWITCH, headers=auth_cookie(director))).json()["data"]

    assert after["enabled"] is False
    assert after["personal_permits"] == before["personal_permits"] + 1


# ---------------------------------------------------------------------------
# What the «Права» tab is told
# ---------------------------------------------------------------------------


async def test_the_rights_tab_names_the_switch_by_the_bundle(client, db, make_worker, auth_cookie):
    lead = await _keeper(make_worker)
    hr = await _keeper(make_worker, role="hr")
    office = await make_worker("senior")
    floor = await make_worker("worker")

    async def block(viewer, person):
        resp = await client.get(
            f"/api/v1/admin/worker/{person.id}/permissions", headers=auth_cookie(viewer)
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["data"]["entry_without_qr"]

    assert await block(lead, office) == {
        "enabled": False,
        "can_set": True,
        "kind": "password",
        "sentence": entry_without_qr.PASSWORD_SENTENCE,
    }
    assert await block(lead, floor) == {
        "enabled": False,
        "can_set": True,
        "kind": "floor",
        "sentence": entry_without_qr.FLOOR_SENTENCE,
    }
    assert (await block(hr, floor))["can_set"] is False
    assert (await block(lead, lead))["can_set"] is False
