"""«Вас підвищено»: the promotion that keeps the session («Х-4», 08.10.2026).

The owner, 07.10.2026, about a welder made «Старший зварник»: today the
promotion throws him out of his account, and it would be better if it did not
(«Хотя лучше, чтобы этого не было»). So a promotion into a password + Telegram post no longer bumps
`token_version`: the phone the person is signed in on stays signed in, and
every route but the promotion screen's own refuses it with
`promotion_pending` until the password is chosen and the bot is linked.

What these tests pin is the other half of that bargain — that keeping the
session hands nobody anything: the pending cookie opens no right of the new
post, the password is chosen by the cookie and never by a typed number, a
bound chat still has to press its button, and the one door without a cookie
is the plant's own tablet — which since «Х-4b» (09.10.2026) opens only behind
a bound chat or a keeper's fifteen minutes, once per scanned code.
"""

import json
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, update

from core.passwords import hash_secret, verify_secret
from core.redis_client import redis_client
from core.security import ACCESS_TOKEN_EXPIRE_MINUTES, FLOOR_PROOF_REFUSAL
from core.timeutils import as_aware, now_kyiv
from database.models import AdminActionLog, Worker, WorkerSession
from services import foreman_service, telegram_service
from services.admin_roles import NOTHING_TO_RESET, TABLET_DOOR_WINDOW
from services.auth_service import (
    PROMOTED_NEEDS_A_KEEPER,
    PROMOTED_NEEDS_THE_TABLET,
    RESET_NEEDS_A_KEEPER,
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


async def _promote(client, auth_cookie, make_worker, worker: Worker, role: str = "senior"):
    director = await make_worker("super_admin")
    resp = await client.put(
        f"/api/v1/admin/worker/{worker.id}/role",
        json={"system_role": role},
        headers=auth_cookie(director),
    )
    assert resp.status_code == 200, resp.text
    return director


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

    resp = await client.post(PROMOTION_PASSWORD, json={"new_password": NEW_PASSWORD}, headers=phone)

    assert resp.status_code == 200, resp.text
    assert resp.json()["step"] == "telegram"
    assert resp.json()["ended"] >= 1
    assert "worker_code" in resp.cookies, "the session is re-minted for the post"
    row = await _reload(db, welder.id)
    assert verify_secret(NEW_PASSWORD, row.password_hash)
    assert row.first_password_open_until is None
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

    resp = await client.post(
        PROMOTION_PASSWORD, json={"new_password": NEW_PASSWORD}, headers={**phone, **WAN}
    )

    assert resp.status_code == 403
    assert resp.json()["detail"] == FLOOR_PROOF_REFUSAL
    assert (await _reload(db, welder.id)).password_hash is None


async def test_a_short_password_is_refused_with_the_rule(
    client, make_worker, auth_cookie, device_cookie
):
    welder = await make_worker("worker")
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    resp = await client.post(PROMOTION_PASSWORD, json={"new_password": "1234"}, headers=phone)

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

    resp = await client.post(PROMOTION_PASSWORD, json={"new_password": NEW_PASSWORD}, headers=phone)

    assert resp.status_code == 409
    assert resp.json()["detail"] == "Пароль уже є — увійдіть з ним"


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

    resp = await client.post(PROMOTION_PASSWORD, json={"new_password": NEW_PASSWORD}, headers=phone)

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
    resp = await client.post(PROMOTION_PASSWORD, json={"new_password": NEW_PASSWORD}, headers=phone)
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


async def test_a_bound_chat_confirms_the_new_session(
    client, db, make_worker, auth_cookie, device_cookie, monkeypatch
):
    asked: list[str] = []

    async def deliver(chat_id, confirm_token):
        asked.append(str(chat_id))
        return True

    monkeypatch.setattr(foreman_service, "send_tg_confirmation", deliver)
    welder = await make_worker("worker", tg_chat_id="1000099")
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    resp = await client.post(PROMOTION_PASSWORD, json={"new_password": NEW_PASSWORD}, headers=phone)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["step"] == "confirm"
    poll = body["poll_token"]
    assert asked == ["1000099"]
    assert (await _reload(db, welder.id)).token_version == 1
    # Every cookie the person held dies, the one that set the password included.
    assert (await client.get(PROMOTION, headers=phone)).status_code == 401
    assert 'worker_code=""' in resp.headers.get(
        "set-cookie", ""
    ) or "Max-Age=0" in resp.headers.get("set-cookie", "")

    # The button in the chat, pressed.
    await redis_client.set(
        f"auth_session:{poll}", json.dumps({"foreman_id": welder.id, "status": "approved"})
    )
    approved = await client.post(f"/api/v1/foreman/auth-status/{poll}")

    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert (await client.get("/api/v1/auth/profile", headers=_cookie(approved))).status_code == 200


async def test_a_message_telegram_refuses_saves_nothing(
    client, db, make_worker, auth_cookie, device_cookie, monkeypatch
):
    async def refuse(chat_id, confirm_token):
        return False

    monkeypatch.setattr(foreman_service, "send_tg_confirmation", refuse)
    welder = await make_worker("worker", tg_chat_id="1000098")
    welder_id = welder.id
    phone = await device_cookie(welder)
    await _promote(client, auth_cookie, make_worker, welder)

    resp = await client.post(PROMOTION_PASSWORD, json={"new_password": NEW_PASSWORD}, headers=phone)

    assert resp.status_code == 502, resp.text
    # What the production `get_db` does on the way out of a raised route; the
    # test's shared session has no such exit.
    await db.rollback()
    row = await _reload(db, welder_id)
    assert row.password_hash is None
    assert row.token_version == 0
    assert (await client.get(PROMOTION, headers=phone)).status_code == 200


# ---------------------------------------------------------------------------
# No cookie: the plant's tablet, behind a bound chat or a keeper («Х-4b»)
# ---------------------------------------------------------------------------


async def test_a_bare_number_is_answered_as_a_strangers(client, make_worker, auth_cookie):
    phone = _phone()
    welder = await make_worker("worker", phone=phone)
    await _promote(client, auth_cookie, make_worker, welder)

    promoted = await client.post("/api/v1/auth/identify", json={"contact": phone})
    stranger = await client.post("/api/v1/auth/identify", json={"contact": _phone()})

    assert promoted.status_code == 200, promoted.text
    assert promoted.json() == stranger.json()


def _unlock_recorder(monkeypatch) -> list[str]:
    """Record tablet unlocks, and stand a live socket up for «tablet-1».

    The pending door spends the code at a tablet that must be on its socket
    now, the way a worker's login does; a test tablet has no socket of its own.
    """
    unlocked: list[str] = []

    async def unlock(session_id, *args, **kwargs):
        unlocked.append(session_id)
        return True

    monkeypatch.setattr(manager, "send_auth_success", unlock)
    monkeypatch.setitem(manager.tablet_to_ws, "tablet-1", object())
    return unlocked


async def _tablet_code() -> str:
    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")
    return session_id


def _chat() -> str:
    return str(1_100_000 + uuid.uuid4().int % 800_000)


async def _at_tablet(client, phone: str, session_id: str):
    return await client.post(
        "/api/v1/auth/identify", json={"contact": phone, "session_id": session_id}
    )


async def _login(client, phone: str, session_id: str):
    return await client.post(
        "/api/v1/auth/login", json={"session_id": session_id, "contact_info": phone}
    )


async def test_the_tablet_lets_a_chat_bound_person_in_and_spends_the_code(
    client, make_worker, auth_cookie, monkeypatch
):
    # The reset manager: the chat is bound, so the bot's button will prove the
    # person after the password is typed.
    unlocked = _unlock_recorder(monkeypatch)
    phone = _phone()
    senior = await make_worker(
        "senior", phone=phone, tg_chat_id=_chat(), password_hash=hash_secret("старий-пароль-1")
    )
    director = await make_worker("super_admin")
    reset = await client.post(
        f"/api/v1/admin/worker/{senior.id}/reset-password", headers=auth_cookie(director)
    )
    assert reset.status_code == 200, reset.text
    session_id = await _tablet_code()

    seen = await _at_tablet(client, phone, session_id)
    assert seen.status_code == 200, seen.text
    assert seen.json()["outcome"] == "promoted"
    assert seen.json()["login_ticket"] is None
    assert seen.json()["telegram_ticket"] is None
    assert seen.json()["password_reset"] is True

    login = await _login(client, phone, session_id)

    assert login.status_code == 200, login.text
    assert f"Max-Age={ACCESS_TOKEN_EXPIRE_MINUTES * 60}" in login.headers["set-cookie"]
    # The tablet is not unlocked for printing, and the code is spent.
    assert unlocked == []
    assert await manager.get_valid_session(session_id) is None
    again = await _login(client, phone, session_id)
    assert again.status_code == 401, again.text
    state = await client.get(PROMOTION, headers=_cookie(login))
    assert state.json()["step"] == "password"
    assert state.json()["reset"] is True


async def test_the_tablet_is_a_workers_door_for_a_promoted_person_with_no_chat(
    client, make_worker, auth_cookie, monkeypatch
):
    # The security finding of 08.10.2026: a QR alone proves only that somebody
    # on the plant network knows the number.
    unlocked = _unlock_recorder(monkeypatch)
    phone = _phone()
    welder = await make_worker("worker", phone=phone)
    await _promote(client, auth_cookie, make_worker, welder)
    session_id = await _tablet_code()

    seen = await _at_tablet(client, phone, session_id)
    assert seen.status_code == 200, seen.text
    assert seen.json()["outcome"] == "telegram"
    assert seen.json()["login_ticket"] is None
    assert seen.json()["telegram_ticket"] is not None

    login = await _login(client, phone, session_id)

    assert login.status_code == 403, login.text
    assert login.json()["detail"] == PROMOTED_NEEDS_A_KEEPER
    assert "set-cookie" not in login.headers
    assert unlocked == []
    assert await manager.get_valid_session(session_id) is not None


async def test_a_keeper_opens_the_tablet_for_fifteen_minutes_and_once(
    client, db, make_worker, auth_cookie, monkeypatch
):
    unlocked = _unlock_recorder(monkeypatch)
    phone = _phone()
    welder = await make_worker("worker", phone=phone)
    director = await _promote(client, auth_cookie, make_worker, welder)

    opened = await client.post(
        f"/api/v1/admin/worker/{welder.id}/reopen-first-password", headers=auth_cookie(director)
    )

    assert opened.status_code == 200, opened.text
    assert opened.json()["data"]["tablet"] is True
    row = await _reload(db, welder.id)
    left = as_aware(row.first_password_open_until) - now_kyiv()
    assert TABLET_DOOR_WINDOW - timedelta(minutes=1) < left <= TABLET_DOOR_WINDOW
    journal = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.description.like(f"Відчинив планшет для '{welder.full_name}'%")
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(journal) == 1

    # The stamp opens the tablet and nothing else: a bare number is still a
    # stranger's, so the hour does not come back through the column.
    bare = await client.post("/api/v1/auth/identify", json={"contact": phone})
    stranger = await client.post("/api/v1/auth/identify", json={"contact": _phone()})
    assert bare.json() == stranger.json()

    session_id = await _tablet_code()
    seen = await _at_tablet(client, phone, session_id)
    assert seen.json()["outcome"] == "promoted"
    assert seen.json()["login_ticket"] is None

    login = await _login(client, phone, session_id)

    assert login.status_code == 200, login.text
    assert unlocked == []
    assert (await _reload(db, welder.id)).first_password_open_until is None
    assert await manager.get_valid_session(session_id) is None
    state = await client.get(PROMOTION, headers=_cookie(login))
    assert state.json()["step"] == "password"

    # Once: the next code meets the shut door.
    second = await _login(client, phone, await _tablet_code())
    assert second.status_code == 403, second.text
    assert second.json()["detail"] == PROMOTED_NEEDS_A_KEEPER


async def test_a_keepers_stamp_that_ran_out_opens_nothing(
    client, db, make_worker, auth_cookie, monkeypatch
):
    _unlock_recorder(monkeypatch)
    phone = _phone()
    welder = await make_worker("worker", phone=phone)
    await _promote(client, auth_cookie, make_worker, welder)
    await db.execute(
        update(Worker)
        .where(Worker.id == welder.id)
        .values(first_password_open_until=now_kyiv() - timedelta(minutes=1))
    )
    await db.flush()

    login = await _login(client, phone, await _tablet_code())

    assert login.status_code == 403, login.text
    assert login.json()["detail"] == PROMOTED_NEEDS_A_KEEPER


async def test_a_ticket_from_before_the_reset_never_sets_a_plant_password(
    client, db, make_worker, auth_cookie
):
    # The review of 09.10.2026: a login ticket minted while the account still
    # had its password lives ten minutes and survives a reset. With the
    # keeper's stamp after it, set-first-password must still refuse a plant
    # account — the stamp opens the tablet and nothing else.
    phone = _phone()
    senior = await make_worker("senior", phone=phone, tg_chat_id=None)
    director = await make_worker("super_admin")
    seen = await client.post("/api/v1/auth/identify", json={"contact": phone})
    assert seen.json()["outcome"] == "management"
    ticket = seen.json()["login_ticket"]
    assert ticket

    reset = await client.post(
        f"/api/v1/admin/worker/{senior.id}/reset-password", headers=auth_cookie(director)
    )
    assert reset.status_code == 200, reset.text
    opened = await client.post(
        f"/api/v1/admin/worker/{senior.id}/reopen-first-password", headers=auth_cookie(director)
    )
    assert opened.status_code == 200, opened.text
    assert opened.json()["data"]["tablet"] is True

    refused = await client.post(
        "/api/v1/auth/set-first-password",
        json={"ticket": ticket, "password": "чужий-пароль-123"},
    )

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == RESET_NEEDS_A_KEEPER
    row = await _reload(db, senior.id)
    assert row.password_hash is None
    # The keeper's fifteen minutes are still the person's, at the tablet.
    assert row.first_password_open_until is not None


async def test_a_reset_of_nothing_is_refused_and_keeps_the_phone(
    client, db, make_worker, auth_cookie, device_cookie
):
    # A promoted person with no password and no chat: the reset would take
    # nothing and end the one cookie that is about to ask for the password.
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


async def test_without_a_session_the_login_names_the_tablet_or_the_keeper(
    client, db, make_worker, auth_cookie
):
    # The route never gets this far without a live code — `require_qr_session`
    # refuses first — so the sentences are pinned on the service, where a
    # second caller without a session would meet them.
    no_chat = _phone()
    welder = await make_worker("worker", phone=no_chat)
    await _promote(client, auth_cookie, make_worker, welder)
    with pytest.raises(HTTPException) as refused:
        await process_login(no_chat, db)
    assert refused.value.status_code == 403
    assert refused.value.detail == PROMOTED_NEEDS_A_KEEPER

    with_chat = _phone()
    await make_worker(
        "senior", phone=with_chat, tg_chat_id=_chat(), password_hash=None, pin_code=None
    )
    with pytest.raises(HTTPException) as refused:
        await process_login(with_chat, db)
    assert refused.value.detail == PROMOTED_NEEDS_THE_TABLET

    reset = _phone()
    await make_worker(
        "senior",
        phone=reset,
        tg_chat_id=None,
        password_hash=None,
        pin_code=None,
        password_reset_required=True,
        # The fixture stamps an hour on a credential-less management row; a
        # reset plant account carries none.
        first_password_open_until=None,
    )
    with pytest.raises(HTTPException) as refused:
        await process_login(reset, db)
    assert refused.value.detail == RESET_NEEDS_A_KEEPER


async def test_this_is_not_me_takes_the_tablet_password_off(
    client, db, make_worker, auth_cookie, device_cookie, monkeypatch
):
    # «Х-4b»: whoever typed the password at the tablet may not have been the
    # owner, and the owner's own button is the repair.
    sent: list[tuple[str, str]] = []

    async def record(chat_id, text, **kwargs):
        sent.append((str(chat_id), text))
        return True

    tokens: list[str] = []

    async def deliver(chat_id, confirm_token):
        tokens.append(confirm_token)
        return True

    monkeypatch.setattr(foreman_service, "send_tg_confirmation", deliver)
    welder = await make_worker("worker", tg_chat_id=_chat())
    phone = await device_cookie(welder)
    keeper = await make_worker("super_admin", tg_chat_id=_chat())
    await _promote(client, auth_cookie, make_worker, welder)
    resp = await client.post(PROMOTION_PASSWORD, json={"new_password": NEW_PASSWORD}, headers=phone)
    assert resp.status_code == 200, resp.text
    poll = resp.json()["poll_token"]
    monkeypatch.setattr(telegram_service, "send_message", record)

    denied = await client.post(f"/api/v1/foreman/deny-auth/{tokens[0]}")

    assert denied.status_code == 200, denied.text
    row = await _reload(db, welder.id)
    assert row.password_hash is None
    assert row.pin_code is None
    assert row.password_reset_required is True
    status = await client.post(f"/api/v1/foreman/auth-status/{poll}")
    assert status.json()["status"] == "denied"
    journal = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == welder.full_name,
                    AdminActionLog.description
                    == "Відхилив у Telegram пароль, придуманий на планшеті",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(journal) == 1
    to_keeper = [text for chat, text in sent if chat == keeper.tg_chat_id]
    assert any("Пароль відхилено" in text for text in to_keeper)


async def test_an_ordinary_denial_leaves_the_password_alone(client, db, make_worker, monkeypatch):
    # The management door's own 2FA: «Ні» refuses the login and nothing else.
    tokens: list[str] = []

    async def deliver(chat_id, confirm_token):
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
