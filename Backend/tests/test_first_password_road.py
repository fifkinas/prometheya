"""One road to a password for every password account («СК-54», plan P-187.4).

The owner's card «В-146» = «a» (11.12.2026): a person on a password post who has
no password gets one way to it, the same for an outside partner and a plant
account. The keeper (rank 5 and up holding `manage_system`) resets the
password, promotes the person, or presses «Відкрити вікно для пароля»; each of
these opens the hour and answers six digits once, and the keeper reads them to
the person, who types the number, the code and a new password on the site.

What is given up, and pinned here as gone: the switch «Вхід без QR-коду», the
fifteen minutes at a table's screen, and the hall branch of the first password.
A structural test keeps the retired column unread.

Nothing reaches Telegram: the conftest stub, or a recorder over the same
`send_message`. People are fictional.
"""

import re
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, text

from core.passwords import hash_secret, verify_secret
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from database.models import Worker
from services import sign_in_standing as sis
from services import telegram_service
from services.admin_roles import WINDOW_KEEPER_REFUSAL
from services.auth_service import (
    FIRST_WINDOW_CODE_FAILS_PREFIX,
    FIRST_WINDOW_CODE_MAX_FAILS,
    FIRST_WINDOW_CODE_PREFIX,
    FIRST_WINDOW_CODE_REFUSAL,
    PROMOTED_BY_A_CODE,
    RESET_BY_A_CODE,
    first_password_code_matches,
    issue_first_password_code,
    spend_first_password_code,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

IDENTIFY = "/api/v1/auth/identify"
SET_FIRST = "/api/v1/auth/set-first-password"
NEW_PASSWORD = "один-шлях-2026"
BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis():
    # Every request here comes from one address, and Redis outlives the test.
    await redis_client.connection_pool.disconnect()
    for pattern in (
        "rl:worker_password*",
        "rl:auth_identify*",
        "rl:set_first_password*",
        f"{FIRST_WINDOW_CODE_PREFIX}*",
        f"{FIRST_WINDOW_CODE_FAILS_PREFIX}*",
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


def _phone() -> str:
    return f"+38067{uuid.uuid4().int % 10_000_000:07d}"


def _chat() -> str:
    return str(3_200_000_000 + uuid.uuid4().int % 1_000_000_000)


async def _reload(db, worker_id: int) -> Worker:
    return (
        await db.execute(
            select(Worker).where(Worker.id == worker_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _partner_bundle(db) -> str:
    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return code


async def _passwordless(db, make_worker, kind: str) -> Worker:
    """A password account with no password and no hour: a partner or a plant account."""
    common = {
        "phone": _phone(),
        "password_hash": None,
        "first_password_open_until": None,
        "tg_chat_id": None,
    }
    if kind == "partner":
        return await make_worker(
            await _partner_bundle(db), specialization="order_manager", **common
        )
    return await make_worker("senior", **common)


def _keeper_for(kind: str) -> str:
    # «У-1»: only the programmer acts on the partner's card.
    return "programmer" if kind == "partner" else "shift_lead"


async def _identify(client, phone: str):
    resp = await client.post(IDENTIFY, json={"contact": phone})
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _set_first(client, ticket: str, code: str, password: str = NEW_PASSWORD):
    return await client.post(SET_FIRST, json={"ticket": ticket, "password": password, "code": code})


# ---------------------------------------------------------------------------
# One road, the same for a partner and a plant account
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["partner", "plant"])
async def test_one_road_for_a_partner_and_a_plant_account_alike(
    client, db, make_worker, auth_cookie, kind
):
    person = await _passwordless(db, make_worker, kind)
    keeper = await make_worker(_keeper_for(kind))

    # Shut: the number answers exactly as a stranger's.
    assert await _identify(client, person.phone) == await _identify(client, _phone())

    opened = await client.post(
        f"/api/v1/admin/worker/{person.id}/reopen-first-password", headers=auth_cookie(keeper)
    )
    assert opened.status_code == 200, opened.text
    code = opened.json()["data"]["code"]

    seen = await _identify(client, person.phone)
    assert seen["outcome"] == "promoted"
    assert seen["login_ticket"]
    resp = await _set_first(client, seen["login_ticket"], code)

    assert resp.status_code == 200, resp.text
    row = await _reload(db, person.id)
    assert verify_secret(NEW_PASSWORD, row.password_hash)
    assert row.first_password_open_until is None
    assert not await redis_client.exists(f"{FIRST_WINDOW_CODE_PREFIX}{person.id}")


async def test_the_hour_alone_sets_nothing_without_the_code(client, db, make_worker):
    # The fixture's open hour with no code minted: the phone number alone.
    person = await make_worker("senior", phone=_phone(), password_hash=None)

    seen = await _identify(client, person.phone)
    assert seen["outcome"] == "promoted"
    resp = await _set_first(client, seen["login_ticket"], "123456")

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == FIRST_WINDOW_CODE_REFUSAL
    assert (await _reload(db, person.id)).password_hash is None


async def test_a_table_code_is_no_door_for_a_passwordless_account(
    client, db, make_worker, monkeypatch
):
    """The hall's fifteen minutes («Х-4b») are gone: a table's code proves
    only that somebody on the plant network knows the number."""
    from services.ws_manager import manager

    monkeypatch.setattr(manager, "send_auth_success", lambda *a, **k: None)
    monkeypatch.setitem(manager.screen_to_ws, "tablet-1", object())
    person = await make_worker("senior", phone=_phone(), password_hash=None, tg_chat_id=_chat())
    session_id = f"qr-{uuid.uuid4().hex[:8]}"
    await manager.sessions.assign(session_id, "tablet-1")

    login = await client.post(
        "/api/v1/auth/login", json={"session_id": session_id, "contact_info": person.phone}
    )

    assert login.status_code == 403, login.text
    assert login.json()["detail"] == PROMOTED_BY_A_CODE
    assert "set-cookie" not in login.headers


# ---------------------------------------------------------------------------
# No hour without a keeper
# ---------------------------------------------------------------------------


async def test_no_hour_without_a_keeper(client, db, make_worker, auth_cookie):
    person = await _passwordless(db, make_worker, "plant")
    for role in ("hr", "sub_admin"):
        actor = await make_worker(role)
        opened = await client.post(
            f"/api/v1/admin/worker/{person.id}/reopen-first-password", headers=auth_cookie(actor)
        )
        assert opened.status_code == 403, opened.text

    not_a_keeper = await make_worker("shift_lead", revoked_permissions=["manage_system"])
    from services.admin_roles import reopen_first_password_window

    with pytest.raises(HTTPException) as refused:
        await reopen_first_password_window(db, person.id, not_a_keeper)
    assert refused.value.detail == WINDOW_KEEPER_REFUSAL
    assert (await _reload(db, person.id)).first_password_open_until is None

    # The card names whose step it is.
    card = await sis.card(db, person, await make_worker("hr"))
    assert card["road"] == "window_shut"
    assert card["next_step"]["actor"] == "keeper"


# ---------------------------------------------------------------------------
# The reset returns the code, once
# ---------------------------------------------------------------------------


async def test_the_reset_returns_the_code_once(client, db, make_worker, auth_cookie, outbox):
    person = await make_worker(
        "senior", phone=_phone(), tg_chat_id=_chat(), password_hash=hash_secret("забутий-1")
    )
    director = await make_worker("super_admin")

    reset = await client.post(
        f"/api/v1/admin/worker/{person.id}/reset-password", headers=auth_cookie(director)
    )

    assert reset.status_code == 200, reset.text
    data = reset.json()["data"]
    assert re.fullmatch(r"\d{6}", data["code"])
    assert data["open_until"]
    # Only a digest stays behind: the six digits are in this answer alone.
    stored = await redis_client.get(f"{FIRST_WINDOW_CODE_PREFIX}{person.id}")
    assert stored and data["code"] not in str(stored)
    # The person's own chat is told the code road, never the hall.
    to_person = [body for chat, body in outbox.sent if chat == person.tg_chat_id]
    assert len(to_person) == 1 and RESET_BY_A_CODE in to_person[0]


# ---------------------------------------------------------------------------
# A lost code is replaced at once (review F1)
# ---------------------------------------------------------------------------


async def test_a_new_code_while_one_is_live_kills_the_old_and_sets_the_password(
    client, db, make_worker, auth_cookie
):
    person = await _passwordless(db, make_worker, "plant")
    keeper = await make_worker("shift_lead")
    url = f"/api/v1/admin/worker/{person.id}/reopen-first-password"
    old = (await client.post(url, headers=auth_cookie(keeper))).json()["data"]["code"]
    wrong = f"{(int(old) + 1) % 1_000_000:06d}"
    assert await first_password_code_matches(person.id, wrong) is False

    again = await client.post(url, headers=auth_cookie(keeper))

    assert again.status_code == 200, again.text
    new = again.json()["data"]["code"]
    assert await redis_client.get(f"{FIRST_WINDOW_CODE_FAILS_PREFIX}{person.id}") is None
    ticket = (await _identify(client, person.phone))["login_ticket"]
    if new != old:
        stale = await _set_first(client, ticket, old)
        assert stale.status_code == 403, stale.text
        assert stale.json()["detail"] == FIRST_WINDOW_CODE_REFUSAL
    made = await _set_first(client, ticket, new)
    assert made.status_code == 200, made.text
    assert verify_secret(NEW_PASSWORD, (await _reload(db, person.id)).password_hash)


async def test_a_non_keeper_gets_no_new_code_either(client, db, make_worker, auth_cookie):
    person = await _passwordless(db, make_worker, "plant")
    keeper = await make_worker("shift_lead")
    url = f"/api/v1/admin/worker/{person.id}/reopen-first-password"
    code = (await client.post(url, headers=auth_cookie(keeper))).json()["data"]["code"]

    refused = await client.post(url, headers=auth_cookie(await make_worker("hr")))

    assert refused.status_code == 403, refused.text
    assert await first_password_code_matches(person.id, code) is True


# ---------------------------------------------------------------------------
# The peek: the promotion screen's check that consumes nothing (review F2)
# ---------------------------------------------------------------------------


async def test_a_right_peek_consumes_nothing(make_worker):
    person = await make_worker("hr", password_hash=None)
    code = await issue_first_password_code(person.id)

    assert await first_password_code_matches(person.id, code) is True
    assert await first_password_code_matches(person.id, code) is True
    assert await spend_first_password_code(person.id, code) is True
    assert await first_password_code_matches(person.id, code) is False


async def test_the_peek_counts_misses_and_five_kill_the_code(make_worker):
    person = await make_worker("hr", password_hash=None)
    code = await issue_first_password_code(person.id)
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"

    for _ in range(FIRST_WINDOW_CODE_MAX_FAILS):
        assert await first_password_code_matches(person.id, wrong) is False

    assert await first_password_code_matches(person.id, code) is False
    assert await redis_client.get(f"{FIRST_WINDOW_CODE_PREFIX}{person.id}") is None


# ---------------------------------------------------------------------------
# The code dies at five
# ---------------------------------------------------------------------------


async def test_the_code_dies_at_five(client, db, make_worker, auth_cookie):
    person = await _passwordless(db, make_worker, "plant")
    keeper = await make_worker("shift_lead")
    opened = await client.post(
        f"/api/v1/admin/worker/{person.id}/reopen-first-password", headers=auth_cookie(keeper)
    )
    code = opened.json()["data"]["code"]
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    ticket = (await _identify(client, person.phone))["login_ticket"]

    for _ in range(FIRST_WINDOW_CODE_MAX_FAILS):
        missed = await _set_first(client, ticket, wrong)
        assert missed.status_code == 403, missed.text

    late = await _set_first(client, ticket, code)
    assert late.status_code == 403, late.text
    assert (await _reload(db, person.id)).password_hash is None
    card = await sis.card(db, person, keeper)
    assert card["road"] == "code_dead"
    assert card["line"] == sis.CODE_DEAD_BY_MISSES
    # The keeper gives a new one: a dead code is no reason to wait.
    fresh = await client.post(
        f"/api/v1/admin/worker/{person.id}/reopen-first-password", headers=auth_cookie(keeper)
    )
    assert fresh.status_code == 200, fresh.text


# ---------------------------------------------------------------------------
# A promotion opens the hour by the promoter's rank
# ---------------------------------------------------------------------------


async def test_a_keepers_promotion_opens_the_hour_and_answers_the_code(
    client, db, make_worker, auth_cookie, outbox
):
    person = await make_worker("worker", phone=_phone(), tg_chat_id=_chat())
    keeper = await make_worker("shift_lead")

    resp = await client.put(
        f"/api/v1/admin/worker/{person.id}/role",
        json={"system_role": "senior"},
        headers=auth_cookie(keeper),
    )

    assert resp.status_code == 200, resp.text
    hour = resp.json()["first_password"]
    assert re.fullmatch(r"\d{6}", hour["code"])
    row = await _reload(db, person.id)
    assert row.first_password_open_until is not None
    assert any(PROMOTED_BY_A_CODE in body for chat, body in outbox.sent if chat == row.tg_chat_id)


async def test_a_promotion_below_the_keeper_opens_nothing(client, db, make_worker, auth_cookie):
    person = await make_worker("worker", phone=_phone())
    # HR was this actor until «Ж-13» took `assign_roles` off her bundle and
    # made a senior bundle the key's: a foreman handed both rights by name is
    # the same shape, below the keeper (rank 5 and MANAGE_SYSTEM).
    lead = await make_worker(
        "sub_admin", granted_permissions=["assign_roles", "assign_office_posts"]
    )

    resp = await client.put(
        f"/api/v1/admin/worker/{person.id}/role",
        json={"system_role": "senior"},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["first_password"] is None
    row = await _reload(db, person.id)
    assert row.first_password_open_until is None
    card = await sis.card(db, row, lead)
    assert card["road"] == "window_shut"
    assert card["next_step"] == {"actor": "keeper", "text": sis.STEP_WINDOW_SHUT_OTHER}


async def test_a_move_onto_a_qr_post_closes_the_hour(client, db, make_worker, auth_cookie):
    person = await make_worker(
        "senior", phone=_phone(), password_hash=None, first_password_open_until=None
    )
    keeper = await make_worker("shift_lead")
    await client.post(
        f"/api/v1/admin/worker/{person.id}/reopen-first-password", headers=auth_cookie(keeper)
    )

    resp = await client.put(
        f"/api/v1/admin/worker/{person.id}/role",
        json={"system_role": "worker"},
        headers=auth_cookie(keeper),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["first_password"] is None
    assert (await _reload(db, person.id)).first_password_open_until is None


# ---------------------------------------------------------------------------
# Structure: the retired switch stays unread, the screens say the one road
# ---------------------------------------------------------------------------


def test_nothing_under_backend_reads_the_retired_switch():
    """`workers.entry_without_qr` stays in the schema, unread («СК-54»).

    The model declares it, the migrations made it, and `worker_merge`
    names its fate in `CARD_FATES`; nothing else may read or write it.
    """
    allowed = {
        BACKEND / "database" / "models.py",
        BACKEND / "services" / "worker_merge.py",
        Path(__file__).resolve(),
    }
    readers = []
    for path in BACKEND.rglob("*.py"):
        parts = set(path.relative_to(BACKEND).parts)
        if parts & {"alembic", ".venv", "venv", "__pycache__", ".mypy_cache"}:
            continue
        if path.resolve() in allowed:
            continue
        if "entry_without_qr" in path.read_text(encoding="utf-8"):
            readers.append(str(path.relative_to(BACKEND)))
    assert readers == []
    merge = (BACKEND / "services" / "worker_merge.py").read_text(encoding="utf-8")
    assert merge.count("entry_without_qr") == 1
    assert not (BACKEND / "services" / "entry_without_qr.py").exists()


def test_the_screens_carry_the_one_road_sentences():
    """The owner's sentences, word for word, where the frontend keeps them."""
    source = REPO / "Frontend" / "src" / "features" / "auth" / "signInWords.ts"
    if not source.is_file():
        pytest.skip("Frontend/ is not in the backend image: run pytest from a checkout")
    words = source.read_text(encoding="utf-8")
    for sentence in (
        "Після скидання картка покаже код: прочитайте його людині, і вона придумає "
        "новий пароль на сайті.",
        "Читайте код лише людині, яку впізнаєте: особисто або знайомим голосом.",
        "Вас підвищено: тепер ви входите за паролем. Придумайте його тут. Код вам "
        "прочитає керівник зміни або директор.",
        "Працюєте в офісі й входите за паролем? Перевірте номер. Якщо він правильний, "
        "пароля зараз немає: керівник зміни або директор відкриє вам вікно для нового "
        "пароля і прочитає код. Вхід з дому за паролем - лише для працівників цеху.",
    ):
        flat = re.sub(r"'\s*\+\s*'", "", words)
        assert sentence in flat, sentence


def test_the_hall_door_and_its_fifteen_minutes_are_gone():
    # The code's hour is the only clock on a first password now.
    from services import admin_roles, auth_service

    for name in ("TABLET_DOOR_WINDOW", "remote_first_password", "keeper_window_open"):
        assert not hasattr(auth_service, name), name
    assert not hasattr(admin_roles, "_open_the_tablet")
