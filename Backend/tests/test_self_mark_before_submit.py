"""Nobody hands in a day they have not answered for.

Until 28.08.2026 the panel answered for them. Opening it seeded a presence row
for everyone in the roster, the holder included once «Може відмічати себе» was
on, so «Моя явка» was drawn already switched on and full of nine hours nobody
had typed. A senior who worked four hours, or did not come in at all, handed in
a shift that said otherwise and never saw the sentence it made.

Three changes, pinned here together because each alone is a half-measure:

1.  Opening the panel writes no row for the person opening it. That is what
    makes "no row" mean "has not said yet" rather than "has not been asked".
2.  A senior of a trade is in his own roster at all — the trade filter used to
    delete the very person it filters for, so there was no control to answer in.
3.  The submit refuses while that row is missing. The owner's instruction on
    28.08.2026: show them a window saying they have not marked themselves, and
    do not let them past until they have.

The refusal is narrow on purpose, and the tests below are mostly about its
edges: an ordinary foreman must not meet it (his presence is still written for
him by the submit), the offline queue must still drain days whose answer can no
longer be given, and the control panel's «Здати за бригадира» must keep working
for exactly the foreman who is not there to answer.
"""

from datetime import timedelta

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select

from core.errors import ShiftStateError
from core.schemas import AttendanceItem, SyncShiftRequest
from core.timeutils import today_kyiv
from database.models import Attendance, Shift
from services.foreman_service import (
    close_shift_and_notify,
    get_allowed_workers,
    get_or_create_shift,
    process_offline_sync,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


async def rows_for(db, shift_id: int) -> set[int]:
    res = await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == shift_id))
    return {wid for wid in res.scalars().all() if wid is not None}


def payload_for(shift, foreman, attendances=None) -> SyncShiftRequest:
    return SyncShiftRequest(
        shift_date=shift.date,
        foreman_code=foreman.unique_code,
        attendances=attendances or [],
        work_logs=[],
    )


# ------------------------------------------------------- opening writes no row


async def test_opening_the_panel_leaves_the_holders_own_day_blank(db, make_worker):
    """The change that gives «no row» its meaning.

    A senior with the switch on is in his own roster. The default rows written
    when the panel opens must skip him, or the question is answered before he
    has read it.
    """
    # No senior post, so SENIOR_TRADES does not narrow the roster and the only
    # thing deciding who gets a default row is the rule under test.
    senior = await make_worker("senior", can_mark_self=True)
    welder = await make_worker("worker", specialization="welder")

    state = await get_or_create_shift(senior.unique_code, db)

    marked = await rows_for(db, state["shift_id"])
    assert welder.id in marked, "the crew still gets its «авто-явка» default"
    assert senior.id not in marked


async def test_a_senior_of_a_trade_is_in_his_own_list_at_all(db, make_worker):
    """The trade filter must not delete the person it is filtering for.

    «Старший зварник» is neither a welder nor management, so none of the arms
    of the senior's trade clause matched his own row and he was silently cut
    from the roster the switch had just put him in. Nothing showed it while the
    submit wrote his hours for him; with the submit now refusing an unanswered
    day it would be a shift that can never be handed in, for exactly the two
    senior posts the previous batch made reachable.
    """
    senior = await make_worker("senior", can_mark_self=True, specialization="senior_welder")

    roster = await get_allowed_workers(db, senior)
    assert senior.id in {w.id for w in roster}

    # Present in the list, absent from the marks: the question is asked, not
    # answered.
    state = await get_or_create_shift(senior.unique_code, db)
    assert senior.id not in await rows_for(db, state["shift_id"])


async def test_and_a_senior_in_somebody_elses_roster_keeps_the_default(db, make_worker):
    """Only the holder is skipped, and only in the shift they hold.

    A `senior` logs in like management but is a line worker in the «табель».
    Standing in a foreman's crew he is marked like the rest of it.
    """
    foreman = await make_worker("sub_admin", specialization="foreman")
    senior = await make_worker("senior", can_mark_self=True, specialization="senior_solderer")

    state = await get_or_create_shift(foreman.unique_code, db)

    assert senior.id in await rows_for(db, state["shift_id"])


# ----------------------------------------------------------------- the refusal


async def test_a_shift_is_refused_while_its_holder_has_not_answered(db, make_worker, make_shift):
    senior = await make_worker("senior", can_mark_self=True)
    worker = await make_worker("worker")
    shift = await make_shift(senior)

    with pytest.raises(ShiftStateError) as excinfo:
        await process_offline_sync(
            payload_for(
                shift, senior, [AttendanceItem(worker_id=worker.id, is_present=True, hours=9)]
            ),
            db,
            BackgroundTasks(),
            senior,
        )

    assert "не відмітили себе" in str(excinfo.value)
    # The refusal names the repair, and the shift is where it was: the tablet
    # replays the very same payload once the mark is there.
    assert shift.status == "draft"


async def test_the_same_shift_goes_in_once_the_answer_is_in_the_payload(
    db, make_worker, make_shift
):
    """The mark may arrive with the submit itself — the guard runs after it.

    This is the ordinary tablet close: the toggle in «Моя явка» writes live
    during the shift, and the payload restates it.
    """
    senior = await make_worker("senior", can_mark_self=True)
    shift = await make_shift(senior)

    await process_offline_sync(
        payload_for(shift, senior, [AttendanceItem(worker_id=senior.id, is_present=True, hours=4)]),
        db,
        BackgroundTasks(),
        senior,
    )

    assert shift.status == "closed"


async def test_an_absence_is_an_answer_too(db, make_worker, make_shift):
    """«Я сьогодні не на роботі» is a day recorded, not a day skipped."""
    senior = await make_worker("senior", can_mark_self=True)
    shift = await make_shift(senior)

    await process_offline_sync(
        payload_for(
            shift, senior, [AttendanceItem(worker_id=senior.id, is_present=False, hours=0)]
        ),
        db,
        BackgroundTasks(),
        senior,
    )

    assert shift.status == "closed"


# ------------------------------------------------------------------- the edges


async def test_an_ordinary_foreman_never_meets_it(db, make_worker, make_shift):
    """`can_mark_self` off — the default, and every foreman in the plant today.

    He is in nobody's roster including his own, and his presence is written by
    the act of submitting. Demanding a mark he has no control to make would
    stop the whole shop floor handing anything in.
    """
    foreman = await make_worker("sub_admin", can_mark_self=False)
    shift = await make_shift(foreman)

    await process_offline_sync(payload_for(shift, foreman), db, BackgroundTasks(), foreman)

    assert shift.status == "closed"
    # And the auto-self row is still written for him.
    assert foreman.id in await rows_for(db, shift.id)


async def test_hr_is_never_held_however_the_switch_is_set(db, make_worker, make_shift):
    """The one bundle above the floor that does not record its own day.

    `mark_own_attendance` refuses HR by name, so holding their submit hostage to
    a mark would leave the shift unsubmittable by any route. The guard asks
    exactly the predicate the write uses, which is what keeps the two in step.
    """
    hr = await make_worker("hr", can_mark_self=True)
    shift = await make_shift(hr)

    await process_offline_sync(payload_for(shift, hr), db, BackgroundTasks(), hr)

    assert shift.status == "closed"


async def test_yesterdays_queued_shift_still_drains(db, make_worker, make_shift):
    """The offline queue is the reason this endpoint exists.

    A tablet that spent the weekend without wifi replays days whose answer can
    no longer be given — the toggle only ever writes today. Holding those would
    wedge the queue on a mark nobody can now make.
    """
    senior = await make_worker("senior", can_mark_self=True)
    shift = await make_shift(senior, date=today_kyiv() - timedelta(days=1))

    await process_offline_sync(payload_for(shift, senior), db, BackgroundTasks(), senior)

    assert shift.status == "closed"


async def test_an_exported_shift_is_not_held_either(db, make_worker, make_shift):
    """Past the export the mark itself would be refused.

    `assert_can_edit_shift` turns away an `exported` shift, which is the route
    «Моя явка» writes through on the tablet — so asking for the mark here would
    leave the day stuck between two refusals.
    """
    senior = await make_worker("senior", can_mark_self=True)
    shift = await make_shift(senior, status="exported")

    await process_offline_sync(payload_for(shift, senior), db, BackgroundTasks(), senior)

    assert shift.status == "exported"


async def test_the_director_can_still_hand_in_the_shift_of_a_foreman_who_is_not_there(
    db, make_worker, make_shift
):
    """«Здати за бригадира» keeps no lock, deliberately.

    That button exists because the tablet died or its foreman went home. Making
    it wait for his own mark would block the one control written for his
    absence.
    """
    senior = await make_worker("senior", can_mark_self=True)
    director = await make_worker("super_admin", can_mark_self=True)
    shift = await make_shift(senior)

    await close_shift_and_notify(shift.id, db, BackgroundTasks(), director)

    refreshed = (await db.execute(select(Shift).where(Shift.id == shift.id))).scalar_one()
    assert refreshed.status == "closed"
