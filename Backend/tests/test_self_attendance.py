"""
The foreman's own attendance: written by submitting, never by hand.

A foreman marking himself present was a self-approval loophole: his own roster
now excludes him, opening his shift creates no row for him, and the only thing
that writes his presence is the act of submitting the shift -- as an auto row
(`is_auto_self`) that any deliberate mark from anyone else outranks in the
payroll merge (core/timesheet.py).
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance

pytestmark = pytest.mark.asyncio


async def _submit_shift(client, headers, shift_date, attendances=None):
    """The foreman panel's close: attendance payload, empty work_logs."""
    return await client.post(
        "/api/v1/foreman/sync-shift",
        headers=headers,
        json={
            "shift_date": shift_date.isoformat(),
            "foreman_code": "ignored -- identity comes from the cookie",
            "attendances": attendances or [],
            "work_logs": [],
        },
    )


async def _self_row(db, shift_id, worker_id):
    res = await db.execute(
        select(Attendance).where(Attendance.shift_id == shift_id, Attendance.worker_id == worker_id)
    )
    return res.scalar_one_or_none()


async def test_the_foreman_is_not_in_his_own_roster(client, make_worker, auth_cookie):
    """
    GET /foreman/workers built the list he can mark -- with himself in it,
    defaulted to present 9h the moment he opened the panel.
    """
    me = await make_worker("sub_admin", full_name="Бригадир Сам")
    colleague = await make_worker("sub_admin", full_name="Бригадир Колега")
    worker = await make_worker("worker")

    response = await client.get("/api/v1/foreman/workers", headers=auth_cookie(me))
    assert response.status_code == 200, response.text
    ids = {w["id"] for w in response.json()}

    assert me.id not in ids, "the foreman can still see himself in his own roster"
    # Other foremen stay visible and markable -- that is who corrects his day.
    assert colleague.id in ids
    assert worker.id in ids


async def test_opening_a_shift_creates_no_row_for_the_foreman_himself(
    db, client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")

    response = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))
    assert response.status_code == 200, response.text
    shift_id = response.json()["shift_id"]

    assert await _self_row(db, shift_id, foreman.id) is None, (
        "opening the panel wrote a default presence row for the foreman himself"
    )
    # The roster auto-fill still covers everyone else.
    assert await _self_row(db, shift_id, worker.id) is not None


async def test_a_senior_still_gets_the_default_presence_row(db, client, make_worker, auth_cookie):
    """
    Seniors sign in like management (PASSWORD_2FA_ROLES) but stay line workers
    on the timesheet: opening a foreman panel must auto-fill their presence
    exactly like any worker's, while true management stays off the roster.
    """
    foreman = await make_worker("sub_admin")
    senior = await make_worker("senior")
    boss = await make_worker("super_admin")

    response = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))
    assert response.status_code == 200, response.text
    shift_id = response.json()["shift_id"]

    assert await _self_row(db, shift_id, senior.id) is not None, (
        "the senior lost the auto-явка default row"
    )
    assert await _self_row(db, shift_id, boss.id) is None, (
        "management must never receive a default presence row"
    )


async def test_submitting_writes_the_flagged_auto_presence_row(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="draft")

    response = await _submit_shift(client, auth_cookie(foreman), shift.date)
    assert response.status_code == 200, response.text

    row = await _self_row(db, shift.id, foreman.id)
    assert row is not None, "submitting did not record the foreman's presence"
    assert row.is_present is True
    assert (row.hours, row.minutes) == (9, 0)
    assert row.is_auto_self is True, "the row is not flagged as auto -- it would win merges"


async def test_a_mark_already_placed_for_him_survives_the_submit(
    db, client, make_worker, make_shift, auth_cookie
):
    """
    A supervisor marked him absent inside his own shift before he pressed
    submit. The submit's DO NOTHING must not overwrite a person's judgement
    with the 9h default.
    """
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="draft")
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=foreman.id,
            is_present=False,
            hours=0,
            minutes=0,
            absence_reason="sick",
            is_auto_self=False,
        )
    )
    await db.flush()

    response = await _submit_shift(client, auth_cookie(foreman), shift.date)
    assert response.status_code == 200, response.text

    row = await _self_row(db, shift.id, foreman.id)
    assert row.is_present is False, "the submit overwrote a supervisor's absence mark"
    assert row.absence_reason == "sick"
    assert row.is_auto_self is False


async def test_a_manual_mark_clears_the_auto_flag(db, client, make_worker, make_shift, auth_cookie):
    """A director correcting the row afterwards turns it into a deliberate mark."""
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    shift = await make_shift(foreman, status="draft")

    submitted = await _submit_shift(client, auth_cookie(foreman), shift.date)
    assert submitted.status_code == 200, submitted.text

    corrected = await client.put(
        f"/api/v1/foreman/shift/{shift.id}/attendance/{foreman.id}",
        headers=auth_cookie(director),
        json={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "truancy"},
    )
    assert corrected.status_code == 200, corrected.text

    row = await _self_row(db, shift.id, foreman.id)
    assert row.is_present is False
    assert row.is_auto_self is False, "a hand-placed mark must stop being an auto row"


async def test_the_merged_export_pays_the_absent_mark_over_the_auto_presence(
    db, client, make_worker, make_shift, auth_cookie
):
    """
    End to end through the on-demand export: he submitted (auto-present 9h)
    AFTER a colleague had marked him absent -- and the absence still wins,
    which is the owner's «нижча цифра перемагає» for foremen.
    """
    from services.admin_service import get_daily_shift_data

    me = await make_worker("sub_admin", full_name="Бригадир Спірний")
    colleague = await make_worker("sub_admin")

    their_shift = await make_shift(colleague, status="closed")
    their_shift.submitted_at = now_kyiv() - timedelta(hours=2)
    db.add(
        Attendance(
            shift_id=their_shift.id,
            worker_id=me.id,
            is_present=False,
            hours=0,
            minutes=0,
            absence_reason="truancy",
            is_auto_self=False,
        )
    )
    await db.flush()

    my_shift = await make_shift(me, status="draft")
    response = await _submit_shift(client, auth_cookie(me), my_shift.date)
    assert response.status_code == 200, response.text

    attendance_rows, _logs = await get_daily_shift_data(db, today_kyiv())
    row = next(r for r in attendance_rows if r["Працівник"] == "Бригадир Спірний")

    assert row["Явка"] == "Прогул", (
        f"the submit-generated presence outranked a colleague's absence mark: {row}"
    )
    assert row["Відпрацьовані години"] == "-"
