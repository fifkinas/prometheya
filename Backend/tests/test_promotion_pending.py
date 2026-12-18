"""«Вас підвищено»: the promotion that keeps the session («Х-4», 08.10.2026).

The owner, 07.10.2026, about a welder made «Старший зварник»: today the
promotion throws him out of his account, and it would be better if it did not
(«Хотя лучше, чтобы этого не было»). So a promotion into a password + Telegram post no longer bumps
`token_version`: the phone the person is signed in on stays signed in, and
every route but the promotion screen's own refuses it with
`promotion_pending` until the password is chosen and the bot is linked.

What these tests pin is the other half of that bargain: keeping the session
hands nobody anything. The pending cookie opens no right of the new post, the
password is chosen by the cookie AND the keeper's code (since «СК-54», D20),
and a bound chat still has to press its button. The door without a cookie is
the one road since «СК-54» (P-187.4): a keeper's promotion opens the hour and
answers the code, and the person sets the password on the site; the plant
tablet's door («Х-4b») is gone.
"""

import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, update

from core.passwords import hash_secret, verify_secret
from core.redis_client import redis_client
from core.security import FLOOR_PROOF_REFUSAL
from core.timeutils import now_kyiv
from database.models import Worker, WorkerJournalEntry, WorkerSession
from services import foreman_service, telegram_service
from services.admin_roles import NOTHING_TO_RESET
from services.auth_service import (
    FIRST_WINDOW_CODE_REFUSAL,
    PERSON_SET_A_PASSWORD,
    PROMOTED_BY_A_CODE,
    PROMOTION_WINDOW_SHUT,
    RESET_BY_A_CODE,
    first_password_code_matches,
    process_login,
)
from services.ws_manager import manager

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

WAN = {"X-Forwarded-For": "203.0.113.7"}
NEW_PASSWORD = "зварник-2026"
PROMOTION = "/api/v1/auth/profile/promotion"
PROMOTION_PASSWORD = "/api/v1/auth/profile/promotion/password"


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis():
    # Each test runs on its own event loop, and the buckets below are shared
    # with every other file that signs somebody in from 127.0.0.1.
    await redis_client.connection_pool.disconnect()
    for pattern in (
        "rl:promotion_password:*",
        "rl:promotion_state:*",
        "rl:auth_identify:*",
        "rl:auth_login*",
    ):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


def _phone() -> str:
    return f"+38050{uuid.uuid4().int % 10_000_000:07d}"


def _cookie(resp) -> dict:
    return {"Cookie": f"worker_code={resp.cookies['worker_code']}"}


# The code each keeper's promotion answered, by worker id («СК-54»).
CODES: dict[int, str] = {}


async def _promote(client, auth_cookie, make_worker, worker: Worker, role: str = "senior"):
    director = await make_worker("super_admin")
    resp = await client.put(
        f"/api/v1/admin/worker/{worker.id}/role",
        json={"system_role": role},
        headers=auth_cookie(director),
    )
    assert resp.status_code == 200, resp.text
    hour = resp.json()["first_password"]
    if hour:
        CODES[worker.id] = hour["code"]
    return director


def _pw(worker: Worker, password: str = NEW_PASSWORD) -> dict:
    """The promotion screen's body: the new password and the keeper's code."""
    return {"new_password": password, "code": CODES[worker.id]}


async def _reload(db, worker_id: int) -> Worker:
    return (
        await db.execute(
            select(Worker).where(Worker.id == worker_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


# ---------------------------------------------------------------------------
# The session is kept, and holds nothing
# ---------------------------------------------------------------------------


async def test_a_promotion_keeps_the_phone_and_holds_it_on_the_screen(
    client, db, make_worker, auth_cookie, device_cookie
):
    welder = await make_worker("worker")
    phone = await device_cookie(welder)

    await _promote(client, auth_cookie, make_worker, welder)

    assert (await _reload(db, welder.id)).token_version == 0
    profile = await client.get("/api/v1/auth/profile", headers=phone)
    assert profile.status_code == 403, profile.text
    body = profile.json()
    assert body["code"] == "promotion_pending"
    assert body["step"] == "password"
    assert body["post"]
    assert body["reset"] is False
    # Not one right of the new post: the senior's roster is behind the same wall.
    roster = await client.get("/api/v1/foreman/workers", headers=phone)
    assert roster.status_code == 403
    assert roster.json()["code"] == "promotion_pending"

    state = await client.get(PROMOTION, headers=phone)
    assert state.status_code == 200, state.text
    assert state.json()["step"] == "password"


async def test_the_screen_reads_nothing_once_nothing_is_pending(client, make_worker, auth_cookie):
    senior = await make_worker("senior")

    state = await client.get(PROMOTION, headers=auth_cookie(senior))

    assert state.status_code == 200, state.text
    assert state.json()["step"] is None


# ---------------------------------------------------------------------------
# The password, chosen by the cookie
# ---------------------------------------------------------------------------


async def test_the_password_is_set_by_the_cookie_and_ends_the_other_devices(
    client, db, make_worker, auth_cookie, device_cookie
):
    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    other = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    resp = await client.post(PROMOTION_PASSWORD, json=_pw(welder), headers=phone)

    assert resp.status_code == 200, resp.text
    assert resp.json()["step"] == "telegram"
    assert resp.json()["ended"] >= 1
    assert "worker_code" in resp.cookies, "the session is re-minted for the post"
    row = await _reload(db, welder.id)
    assert verify_secret(NEW_PASSWORD, row.password_hash)
    assert row.first_password_open_until is None
    # «СК-52»: the password carries its date, and the person's journal says it.
    assert row.password_set_at is not None
    journal = (
        (
            await db.execute(
                select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == welder.id)
            )
        )
        .scalars()
        .all()
    )
    assert PERSON_SET_A_PASSWORD in journal
    # This phone carries on to the second step; the other device was the
    # worker's and is gone.
    assert (await client.get(PROMOTION, headers=phone)).status_code == 200
    assert (await client.get(PROMOTION, headers=_cookie(resp))).status_code == 200
    assert (await client.get(PROMOTION, headers=other)).status_code == 401


async def test_the_password_is_refused_without_a_fresh_table_code(
    client, db, make_worker, auth_cookie, unproved_cookie
):
    # The cookie is still the worker's, whose only credential was the floor --
    # since «СК-24» a table's code spent today on this device, not the LAN.
    welder = await make_worker("worker")
    phone = await unproved_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    resp = await client.post(PROMOTION_PASSWORD, json=_pw(welder), headers={**phone, **WAN})

    assert resp.status_code == 403
    assert resp.json()["detail"] == FLOOR_PROOF_REFUSAL
    assert (await _reload(db, welder.id)).password_hash is None


async def test_the_promotion_screen_wants_the_keepers_code(
    client, db, make_worker, auth_cookie, device_cookie
):
    # «СК-54», D20: the pending cookie was minted by the worker's credential
    # and proves no more than a phone number, so the code is asked here too.
    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    wrong = await client.post(
        PROMOTION_PASSWORD, json={"new_password": NEW_PASSWORD, "code": "000000"}, headers=phone
    )
    bare = await client.post(PROMOTION_PASSWORD, json={"new_password": NEW_PASSWORD}, headers=phone)

    assert wrong.status_code == 403, wrong.text
    assert wrong.json()["detail"] == FIRST_WINDOW_CODE_REFUSAL
    assert bare.status_code == 403, bare.text
    assert (await _reload(db, welder.id)).password_hash is None
    right = await client.post(PROMOTION_PASSWORD, json=_pw(welder), headers=phone)
    assert right.status_code == 200, right.text


async def test_a_telegram_refusal_keeps_the_code_for_the_retry(
    client, db, make_worker, auth_cookie, device_cookie, monkeypatch
):
    # Review F2: peek, send, spend. The 502 says «спробуйте ще раз», so the
    # code the keeper read must still work for that retry.
    chat = _chat()
    welder = await make_worker("worker", tg_chat_id=chat)
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    async def refuse(*args, **kwargs):
        return False

    monkeypatch.setattr(telegram_service, "send_message", refuse)
    failed = await client.post(PROMOTION_PASSWORD, json=_pw(welder), headers=phone)

    assert failed.status_code == 502, failed.text
    assert await first_password_code_matches(welder.id, CODES[welder.id]) is True
    assert (await _reload(db, welder.id)).password_hash is None

    async def deliver(*args, **kwargs):
        return True

    monkeypatch.setattr(telegram_service, "send_message", deliver)
    retried = await client.post(PROMOTION_PASSWORD, json=_pw(welder), headers=phone)

    assert retried.status_code == 200, retried.text
    assert verify_secret(NEW_PASSWORD, (await _reload(db, welder.id)).password_hash)
    assert await first_password_code_matches(welder.id, CODES[welder.id]) is False


async def test_a_code_lost_between_the_peek_and_the_spend_sets_nothing(
    client, db, make_worker, auth_cookie, device_cookie, monkeypatch
):
    # A re-mint by the keeper or a second tab in between: refused, nothing saved.
    import api.routers.auth as auth_router

    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    async def raced(worker_id, given):
        return False

    monkeypatch.setattr(auth_router, "spend_first_password_code", raced)
    resp = await client.post(PROMOTION_PASSWORD, json=_pw(welder), headers=phone)

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == FIRST_WINDOW_CODE_REFUSAL
    assert (await _reload(db, welder.id)).password_hash is None


async def test_the_promotion_screen_is_shut_without_the_hour(
    client, db, make_worker, auth_cookie, device_cookie
):
    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)
    await db.execute(
        update(Worker)
        .where(Worker.id == welder.id)
        .values(first_password_open_until=now_kyiv() - timedelta(minutes=1))
    )
    await db.flush()

    resp = await client.post(PROMOTION_PASSWORD, json=_pw(welder), headers=phone)

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == PROMOTION_WINDOW_SHUT
    assert (await _reload(db, welder.id)).password_hash is None


async def test_a_short_password_is_refused_with_the_rule(
    client, make_worker, auth_cookie, device_cookie
):
    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    resp = await client.post(PROMOTION_PASSWORD, json=_pw(welder, "1234"), headers=phone)

    assert resp.status_code == 400, resp.text


async def test_somebody_with_a_password_is_sent_to_it(
    client, db, make_worker, auth_cookie, device_cookie
):
    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)
    row = await _reload(db, welder.id)
    row.password_hash = "$2b$12$" + "x" * 53
    await db.flush()

    resp = await client.post(PROMOTION_PASSWORD, json=_pw(welder), headers=phone)

    assert resp.status_code == 409
    assert resp.json()["detail"] == "Пароль уже є - увійдіть з ним"


async def test_the_keepers_are_told_of_the_password(
    client, make_worker, auth_cookie, device_cookie, monkeypatch
):
    sent: list[tuple[str, str]] = []

    async def record(chat_id, text, **kwargs):
        sent.append((str(chat_id), text))
        return True

    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    keeper = await make_worker("super_admin", tg_chat_id="1000077")
    await _promote(client, auth_cookie, make_worker, welder)
    monkeypatch.setattr(telegram_service, "send_message", record)

    resp = await client.post(PROMOTION_PASSWORD, json=_pw(welder), headers=phone)

    assert resp.status_code == 200, resp.text
    to_keeper = [text for chat, text in sent if chat == keeper.tg_chat_id]
    assert len(to_keeper) == 1
    assert "Придумано пароль після підвищення" in to_keeper[0]
    assert welder.full_name in to_keeper[0]


async def test_the_telegram_step_lasts_until_the_bot_writes_the_chat(
    client, db, make_worker, auth_cookie, device_cookie
):
    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)
    resp = await client.post(PROMOTION_PASSWORD, json=_pw(welder), headers=phone)
    fresh = _cookie(resp)

    held = await client.get("/api/v1/auth/profile", headers=fresh)
    assert held.status_code == 403
    assert held.json()["step"] == "telegram"

    row = await _reload(db, welder.id)
    row.tg_chat_id = "1000088"
    await db.flush()

    assert (await client.get("/api/v1/auth/profile", headers=fresh)).status_code == 200
    assert (await client.get(PROMOTION, headers=fresh)).json()["step"] is None


# ---------------------------------------------------------------------------
# A chat already bound: the button is still the factor
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# No cookie: the one road («СК-54», P-187.4), and no door at a table
# ---------------------------------------------------------------------------


async def _identify(client, phone: str, session_id: str | None = None):
    body: dict = {"contact": phone}
    if session_id:
        body["session_id"] = session_id
    return await client.post("/api/v1/auth/identify", json=body)


async def _login(client, phone: str, session_id: str):
    return await client.post(
        "/api/v1/auth/login", json={"session_id": session_id, "contact_info": phone}
    )


async def _tablet_code() -> str:
    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")
    return session_id


def _chat() -> str:
    return str(1_100_000 + uuid.uuid4().int % 800_000)


async def test_a_keepers_promotion_opens_the_road_from_outside(
    client, db, make_worker, auth_cookie
):
    phone = _phone()
    welder = await make_worker("worker", phone=phone)
    await _promote(client, auth_cookie, make_worker, welder)

    seen = await _identify(client, phone)

    assert seen.status_code == 200, seen.text
    assert seen.json()["outcome"] == "promoted"
    ticket = seen.json()["login_ticket"]
    assert ticket
    resp = await client.post(
        "/api/v1/auth/set-first-password",
        json={"ticket": ticket, "password": NEW_PASSWORD, "code": CODES[welder.id]},
    )
    assert resp.status_code == 200, resp.text
    assert verify_secret(NEW_PASSWORD, (await _reload(db, welder.id)).password_hash)


async def test_a_promotion_below_the_keeper_opens_nothing(client, db, make_worker, auth_cookie):
    phone = _phone()
    welder = await make_worker("worker", phone=phone)
    # HR was this actor until «Ж-13» took `assign_roles` off her bundle and
    # made a senior bundle the key's: a foreman handed both rights by name is
    # the same shape, below the keeper (rank 5 and MANAGE_SYSTEM).
    lead = await make_worker(
        "sub_admin", granted_permissions=["assign_roles", "assign_office_posts"]
    )

    resp = await client.put(
        f"/api/v1/admin/worker/{welder.id}/role",
        json={"system_role": "senior"},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["first_password"] is None
    assert (await _reload(db, welder.id)).first_password_open_until is None
    bare = await _identify(client, phone)
    stranger = await _identify(client, _phone())
    assert bare.json() == stranger.json()


async def test_a_promoted_number_never_signs_in_at_a_table(
    client, make_worker, auth_cookie, monkeypatch
):
    # The security finding of 08.10.2026 and «СК-54»: a table's code proves
    # only that somebody on the plant network knows the number.
    unlocked: list[str] = []

    async def unlock(session_id, *args, **kwargs):
        unlocked.append(session_id)
        return True

    monkeypatch.setattr(manager, "send_auth_success", unlock)
    monkeypatch.setitem(manager.screen_to_ws, "tablet-1", object())
    phone = _phone()
    welder = await make_worker("worker", phone=phone, tg_chat_id=_chat())
    await _promote(client, auth_cookie, make_worker, welder)
    session_id = await _tablet_code()

    login = await _login(client, phone, session_id)

    assert login.status_code == 403, login.text
    assert login.json()["detail"] == PROMOTED_BY_A_CODE
    assert "set-cookie" not in login.headers
    assert unlocked == []
    assert await manager.get_valid_session(session_id) is not None


async def test_the_reset_answers_the_code_and_the_road_takes_it(
    client, db, make_worker, auth_cookie
):
    phone = _phone()
    senior = await make_worker(
        "senior", phone=phone, tg_chat_id=_chat(), password_hash=hash_secret("старий-пароль-1")
    )
    director = await make_worker("super_admin")

    reset = await client.post(
        f"/api/v1/admin/worker/{senior.id}/reset-password", headers=auth_cookie(director)
    )

    assert reset.status_code == 200, reset.text
    code = reset.json()["data"]["code"]
    assert len(code) == 6 and code.isdigit()
    seen = await _identify(client, phone, await _tablet_code())
    assert seen.json()["outcome"] == "promoted"
    assert seen.json()["password_reset"] is True
    assert seen.json()["login_ticket"]
    set_it = await client.post(
        "/api/v1/auth/set-first-password",
        json={"ticket": seen.json()["login_ticket"], "password": NEW_PASSWORD, "code": code},
    )
    assert set_it.status_code == 200, set_it.text


async def test_a_ticket_from_before_the_reset_needs_the_code(client, db, make_worker, auth_cookie):
    # The review of 09.10.2026: a login ticket minted while the account still
    # had its password lives ten minutes and survives a reset. Since «СК-54»
    # the code is what stops it: without the six digits nothing is set.
    phone = _phone()
    senior = await make_worker("senior", phone=phone, tg_chat_id=None)
    director = await make_worker("super_admin")
    seen = await _identify(client, phone)
    assert seen.json()["outcome"] == "management"
    ticket = seen.json()["login_ticket"]
    assert ticket

    reset = await client.post(
        f"/api/v1/admin/worker/{senior.id}/reset-password", headers=auth_cookie(director)
    )
    assert reset.status_code == 200, reset.text

    refused = await client.post(
        "/api/v1/auth/set-first-password",
        json={"ticket": ticket, "password": "чужий-пароль-123", "code": "000000"},
    )

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == FIRST_WINDOW_CODE_REFUSAL
    row = await _reload(db, senior.id)
    assert row.password_hash is None
    assert row.first_password_open_until is not None


async def test_a_reset_of_nothing_is_refused_and_keeps_the_phone(
    client, db, make_worker, auth_cookie, device_cookie
):
    # A promoted person with no password: the reset would take nothing and
    # end the one cookie that is about to ask for the password. Since «СК-52»
    # a bound chat changes nothing (the next test).
    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    director = await _promote(client, auth_cookie, make_worker, welder)

    refused = await client.post(
        f"/api/v1/admin/worker/{welder.id}/reset-password", headers=auth_cookie(director)
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOTHING_TO_RESET
    assert (await _reload(db, welder.id)).token_version == 0
    assert (await client.get(PROMOTION, headers=phone)).status_code == 200


async def test_a_reset_of_nothing_is_refused_whatever_the_chat(
    client, db, make_worker, auth_cookie
):
    # «СК-52», D3: until then a bound chat let the reset through, and it ended
    # every session and took nothing. The road is «Відкрити вікно для пароля».
    director = await make_worker("super_admin")
    person = await make_worker("senior", password_hash=None, tg_chat_id="1000052")

    refused = await client.post(
        f"/api/v1/admin/worker/{person.id}/reset-password", headers=auth_cookie(director)
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOTHING_TO_RESET
    assert NOTHING_TO_RESET == "Пароля немає - скидати нічого. Відкрийте вікно для пароля."
    assert (await _reload(db, person.id)).token_version == 0


async def test_without_a_session_the_login_names_the_code_road(
    client, db, make_worker, auth_cookie
):
    # The route never gets this far without a live code (`require_qr_session`
    # refuses first), so the sentences are pinned on the service.
    no_chat = _phone()
    welder = await make_worker("worker", phone=no_chat)
    await _promote(client, auth_cookie, make_worker, welder)
    with pytest.raises(HTTPException) as refused:
        await process_login(no_chat, db)
    assert refused.value.status_code == 403
    assert refused.value.detail == PROMOTED_BY_A_CODE

    with_chat = _phone()
    await make_worker(
        "senior", phone=with_chat, tg_chat_id=_chat(), password_hash=None, pin_code=None
    )
    with pytest.raises(HTTPException) as refused:
        await process_login(with_chat, db)
    assert refused.value.detail == PROMOTED_BY_A_CODE

    reset = _phone()
    await make_worker(
        "senior",
        phone=reset,
        tg_chat_id=None,
        password_hash=None,
        pin_code=None,
        password_reset_required=True,
        first_password_open_until=None,
    )
    with pytest.raises(HTTPException) as refused:
        await process_login(reset, db)
    assert refused.value.detail == RESET_BY_A_CODE


async def test_an_ordinary_denial_leaves_the_password_alone(client, db, make_worker, monkeypatch):
    # The management door's own 2FA: «Ні» refuses the login and nothing else.
    tokens: list[str] = []

    async def deliver(chat_id, confirm_token, **_kwargs):
        tokens.append(confirm_token)
        return True

    monkeypatch.setattr(foreman_service, "send_tg_confirmation", deliver)
    manager_row = await make_worker("sub_admin", password_hash=hash_secret(NEW_PASSWORD))
    await foreman_service.start_telegram_confirmation(manager_row)

    denied = await client.post(f"/api/v1/foreman/deny-auth/{tokens[0]}")

    assert denied.status_code == 200, denied.text
    assert verify_secret(NEW_PASSWORD, (await _reload(db, manager_row.id)).password_hash)


# ---------------------------------------------------------------------------
# /auth/check and the shared screens
# ---------------------------------------------------------------------------


async def test_the_session_check_holds_a_pending_cookie_to_the_floor(
    client, make_worker, auth_cookie, device_cookie, unproved_cookie, monkeypatch
):
    unlocked: list[str] = []

    async def unlock(session_id, *args, **kwargs):
        unlocked.append(session_id)
        return True

    monkeypatch.setattr(manager, "send_auth_success", unlock)
    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    # «СК-24»: a device no table's code proved today is held, wherever it is.
    carried_off = await unproved_cookie(welder)
    away = await client.get("/api/v1/auth/check", headers={**carried_off, **WAN})
    assert away.status_code == 403
    assert away.json()["detail"] == FLOOR_PROOF_REFUSAL

    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")
    here = await client.get("/api/v1/auth/check", params={"session_id": session_id}, headers=phone)
    assert here.status_code == 200, here.text
    assert unlocked == []


async def test_the_panel_check_names_the_step_when_a_chat_is_already_bound(
    client, make_worker, auth_cookie, device_cookie
):
    """The panel asks `/foreman/check-session` before anything else. A person
    whose chat was bound before the promotion has Telegram and no password,
    and the check used to answer «success» for exactly that state."""
    welder = await make_worker("worker", tg_chat_id="1000098")
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    resp = await client.get("/api/v1/foreman/check-session", headers=phone)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "error"
    assert body["code"] == "promotion_pending"
    assert body["step"] == "password"
    assert body["reset"] is False
    assert body["post"]


async def test_a_table_session_is_never_where_the_password_is_set(
    client, db, make_worker, auth_cookie, device_cookie
):
    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    await db.execute(
        update(WorkerSession).where(WorkerSession.worker_id == welder.id).values(station_code="1_1")
    )
    await db.flush()
    await _promote(client, auth_cookie, make_worker, welder)

    resp = await client.get(PROMOTION, headers=phone)

    assert resp.status_code == 401
