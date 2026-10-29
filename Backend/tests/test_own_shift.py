"""«Х-10»: one rule for the shift a mark lands in when no list holds the person.

The owner, 29.10.2026: his own mark must simply be saved, not send him to hand
in a draft in the foreman panel. `services/own_shift.target_shift_for` is the
rule, shared by «Моя явка» and the manager's «Перезаписати явку»; these pin
each of its four outcomes, the management shift's shape, and that neither the
foreman panel nor the payroll merge treats that shift as anybody's crew.
"""

from decimal import Decimal

import pytest
from sqlalchemy import select

from core.schemas import AttendanceUpdate
from core.timeutils import today_kyiv
from database.models import AdminActionLog, Attendance, Shift
from services import director_service, self_attendance
from services.foreman_service import get_or_create_shift
from services.worked_days import load_worked_days

pytestmark = pytest.mark.asyncio


class _Override:
    def __init__(self, is_present: bool, hours: int, minutes: int = 0):
        self.is_present = is_present
        self.hours = hours
        self.minutes = minutes
        self.absence_reason = None if is_present else "truancy"
        self.comment = None


def _mark(hours: int = 7, minutes: int = 30) -> AttendanceUpdate:
    return AttendanceUpdate(is_present=True, hours=hours, minutes=minutes)


async def _rows(db, shift_id: int) -> set[int]:
    res = await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == shift_id))
    return {wid for wid in res.scalars().all() if wid is not None}


async def _own_shift(db, worker) -> Shift:
    res = await db.execute(
        select(Shift).where(Shift.foreman_id == worker.id, Shift.date == today_kyiv())
    )
    return res.scalar_one()


async def test_no_shift_yet_means_one_is_created_closed(db, make_worker):
    director = await make_worker("super_admin", can_mark_self=True)

    state = await self_attendance.mark_own_attendance(db, director, _mark())

    shift = await _own_shift(db, director)
    assert shift.status == "closed"
    assert shift.is_management is False
    assert state["shift_status"] == "closed" and state["crew_count"] == 0


async def test_a_look_draft_is_collapsed_and_journaled(db, make_worker):
    """The panel opened and left: nine-hour prefills nobody touched. The mark is
    simply saved, the prefills go, and the journal says it was done live."""
    foreman = await make_worker("sub_admin", can_mark_self=True, specialization="foreman")
    await make_worker("worker", specialization="welder")
    await make_worker("worker", specialization="welder")

    await get_or_create_shift(foreman.unique_code, db)
    shift = await _own_shift(db, foreman)
    assert shift.status == "draft" and len(await _rows(db, shift.id)) == 2

    state = await self_attendance.mark_own_attendance(db, foreman, _mark())

    await db.refresh(shift)
    assert shift.status == "closed"
    assert await _rows(db, shift.id) == {foreman.id}
    assert state["shift_status"] == "closed" and state["crew_count"] == 0
    line = (
        await db.execute(
            select(AdminActionLog.description).where(
                AdminActionLog.action_type == "Зміна",
                AdminActionLog.admin_name == foreman.full_name,
            )
        )
    ).scalar_one()
    assert line == (
        f"Ремонт ДФ-1 (наживо, при відмітці): зміна #{shift.id} закрита з однією відміткою, "
        "знято 2 типових рядків"
    )


async def test_a_real_crew_keeps_the_self_mark_in_the_draft(db, client, make_worker, auth_cookie):
    """A row the foreman actually set through the panel is a crew, not a look."""
    foreman = await make_worker("sub_admin", can_mark_self=True, specialization="foreman")
    welder = await make_worker("worker", specialization="welder")
    await make_worker("worker", specialization="welder")

    opened = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))
    assert opened.status_code == 200, opened.text
    shift_id = opened.json()["shift_id"]
    put = await client.put(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{welder.id}",
        headers=auth_cookie(foreman),
        json={"is_present": True, "hours": 8, "minutes": 0},
    )
    assert put.status_code == 200, put.text
    stamped = (
        await db.execute(
            select(Attendance.edited_by_id).where(
                Attendance.shift_id == shift_id, Attendance.worker_id == welder.id
            )
        )
    ).scalar_one()
    assert stamped == foreman.id

    state = await self_attendance.mark_own_attendance(db, foreman, _mark())

    shift = await _own_shift(db, foreman)
    assert shift.status == "draft"
    assert state["shift_status"] == "draft"
    assert state["crew_count"] == 1
    assert foreman.id in await _rows(db, shift_id)


async def _crew_draft_of(db, make_shift, make_worker, actor) -> Shift:
    crew = await make_worker("worker")
    shift = await make_shift(actor)
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=crew.id,
            is_present=True,
            hours=8,
            edited_by_id=actor.id,
        )
    )
    await db.flush()
    return shift


async def test_an_override_of_an_unheld_person_lands_in_the_management_shift(
    db, make_worker, make_shift
):
    """The actor's own draft has a crew, so the locked row must not wait for
    his «Зберегти зміну»: it goes into the date's management correction."""
    lead = await make_worker("shift_lead")
    nobody_marked = await make_worker("worker")
    draft = await _crew_draft_of(db, make_shift, make_worker, lead)

    await director_service.override_day_attendance(
        db, nobody_marked.id, today_kyiv(), _Override(True, 5), lead
    )

    row = (
        await db.execute(select(Attendance).where(Attendance.worker_id == nobody_marked.id))
    ).scalar_one()
    management = (await db.execute(select(Shift).where(Shift.id == row.shift_id))).scalar_one()
    assert management.is_management is True
    assert management.foreman_id is None
    assert management.status == "closed"
    assert management.submitted_at is None
    assert row.locked_at is not None and row.edited_by_id == lead.id

    await db.refresh(draft)
    assert draft.status == "draft"
    assert nobody_marked.id not in await _rows(db, draft.id)


async def test_a_second_override_reuses_the_one_management_shift(db, make_worker, make_shift):
    lead = await make_worker("shift_lead")
    first = await make_worker("worker")
    second = await make_worker("worker")
    await _crew_draft_of(db, make_shift, make_worker, lead)

    for person in (first, second):
        await director_service.override_day_attendance(
            db, person.id, today_kyiv(), _Override(True, 4), lead
        )

    management = (
        (
            await db.execute(
                select(Shift).where(Shift.date == today_kyiv(), Shift.is_management.is_(True))
            )
        )
        .scalars()
        .all()
    )
    assert len(management) == 1
    assert await _rows(db, management[0].id) == {first.id, second.id}


async def test_the_foreman_panel_never_opens_the_management_shift(db, make_worker, make_shift):
    lead = await make_worker("shift_lead")
    nobody_marked = await make_worker("worker", specialization="welder")
    await _crew_draft_of(db, make_shift, make_worker, lead)
    await director_service.override_day_attendance(
        db, nobody_marked.id, today_kyiv(), _Override(True, 5), lead
    )
    management = (await db.execute(select(Shift).where(Shift.is_management.is_(True)))).scalar_one()
    before = await _rows(db, management.id)

    foreman = await make_worker("sub_admin", specialization="foreman")
    state = await get_or_create_shift(foreman.unique_code, db)

    assert state["shift_id"] != management.id
    await db.refresh(management)
    assert management.status == "closed"
    assert await _rows(db, management.id) == before


async def test_the_merge_treats_the_management_row_as_settled(db, make_worker, make_shift):
    lead = await make_worker("shift_lead")
    person = await make_worker("worker")
    await _crew_draft_of(db, make_shift, make_worker, lead)
    await director_service.override_day_attendance(
        db, person.id, today_kyiv(), _Override(True, 5), lead
    )

    # A foreman who marks the same person afterwards and hands his shift in.
    foreman = await make_worker("sub_admin")
    closed = await make_shift(foreman, status="closed")
    db.add(Attendance(shift_id=closed.id, worker_id=person.id, is_present=True, hours=11))
    await db.flush()

    days = await load_worked_days(db, today_kyiv(), today_kyiv(), worker_ids=[person.id])
    assert [d.hours for d in days] == [Decimal(5)]


async def test_the_shape_check_refuses_a_management_draft(db):
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError, match="ck_shifts_management_shape"):
        async with db.begin_nested():
            db.add(Shift(date=today_kyiv(), foreman_id=None, status="draft", is_management=True))
            await db.flush()
