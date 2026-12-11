"""«Вхід без QR-коду»: one switch on the card of a password post («СК-48», plan P-179).

The switch lets the keeper's button open the partner's road for a plant
account — the hour and six digits read over the phone (A1). It exists on
password posts only: «СК-49» was dropped on 04.12.2026, so a floor post's
switch is refused and the home door answers exactly as on dev. With the switch
off every answer is today's, and nothing here mints a worker session without a
table's code (D4).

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
from core.role_registry import password_2fa_roles, refresh_roles, reset_roles
from core.timeutils import as_aware, now_kyiv
from database.models import AdminActionLog, Role, Worker, WorkerJournalEntry
from services import entry_without_qr, power_watch, telegram_service
from services.admin_rights import apply_post_rights
from services.admin_roles import NOTHING_TO_RESET, TABLET_DOOR_KEEPER_REFUSAL
from services.auth_service import (
    FIRST_WINDOW_CODE_PREFIX,
    FIRST_WINDOW_CODE_REFUSAL,
    PERSON_SET_A_PASSWORD,
    PROMOTED_BY_A_CODE,
    PROMOTED_NEEDS_A_KEEPER,
    RESET_BY_A_CODE,
    RESET_NEEDS_A_KEEPER,
    TABLET_DOOR_WINDOW,
    keeper_window_open,
    promoted_refusal,
    remote_first_password,
    screen_opens_for,
)
from services.ws_manager import manager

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


def _tablet(monkeypatch) -> list[str]:
    """Stand a live socket up for «tablet-1» and record the unlocks it would get."""
    unlocked: list[str] = []

    async def unlock(session_id, *args, **kwargs):
        unlocked.append(session_id)
        return True

    monkeypatch.setattr(manager, "send_auth_success", unlock)
    monkeypatch.setitem(manager.screen_to_ws, "tablet-1", object())
    return unlocked


async def _tablet_code() -> str:
    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")
    return session_id


async def _tablet_login(client, phone: str):
    return await client.post(
        "/api/v1/auth/login",
        json={"session_id": await _tablet_code(), "contact_info": phone},
    )


async def _partner_bundle(db) -> str:
    """The partner's bundle as the migration left it, live in the registry."""
    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return code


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
    # «СК-52»: the password carries its date, and the person's journal says it.
    assert row.password_set_at is not None
    journal = (
        (
            await db.execute(
                select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == person.id)
            )
        )
        .scalars()
        .all()
    )
    assert PERSON_SET_A_PASSWORD in journal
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


async def test_a_reset_of_nothing_leaves_the_open_code_alone(client, db, make_worker, auth_cookie):
    # Until «СК-52» a chat made the reset possible on an account with no
    # password yet, and the reset killed the code the keeper had just read out.
    # Now it is refused (D3): there is nothing to take, and the code still works.
    person = await _office_person(make_worker, tg_chat_id=_chat())
    keeper = await _keeper(make_worker)
    await _switch(client, auth_cookie, keeper, person)
    code = (await client.post(_reopen_url(person), headers=auth_cookie(keeper))).json()["data"][
        "code"
    ]
    ticket = (await _identify(client, person.phone)).json()["login_ticket"]
    assert ticket

    reset = await client.post(
        f"/api/v1/admin/worker/{person.id}/reset-password", headers=auth_cookie(keeper)
    )
    assert reset.status_code == 409, reset.text
    assert reset.json()["detail"] == NOTHING_TO_RESET

    done = await _set_first(client, ticket, code)
    assert done.status_code == 200, done.text
    assert verify_secret(NEW_PASSWORD, (await _reload(db, person.id)).password_hash)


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

    # A registration onto a password post: the card is born unswitched and
    # stamps nothing («Х-4»), so the switch has nothing to inherit.
    registered = await client.post(
        "/api/v1/admin/workers",
        json={
            "full_name": f"Новенький {uuid.uuid4().hex[:6]}",
            "specialization": "senior_welder",
            "phone": _phone(),
        },
        headers=auth_cookie(keeper),
    )
    assert registered.status_code == 201, registered.text
    born = await _reload(db, registered.json()["worker"]["id"])
    assert born.system_role in password_2fa_roles()
    assert born.entry_without_qr is False
    assert born.first_password_open_until is None

    # A bundle change off a password post and back onto one: leaving clears
    # the switch, so the person comes back unswitched and with no hour.
    welder = await _office_person(make_worker)
    await _switch(client, auth_cookie, keeper, welder)
    for role in ("worker", "senior"):
        moved = await client.put(
            f"/api/v1/admin/worker/{welder.id}/role",
            json={"system_role": role},
            headers=auth_cookie(keeper),
        )
        assert moved.status_code == 200, moved.text
    welder = await _reload(db, welder.id)
    assert welder.entry_without_qr is False
    assert welder.first_password_open_until is None

    # A post change onto a password post on a switched account.
    solderer = await _office_person(make_worker)
    await _switch(client, auth_cookie, keeper, solderer)
    solderer = await _reload(db, solderer.id)
    await apply_post_rights(
        db,
        solderer,
        new_spec="senior_welder",
        old_spec_label="Старший",
        new_spec_label="Старший зварник",
        actor=keeper,
    )
    await db.flush()
    solderer = await _reload(db, solderer.id)
    assert solderer.first_password_open_until is None
    assert solderer.system_role in password_2fa_roles()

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
    target = await _office_person(make_worker)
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
    person = await make_worker("senior", full_name="Зварник Остап")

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
# Security review of «СК-48» (05.12.2026): the race, the stale flag, the gaps
# ---------------------------------------------------------------------------


async def test_a_stamp_an_hour_ahead_opens_no_passwordless_screen_door(
    client, db, make_worker, monkeypatch
):
    # An unswitched plant account holding an hour — what a keeper's press that
    # raced a switch-off would leave — is no keeper's fifteen minutes.
    unlocked = _tablet(monkeypatch)
    person = await _office_person(
        make_worker, first_password_open_until=now_kyiv() + timedelta(hours=1)
    )

    assert keeper_window_open(person) is False
    assert screen_opens_for(person) is False
    login = await _tablet_login(client, person.phone)

    assert login.status_code == 403, login.text
    assert "set-cookie" not in login.headers
    assert unlocked == []

    # The tablet's own fifteen minutes still open it.
    person.first_password_open_until = now_kyiv() + TABLET_DOOR_WINDOW
    assert keeper_window_open(person) is True


async def test_a_switched_account_gets_no_pending_cookie_without_the_code(
    client, db, make_worker, auth_cookie, monkeypatch
):
    unlocked = _tablet(monkeypatch)
    person = await _office_person(make_worker)
    keeper = await _keeper(make_worker)
    await _switch(client, auth_cookie, keeper, person)
    opened = await client.post(_reopen_url(person), headers=auth_cookie(keeper))
    assert opened.status_code == 200, opened.text
    assert opened.json()["data"]["code"]

    login = await _tablet_login(client, person.phone)

    assert login.status_code == 403, login.text
    assert "set-cookie" not in login.headers
    assert unlocked == []
    row = await _reload(db, person.id)
    assert row.password_hash is None
    assert row.first_password_open_until is not None


@pytest.mark.parametrize("role", ["hr", "accountant"])
async def test_below_rank_five_the_button_mints_no_code_on_a_switched_account(
    client, db, make_worker, auth_cookie, role
):
    person = await _office_person(make_worker)
    lead = await _keeper(make_worker)
    await _switch(client, auth_cookie, lead, person)
    holder = await _keeper(
        make_worker, role=role, granted_permissions=[Permission.ASSIGN_ROLES.value]
    )

    pressed = await client.post(_reopen_url(person), headers=auth_cookie(holder))

    assert pressed.status_code == 403, pressed.text
    assert pressed.json()["detail"] == TABLET_DOOR_KEEPER_REFUSAL
    assert await redis_client.get(f"{FIRST_WINDOW_CODE_PREFIX}{person.id}") is None
    assert (await _reload(db, person.id)).first_password_open_until is None


async def test_turning_the_switch_on_closes_a_running_tablet_stamp(
    client, db, make_worker, auth_cookie
):
    person = await _office_person(make_worker)
    keeper = await _keeper(make_worker)
    opened = await client.post(_reopen_url(person), headers=auth_cookie(keeper))
    assert opened.json()["data"]["tablet"] is True
    left = as_aware((await _reload(db, person.id)).first_password_open_until) - now_kyiv()
    assert timedelta(0) < left <= TABLET_DOOR_WINDOW

    on = await _switch(client, auth_cookie, keeper, person)

    assert on.status_code == 200, on.text
    assert (await _reload(db, person.id)).first_password_open_until is None
    seen = (await _identify(client, person.phone)).json()
    assert seen["outcome"] != "promoted"
    assert seen["login_ticket"] is None


async def test_a_partners_card_has_no_switch(client, db, make_worker, auth_cookie):
    bundle = await _partner_bundle(db)
    partner = await make_worker(bundle, specialization="order_manager", phone=_phone())
    programmer = await _keeper(make_worker, role="programmer")

    assert entry_without_qr.password_post(partner) is False
    assert entry_without_qr.view(partner, programmer) is None
    refused = await _switch(client, auth_cookie, programmer, partner)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == entry_without_qr.FLOOR_POST_REFUSAL
    assert (await _reload(db, partner.id)).entry_without_qr is False


async def test_leaving_a_password_post_clears_the_switch_with_a_journal_line(
    client, db, make_worker, auth_cookie
):
    keeper = await _keeper(make_worker, role="super_admin")
    person = await _office_person(make_worker, full_name="Кадровик Ірина")
    await _switch(client, auth_cookie, keeper, person)
    code = (await client.post(_reopen_url(person), headers=auth_cookie(keeper))).json()["data"][
        "code"
    ]
    assert code

    moved = await client.put(
        f"/api/v1/admin/worker/{person.id}/role",
        json={"system_role": "worker"},
        headers=auth_cookie(keeper),
    )

    assert moved.status_code == 200, moved.text
    assert (await _reload(db, person.id)).entry_without_qr is False
    assert await redis_client.get(f"{FIRST_WINDOW_CODE_PREFIX}{person.id}") is None
    line = (
        "Вхід без QR-коду вимкнено: посада без входу за паролем "
        f"('Кадровик Ірина', №{person.unique_code})"
    )
    logged = (
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Доступ")
                .where(AdminActionLog.description == line)
            )
        )
        .scalars()
        .all()
    )
    assert logged == [line]
    own = (
        (
            await db.execute(
                select(WorkerJournalEntry.details)
                .where(WorkerJournalEntry.worker_id == person.id)
                .where(WorkerJournalEntry.details == line)
            )
        )
        .scalars()
        .all()
    )
    assert own == [line]


async def test_a_post_change_off_a_password_post_clears_the_switch(
    client, db, make_worker, auth_cookie
):
    keeper = await _keeper(make_worker, role="super_admin")
    person = await _office_person(make_worker, specialization="senior_welder")
    await _switch(client, auth_cookie, keeper, person)
    person = await _reload(db, person.id)

    await apply_post_rights(
        db,
        person,
        new_spec="solderer",
        old_spec_label="Старший зварник",
        new_spec_label="Паяльщик",
        actor=keeper,
    )
    await db.flush()

    person = await _reload(db, person.id)
    assert person.system_role not in password_2fa_roles()
    assert person.entry_without_qr is False


# ---------------------------------------------------------------------------
# A floor post: no switch, and the door from home is dev's
# ---------------------------------------------------------------------------


async def test_a_floor_posts_switch_is_refused_with_the_sentence(
    client, db, make_worker, auth_cookie
):
    lead = await _keeper(make_worker)
    floor = await make_worker("worker")

    on = await _switch(client, auth_cookie, lead, floor)
    off = await _switch(client, auth_cookie, lead, floor, enabled=False)

    for refused in (on, off):
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == (
            "Перемикач діє лише для посад із входом за паролем. "
            "Вхід з дому для працівників вмикається на «Система»."
        )
    assert (await _reload(db, floor.id)).entry_without_qr is False


async def test_a_column_left_on_a_floor_post_opens_no_road(db, make_worker):
    # A column left on by a write outside the paths: a move off a password post
    # and a bundle leaving one both clear it, so only a hand-written UPDATE gets
    # here — and the bundle test still opens nothing.
    moved = await make_worker(
        "worker",
        phone=_phone(),
        entry_without_qr=True,
        first_password_open_until=now_kyiv() + timedelta(minutes=30),
    )

    assert remote_first_password(moved, moved.system_role) is False


async def test_the_home_door_and_identify_answer_as_on_dev_with_a_switched_password_post(
    client, db, make_worker, auth_cookie
):
    lead = await _keeper(make_worker)
    office = await _armed(make_worker, db, role="senior")
    floor = await _armed(make_worker, db)
    assert (await _switch(client, auth_cookie, lead, office)).status_code == 200
    office = await _reload(db, office.id)

    await _plant_switch(db, False)
    settings = await hs.read_auth_settings(db)
    assert hs.home_door_open(office, settings) == "switch_off"
    assert hs.home_door_open(floor, settings) == "switch_off"
    assert (await _identify(client, floor.phone)).json()["home_login"] is False
    assert (await _identify(client, _phone())).json()["home_login"] is False

    await _plant_switch(db, True)
    settings = await hs.read_auth_settings(db)
    assert hs.home_door_open(office, settings) == "management"
    assert hs.home_door_open(floor, settings) is None
    assert (await _identify(client, floor.phone)).json()["home_login"] is True


async def test_the_system_card_is_dev_s(client, db, make_worker, auth_cookie):
    director = await _keeper(make_worker, role="super_admin")

    card = (await client.get(HOME_SWITCH, headers=auth_cookie(director))).json()["data"]

    assert "personal_permits" not in card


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
    assert await block(lead, floor) is None
    assert (await block(hr, office))["can_set"] is False
    assert (await block(lead, lead))["can_set"] is False


# ---------------------------------------------------------------------------
# «СК-48a»: a bundle that stops being a password post takes the switch away
# ---------------------------------------------------------------------------

BUNDLE_LABEL = "Кошторисник"


async def _bundle(db, *, external: bool = False, label: str = BUNDLE_LABEL) -> str:
    """A plant bundle (or a partner's) that signs in with a password, live in the registry."""
    code = f"estimator_{uuid.uuid4().hex[:6]}"
    db.add(
        Role(
            code=code,
            label_uk=label,
            rank=3,
            display_order=90,
            long_session=True,
            is_external=external,
        )
    )
    await db.flush()
    await refresh_roles(db)
    return code


async def _edit_bundle(client, auth_cookie, actor: Worker, code: str, **body):
    resp = await client.put(f"/api/v1/admin/roles/{code}", json=body, headers=auth_cookie(actor))
    assert resp.status_code == 200, resp.text
    return resp


async def _access_lines(db, needle: str) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Доступ")
                .where(AdminActionLog.description.contains(needle))
                .order_by(AdminActionLog.id)
            )
        )
        .scalars()
        .all()
    )


async def _own_lines(db, worker_id: int) -> list[str]:
    return list(
        (
            await db.execute(
                select(WorkerJournalEntry.details)
                .where(WorkerJournalEntry.worker_id == worker_id)
                .where(WorkerJournalEntry.details.contains(entry_without_qr.LEFT_PASSWORD_POST))
                .order_by(WorkerJournalEntry.id)
            )
        )
        .scalars()
        .all()
    )


async def test_a_bundle_leaving_password_login_clears_every_switched_holder(
    client, db, make_worker, auth_cookie, announced
):
    director = await _keeper(make_worker, role="super_admin", full_name="Директорка Леся")
    code = await _bundle(db)
    first = await make_worker(code, full_name="Кошторисник Перший", entry_without_qr=True)
    second = await make_worker(code, full_name="Кошторисник Другий", entry_without_qr=True)
    never = await make_worker(code, full_name="Кошторисник Третій")

    await _edit_bundle(client, auth_cookie, director, code, long_session=False)

    for person in (first, second):
        assert (await _reload(db, person.id)).entry_without_qr is False
        assert await _own_lines(db, person.id) == [
            f"{entry_without_qr.LEFT_PASSWORD_POST} ('{person.full_name}', №{person.unique_code})"
        ]
    assert await _own_lines(db, never.id) == []
    sentence = f"Вхід без QR-коду вимкнено для 2 осіб: посада «{BUNDLE_LABEL}» більше не входить за паролем"
    assert await _access_lines(db, f"«{BUNDLE_LABEL}»") == [sentence]
    assert announced == [
        f"вимкнув вхід без QR-коду для 2 осіб: посада «{BUNDLE_LABEL}» більше не входить за паролем"
    ]


async def test_a_bundle_flipped_back_switches_nobody_on(
    client, db, make_worker, auth_cookie, announced
):
    director = await _keeper(make_worker, role="super_admin")
    code = await _bundle(db)
    person = await make_worker(code, entry_without_qr=True)

    await _edit_bundle(client, auth_cookie, director, code, long_session=False)
    await _edit_bundle(client, auth_cookie, director, code, long_session=True)

    assert code in password_2fa_roles()
    assert (await _reload(db, person.id)).entry_without_qr is False
    assert len(await _access_lines(db, f"«{BUNDLE_LABEL}»")) == 1
    assert len(announced) == 1


async def test_the_flip_closes_the_hour_and_the_keepers_code(
    client, db, make_worker, auth_cookie, announced
):
    director = await _keeper(make_worker, role="super_admin")
    code = await _bundle(db)
    person = await make_worker(
        code,
        phone=_phone(),
        password_hash=None,
        first_password_open_until=None,
        tg_chat_id=None,
    )
    assert (await _switch(client, auth_cookie, director, person)).status_code == 200
    opened = await client.post(_reopen_url(person), headers=auth_cookie(director))
    assert opened.status_code == 200, opened.text
    keeper_code = opened.json()["data"]["code"]
    ticket = (await _identify(client, person.phone)).json()["login_ticket"]
    assert keeper_code and ticket
    # One with a password keeps its stamp, as a switch-off leaves it.
    with_password = await make_worker(
        code, entry_without_qr=True, first_password_open_until=now_kyiv() + timedelta(minutes=40)
    )

    await _edit_bundle(client, auth_cookie, director, code, long_session=False)

    person = await _reload(db, person.id)
    assert person.entry_without_qr is False
    assert person.first_password_open_until is None
    assert await redis_client.get(f"{FIRST_WINDOW_CODE_PREFIX}{person.id}") is None
    # Off a password post the route refuses before it reads the code at all.
    refused = await _set_first(client, ticket, keeper_code)
    assert refused.status_code == 409, refused.text
    assert (await _reload(db, person.id)).password_hash is None
    kept = await _reload(db, with_password.id)
    assert kept.entry_without_qr is False
    assert kept.first_password_open_until is not None


async def test_a_partners_bundle_is_untouched_by_the_flip(
    client, db, make_worker, auth_cookie, announced
):
    programmer = await _keeper(make_worker, role="programmer")
    code = await _bundle(db, external=True, label="Партнер з Дніпра")
    # A column no route writes on a partner's card; the flip must not read it.
    partner = await make_worker(code, phone=_phone(), entry_without_qr=True)

    await _edit_bundle(client, auth_cookie, programmer, code, long_session=False)

    assert (await _reload(db, partner.id)).entry_without_qr is True
    assert await _own_lines(db, partner.id) == []
    assert await _access_lines(db, "«Партнер з Дніпра»") == []
    assert announced == []


async def test_an_edit_that_keeps_the_password_post_clears_nobody(
    client, db, make_worker, auth_cookie, announced
):
    director = await _keeper(make_worker, role="super_admin")
    code = await _bundle(db)
    person = await make_worker(code, entry_without_qr=True)

    await _edit_bundle(client, auth_cookie, director, code, rank=2, is_management=True)

    assert (await _reload(db, person.id)).entry_without_qr is True
    assert await _own_lines(db, person.id) == []
    assert await _access_lines(db, f"«{BUNDLE_LABEL}»") == []
    assert announced == []


async def test_a_move_between_the_bundle_lock_and_the_row_lock_is_refused(
    client, db, make_worker, auth_cookie, monkeypatch
):
    # The press reads the bundle, takes its row FOR SHARE, and only then locks
    # the person: a move landing in between leaves the share lock on the old
    # bundle, so the press must refuse rather than decide on it.
    keeper = await _keeper(make_worker, role="super_admin")
    person = await make_worker("senior")
    execute = db.execute

    async def move_after_the_share_lock(statement, *args, **kwargs):
        result = await execute(statement, *args, **kwargs)
        locking = getattr(statement, "_for_update_arg", None)
        if locking is not None and locking.read:
            await execute(
                update(Worker).where(Worker.id == person.id).values(system_role="worker"),
                execution_options={"synchronize_session": False},
            )
        return result

    monkeypatch.setattr(db, "execute", move_after_the_share_lock)
    refused = await _switch(client, auth_cookie, keeper, person)
    monkeypatch.undo()

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == entry_without_qr.MOVED_REFUSAL
    moved = await _reload(db, person.id)
    assert moved.system_role == "worker"
    assert moved.entry_without_qr is False


async def test_a_write_decision_reads_the_bundle_off_the_table_not_the_cache(db, make_worker):
    # After a blip the cache is the shipped map, where a bundle the plant made
    # is no password post; the clear must not believe it.
    keeper = await _keeper(make_worker, role="super_admin")
    code = await _bundle(db)
    person = await make_worker(code, entry_without_qr=True)
    reset_roles()
    try:
        assert entry_without_qr.password_post(person) is False
        assert await entry_without_qr.password_post_now(db, code) is True

        await entry_without_qr.leave_password_post(db, person, keeper)

        assert person.entry_without_qr is True
    finally:
        await refresh_roles(db)


# ---------------------------------------------------------------------------
# «СК-52», D6: the road picks the words, not the bundle
# ---------------------------------------------------------------------------


async def test_a_switched_card_is_told_about_the_code_and_a_hall_card_about_the_table(
    make_worker,
):
    switched = await _office_person(make_worker, entry_without_qr=True)
    hall = await _office_person(make_worker)
    assert promoted_refusal(switched) == PROMOTED_BY_A_CODE
    assert promoted_refusal(hall) == PROMOTED_NEEDS_A_KEEPER
    switched.password_reset_required = True
    hall.password_reset_required = True
    assert promoted_refusal(switched) == RESET_BY_A_CODE
    assert promoted_refusal(hall) == RESET_NEEDS_A_KEEPER


async def test_a_reset_tells_a_switched_card_the_road_by_the_code(
    client, db, make_worker, auth_cookie, outbox, announced
):
    keeper = await _keeper(make_worker)
    person = await make_worker(
        "senior",
        phone=_phone(),
        tg_chat_id=_chat(),
        password_hash=hash_secret("стара-таємниця"),
        entry_without_qr=True,
    )

    done = await client.post(
        f"/api/v1/admin/worker/{person.id}/reset-password", headers=auth_cookie(keeper)
    )

    assert done.status_code == 200, done.text
    told = [body for chat, body in outbox.sent if chat == person.tg_chat_id]
    assert told and RESET_BY_A_CODE in told[-1]
    assert "Відскануйте" not in told[-1]
