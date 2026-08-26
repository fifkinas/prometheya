"""
«Перезаписати явку в усіх бригадирів» + the dossier's «Історія змін явки».

The single-row override edited one foreman's mark and left the others
standing, so the payroll merge re-opened the argument the director had just
settled. The day override writes the mark into EVERY shift of the date —
rows that exist and rows that don't alike — and the worker-keyed history
table records who did it, durably enough to survive the marks being deleted.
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


async def _override_day(client, headers, worker_id, target_date, **mark):
    payload = {
        "worker_id": worker_id,
        "target_date": target_date.isoformat(),
        "is_present": True,
        "hours": 8,
        "minutes": 0,
        **mark,
    }
    return await client.put(
        "/api/v1/director/attendance/override-day", headers=headers, json=payload
    )


async def _history_for(client, headers, worker_id):
    resp = await client.get(
        f"/api/v1/director/worker/{worker_id}/attendance-history", headers=headers
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


async def _rows_for(db, worker_id):
    res = await db.execute(select(Attendance).where(Attendance.worker_id == worker_id))
    return res.scalars().all()


async def test_the_override_lands_in_every_foremans_shift(db, client, make_worker, auth_cookie):
    foreman_a = await make_worker("sub_admin")
    foreman_b = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    # Two foremen, two shifts, two independent present-9h defaults.
    await _open_panel(client, auth_cookie(foreman_a))
    await _open_panel(client, auth_cookie(foreman_b))
    assert len(await _rows_for(db, worker.id)) == 2

    resp = await _override_day(
        client,
        auth_cookie(director),
        worker.id,
        today_kyiv(),
        is_present=False,
        absence_reason="truancy",
    )
    assert resp.status_code == 200, resp.text

    rows = await _rows_for(db, worker.id)
    assert len(rows) == 2
    for row in rows:
        assert row.is_present is False
        assert row.absence_reason == "truancy"
        assert row.edited_by_id == director.id
        assert row.is_auto_self is False


async def test_the_override_writes_a_row_where_none_existed_and_clears_the_tombstone(
    db, client, make_worker, auth_cookie
):
    """After a reset the worker has no rows and a tombstone; the override must
    create the row anyway and lift the tombstone — the day has a value again."""
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    await _open_panel(client, auth_cookie(foreman))
    reset = await client.post(
        "/api/v1/director/attendance/reset",
        headers=auth_cookie(director),
        json={"worker_id": worker.id, "target_date": today_kyiv().isoformat()},
    )
    assert reset.status_code == 200, reset.text
    assert await _rows_for(db, worker.id) == []

    resp = await _override_day(
        client, auth_cookie(director), worker.id, today_kyiv(), hours=8, minutes=30
    )
    assert resp.status_code == 200, resp.text

    rows = await _rows_for(db, worker.id)
    assert len(rows) == 1
    assert rows[0].is_present is True
    assert rows[0].hours == 8
    assert rows[0].minutes == 30

    tomb = await db.execute(select(AttendanceReset).where(AttendanceReset.worker_id == worker.id))
    assert tomb.scalars().all() == [], "the override left the reset tombstone in place"


async def test_an_override_on_a_day_without_shifts_is_409(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    resp = await _override_day(client, auth_cookie(director), worker.id, today_kyiv())
    assert resp.status_code == 409, resp.text


async def test_an_override_of_a_missing_worker_is_404(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")

    await _open_panel(client, auth_cookie(foreman))
    resp = await _override_day(client, auth_cookie(director), 999_999_999, today_kyiv())
    assert resp.status_code == 404, resp.text


async def test_the_history_names_the_actor_for_override_and_reset_newest_first(
    client, make_worker, auth_cookie
):
    """«Щоб можна було знайти крайнього»: the dossier history says who did
    what, and keeps saying it after the marks themselves are gone."""
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin", full_name="Директор Історії")
    worker = await make_worker("worker")

    await _open_panel(client, auth_cookie(foreman))
    reset = await client.post(
        "/api/v1/director/attendance/reset",
        headers=auth_cookie(director),
        json={"worker_id": worker.id, "target_date": today_kyiv().isoformat()},
    )
    assert reset.status_code == 200, reset.text
    assert (
        await _override_day(
            client,
            auth_cookie(director),
            worker.id,
            today_kyiv(),
            is_present=False,
            absence_reason="sick",
        )
    ).status_code == 200

    entries = await _history_for(client, auth_cookie(director), worker.id)
    assert [e["action"] for e in entries] == ["override_all", "reset"]
    assert all(e["actor_name"] == "Директор Історії" for e in entries)
    assert "перезаписав явку всіх бригадирів" in entries[0]["details"]
    assert "Лікарняний" in entries[0]["details"]
    assert "скинув явку" in entries[1]["details"]
    assert entries[0]["work_date"] == today_kyiv().isoformat()


async def test_the_day_reset_writes_a_history_entry_for_each_marked_worker(
    client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker_a = await make_worker("worker")
    worker_b = await make_worker("worker")

    await _open_panel(client, auth_cookie(foreman))
    resp = await client.post(
        "/api/v1/director/attendance/reset-day",
        headers=auth_cookie(director),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert resp.status_code == 200, resp.text

    for wid in (worker_a.id, worker_b.id):
        entries = await _history_for(client, auth_cookie(director), wid)
        assert [e["action"] for e in entries] == ["reset_day"]
        assert "всім за день" in entries[0]["details"]


async def test_override_day_and_history_refuse_a_line_worker(client, make_worker, auth_cookie):
    line_worker = await make_worker("worker")
    target = await make_worker("worker")

    denied = await _override_day(client, auth_cookie(line_worker), target.id, today_kyiv())
    assert denied.status_code == 403, denied.text

    denied_read = await client.get(
        f"/api/v1/director/worker/{target.id}/attendance-history",
        headers=auth_cookie(line_worker),
    )
    assert denied_read.status_code == 403, denied_read.text
