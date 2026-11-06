"""«Мій бейдж» on the phone («Т-7», P-7, P-63): a code that lives one read or ninety seconds.

The director refused laminated cards, so the phone is the badge. What these tests
hold it to: the code is never kept in the clear, it seats once and dies, the
printed badge keeps working beside it (a Redis outage included), and the code
cannot be bought from a shared screen or minted for somebody else.

«Т-9» (P-70, P-71): the first read claims the code for its table, so the second
step of a seat («Пересісти сюди», «КЯ-7»'s release) works with the same digits
there and nowhere else; a new seat or a release spends it, a refused seat hands
it back; and only management goes without the button.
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
from services import phone_badges, scan_refusals, self_profile, worker_badges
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


async def make_workplace(db, *, allowed: list[str] | None = None) -> Workplace:
    workplace = Workplace(
        code=f"b_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        allowed_posts=allowed,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def mint(client, headers: dict) -> str:
    resp = await client.get(MY_BADGE, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["code"]


async def scan(client, code: str, table: Workplace, **step):
    return await client.post(
        STATION_BADGE,
        json={"code": code, "workplace_code": table.code, **step},
        headers=station(),
    )


async def refusals_at(table: Workplace) -> int:
    return (await scan_refusals.read([table.code]))[table.code]["total"]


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


@pytest.mark.parametrize("role", ["super_admin", "programmer", "shift_lead", "sub_admin", "hr"])
async def test_a_management_account_has_no_phone_badge(client, make_worker, auth_cookie, role):
    """P-63's test, the server's half: the button is absent because the route refuses."""
    headers = auth_cookie(await make_worker(role))

    refused = await client.get(MY_BADGE, headers=headers)
    profile = await client.get(PROFILE, headers=headers)

    assert refused.status_code == 403
    assert refused.json()["detail"] == phone_badges.MANAGEMENT_LOGIN_REFUSED
    assert profile.json()["profile"]["phone_badge"] is False


async def test_a_senior_who_signs_in_by_password_has_it(client, make_worker, auth_cookie):
    """P-71: `senior` signs in with a password and is not management; he stands at a table."""
    headers = auth_cookie(await make_worker("senior"))

    minted = await client.get(MY_BADGE, headers=headers)
    profile = await client.get(PROFILE, headers=headers)

    assert minted.status_code == 200, minted.text
    assert profile.json()["profile"]["phone_badge"] is True


async def test_a_senior_s_phone_code_seats_him_without_a_station_session(
    client, db, make_worker, auth_cookie
):
    """A badge seats a password post and signs nobody in, the printed badge's rule."""
    senior = await make_worker("senior")
    table = await make_workplace(db)
    code = await mint(client, auth_cookie(senior))

    seated = await scan(client, code, table)

    assert seated.status_code == 200, seated.text
    assert seated.json()["data"]["binding"]["worker_id"] == senior.id
    assert "set-cookie" not in seated.headers
    # His own phone's session is there (the cookie that minted); no table session is.
    at_tables = select(WorkerSession).where(
        WorkerSession.worker_id == senior.id, WorkerSession.station_code.isnot(None)
    )
    assert (await db.execute(at_tables)).scalars().all() == []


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


async def test_two_tables_racing_for_one_code_one_claims_it(make_worker, client, auth_cookie):
    worker = await make_worker("worker")
    code = await mint(client, auth_cookie(worker))

    reads = await asyncio.gather(
        phone_badges.claim(code, "race_a"), phone_badges.claim(code, "race_b")
    )

    assert sorted(read is not None for read in reads) == [False, True]
    assert worker.id in reads
    winner, loser = ("race_a", "race_b") if reads[0] is not None else ("race_b", "race_a")
    assert await phone_badges.claim(code, winner) == worker.id
    assert await phone_badges.claim(code, loser) is None


async def test_the_claim_keeps_the_ninety_seconds(make_worker, client, auth_cookie):
    code = await mint(client, auth_cookie(await make_worker("worker")))
    key = f"{phone_badges.KEY_PREFIX}{badges.badge_hash(code)}"
    await redis_client.expire(key, 40)

    assert await phone_badges.claim(code, "ttl_table") is not None
    assert 30 <= await redis_client.ttl(key) <= 40
    await phone_badges.unclaim(code, "ttl_table")
    assert 30 <= await redis_client.ttl(key) <= 40


async def test_a_new_seat_spends_the_code_at_its_own_table_too(
    client, db, make_worker, auth_cookie
):
    table = await make_workplace(db)
    code = await mint(client, auth_cookie(await make_worker("worker")))
    assert (await scan(client, code, table)).json()["data"]["result"] == "bound"

    again = await scan(client, code, table)

    assert again.status_code == 401
    assert again.json()["detail"] == worker_badges.BADGE_REFUSED
    assert await redis_client.exists(f"{phone_badges.KEY_PREFIX}{badges.badge_hash(code)}") == 0


async def test_a_code_claimed_at_one_table_is_dead_at_another(client, db, make_worker, auth_cookie):
    """An `occupied` answer keeps the claim: the screenshot walks to the next bench."""
    first, second = await make_workplace(db), await make_workplace(db)
    occupant = await make_worker("worker")
    assert (await scan(client, await mint(client, auth_cookie(occupant)), first)).status_code == 200
    code = await mint(client, auth_cookie(await make_worker("worker")))
    assert (await scan(client, code, first)).json()["data"]["result"] == "occupied"

    elsewhere = await scan(client, code, second)

    assert elsewhere.status_code == 401
    assert elsewhere.json()["detail"] == worker_badges.BADGE_REFUSED


async def test_occupied_then_displace_with_the_same_code_takes_the_table(
    client, db, make_worker, auth_cookie
):
    """«Пересісти сюди» sends the held digits again; it is no refusal at all."""
    table = await make_workplace(db)
    occupant = await make_worker("worker")
    assert (await scan(client, await mint(client, auth_cookie(occupant)), table)).status_code == 200
    newcomer = await make_worker("worker")
    code = await mint(client, auth_cookie(newcomer))

    asked = await scan(client, code, table)
    assert asked.json()["data"]["result"] == "occupied"
    assert asked.json()["data"]["occupant"]["worker_id"] == occupant.id
    taken = await scan(client, code, table, displace=True, expected_occupant_id=occupant.id)

    assert taken.status_code == 200, taken.text
    assert taken.json()["data"]["result"] == "bound"
    assert taken.json()["data"]["binding"]["worker_id"] == newcomer.id
    assert await refusals_at(table) == 0
    # The seat spent it: the same card cannot take the table back for anybody.
    assert (await scan(client, code, table)).status_code == 401


async def test_held_then_release_with_the_same_code_frees_the_table(
    client, db, make_worker, auth_cookie
):
    """«КЯ-7»: the 2–15 s window is the station's clock (`useBadgeSeat`); the server
    is asked the second scan with `release`, and the code must still be good for it."""
    table = await make_workplace(db)
    headers = auth_cookie(await make_worker("worker"))
    assert (await scan(client, await mint(client, headers), table)).status_code == 200
    code = await mint(client, headers)

    held = await scan(client, code, table)
    assert held.json()["data"]["result"] == "held"
    freed = await scan(client, code, table, release=True)

    assert freed.status_code == 200, freed.text
    assert freed.json()["data"]["result"] == "released"
    assert await refusals_at(table) == 0
    assert (await scan(client, code, table)).status_code == 401


async def test_a_plain_rescan_at_the_held_table_opens_the_window_again(
    client, db, make_worker, auth_cookie
):
    """The window closed with nothing sent: the next read there is the first one again."""
    table = await make_workplace(db)
    headers = auth_cookie(await make_worker("worker"))
    assert (await scan(client, await mint(client, headers), table)).status_code == 200
    code = await mint(client, headers)

    assert (await scan(client, code, table)).json()["data"]["result"] == "held"
    assert (await scan(client, code, table)).json()["data"]["result"] == "held"
    assert (await scan(client, code, table, release=True)).json()["data"]["result"] == "released"


async def test_a_refused_seat_leaves_the_code_good_at_another_table(
    client, db, make_worker, auth_cookie
):
    """A bench for another post refuses the solderer; the right bench takes the same card."""
    solderer = await make_worker("worker", specialization="solderer")
    wrong = await make_workplace(db, allowed=["welder"])
    right = await make_workplace(db)
    code = await mint(client, auth_cookie(solderer))

    refused = await scan(client, code, wrong)
    assert refused.status_code == 409, refused.text
    seated = await scan(client, code, right)

    assert seated.status_code == 200, seated.text
    assert seated.json()["data"]["binding"]["worker_id"] == solderer.id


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

    monkeypatch.setattr(redis_client, "eval", down)

    resp = await scan(client, PRINTED, table)

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["binding"]["worker_id"] == worker.id
