"""«Моя явка»: the one timesheet write whose subject is the person writing it.

The rules being pinned here are the three the endpoint has no other way to
state — yourself, today, and only if the plant said so — plus the one thing
that decides whether any of it reaches payroll: the shift's status. The 17:40
export claims `closed` shifts and nothing else (services/export_job.py), so a
manager's day left in a draft nobody submits is a day that is never paid.
"""

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select

from core.errors import ForbiddenError, ShiftStateError
from core.schemas import AttendanceItem, AttendanceUpdate, SyncShiftRequest
from core.timeutils import today_kyiv
from database.models import AdminActionLog, Attendance, Shift
from services import self_attendance
from services.foreman_service import get_or_create_shift, process_offline_sync, reopen_shift

pytestmark = pytest.mark.asyncio


def mark(hours: int = 7, minutes: int = 30, present: bool = True) -> AttendanceUpdate:
    return AttendanceUpdate(is_present=present, hours=hours, minutes=minutes)


async def own_row(db, worker):
    res = await db.execute(
        select(Attendance)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(Shift.foreman_id == worker.id, Attendance.worker_id == worker.id)
    )
    return res.scalar_one_or_none()


async def rows_in(db, shift_id: int) -> set[int]:
    res = await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == shift_id))
    return {wid for wid in res.scalars().all() if wid is not None}


async def test_a_director_marking_himself_lands_in_a_shift_the_export_will_claim(db, make_worker):
    director = await make_worker("super_admin", can_mark_self=True)

    await self_attendance.mark_own_attendance(db, director, mark(hours=6, minutes=15))

    row = await own_row(db, director)
    assert row is not None
    assert (row.hours, row.minutes, row.is_present) == (6, 15, True)
    # Not an auto-self row: he decided, and the payroll merge must not let a
    # foreman's default nine hours quietly outrank what he said about himself.
    assert row.is_auto_self is False
    assert row.edited_by_id == director.id

    shift = (await db.execute(select(Shift).where(Shift.id == row.shift_id))).scalar_one()
    assert shift.date == today_kyiv()
    # The whole point: `draft` here would never reach the 17:40 export.
    assert shift.status == "closed"


async def test_marking_twice_corrects_the_day_rather_than_doubling_it(db, make_worker):
    senior = await make_worker("senior", can_mark_self=True)

    await self_attendance.mark_own_attendance(db, senior, mark(hours=4))
    state = await self_attendance.mark_own_attendance(db, senior, mark(hours=8))

    rows = (
        (await db.execute(select(Attendance).where(Attendance.worker_id == senior.id)))
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert rows[0].hours == 8
    assert state["hours"] == 8
    assert state["marked"] is True


async def test_a_foremans_own_shift_is_not_submitted_out_from_under_him(
    db, make_worker, make_shift
):
    """The case that decides the design: his crew's day is not his own.

    He has a draft open with people in it. Closing that shift because he said
    how long he was here would hand his whole statement in — hours before it is
    finished, and after that only a supervisor can reopen it.
    """
    foreman = await make_worker("sub_admin", can_mark_self=True)
    worker = await make_worker("worker")
    shift = await make_shift(foreman)
    db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9))
    await db.flush()

    await self_attendance.mark_own_attendance(db, foreman, mark())

    await db.refresh(shift)
    assert shift.status == "draft"
    row = await own_row(db, foreman)
    assert row is not None and row.shift_id == shift.id


async def test_a_self_marked_shift_takes_a_crew_only_through_reopen(db, make_worker):
    """The other half of the same rule, at the moment the two cases meet.

    He marks himself from the control panel at 08:00 with no crew entered yet,
    so the shift is closed and exportable. Until 02.10.2026 picking up the
    tablet put it back to draft and filled it with the whole roster — and a
    look that went no further left his mark hidden in a draft nobody handed in
    («ДФ-1»). Now a look changes nothing; the crew comes in through
    «Відкрити зміну для бригади», and the day goes back in with his mark.
    """
    foreman = await make_worker("sub_admin", can_mark_self=True, specialization="foreman")
    welder = await make_worker("worker", specialization="welder")

    await self_attendance.mark_own_attendance(db, foreman, mark())
    shift = (await db.execute(select(Shift).where(Shift.foreman_id == foreman.id))).scalar_one()
    shift_id = shift.id
    assert shift.status == "closed"

    # A look: the shift stays closed and holds his one row.
    await get_or_create_shift(foreman.unique_code, db)
    await db.refresh(shift)
    assert shift.status == "closed"
    assert await rows_in(db, shift_id) == {foreman.id}

    # The door: reopen, and the next look prefills the draft it leaves.
    await reopen_shift(db, shift_id, foreman, BackgroundTasks())
    await get_or_create_shift(foreman.unique_code, db)
    await db.refresh(shift)
    assert shift.status == "draft"
    assert await rows_in(db, shift_id) == {foreman.id, welder.id}
    log = (
        await db.execute(
            select(AdminActionLog.description).where(AdminActionLog.action_type == "Зміна")
        )
    ).scalar_one()
    assert log == f"Відкрито зміну для бригади після власної відмітки (зміна #{shift_id})"

    # His own mark is still his, and the submit takes the day with it.
    await process_offline_sync(
        SyncShiftRequest(
            shift_date=today_kyiv(),
            foreman_code=foreman.unique_code,
            attendances=[
                AttendanceItem(worker_id=foreman.id, is_present=True, hours=7, minutes=30),
                AttendanceItem(worker_id=welder.id, is_present=True, hours=9),
            ],
            work_logs=[],
        ),
        db,
        BackgroundTasks(),
        foreman,
    )
    await db.refresh(shift)
    assert shift.status == "closed" and shift.submitted_at is not None
    row = await own_row(db, foreman)
    assert row is not None and (row.hours, row.minutes) == (7, 30)


async def test_the_widget_is_told_when_the_mark_sits_in_a_draft(db, make_worker, make_shift):
    """«ДФ-1b»: a mark saved into a crew's draft is not on the board yet.

    The card used to say «saved» where the board said «unmarked». The shift's
    status rides with the state so the card can say why.
    """
    alone = await make_worker("super_admin", can_mark_self=True)
    state = await self_attendance.mark_own_attendance(db, alone, mark())
    assert state["shift_status"] == "closed"

    foreman = await make_worker("sub_admin", can_mark_self=True)
    shift = await make_shift(foreman)
    worker = await make_worker("worker")
    db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9))
    await db.flush()
    state = await self_attendance.mark_own_attendance(db, foreman, mark())
    assert state["shift_status"] == "draft"

    unmarked = await make_worker("super_admin", can_mark_self=True)
    assert (await self_attendance.own_attendance(db, unmarked))["shift_status"] is None


async def test_a_look_writes_nothing_into_an_exported_shift(db, make_worker, make_shift):
    """A worker registered after the export would otherwise gain nine hours in it."""
    foreman = await make_worker("sub_admin", specialization="foreman")
    shift = await make_shift(foreman, status="exported")
    shift_id = shift.id
    await make_worker("worker", specialization="welder")

    await get_or_create_shift(foreman.unique_code, db)

    await db.refresh(shift)
    assert shift.status == "exported"
    assert await rows_in(db, shift_id) == set()


async def test_a_submitted_shift_is_left_submitted(db, make_worker, make_shift):
    """`submitted_at` is what tells the two kinds of `closed` apart."""
    foreman = await make_worker("sub_admin", can_mark_self=True)
    from core.timeutils import now_kyiv

    shift = await make_shift(foreman, status="closed")
    shift.submitted_at = now_kyiv()
    await db.flush()

    await get_or_create_shift(foreman.unique_code, db)

    await db.refresh(shift)
    assert shift.status == "closed"


async def test_a_line_worker_is_refused_however_the_switch_is_set(db, make_worker):
    """Rank is the floor under the switch, not a second copy of it.

    A worker's day is recorded by whoever watched them work. `can_mark_self`
    exists to put somebody in their OWN roster, and on a `worker` card it was a
    control with nothing behind it (batch 2), and must not become a way in here.
    """
    worker = await make_worker("worker", can_mark_self=True)

    with pytest.raises(ForbiddenError):
        await self_attendance.mark_own_attendance(db, worker, mark())

    assert await own_row(db, worker) is None


async def test_a_manager_whose_switch_was_turned_off_is_refused(db, make_worker):
    senior = await make_worker("senior", can_mark_self=False)

    with pytest.raises(ForbiddenError):
        await self_attendance.mark_own_attendance(db, senior, mark())


async def test_hr_is_refused_however_the_switch_is_set(db, make_worker):
    """The one bundle above the floor that does not record its own day.

    `f1b6d3e9c257` turned the switch on for every rank at or above `senior`,
    which swept HR in with them. The owner drew the line by name on 28.08.2026
    («кроме ейчар менеджер»): HR keeps everybody else's calendar, and their own
    hours are not theirs to enter. Rank cannot express it — HR sits at 4,
    between the foreman at 3 and the director at 6, and both of those do mark
    themselves.
    """
    hr = await make_worker("hr", can_mark_self=True)

    with pytest.raises(ForbiddenError):
        await self_attendance.mark_own_attendance(db, hr, mark())

    assert await own_row(db, hr) is None


async def test_and_hr_is_told_so_rather_than_shown_a_form(db, make_worker):
    """Reading is not writing: the widget still says what the day holds.

    `allowed: false` with the real state, so «Моя явка» renders a sentence
    instead of a switch that would be refused on the way out.
    """
    hr = await make_worker("hr", can_mark_self=True)

    state = await self_attendance.own_attendance(db, hr)

    assert state["allowed"] is False
    assert state["marked"] is False


async def test_an_exported_day_is_refused_like_every_other_timesheet_write(
    db, make_worker, make_shift
):
    director = await make_worker("super_admin", can_mark_self=True)
    other = await make_worker("sub_admin")
    await make_shift(other, status="exported")

    with pytest.raises(ShiftStateError):
        await self_attendance.mark_own_attendance(db, director, mark())


async def test_the_mark_is_named_in_the_journal(db, make_worker):
    senior = await make_worker("senior", can_mark_self=True, full_name="Старший Олег")

    await self_attendance.mark_own_attendance(db, senior, mark(hours=5, minutes=0))

    logs = (
        (
            await db.execute(
                select(AdminActionLog).where(AdminActionLog.admin_name == senior.full_name)
            )
        )
        .scalars()
        .all()
    )
    assert len(logs) == 1
    assert logs[0].action_type == "Явка"
    assert "5 год" in logs[0].description


async def test_an_absent_day_records_no_hours(db, make_worker):
    senior = await make_worker("senior", can_mark_self=True)

    state = await self_attendance.mark_own_attendance(
        db, senior, mark(hours=9, minutes=0, present=False)
    )

    assert state["is_present"] is False
    row = await own_row(db, senior)
    assert row is not None and (row.hours, row.minutes) == (0, 0)


async def test_reading_the_day_says_what_is_allowed_without_writing_anything(db, make_worker):
    senior = await make_worker("senior", can_mark_self=False)

    state = await self_attendance.own_attendance(db, senior)

    assert state["allowed"] is False
    assert state["marked"] is False
    assert state["date"] == today_kyiv().isoformat()
    # Reading must not create the shift a write would have created.
    assert (
        await db.execute(select(Shift).where(Shift.foreman_id == senior.id))
    ).scalar_one_or_none() is None


async def test_somebody_elses_mark_for_me_is_not_mine_to_edit(db, make_worker, make_shift):
    """A foreman marked the director present. That row is the foreman's statement.

    It belongs to the foreman's shift, and «Моя явка» reads and writes only the
    row in the director's own — otherwise the widget would silently overwrite
    somebody's judgement about a colleague and call it a self-mark.
    """
    director = await make_worker("super_admin", can_mark_self=True)
    foreman = await make_worker("sub_admin")
    his_shift = await make_shift(foreman)
    db.add(Attendance(shift_id=his_shift.id, worker_id=director.id, is_present=True, hours=9))
    await db.flush()

    state = await self_attendance.own_attendance(db, director)
    assert state["marked"] is False

    await self_attendance.mark_own_attendance(db, director, mark(hours=3))

    theirs = (
        await db.execute(
            select(Attendance).where(
                Attendance.shift_id == his_shift.id, Attendance.worker_id == director.id
            )
        )
    ).scalar_one()
    assert theirs.hours == 9


async def test_the_route_writes_for_the_cookie_and_for_today(client, make_worker, auth_cookie):
    """No worker id and no date are expressible on the wire — that IS the guard."""
    senior = await make_worker("senior", can_mark_self=True)

    read = await client.get("/api/v1/auth/profile/attendance", headers=auth_cookie(senior))
    assert read.status_code == 200, read.text
    assert read.json()["attendance"] == {
        "date": today_kyiv().isoformat(),
        "allowed": True,
        "marked": False,
        "is_present": True,
        "hours": 9,
        "minutes": 0,
        "absence_reason": None,
        "locked": False,
        "marked_at": None,
        "shift_status": None,
    }

    wrote = await client.put(
        "/api/v1/auth/profile/attendance",
        headers=auth_cookie(senior),
        json={
            "is_present": True,
            "hours": 8,
            "minutes": 15,
            "worker_id": 999,
            "date": "2020-01-01",
        },
    )
    assert wrote.status_code == 200, wrote.text
    body = wrote.json()["attendance"]
    assert (body["hours"], body["minutes"], body["marked"]) == (8, 15, True)
    assert body["date"] == today_kyiv().isoformat()


async def test_the_route_refuses_a_line_worker_with_a_sentence_he_can_act_on(
    client, make_worker, auth_cookie
):
    worker = await make_worker("worker", can_mark_self=True)

    refused = await client.put(
        "/api/v1/auth/profile/attendance",
        headers=auth_cookie(worker),
        json={"is_present": True, "hours": 9, "minutes": 0},
    )

    assert refused.status_code == 403, refused.text
    assert "зверніться до керівництва" in refused.json()["detail"]
