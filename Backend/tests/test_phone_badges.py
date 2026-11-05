"""«Мій бейдж» on the phone («Т-7», P-7, P-63): a code that lives one read or ninety seconds.

The director refused laminated cards, so the phone is the badge. What these tests
hold it to: the code is never kept in the clear, it seats once and dies, the
printed badge keeps working beside it (a Redis outage included), and the code
cannot be bought from a shared screen or minted for somebody else.

What a spent code answers at the second step of a seat («Пересісти сюди», «КЯ-7»'s
release) is the plan's open P-70, so nothing here holds those two steps to a verdict.
"""

import asyncio
import logging
import re
import uuid

import pytest
import pytest_asyncio
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import select

from core import badges
from core.redis_client import redis_client
from core.security import TABLE_SESSION_NO_PROFILE, create_kiosk_token
from core.timeutils import now_kyiv
from database.models import WorkerBadge, WorkerJournalEntry, WorkerSession, Workplace
from services import phone_badges, self_profile, worker_badges
from services.ws_manager import manager

pytestmark = pytest.mark.db

MY_BADGE = "/api/v1/auth/my-badge"
PROFILE = "/api/v1/auth/profile"
STATION_BADGE = "/api/v1/auth/station-badge"
PRINTED = "4172093856102938475610293"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "бейдж-тест")


@pytest_asyncio.fixture(autouse=True)
async def fresh_budgets():
    for prefix in ("rl:station_badge*", "rl:my_badge*"):
        async for key in redis_client.scan_iter(prefix):
            await redis_client.delete(key)


def station() -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


async def make_workplace(db) -> Workplace:
    workplace = Workplace(
        code=f"b_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def mint(client, headers: dict) -> str:
    resp = await client.get(MY_BADGE, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["code"]


async def scan(client, code: str, table: Workplace):
    return await client.post(
        STATION_BADGE, json={"code": code, "workplace_code": table.code}, headers=station()
    )


async def journal_lines(db) -> list[str]:
    return list((await db.execute(select(WorkerJournalEntry.details))).scalars().all())


async def live_keys() -> list[str]:
    return [key async for key in redis_client.scan_iter(f"{phone_badges.KEY_PREFIX}*")]


# --------------------------------------------------------------------------
# Minting
# --------------------------------------------------------------------------


async def test_the_answer_is_a_fresh_code_kept_only_as_its_hash(client, make_worker, auth_cookie):
    worker = await make_worker("worker")

    resp = await client.get(MY_BADGE, headers=auth_cookie(worker))

    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    data = resp.json()["data"]
    assert re.fullmatch(r"[0-9]{25}", data["code"])
    assert data["expires_at"]
    key = f"{phone_badges.KEY_PREFIX}{badges.badge_hash(data['code'])}"
    assert await redis_client.get(key) == str(worker.id)
    assert 80 <= await redis_client.ttl(key) <= 90
    assert all(data["code"] not in live for live in await live_keys())


async def test_two_asks_are_two_codes(client, make_worker, auth_cookie):
    headers = auth_cookie(await make_worker("worker"))

    assert await mint(client, headers) != await mint(client, headers)


async def test_a_table_session_cannot_mint(client, db, make_worker):
    """A rule named in the code: a badge at a shared screen must not buy credentials."""
    worker = await make_worker("worker")
    db.add(
        WorkerBadge(
            worker_id=worker.id, token_hash=badges.badge_hash(PRINTED), issued_at=now_kyiv()
        )
    )
    await db.flush()
    table = await make_workplace(db)
    seated = await scan(client, PRINTED, table)
    assert seated.status_code == 200, seated.text
    cookie = {"Cookie": f"worker_code={seated.cookies['worker_code']}"}
    before = await live_keys()

    resp = await client.get(MY_BADGE, headers=cookie)

    assert resp.status_code == 403
    assert resp.json()["detail"] == TABLE_SESSION_NO_PROFILE
    assert await live_keys() == before


@pytest.mark.parametrize("role", ["senior", "sub_admin", "super_admin"])
async def test_an_account_with_a_password_has_no_phone_badge(
    client, make_worker, auth_cookie, role
):
    """P-63's test, the server's half: the button is absent because the route refuses."""
    headers = auth_cookie(await make_worker(role))

    refused = await client.get(MY_BADGE, headers=headers)
    profile = await client.get(PROFILE, headers=headers)

    assert refused.status_code == 403
    assert refused.json()["detail"] == phone_badges.MANAGEMENT_LOGIN_REFUSED
    assert profile.json()["profile"]["phone_badge"] is False


async def test_the_profile_offers_it_to_a_worker(client, make_worker, auth_cookie):
    worker = await make_worker("worker")

    profile = (await client.get(PROFILE, headers=auth_cookie(worker))).json()["profile"]

    assert profile["phone_badge"] is True
    assert profile["worker_id"] == worker.id
    assert profile["photo_version"] is None


async def test_the_profile_and_its_edit_carry_the_photo_version(
    client, make_worker, auth_cookie, monkeypatch
):
    """The screen keeps an edit's answer as its copy, so the face must not vanish with it."""
    worker = await make_worker("worker")
    headers = auth_cookie(worker)

    async def versions(db, ids):
        return {worker.id: 7}

    monkeypatch.setattr(self_profile, "photo_versions", versions)

    read = await client.get(PROFILE, headers=headers)
    edited = await client.patch(PROFILE, json={"email": None}, headers=headers)

    assert read.json()["profile"]["photo_version"] == 7
    assert edited.json()["profile"]["photo_version"] == 7


async def test_nobody_mints_for_the_person_they_are_viewing(client, make_worker, device_cookie):
    """`get_current_user` answers a view-as session with the target, and a GET passes it."""
    director = await make_worker("super_admin")
    target = await make_worker("worker")
    headers = await device_cookie(director)
    entered = await client.post(f"/api/v1/admin/view-as/{target.id}", headers=headers)
    assert entered.status_code == 200, entered.text
    both = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies['view_as']}"}
    before = await live_keys()

    refused = await client.get(MY_BADGE, headers=both)
    profile = await client.get(PROFILE, headers=both)

    assert refused.status_code == 403
    assert refused.json()["detail"] == phone_badges.VIEW_AS_REFUSED
    assert await live_keys() == before
    assert profile.json()["profile"]["unique_code"] == target.unique_code
    assert profile.json()["profile"]["phone_badge"] is False


async def test_a_redis_that_does_not_answer_is_a_sentence_not_a_500(
    client, make_worker, auth_cookie, monkeypatch
):
    async def down(*args, **kwargs):
        raise RedisConnectionError("connection refused")

    monkeypatch.setattr(redis_client, "set", down)

    resp = await client.get(MY_BADGE, headers=auth_cookie(await make_worker("worker")))

    assert resp.status_code == 503
    assert resp.json()["detail"] == phone_badges.MINT_FAILED


async def test_the_budget_is_each_session_s_own_and_not_the_halls(
    client, make_worker, device_cookie
):
    """Every phone in the hall leaves through one address: a per-address 12 is the plant's 12."""
    first = await device_cookie(await make_worker("worker"))
    second = await device_cookie(await make_worker("worker"))

    for _ in range(12):
        assert (await client.get(MY_BADGE, headers=first)).status_code == 200

    over = await client.get(MY_BADGE, headers=first)
    other = await client.get(MY_BADGE, headers=second)

    assert over.status_code == 429
    assert over.json()["detail"].startswith("Забагато кодів за короткий час.")
    assert other.status_code == 200


async def test_the_code_reaches_no_log(client, db, make_worker, auth_cookie, caplog):
    table = await make_workplace(db)
    with caplog.at_level(logging.DEBUG):
        code = await mint(client, auth_cookie(await make_worker("worker")))
        assert (await scan(client, code, table)).status_code == 200

    assert code not in caplog.text


# --------------------------------------------------------------------------
# Reading it at the table
# --------------------------------------------------------------------------


async def test_a_one_time_code_seats_once_and_dies(client, db, make_worker, auth_cookie):
    worker = await make_worker("worker")
    first_table = await make_workplace(db)
    other_table = await make_workplace(db)
    code = await mint(client, auth_cookie(worker))

    seated = await scan(client, code, first_table)

    assert seated.status_code == 200, seated.text
    data = seated.json()["data"]
    assert data["result"] == "bound" and data["binding"]["worker_id"] == worker.id
    [session] = (
        (await db.execute(select(WorkerSession).where(WorkerSession.worker_id == worker.id)))
        .scalars()
        .all()
    )
    assert session.station_code == first_table.code
    assert "Max-Age=43200" in seated.headers["set-cookie"]

    # A second read, at a table this person does not hold: a screenshot walked away.
    again = await scan(client, code, other_table)

    assert again.status_code == 401
    assert again.json()["detail"] == worker_badges.BADGE_REFUSED


async def test_the_read_itself_spends_the_code_once_under_a_race(make_worker, client, auth_cookie):
    worker = await make_worker("worker")
    code = await mint(client, auth_cookie(worker))

    reads = await asyncio.gather(phone_badges.consume(code), phone_badges.consume(code))

    assert sorted(read is not None for read in reads) == [False, True]
    assert worker.id in reads


async def test_an_expired_code_is_the_one_sentence(client, db, make_worker, auth_cookie):
    code = await mint(client, auth_cookie(await make_worker("worker")))
    await redis_client.pexpire(f"{phone_badges.KEY_PREFIX}{badges.badge_hash(code)}", 1)
    await asyncio.sleep(0.05)

    resp = await scan(client, code, await make_workplace(db))

    assert resp.status_code == 401
    assert resp.json()["detail"] == worker_badges.BADGE_REFUSED


async def test_an_archived_person_s_unspent_code_is_refused(client, db, make_worker, auth_cookie):
    worker = await make_worker("worker")
    code = await mint(client, auth_cookie(worker))
    worker.archived_at = now_kyiv()
    await db.flush()

    resp = await scan(client, code, await make_workplace(db))

    assert resp.status_code == 401
    assert resp.json()["detail"] == worker_badges.BADGE_REFUSED


async def test_the_journal_names_the_phone_and_never_the_code(client, db, make_worker, auth_cookie):
    table = await make_workplace(db)
    code = await mint(client, auth_cookie(await make_worker("worker")))

    assert (await scan(client, code, table)).status_code == 200

    lines = await journal_lines(db)
    assert f"Увійшов бейджем з телефону на столі «{table.label_uk}»" in lines
    assert all(code not in line for line in lines)


async def test_the_printed_badge_works_beside_it_in_its_own_words(
    client, db, make_worker, auth_cookie
):
    worker = await make_worker("worker")
    db.add(
        WorkerBadge(
            worker_id=worker.id, token_hash=badges.badge_hash(PRINTED), issued_at=now_kyiv()
        )
    )
    await db.flush()
    table = await make_workplace(db)
    await mint(client, auth_cookie(worker))

    resp = await scan(client, PRINTED, table)

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["binding"]["worker_id"] == worker.id
    assert f"Увійшов бейджем на столі «{table.label_uk}»" in await journal_lines(db)


async def test_the_printed_badge_keeps_working_through_a_redis_outage(
    client, db, make_worker, monkeypatch
):
    worker = await make_worker("worker")
    db.add(
        WorkerBadge(
            worker_id=worker.id, token_hash=badges.badge_hash(PRINTED), issued_at=now_kyiv()
        )
    )
    await db.flush()
    table = await make_workplace(db)

    async def down(*args, **kwargs):
        raise RedisConnectionError("connection refused")

    monkeypatch.setattr(redis_client, "getdel", down)

    resp = await scan(client, PRINTED, table)

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["binding"]["worker_id"] == worker.id
