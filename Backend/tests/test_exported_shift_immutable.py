# -*- coding: utf-8 -*-
"""
An exported shift never goes back to "closed".

The 17:40 export marks shifts `exported` and uploads the day's report. Two paths
could demote one afterwards: the tablet's offline queue replaying a report whose
response was lost, and a supervisor pressing close on an already-exported shift.
Either way the next boot's catch-up saw `closed` again and exported the date a
second time — as a partial file under the same Drive filename as the full one.
"""
from datetime import timedelta

import pytest
from fastapi import BackgroundTasks, HTTPException

from core.schemas import AttendanceItem, SyncShiftRequest
from core.timeutils import now_kyiv
from services.foreman_service import close_shift_and_notify, process_offline_sync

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
        "повторний sync повернув зміну в 'closed' — наступний catch-up "
        "вивантажив би дату вдруге"
    )


async def test_reclosing_an_exported_shift_is_refused(db, make_worker, make_shift):
    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman, status="exported")
    shift.submitted_at = now_kyiv() - timedelta(hours=2)
    await db.flush()

    with pytest.raises(HTTPException) as exc:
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
