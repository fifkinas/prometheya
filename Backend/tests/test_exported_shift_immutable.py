"""
An exported shift never goes back to "closed", and nobody edits one in place.

The 17:40 export marks shifts `exported` and uploads the day's report. Two paths
could demote one afterwards: the tablet's offline queue replaying a report whose
response was lost, and a supervisor pressing close on an already-exported shift.
Either way the next boot's catch-up saw `closed` again and exported the date a
second time — as a partial file under the same Drive filename as the full one.

The third path did not demote anything — it simply wrote. `assert_can_edit_shift`
waved every supervisor through by rank before it looked at the status at all, so
the attendance PUT, the work-log POST and the work-log DELETE all accepted an
exported shift. Meanwhile the director's own three attendance paths refused the
very same edit through `assert_day_not_exported`. Same person, same day, refused
on one screen and accepted on another, with the database quietly drifting away
from a document somebody had been paid from (audit 26.08.2026, finding M-2).
"""

from datetime import timedelta

import pytest
from fastapi import BackgroundTasks

from core.errors import ShiftStateError
from core.schemas import AttendanceItem, SyncShiftRequest
from core.timeutils import now_kyiv
from services.foreman_service import (
    assert_can_edit_shift,
    close_shift_and_notify,
    process_offline_sync,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


async def test_offline_replay_does_not_demote_an_exported_shift(db, make_worker, make_shift):
    foreman = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker")
    shift = await make_shift(foreman, status="exported")
    shift.submitted_at = now_kyiv() - timedelta(hours=2)
    await db.flush()

    payload = SyncShiftRequest(
        shift_date=shift.date,
        foreman_code=foreman.unique_code,
        attendances=[AttendanceItem(worker_id=worker.id, is_present=True, hours=9)],
        work_logs=[],
    )

    await process_offline_sync(payload, db, BackgroundTasks(), foreman)

    await db.refresh(shift)
    assert shift.status == "exported", (
        "повторний sync повернув зміну в 'closed' — наступний catch-up вивантажив би дату вдруге"
    )


async def test_reclosing_an_exported_shift_is_refused(db, make_worker, make_shift):
    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman, status="exported")
    shift.submitted_at = now_kyiv() - timedelta(hours=2)
    await db.flush()

    with pytest.raises(ShiftStateError) as exc:
        await close_shift_and_notify(shift.id, db, BackgroundTasks())

    assert exc.value.status_code == 409
    await db.refresh(shift)
    assert shift.status == "exported"


async def test_a_closed_shift_still_closes_normally(db, make_worker, make_shift):
    """The ordinary close path is untouched: draft -> closed with a timestamp."""
    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman, status="draft")

    await close_shift_and_notify(shift.id, db, BackgroundTasks())

    await db.refresh(shift)
    assert shift.status == "closed"
    assert shift.submitted_at is not None


# --- a supervisor may correct a closed shift, never an exported one (M-2) ---


async def test_a_supervisor_cannot_edit_an_exported_shift(db, make_worker, make_shift):
    """The guard behind the attendance PUT, the log POST and the log DELETE."""
    foreman = await make_worker(role="sub_admin")
    boss = await make_worker(role="super_admin")
    shift = await make_shift(foreman, status="exported")

    with pytest.raises(ShiftStateError) as exc:
        await assert_can_edit_shift(db, shift.id, boss)

    assert exc.value.status_code == 409
    # The message names the way out, because there is one («Х-9»): the
    # person's card, where a holder of CORRECT_EXPORTED_DAY confirms the change.
    assert "з картки людини" in exc.value.detail


async def test_a_supervisor_still_corrects_a_closed_shift(db, make_worker, make_shift):
    """«Здати за бригадира» is the whole reason the rank bypass exists, and it
    is untouched: a submitted day is still a supervisor's to correct."""
    foreman = await make_worker(role="sub_admin")
    boss = await make_worker(role="super_admin")
    shift = await make_shift(foreman, status="closed")

    allowed = await assert_can_edit_shift(db, shift.id, boss)

    assert allowed.id == shift.id


async def test_a_foremans_own_draft_survives_a_colleagues_export(db, make_worker, make_shift):
    """The guard reads the shift's own status, not the date's, and that matters:
    a draft nobody exported is still editable even when another foreman's shift
    on the same day has gone out. The day rule belongs to the director's paths,
    which write by date and have no shift in hand to ask about."""
    mine = await make_worker(role="sub_admin")
    theirs = await make_worker(role="sub_admin")
    boss = await make_worker(role="super_admin")
    await make_shift(theirs, status="exported")
    my_draft = await make_shift(mine, status="draft")

    allowed = await assert_can_edit_shift(db, my_draft.id, boss)

    assert allowed.id == my_draft.id
