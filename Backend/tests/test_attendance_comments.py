"""
Comments on attendance marks: «Усі, хто відмічає» see each other's notes.

The write convention is the part worth pinning: an absent comment field means
"leave the stored note alone" — so an ordinary switch flip never eats a note —
while an empty string deliberately clears it. The export prints every note
prefixed with its author in a «Коментарі» column.
"""

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import Attendance

pytestmark = pytest.mark.asyncio


async def _open_panel(client, headers):
    resp = await client.get("/api/v1/foreman/shift/current", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _put_mark(client, headers, shift_id, worker_id, **payload):
    body = {"is_present": True, "hours": 9, "minutes": 0, **payload}
    return await client.put(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{worker_id}",
        headers=headers,
        json=body,
    )


async def _comment_of(db, shift_id, worker_id):
    res = await db.execute(
        select(Attendance.comment).where(
            Attendance.shift_id == shift_id, Attendance.worker_id == worker_id
        )
    )
    return res.scalar_one()


async def test_a_comment_survives_a_toggle_and_an_empty_string_clears_it(
    db, client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    shift_id = state["shift_id"]

    wrote = await _put_mark(
        client, auth_cookie(foreman), shift_id, worker.id, comment="запізнився на годину"
    )
    assert wrote.status_code == 200, wrote.text
    assert await _comment_of(db, shift_id, worker.id) == "запізнився на годину"

    # A mark update without the field is a switch flip, not a note edit.
    toggled = await _put_mark(
        client, auth_cookie(foreman), shift_id, worker.id, is_present=False, hours=0
    )
    assert toggled.status_code == 200, toggled.text
    assert await _comment_of(db, shift_id, worker.id) == "запізнився на годину", (
        "flipping the switch ate the foreman's note"
    )

    cleared = await _put_mark(client, auth_cookie(foreman), shift_id, worker.id, comment="")
    assert cleared.status_code == 200, cleared.text
    assert await _comment_of(db, shift_id, worker.id) is None


async def test_foremen_see_each_others_comments(client, make_worker, auth_cookie):
    foreman_a = await make_worker("sub_admin", full_name="Бригадир Перший")
    foreman_b = await make_worker("sub_admin")
    worker = await make_worker("worker")

    state_a = await _open_panel(client, auth_cookie(foreman_a))
    wrote = await _put_mark(
        client, auth_cookie(foreman_a), state_a["shift_id"], worker.id, comment="пішов раніше"
    )
    assert wrote.status_code == 200, wrote.text

    state_b = await _open_panel(client, auth_cookie(foreman_b))
    others = [c for c in state_b["others_comments"] if c["worker_id"] == worker.id]
    assert others == [
        {"worker_id": worker.id, "foreman_name": "Бригадир Перший", "comment": "пішов раніше"}
    ]

    # The author's own panel carries the note on the row, not in others'.
    state_a2 = await _open_panel(client, auth_cookie(foreman_a))
    own_row = next(a for a in state_a2["attendances"] if a["worker_id"] == worker.id)
    assert own_row["comment"] == "пішов раніше"
    assert all(c["worker_id"] != worker.id for c in state_a2["others_comments"])


async def test_a_comment_rides_the_offline_sync(db, client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    replay = await client.post(
        "/api/v1/foreman/sync-shift",
        headers=auth_cookie(foreman),
        json={
            "shift_date": today_kyiv().isoformat(),
            "foreman_code": "ignored",
            "attendances": [
                {
                    "worker_id": worker.id,
                    "is_present": True,
                    "hours": 9,
                    "minutes": 0,
                    "comment": "працював у другому цеху",
                }
            ],
            "work_logs": [],
        },
    )
    assert replay.status_code == 200, replay.text
    assert await _comment_of(db, state["shift_id"], worker.id) == "працював у другому цеху"


async def test_the_export_prints_who_said_what(db, client, make_worker, auth_cookie):
    from services.admin_service import get_daily_shift_data

    foreman = await make_worker("sub_admin", full_name="Бригадир Експортний")
    worker = await make_worker("worker", full_name="Працівник Із Приміткою")

    state = await _open_panel(client, auth_cookie(foreman))
    wrote = await _put_mark(
        client, auth_cookie(foreman), state["shift_id"], worker.id, comment="запізнився"
    )
    assert wrote.status_code == 200, wrote.text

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
    row = next(r for r in attendance_rows if r["Працівник"] == "Працівник Із Приміткою")
    assert row["Коментарі"] == "Бригадир Експортний: запізнився"
    # Workers without notes get an empty cell, not a missing column.
    assert all("Коментарі" in r for r in attendance_rows)


async def test_the_day_override_writes_the_directors_note_everywhere(
    db, client, make_worker, auth_cookie
):
    foreman_a = await make_worker("sub_admin")
    foreman_b = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    state_a = await _open_panel(client, auth_cookie(foreman_a))
    state_b = await _open_panel(client, auth_cookie(foreman_b))

    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=auth_cookie(director),
        json={
            "worker_id": worker.id,
            "target_date": today_kyiv().isoformat(),
            "is_present": True,
            "hours": 8,
            "minutes": 0,
            "comment": "погоджено з директором",
        },
    )
    assert resp.status_code == 200, resp.text

    for shift_id in (state_a["shift_id"], state_b["shift_id"]):
        assert await _comment_of(db, shift_id, worker.id) == "погоджено з директором"
