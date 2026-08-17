"""
Once a day is exported, nobody rewrites its timesheet.

`assert_can_edit_shift` freezes a submitted shift everywhere a foreman touches
it, but the four director-side attendance writers went straight to the rows and
never looked at `Shift.status`. So any VIEW_ALL_LOGS holder — which includes
every foreman — could rewrite payroll for a day whose report had already been
uploaded to Drive and paid from. The file on Drive and the database then
disagreed, with nothing to say which was right.

The guard is one query (`_assert_day_not_exported`) placed in all four; these
tests pin each of them, and pin that an ordinary closed day is still editable —
correcting yesterday's mark before the 17:40 export is normal work.
"""

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import Attendance

pytestmark = pytest.mark.asyncio

EXPORTED_DETAIL_FRAGMENT = "вже експортовано"


async def _open_panel(client, headers):
    resp = await client.get("/api/v1/foreman/shift/current", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _mark_row_for(db, worker_id) -> Attendance:
    res = await db.execute(select(Attendance).where(Attendance.worker_id == worker_id))
    return res.scalars().first()


async def _export_the_day(db, shift_id):
    from database.models import Shift

    res = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res.scalar_one()
    shift.status = "exported"
    await db.flush()


async def test_single_row_override_is_refused_on_an_exported_day(
    db, client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    director = await make_worker("director")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    mark = await _mark_row_for(db, worker.id)
    await _export_the_day(db, state["shift_id"])

    resp = await client.put(
        f"/api/v1/director/attendance/{mark.id}/override",
        headers=auth_cookie(director),
        json={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "truancy"},
    )
    assert resp.status_code == 409, resp.text
    assert EXPORTED_DETAIL_FRAGMENT in resp.json()["detail"]

    await db.refresh(mark)
    assert mark.is_present is True, "the override rewrote a day that was already paid out"


async def test_day_override_is_refused_on_an_exported_day(db, client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    director = await make_worker("director")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=auth_cookie(director),
        json={
            "worker_id": worker.id,
            "target_date": today_kyiv().isoformat(),
            "is_present": False,
            "hours": 0,
            "minutes": 0,
        },
    )
    assert resp.status_code == 409, resp.text
    assert EXPORTED_DETAIL_FRAGMENT in resp.json()["detail"]


async def test_worker_reset_is_refused_on_an_exported_day(db, client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    director = await make_worker("director")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.post(
        "/api/v1/director/attendance/reset",
        headers=auth_cookie(director),
        json={"worker_id": worker.id, "target_date": today_kyiv().isoformat()},
    )
    assert resp.status_code == 409, resp.text

    assert await _mark_row_for(db, worker.id) is not None, (
        "the reset erased marks that an uploaded report was built from"
    )


async def test_day_reset_is_refused_on_an_exported_day(db, client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    director = await make_worker("director")
    await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.post(
        "/api/v1/director/attendance/reset-day",
        headers=auth_cookie(director),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert resp.status_code == 409, resp.text


async def test_a_closed_day_is_still_editable(db, client, make_worker, auth_cookie):
    """The guard names `exported` only. Correcting a mark on a closed shift
    before the 17:40 export is exactly what the override is for."""
    from database.models import Shift

    foreman = await make_worker("sub_admin")
    director = await make_worker("director")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    mark = await _mark_row_for(db, worker.id)

    res = await db.execute(select(Shift).where(Shift.id == state["shift_id"]))
    res.scalar_one().status = "closed"
    await db.flush()

    resp = await client.put(
        f"/api/v1/director/attendance/{mark.id}/override",
        headers=auth_cookie(director),
        json={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "truancy"},
    )
    assert resp.status_code == 200, resp.text

    await db.refresh(mark)
    assert mark.is_present is False


async def test_one_exported_shift_freezes_the_whole_date(db, client, make_worker, auth_cookie):
    """Several foremen own separate shifts per date and the export merges them,
    so a single exported row means the date's report is out — the other
    foremen's shifts are frozen with it."""
    foreman_a = await make_worker("sub_admin")
    foreman_b = await make_worker("sub_admin")
    director = await make_worker("director")
    worker = await make_worker("worker")

    state_a = await _open_panel(client, auth_cookie(foreman_a))
    await _open_panel(client, auth_cookie(foreman_b))
    # Only A's shift is exported; B's is still draft.
    await _export_the_day(db, state_a["shift_id"])

    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=auth_cookie(director),
        json={
            "worker_id": worker.id,
            "target_date": today_kyiv().isoformat(),
            "is_present": True,
            "hours": 12,
            "minutes": 0,
        },
    )
    assert resp.status_code == 409, resp.text
