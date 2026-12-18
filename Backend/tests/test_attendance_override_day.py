"""
«Перезаписати явку в усіх бригадирів» + the dossier's «Історія змін явки».

The single-row override edited one foreman's mark and left the others
standing, so the payroll merge re-opened the argument the director had just
settled. The day override then wrote the mark into EVERY shift of the date,
rows or not — and the owner found his own override as six «Прогул» rows, three
of them in seniors' shifts that had never held him. Since «Х-8» (07.10.2026)
the mark lands only in the shifts that already hold the person, and — when
none does — in the actor's own shift of the date. The worker-keyed history
table records who did it, durably enough to survive the marks being deleted.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance, AttendanceReset, Shift
from services import director_service
from services.director_attendance import OVERRIDE_FUTURE_REFUSAL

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


# populate_existing: the override is a Core upsert, which does not refresh
# the Attendance objects the panel open left in the shared session.
async def _rows_for(db, worker_id):
    res = await db.execute(
        select(Attendance)
        .where(Attendance.worker_id == worker_id)
        .execution_options(populate_existing=True)
    )
    return res.scalars().all()


async def _shift(db, shift_id):
    res = await db.execute(
        select(Shift).where(Shift.id == shift_id).execution_options(populate_existing=True)
    )
    return res.scalar_one()


async def _shifts_of(db, foreman_id):
    res = await db.execute(select(Shift).where(Shift.foreman_id == foreman_id))
    return res.scalars().all()


async def test_the_override_lands_in_every_shift_that_holds_the_person(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman_a = await make_worker("sub_admin", full_name="Бригадир Перший")
    foreman_b = await make_worker("sub_admin", full_name="Бригадир Другий")
    foreman_c = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    # Two foremen, two shifts, two independent present-9h defaults; a third
    # shift of the same date that never held the person. Both holders are
    # handed in: a holder that is only a draft is «Х-11»'s case, not this one.
    for foreman in (foreman_a, foreman_b):
        state = await _open_panel(client, auth_cookie(foreman))
        (await _shift(db, state["shift_id"])).status = "closed"
    await db.flush()
    bystander = await make_shift(foreman_c)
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
    assert "змін: 2" in resp.json()["message"]

    rows = await _rows_for(db, worker.id)
    assert len(rows) == 2
    for row in rows:
        assert row.is_present is False
        assert row.absence_reason == "truancy"
        assert row.edited_by_id == director.id
        assert row.is_auto_self is False
        assert row.locked_by_id == director.id
    holders = {(await _shift(db, row.shift_id)).foreman_id for row in rows}
    assert holders == {foreman_a.id, foreman_b.id}

    untouched = await db.execute(select(Attendance).where(Attendance.shift_id == bystander.id))
    assert untouched.scalars().all() == [], "a shift that never held the person got the mark"
    assert await _shifts_of(db, director.id) == [], "the actor's own shift was made for nothing"

    entries = await _history_for(client, auth_cookie(director), worker.id)
    assert "у бригадирів: Бригадир Перший, Бригадир Другий" in entries[0]["details"]


async def test_the_override_writes_a_row_where_none_existed_and_clears_the_tombstone(
    db, client, make_worker, auth_cookie
):
    """After a reset the worker has no rows and a tombstone; the override must
    create the row anyway — in the actor's own shift, nobody else's — and lift
    the tombstone: the day has a value again."""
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
    own = await _shift(db, rows[0].shift_id)
    assert own.foreman_id == director.id
    assert own.status == "closed"

    tomb = await db.execute(select(AttendanceReset).where(AttendanceReset.worker_id == worker.id))
    assert tomb.scalars().all() == [], "the override left the reset tombstone in place"


async def test_a_person_nobody_marked_lands_in_the_actors_own_closed_shift(
    db, client, make_worker, auth_cookie
):
    """Not a 409 any more: the director settles a day nobody marked by
    writing it into their own shift, closed by the «ДФ-1» rule so the 17:40
    export claims it."""
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    resp = await _override_day(client, auth_cookie(director), worker.id, today_kyiv())
    assert resp.status_code == 200, resp.text
    assert "змін: 1" in resp.json()["message"]

    rows = await _rows_for(db, worker.id)
    assert len(rows) == 1
    assert rows[0].locked_by_id == director.id
    own = await _shift(db, rows[0].shift_id)
    assert own.foreman_id == director.id
    assert own.status == "closed"
    assert own.last_activity_at is not None


async def test_the_actors_draft_of_untouched_prefills_collapses(
    db, client, make_worker, make_shift, auth_cookie
):
    """«Х-10»: a draft whose only other row is a prefill nobody touched is a
    look at the panel, not a crew — it is closed with the locked row alone."""
    director = await make_worker("super_admin")
    other = await make_worker("worker")
    worker = await make_worker("worker")
    own = await make_shift(director, "draft")
    db.add(Attendance(shift_id=own.id, worker_id=other.id, is_present=True, hours=9, minutes=0))
    await db.flush()

    resp = await _override_day(client, auth_cookie(director), worker.id, today_kyiv())
    assert resp.status_code == 200, resp.text

    rows = await _rows_for(db, worker.id)
    assert [row.shift_id for row in rows] == [own.id]
    assert (await _shift(db, own.id)).status == "closed"
    assert await _rows_for(db, other.id) == []


async def test_the_actors_draft_with_a_real_crew_stays_and_the_row_goes_to_management(
    db, client, make_worker, make_shift, auth_cookie
):
    """A draft with a crew somebody marked waits for its own submit; a person
    none of its rows holds is written into the date's management shift."""
    director = await make_worker("super_admin")
    other = await make_worker("worker")
    worker = await make_worker("worker")
    own = await make_shift(director, "draft")
    db.add(
        Attendance(
            shift_id=own.id,
            worker_id=other.id,
            is_present=True,
            hours=9,
            minutes=0,
            edited_by_id=director.id,
        )
    )
    await db.flush()

    resp = await _override_day(client, auth_cookie(director), worker.id, today_kyiv())
    assert resp.status_code == 200, resp.text

    rows = await _rows_for(db, worker.id)
    assert len(rows) == 1
    target = await _shift(db, rows[0].shift_id)
    assert target.is_management is True
    assert target.foreman_id is None
    assert target.status == "closed"
    assert (await _shift(db, own.id)).status == "draft"


async def test_an_override_of_a_future_date_is_409(db, client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    resp = await _override_day(
        client, auth_cookie(director), worker.id, today_kyiv() + timedelta(days=1)
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == OVERRIDE_FUTURE_REFUSAL
    assert await _rows_for(db, worker.id) == []
    assert await _shifts_of(db, director.id) == []


async def test_the_fallback_shift_on_an_unlocked_day_carries_reopened_at(
    db, client, make_worker, make_shift, auth_cookie
):
    """A day unlocked for a correction stamps `reopened_at` on its shifts, and
    the hourly catch-up exports any date with a closed shift that lacks it —
    the actor's new shift must carry the stamp or it ships a correction in the
    middle of the fix."""
    yesterday = today_kyiv() - timedelta(days=1)
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")
    unlocked = await make_shift(foreman, "closed", date=yesterday)
    stamp = now_kyiv() - timedelta(hours=1)
    unlocked.reopened_at = stamp
    await db.flush()

    resp = await _override_day(client, auth_cookie(director), worker.id, yesterday)
    assert resp.status_code == 200, resp.text

    rows = await _rows_for(db, worker.id)
    assert len(rows) == 1
    own = await _shift(db, rows[0].shift_id)
    assert own.foreman_id == director.id
    assert own.date == yesterday
    assert own.reopened_at == stamp


async def test_the_live_board_names_who_overwrote(db, client, make_worker, auth_cookie):
    director = await make_worker("super_admin", full_name="Директор Перезапису")
    worker = await make_worker("worker")

    resp = await _override_day(client, auth_cookie(director), worker.id, today_kyiv())
    assert resp.status_code == 200, resp.text

    _, rows = await director_service.get_live_attendance_board(db, today_kyiv())
    card = next(r for r in rows if r["worker_id"] == worker.id)
    assert card["marks"][0]["locked_by_name"] == "Директор Перезапису"
    assert card["is_locked"] is True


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
    # The reset emptied every shift, so the mark went into the actor's own.
    assert "перезаписав явку (у своїй зміні - ніхто не відмічав)" in entries[0]["details"]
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
