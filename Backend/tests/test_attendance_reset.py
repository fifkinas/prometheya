"""
«Скинути явку»: the tombstone that keeps a reset reset.

Deleting Attendance rows alone cannot work — the foreman panel re-inserts
present-9h defaults on every open, the submit re-inserts the auto-self row,
and an offline tablet replays its marks on sync. Each test here pins one of
those resurrection paths shut, plus the one deliberate way back: a live
foreman PUT clears the tombstone, because marking someone after a reset is
normal work again.
"""

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import Attendance, AttendanceReset

pytestmark = pytest.mark.asyncio


async def _open_panel(client, headers):
    resp = await client.get("/api/v1/foreman/shift/current", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _reset_worker(client, headers, worker_id, target_date):
    return await client.post(
        "/api/v1/director/attendance/reset",
        headers=headers,
        json={"worker_id": worker_id, "target_date": target_date.isoformat()},
    )


async def _rows_for(db, worker_id):
    res = await db.execute(select(Attendance).where(Attendance.worker_id == worker_id))
    return res.scalars().all()


async def _tombstones_for(db, worker_id):
    res = await db.execute(select(AttendanceReset).where(AttendanceReset.worker_id == worker_id))
    return res.scalars().all()


async def test_reset_deletes_marks_and_the_panel_does_not_resurrect_them(
    db, client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    # Opening the panel writes the default present-9h row.
    await _open_panel(client, auth_cookie(foreman))
    assert len(await _rows_for(db, worker.id)) == 1

    resp = await _reset_worker(client, auth_cookie(director), worker.id, today_kyiv())
    assert resp.status_code == 200, resp.text
    assert await _rows_for(db, worker.id) == []

    # The trap this table exists for: reopening the panel used to re-insert
    # the default row, silently undoing the director's reset.
    state = await _open_panel(client, auth_cookie(foreman))
    assert all(a["worker_id"] != worker.id for a in state["attendances"]), (
        "the panel reload resurrected a reset worker's default row"
    )
    assert len(await _tombstones_for(db, worker.id)) == 1


async def test_a_live_mark_after_the_reset_clears_the_tombstone(
    db, client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    shift_id = state["shift_id"]
    assert (
        await _reset_worker(client, auth_cookie(director), worker.id, today_kyiv())
    ).status_code == 200

    marked = await client.put(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{worker.id}",
        headers=auth_cookie(foreman),
        json={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "sick"},
    )
    assert marked.status_code == 200, marked.text

    rows = await _rows_for(db, worker.id)
    assert len(rows) == 1
    assert rows[0].is_present is False
    assert await _tombstones_for(db, worker.id) == [], (
        "a deliberate live mark must clear the tombstone"
    )


async def test_an_offline_replay_cannot_out_vote_the_director(db, client, make_worker, auth_cookie):
    """A tablet that was offline during the reset replays its old marks on
    sync — those marks are dropped, not applied."""
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    await _open_panel(client, auth_cookie(foreman))
    assert (
        await _reset_worker(client, auth_cookie(director), worker.id, today_kyiv())
    ).status_code == 200

    replay = await client.post(
        "/api/v1/foreman/sync-shift",
        headers=auth_cookie(foreman),
        json={
            "shift_date": today_kyiv().isoformat(),
            "foreman_code": "ignored",
            "attendances": [{"worker_id": worker.id, "is_present": True, "hours": 9, "minutes": 0}],
            "work_logs": [],
        },
    )
    assert replay.status_code == 200, replay.text
    assert await _rows_for(db, worker.id) == [], (
        "an offline tablet's replay restored a mark the director erased"
    )
    assert len(await _tombstones_for(db, worker.id)) == 1


async def test_the_foremans_own_submit_does_not_restore_his_reset_day(
    db, client, make_worker, auth_cookie
):
    """The auto-self row is the third resurrection path: a reset foreman
    closing his shift must stay unmarked."""
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")

    assert (
        await _reset_worker(client, auth_cookie(director), foreman.id, today_kyiv())
    ).status_code == 200

    submit = await client.post(
        "/api/v1/foreman/sync-shift",
        headers=auth_cookie(foreman),
        json={
            "shift_date": today_kyiv().isoformat(),
            "foreman_code": "ignored",
            "attendances": [],
            "work_logs": [],
        },
    )
    assert submit.status_code == 200, submit.text
    assert await _rows_for(db, foreman.id) == [], (
        "submitting the shift re-created the reset foreman's auto-self row"
    )


async def test_the_reset_worker_disappears_from_the_export(db, client, make_worker, auth_cookie):
    from services.admin_service import get_daily_shift_data

    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker", full_name="Скинутий Працівник")

    await _open_panel(client, auth_cookie(foreman))
    assert (
        await _reset_worker(client, auth_cookie(director), worker.id, today_kyiv())
    ).status_code == 200

    # The export reads submitted statements only — close the shift the way a
    # tablet does. The empty payload replays nothing, so the reset holds.
    submit = await client.post(
        "/api/v1/foreman/sync-shift",
        headers=auth_cookie(foreman),
        json={
            "shift_date": today_kyiv().isoformat(),
            "foreman_code": "ignored",
            "attendances": [],
            "work_logs": [],
        },
    )
    assert submit.status_code == 200, submit.text

    attendance_rows, _logs = await get_daily_shift_data(db, today_kyiv())
    assert all(r["Працівник"] != "Скинутий Працівник" for r in attendance_rows), (
        "the export still pays a worker whose day was reset"
    )


async def test_day_reset_erases_everyone_and_tombstones_the_roster(
    db, client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker_a = await make_worker("worker")
    worker_b = await make_worker("worker")

    await _open_panel(client, auth_cookie(foreman))
    assert len(await _rows_for(db, worker_a.id)) == 1

    resp = await client.post(
        "/api/v1/director/attendance/reset-day",
        headers=auth_cookie(director),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert resp.status_code == 200, resp.text

    assert await _rows_for(db, worker_a.id) == []
    assert await _rows_for(db, worker_b.id) == []
    # Both had rows; both are tombstoned, so no panel reload brings them back.
    assert len(await _tombstones_for(db, worker_a.id)) == 1
    assert len(await _tombstones_for(db, worker_b.id)) == 1

    state = await _open_panel(client, auth_cookie(foreman))
    assert state["attendances"] == [], "the panel reload refilled a fully reset day"


async def test_day_reset_with_no_marks_is_a_409(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    resp = await client.post(
        "/api/v1/director/attendance/reset-day",
        headers=auth_cookie(director),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert resp.status_code == 409, resp.text


async def test_reset_permissions(client, make_worker, auth_cookie):
    """Per-worker reset now rides OVERRIDE_ATTENDANCE, not VIEW_ALL_LOGS.

    It used to ride the read right, so «pinned here so a permission change is
    loud» said out loud that a foreman could erase anybody's day. Batch 19
    split the write off; the HR manager keeps it, the foreman does not, and a
    line worker never had it. Erasing the WHOLE day stays MANAGE_SYSTEM: even
    the HR manager may not.

    «HR-Менеджер» rather than a supervisor because the point is a bundle that
    corrects the calendar WITHOUT full authority. She was the only one of those
    from e5b2c8a41f36 until «Ж-1b» (05.09.2026) put «Керівник зміни» back at
    rank 5 holding the same right; who else holds it is
    tests/test_attendance_override_rights.py, and what is pinned here is that
    neither of them may erase the WHOLE day.
    """
    line_worker = await make_worker("worker")
    foreman = await make_worker("sub_admin")
    supervisor = await make_worker("hr")
    target = await make_worker("worker")

    for stranger in (line_worker, foreman):
        denied = await _reset_worker(client, auth_cookie(stranger), target.id, today_kyiv())
        assert denied.status_code == 403, denied.text

    allowed = await _reset_worker(client, auth_cookie(supervisor), target.id, today_kyiv())
    assert allowed.status_code == 200, allowed.text

    day_denied = await client.post(
        "/api/v1/director/attendance/reset-day",
        headers=auth_cookie(supervisor),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert day_denied.status_code == 403, day_denied.text


async def test_resetting_a_missing_worker_is_404(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    resp = await _reset_worker(client, auth_cookie(director), 999_999_999, today_kyiv())
    assert resp.status_code == 404, resp.text
