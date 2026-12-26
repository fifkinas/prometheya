"""
A route about ONE person answers a hidden id as an id nobody has («Ж-15c» step 7).

Below the stealth gate (rank 5) the two answers are the same status and the
same words, on a read and on a write, and nothing about the person changes. The
check stands before the rank ladder, whose refusal would say that somebody is
there: the hidden people here hold the lowest rank of all, so no ladder can be
what answers. The doors that stay open on purpose have a test each: the day
override of whoever pays by name, and a photograph for the holder of
`edit_any_photo` (`tests/test_edit_any_photo.py`).
"""

import io

import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import func, select

from core.permissions import Permission
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.spec_registry import refresh_specs
from core.stealth import HIDDEN_NAME
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    Attendance,
    AttendanceHistory,
    AttendanceReset,
    PrintLog,
    Shift,
    TraineePromotion,
    Worker,
    WorkerBadge,
    WorkerDistinctPair,
    WorkerJournalEntry,
    WorkerPhoto,
)
from services import hik_sync, photo_service, printer_service, worker_merge

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

NOBODY_ID = 918273645
NOBODY_CODE = "NOBODY-0000"
CARD = "/api/v1/admin/worker/{id}"
CARDS = "/api/v1/admin/workers/{id}"
PHOTO = f"{CARDS}/photo"
DAY = "/api/v1/director/attendance"

# What the bundle `hr` does not hold and these doors ask for: with them every
# route below is past its own right, and only the person is left to answer.
GRANTED = [
    Permission.ASSIGN_ROLES.value,
    Permission.ACCESS_CONTROL_PANEL.value,
    Permission.MANAGE_SYSTEM.value,
    Permission.PRINT_LABELS.value,
    Permission.PRINT_FOR_OTHERS.value,
]


def a_photograph() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (400, 400), (90, 120, 150)).save(out, "JPEG")
    return out.getvalue()


FACE = a_photograph()

PHOTO_DOORS = [
    ("POST", PHOTO, {"files": {"photo": ("face.jpg", FACE, "image/jpeg")}}),
    ("GET", f"{PHOTO}/source", {}),
    ("PATCH", f"{PHOTO}/crop", {"json": {"x": 0, "y": 0, "size": 200}}),
    ("DELETE", PHOTO, {}),
]

DOORS = [
    ("GET", f"{CARD}/contacts", {}),
    ("GET", f"{CARD}/permissions", {}),
    ("PUT", f"{CARD}/permissions", {"json": {"permission": "view_own_logs", "enabled": False}}),
    ("PUT", f"{CARD}/role", {"json": {"system_role": "senior"}}),
    ("POST", f"{CARD}/rights/apply-post-base", {}),
    ("GET", f"{CARD}/station-pin", {}),
    ("PUT", f"{CARD}/station-pin", {"json": {"pin": "480157"}}),
    ("GET", f"{CARD}/badge", {}),
    ("POST", f"{CARD}/badge", {}),
    ("DELETE", f"{CARD}/badge", {}),
    ("PUT", f"{CARD}/specialization", {"json": {"specialization": "solderer"}}),
    ("POST", f"{CARDS}/employment-kind/undo", {}),
    (
        "POST",
        f"{CARD}/change-password",
        {"json": {"current_password": "old-one-2026", "new_password": "new-one-2026"}},
    ),
    ("POST", f"{CARD}/reset-password", {}),
    ("POST", f"{CARD}/reopen-first-password", {}),
    ("POST", f"{CARD}/clear-telegram", {}),
    ("POST", f"{CARD}/lift-locks", {}),
    ("DELETE", CARD, {}),
    ("POST", f"{CARD}/restore", {}),
    ("GET", f"{CARD}/archived-card", {}),
    ("GET", f"{CARDS}/remove-empty-preview", {}),
    ("POST", f"{CARDS}/remove-empty", {}),
    ("POST", "/api/v1/admin/trainees/{id}/end-stage", {"json": {"reason": "закінчив раніше"}}),
    *PHOTO_DOORS,
]


def named(door) -> str:
    return f"{door[0]} {door[1].removeprefix('/api/v1/admin')}"


@pytest_asyncio.fixture(autouse=True)
async def an_unspent_budget():
    """These doors count requests per address, and every request here comes from one."""
    async for key in redis_client.scan_iter("rl:*"):
        await redis_client.delete(key)


@pytest.fixture(autouse=True)
def nothing_leaves(monkeypatch):
    """No printer, no segmentation model, no entrance: the badge prints into nothing."""

    async def ready(db, printer):
        return {"state": "serial", "device": "/dev/usb/lp0"}

    async def wait(*args, **kwargs):
        return None

    monkeypatch.setattr(printer_service, "refuse_unless_ready", ready)
    monkeypatch.setattr(printer_service, "print_and_wait", wait)
    monkeypatch.setattr(photo_service, "_remove_background", lambda image: image.convert("RGBA"))
    monkeypatch.setattr(hik_sync, "wake", lambda *args, **kwargs: None)


@pytest.fixture
def queued_jobs():
    def drain() -> list[dict]:
        jobs = []
        while not printer_service.print_queue.empty():
            jobs.append(printer_service.print_queue.get_nowait())
        return jobs

    drain()
    yield drain
    drain()


class Cast:
    """Ids, numbers and cookies read once: a route's rollback expires every row
    the test holds, and touching one afterwards would load outside the loop."""

    def __init__(self) -> None:
        self.ids: dict[str, int] = {}
        self.codes: dict[str, str] = {}
        self.cookies: dict[str, dict] = {}


@pytest_asyncio.fixture
async def cast(db, make_worker, auth_cookie) -> Cast:
    """`officer` holds every right these doors ask but the photo one, at rank 4;
    `lead` holds the same at rank 5; `foreman` is the shipped bundle as it is."""
    await refresh_roles(db)
    await refresh_specs(db)
    people = {
        "officer": await make_worker(
            "hr",
            full_name="Кадровик Ольга",
            granted_permissions=GRANTED,
            revoked_permissions=[Permission.EDIT_ANY_PHOTO.value],
        ),
        "lead": await make_worker(
            "shift_lead", full_name="Керівник Зміни", granted_permissions=GRANTED
        ),
        "foreman": await make_worker("sub_admin", full_name="Бригадир Олег"),
        "seen": await make_worker("worker", full_name="Видимий Петро", specialization="welder"),
        "unseen": await make_worker(
            "worker", full_name="Невидимий Тарас", specialization="welder", is_hidden=True
        ),
    }
    await db.commit()
    out = Cast()
    for name, person in people.items():
        await db.refresh(person)
        out.ids[name] = person.id
        out.codes[name] = person.unique_code
        out.cookies[name] = auth_cookie(person)
    return out


async def ask(client, cast: Cast, reader: str, door, person_id: int) -> tuple[int, str]:
    method, path, sent = door
    res = await client.request(
        method, path.format(id=person_id), headers=cast.cookies[reader], **sent
    )
    return res.status_code, res.text


async def state_of(db, worker_id: int) -> dict:
    """The whole card and what these doors write beside it."""
    row = (
        (await db.execute(select(Worker.__table__).where(Worker.__table__.c.id == worker_id)))
        .mappings()
        .one()
    )
    beside = {}
    for table in (WorkerPhoto, WorkerBadge, WorkerJournalEntry, Attendance, AttendanceHistory):
        beside[table.__tablename__] = (
            await db.execute(select(func.count()).where(table.worker_id == worker_id))
        ).scalar_one()
    return {**row, **beside}


# ---------------------------------------------------------------------------
# 1. The card's doors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("door", DOORS, ids=named)
async def test_a_hidden_person_is_an_id_nobody_has(client, db, cast, door):
    before = await state_of(db, cast.ids["unseen"])

    hidden = await ask(client, cast, "officer", door, cast.ids["unseen"])
    nobody = await ask(client, cast, "officer", door, NOBODY_ID)

    assert hidden == nobody
    assert hidden[0] == 404, hidden
    assert await state_of(db, cast.ids["unseen"]) == before


@pytest.mark.parametrize("door", DOORS, ids=named)
async def test_the_gate_opens_at_the_shift_lead(client, cast, door):
    """Whatever the door then says about her, it is not what it says about nobody."""
    nobody = await ask(client, cast, "lead", door, NOBODY_ID)
    hidden = await ask(client, cast, "lead", door, cast.ids["unseen"])

    assert nobody[0] == 404, nobody
    assert hidden != nobody
    assert hidden[0] < 500, hidden


@pytest.mark.parametrize("door", DOORS, ids=named)
async def test_a_visible_person_of_the_same_rank_is_still_somebody(client, cast, door):
    nobody = await ask(client, cast, "officer", door, NOBODY_ID)
    seen = await ask(client, cast, "officer", door, cast.ids["seen"])

    assert seen != nobody
    assert seen[0] < 500, seen


@pytest.mark.parametrize("door", PHOTO_DOORS, ids=named)
async def test_the_photo_doors_hold_for_a_foreman_with_nothing_granted(client, db, cast, door):
    """The bundle carries `register_workers` and not the photo right: past the
    route's own right, so the person is what is left to answer."""
    before = await state_of(db, cast.ids["unseen"])

    hidden = await ask(client, cast, "foreman", door, cast.ids["unseen"])
    nobody = await ask(client, cast, "foreman", door, NOBODY_ID)

    assert hidden == nobody
    assert hidden[0] == 404, hidden
    assert await state_of(db, cast.ids["unseen"]) == before
    assert await ask(client, cast, "foreman", door, cast.ids["seen"]) != nobody


async def test_a_hidden_reader_keeps_her_own_card(client, make_worker, auth_cookie):
    """The rule is about other people: nobody is hidden from herself."""
    me = await make_worker("hr", is_hidden=True, granted_permissions=GRANTED)
    cookie, mine = auth_cookie(me), me.id

    for path in ("station-pin", "badge"):
        res = await client.get(f"/api/v1/admin/worker/{mine}/{path}", headers=cookie)
        assert res.status_code == 200, res.text


@pytest.mark.parametrize(
    "door", [("POST", f"{CARD}/restore", {}), ("GET", f"{CARD}/archived-card", {})], ids=named
)
async def test_the_archive_knows_a_visible_leaver_and_not_a_hidden_one(
    client, db, make_worker, cast, door
):
    """Archived is not hidden: a visible person who left stays known."""
    gone = await make_worker("worker", archived_at=now_kyiv())
    gone_unseen = await make_worker("worker", archived_at=now_kyiv(), is_hidden=True)
    gone_id, unseen_id = gone.id, gone_unseen.id
    await db.commit()

    nobody = await ask(client, cast, "officer", door, NOBODY_ID)
    assert await ask(client, cast, "officer", door, unseen_id) == nobody
    assert (await ask(client, cast, "officer", door, gone_id))[0] == 200
    assert (await ask(client, cast, "lead", door, unseen_id))[0] == 200


async def test_rights_are_not_copied_from_a_hidden_person(client, cast):
    async def copy_from(reader: str, worker_id: int) -> tuple[int, object]:
        res = await client.post(
            "/api/v1/admin/specializations",
            json={"name": "Посада за зразком", "rights_from_worker": worker_id},
            headers=cast.cookies[reader],
        )
        return res.status_code, res.json()

    nobody = await copy_from("officer", NOBODY_ID)
    assert nobody[0] == 404, nobody
    assert await copy_from("officer", cast.ids["unseen"]) == nobody
    assert await copy_from("officer", cast.ids["seen"]) != nobody


# ---------------------------------------------------------------------------
# 2. Two cards at once
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("place", ["removed", "kept"])
@pytest.mark.parametrize("act", ["preview", "merge"])
async def test_a_merge_finds_no_hidden_card_in_either_place(client, cast, place, act):
    async def merge(worker_id: int) -> tuple[int, object]:
        seen = cast.ids["seen"]
        removed, kept = (worker_id, seen) if place == "removed" else (seen, worker_id)
        cookie = cast.cookies["officer"]
        if act == "preview":
            res = await client.get(
                CARDS.format(id=removed) + "/merge-preview", params={"into": kept}, headers=cookie
            )
        else:
            res = await client.post(
                CARDS.format(id=removed) + "/merge",
                json={"into": kept, "digest": "0" * 64},
                headers=cookie,
            )
        return res.status_code, res.json()

    nobody = await merge(NOBODY_ID)
    assert nobody[0] == 404, nobody
    assert await merge(cast.ids["unseen"]) == nobody


async def test_the_pair_warning_names_no_hidden_marker(client, db, make_worker, cast):
    """Whoever wrote «різні люди» may be hidden since: masked on the way out,
    and the same plan underneath, so the digest is good for both readers."""
    other = await make_worker("worker", full_name="Видимий Павло")
    a, b = sorted((cast.ids["seen"], other.id))
    pair = WorkerDistinctPair(worker_a_id=a, worker_b_id=b, created_by_name="Невидимий Тарас")
    db.add(pair)
    await db.commit()
    await db.refresh(pair)
    when = pair.created_at.strftime("%d.%m.%Y")

    async def preview(reader: str) -> dict:
        res = await client.get(
            CARDS.format(id=b) + "/merge-preview",
            params={"into": a},
            headers=cast.cookies[reader],
        )
        assert res.status_code == 200, res.text
        assert (reader == "lead") == ("Невидимий Тарас" in res.text)
        return res.json()["data"]

    below, above = await preview("officer"), await preview("lead")
    assert below["warnings"] == [worker_merge.PAIR_WARNING.format(who=HIDDEN_NAME, when=when)]
    assert above["warnings"] == [worker_merge.PAIR_WARNING.format(who="Невидимий Тарас", when=when)]
    assert below["digest"] == above["digest"]


# ---------------------------------------------------------------------------
# 3. A trial period that ended
# ---------------------------------------------------------------------------


async def open_question(db, worker_id: int, name: str) -> int:
    row = TraineePromotion(
        worker_id=worker_id,
        worker_name=name,
        spec_code="trial_welder",
        qualifying_days=5,
        ended_on=today_kyiv(),
    )
    db.add(row)
    await db.commit()
    return row.id


@pytest.mark.parametrize("outcome", ["promoted", "failed"])
@pytest.mark.parametrize(
    "door,reader",
    [
        ("/api/v1/admin/trainee-promotions/{id}/resolve", "officer"),
        ("/api/v1/foreman/trainee-promotions/{id}/resolve", "foreman"),
    ],
)
async def test_a_hidden_trainees_question_is_one_nobody_asked(
    client, db, make_worker, cast, door, reader, outcome
):
    trainee = await make_worker(
        "worker", full_name="Стажист Тихий", specialization="trial_welder", is_hidden=True
    )
    trainee_id = trainee.id
    question = await open_question(db, trainee_id, "Стажист Тихий")
    before = await state_of(db, trainee_id)
    body = {"outcome": outcome, "chosen_spec": "welder" if outcome == "promoted" else None}

    async def answer(who: str, promotion_id: int) -> tuple[int, object]:
        res = await client.post(door.format(id=promotion_id), json=body, headers=cast.cookies[who])
        return res.status_code, res.json()

    nobody = await answer(reader, NOBODY_ID)
    assert nobody[0] == 404, nobody
    assert await answer(reader, question) == nobody
    assert await state_of(db, trainee_id) == before
    still = await db.execute(
        select(TraineePromotion.resolved_at).where(TraineePromotion.id == question)
    )
    assert still.scalar_one() is None

    assert (await answer("lead", question))[0] == 200


# ---------------------------------------------------------------------------
# 4. Labels under somebody's number
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("reader", ["officer", "foreman"])
async def test_a_hidden_number_prints_for_nobody_at_plant_reach(
    client, db, cast, queued_jobs, reader
):
    async def print_for(who: str, code: str) -> tuple[int, object]:
        res = await client.post(
            "/api/v1/print/mobile",
            json={"role": "welder", "amount": 3, "target_worker_code": code},
            headers=cast.cookies[who],
        )
        return res.status_code, res.json()

    nobody = await print_for(reader, NOBODY_CODE)
    assert nobody == (404, {"detail": "Працівника з таким номером не знайдено"})
    assert await print_for(reader, cast.codes["unseen"]) == nobody
    logged = select(func.count()).where(PrintLog.worker_id == cast.ids["unseen"])
    assert (await db.execute(logged)).scalar_one() == 0
    assert queued_jobs() == []

    assert (await print_for(reader, cast.codes["seen"]))[0] == 200
    assert (await print_for("lead", cast.codes["unseen"]))[0] == 200
    assert [job["unique_code"] for job in queued_jobs()] == [
        cast.codes["seen"],
        cast.codes["unseen"],
    ]


async def test_a_hidden_foreman_prints_his_own_labels(
    client, make_worker, auth_cookie, queued_jobs
):
    me = await make_worker("sub_admin", is_hidden=True)
    cookie, code = auth_cookie(me), me.unique_code

    res = await client.post(
        "/api/v1/print/mobile",
        json={"role": "welder", "amount": 1, "target_worker_code": code},
        headers=cookie,
    )

    assert res.status_code == 200, res.text
    assert [job["unique_code"] for job in queued_jobs()] == [code]


# ---------------------------------------------------------------------------
# 5. Somebody's day
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def marks(db, make_worker, make_shift, cast) -> dict[str, int]:
    """Today's draft of another foreman, holding a mark of each of the two."""
    marker = await make_worker("sub_admin", full_name="Бригадир Маркер")
    shift = await make_shift(marker)
    rows = {
        name: Attendance(
            shift_id=shift.id,
            worker_id=cast.ids[name],
            is_present=True,
            hours=7,
            minutes=0,
            edited_by_id=marker.id,
            marked_at=now_kyiv(),
        )
        for name in ("seen", "unseen")
    }
    db.add_all(rows.values())
    await db.commit()
    return {name: row.id for name, row in rows.items()}


async def hours_of(db, worker_id: int) -> list[tuple[int, bool]]:
    rows = await db.execute(
        select(Attendance.hours, Attendance.is_present).where(Attendance.worker_id == worker_id)
    )
    return [(row.hours, row.is_present) for row in rows]


async def traces_of(db, worker_id: int) -> int:
    """What a write about a day leaves besides the mark itself."""
    total = 0
    for table in (AttendanceHistory, AttendanceReset):
        total += (
            await db.execute(select(func.count()).where(table.worker_id == worker_id))
        ).scalar_one()
    return total


async def test_a_hidden_mark_is_a_mark_nobody_has(client, db, cast, marks):
    async def override(reader: str, att_id: int) -> tuple[int, object]:
        res = await client.put(
            f"{DAY}/{att_id}/override",
            json={"is_present": True, "hours": 3, "minutes": 0},
            headers=cast.cookies[reader],
        )
        return res.status_code, res.json()

    nobody = await override("officer", NOBODY_ID)
    assert nobody[0] == 404, nobody
    assert await override("officer", marks["unseen"]) == nobody
    assert await hours_of(db, cast.ids["unseen"]) == [(7, True)]
    assert await traces_of(db, cast.ids["unseen"]) == 0

    assert (await override("officer", marks["seen"]))[0] == 200
    assert (await override("lead", marks["unseen"]))[0] == 200
    assert await hours_of(db, cast.ids["unseen"]) == [(3, True)]


async def test_a_hidden_day_is_not_reset_below_the_gate(client, db, cast, marks):
    """For every reader below it, the one who pays by name included: «Оплати»
    offers no reset."""

    async def reset(reader: str, worker_id: int) -> tuple[int, object]:
        res = await client.post(
            f"{DAY}/reset",
            json={"worker_id": worker_id, "target_date": today_kyiv().isoformat()},
            headers=cast.cookies[reader],
        )
        return res.status_code, res.json()

    nobody = await reset("officer", NOBODY_ID)
    assert nobody == (404, {"detail": "Співробітника не знайдено"})
    assert await reset("officer", cast.ids["unseen"]) == nobody
    assert await hours_of(db, cast.ids["unseen"]) == [(7, True)]
    assert await traces_of(db, cast.ids["unseen"]) == 0

    assert (await reset("officer", cast.ids["seen"]))[0] == 200
    assert (await reset("lead", cast.ids["unseen"]))[0] == 200
    assert await hours_of(db, cast.ids["unseen"]) == []


async def test_the_day_override_opens_a_hidden_person_to_whoever_pays_by_name(
    client, db, make_worker, auth_cookie, cast, marks
):
    """«Оплати» names everybody it pays, so the holder of `export_salary` writes
    the day it shows him; without that right the person is nobody."""
    clerk = await make_worker("hr", revoked_permissions=[Permission.EXPORT_SALARY.value])
    cast.cookies["clerk"] = auth_cookie(clerk)
    clerk_id = clerk.id
    await db.commit()

    async def write(reader: str, worker_id: int, hours: int) -> tuple[int, object]:
        res = await client.put(
            f"{DAY}/override-day",
            json={
                "worker_id": worker_id,
                "target_date": today_kyiv().isoformat(),
                "is_present": True,
                "hours": hours,
                "minutes": 0,
            },
            headers=cast.cookies[reader],
        )
        return res.status_code, res.json()

    nobody = await write("clerk", NOBODY_ID, 3)
    assert nobody == (404, {"detail": "Співробітника не знайдено"})
    assert await write("clerk", cast.ids["unseen"], 3) == nobody
    assert await hours_of(db, cast.ids["unseen"]) == [(7, True)]
    assert await traces_of(db, cast.ids["unseen"]) == 0
    opened = select(func.count()).where(Shift.foreman_id == clerk_id)
    assert (await db.execute(opened)).scalar_one() == 0

    assert (await write("clerk", cast.ids["seen"], 4))[0] == 200
    assert (await write("officer", NOBODY_ID, 5))[0] == 404
    assert (await write("officer", cast.ids["unseen"], 5))[0] == 200
    # A draft holds the mark, so it lands in the officer's own shift too («Х-11»).
    assert await hours_of(db, cast.ids["unseen"]) == [(5, True), (5, True)]
    assert (await write("lead", cast.ids["unseen"], 6))[0] == 200
