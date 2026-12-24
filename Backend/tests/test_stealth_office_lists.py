"""
The office's lists of people leave a hidden person out («Ж-15c» step 7).

A reader below the stealth gate gets the list without the row, and a visible
person of the same kind stays on it; from rank 5 up the row is there. The same
on the two shapes that carry a person without being a list of people: the
output on the foreman's own shift, and the foreman on somebody's profile, whose
id would say who «приховано» is.
"""

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from core.permissions import Permission
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.spec_registry import refresh_specs
from core.stealth import HIDDEN_NAME
from core.timeutils import now_kyiv, today_kyiv
from core.worker_status import DISMISSED, INTERNSHIP_FAILED
from database.models import Attendance, TraineePromotion, WorkerBadge, WorkLog
from services import trainee_promotions, worker_badges

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

SHEET = "/api/v1/admin/badges/sheet"
NOBODY_ID = 918273645
SEEN, UNSEEN = "Видима Людина", "Невидима Людина"


@pytest_asyncio.fixture(autouse=True)
async def an_unspent_budget():
    """The sheet is counted per address, and every request here comes from one."""
    async for key in redis_client.scan_iter("rl:*"):
        await redis_client.delete(key)


@pytest_asyncio.fixture
async def readers(db, make_worker, auth_cookie) -> dict[str, dict]:
    """Cookies, minted once: a route's rollback expires the rows behind them."""
    await refresh_roles(db)
    await refresh_specs(db)
    door = [Permission.ACCESS_CONTROL_PANEL.value]
    people = {
        "officer": await make_worker("hr", granted_permissions=door),
        "foreman": await make_worker("sub_admin"),
        "lead": await make_worker("shift_lead"),
    }
    return {name: auth_cookie(person) for name, person in people.items()}


async def rows(client, cookie: dict, url: str) -> list[dict]:
    res = await client.get(url, headers=cookie)
    assert res.status_code == 200, res.text
    body = res.json()
    return body["data"] if isinstance(body, dict) else body


@pytest.mark.parametrize(
    "url,reason",
    [
        ("/api/v1/admin/workers/archived", DISMISSED),
        ("/api/v1/admin/workers/failed-trainees", INTERNSHIP_FAILED),
    ],
)
@pytest.mark.parametrize("reader", ["officer", "foreman"])
async def test_the_two_archives_leave_a_hidden_person_out(
    client, db, make_worker, readers, url, reason, reader
):
    gone = {"archived_at": now_kyiv(), "archive_reason": reason}
    seen = await make_worker("worker", full_name=SEEN, **gone)
    unseen = await make_worker("worker", full_name=UNSEEN, is_hidden=True, **gone)
    seen_id, unseen_id = seen.id, unseen.id
    await db.commit()

    below = {row["id"] for row in await rows(client, readers[reader], url)}
    above = {row["id"] for row in await rows(client, readers["lead"], url)}

    assert seen_id in below and unseen_id not in below
    assert {seen_id, unseen_id} <= above


@pytest.mark.parametrize(
    "url,reader",
    [
        ("/api/v1/admin/trainee-promotions", "officer"),
        ("/api/v1/foreman/trainee-promotions", "foreman"),
    ],
)
async def test_the_open_questions_leave_a_hidden_trainee_out(
    client, db, make_worker, readers, url, reader
):
    asked = {}
    for name, hidden in ((SEEN, False), (UNSEEN, True)):
        trainee = await make_worker(
            "worker", full_name=name, specialization="trial_welder", is_hidden=hidden
        )
        asked[name] = trainee.id
        db.add(
            TraineePromotion(
                worker_id=trainee.id,
                worker_name=name,
                spec_code="trial_welder",
                qualifying_days=5,
                ended_on=today_kyiv(),
            )
        )
    await db.commit()

    below = {row["worker_id"] for row in await rows(client, readers[reader], url)}
    above = {row["worker_id"] for row in await rows(client, readers["lead"], url)}

    assert asked[SEEN] in below and asked[UNSEEN] not in below
    assert set(asked.values()) <= above


async def test_no_reader_at_all_is_below_the_gate(db, make_worker):
    """A caller that names nobody gets the short list, not the whole one."""
    trainee = await make_worker("worker", specialization="trial_welder", is_hidden=True)
    db.add(
        TraineePromotion(
            worker_id=trainee.id,
            worker_name=trainee.full_name,
            spec_code="trial_welder",
            qualifying_days=5,
            ended_on=today_kyiv(),
        )
    )
    await db.flush()

    listed = await trainee_promotions.list_open_promotions(db)

    assert trainee.id not in {row["worker_id"] for row in listed}


async def test_the_badge_sheet_offers_no_hidden_person(client, db, make_worker, readers):
    seen = await make_worker("worker", full_name=SEEN)
    unseen = await make_worker("worker", full_name=UNSEEN, is_hidden=True)
    seen_id, unseen_id = seen.id, unseen.id
    await db.commit()

    below = {row["id"] for row in await rows(client, readers["officer"], f"{SHEET}/people")}
    above = {row["id"] for row in await rows(client, readers["lead"], f"{SHEET}/people")}

    assert seen_id in below and unseen_id not in below
    assert {seen_id, unseen_id} <= above


async def test_a_sheet_with_a_hidden_id_is_a_sheet_with_an_id_nobody_has(
    client, db, make_worker, readers
):
    seen = await make_worker("worker", full_name=SEEN)
    unseen = await make_worker("worker", full_name=UNSEEN, is_hidden=True)
    seen_id, unseen_id = seen.id, unseen.id
    await db.commit()

    async def sheet(reader: str, *ids: int):
        return await client.post(SHEET, json={"worker_ids": list(ids)}, headers=readers[reader])

    nobody = await sheet("officer", seen_id, NOBODY_ID)
    hidden = await sheet("officer", seen_id, unseen_id)
    assert nobody.status_code == hidden.status_code == 404
    assert hidden.text == nobody.text
    issued = select(func.count()).where(WorkerBadge.worker_id.in_([seen_id, unseen_id]))
    assert (await db.execute(issued)).scalar_one() == 0

    assert (await sheet("officer", seen_id)).status_code == 200
    assert (await sheet("lead", seen_id, unseen_id)).status_code == 200
    held = await worker_badges.open_badge(db, unseen_id)
    assert held is not None


@pytest.mark.parametrize("role,sees", [("sub_admin", False), ("shift_lead", True)])
async def test_the_shift_shows_no_output_of_a_hidden_person(
    client, db, make_worker, make_shift, auth_cookie, role, sees
):
    holder = await make_worker(role)
    cookie = auth_cookie(holder)
    seen = await make_worker("worker", full_name=SEEN)
    unseen = await make_worker("worker", full_name=UNSEEN, is_hidden=True)
    seen_id, unseen_id = seen.id, unseen.id
    shift = await make_shift(holder)
    db.add_all(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker_id,
            battery_name="6S1P",
            task_type="Зварювання",
            amount=amount,
        )
        for worker_id, amount in ((seen_id, 4), (unseen_id, 9))
    )
    await db.commit()

    res = await client.get("/api/v1/foreman/shift/current", headers=cookie)

    assert res.status_code == 200, res.text
    shown = {log["worker_id"] for log in res.json()["work_logs"]}
    assert shown == ({seen_id, unseen_id} if sees else {seen_id})


async def test_a_masked_foreman_has_no_id_on_the_profile(
    client, db, make_worker, make_shift, auth_cookie, readers
):
    """The id beside «приховано» is on every page that names people."""
    boss = await make_worker("super_admin", full_name="Начальник Тихий", is_hidden=True)
    person = await make_worker("worker", full_name=SEEN, specialization="welder")
    boss_id, person_id, own = boss.id, person.id, auth_cookie(person)
    shift = await make_shift(boss)
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=person_id,
            is_present=True,
            hours=7,
            minutes=0,
            edited_by_id=boss_id,
            marked_at=now_kyiv(),
        )
    )
    await db.commit()

    async def foreman_of(cookie: dict, who: str) -> dict:
        res = await client.get(f"/api/v1/people/{who}/profile", headers=cookie)
        assert res.status_code == 200, res.text
        return res.json()["person"]["foreman"]

    masked = {"id": None, "full_name": HIDDEN_NAME}
    assert await foreman_of(own, "me") == masked
    assert await foreman_of(readers["officer"], str(person_id)) == masked
    assert await foreman_of(readers["lead"], str(person_id)) == {
        "id": boss_id,
        "full_name": "Начальник Тихий",
    }
