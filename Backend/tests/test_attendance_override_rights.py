"""
Correcting somebody else's attendance is a write, and had a read for a lock.

The single-row override, the day-wide override and «Скинути явку» all sat
behind VIEW_ALL_LOGS — the right to SEE the calendar, which every foreman holds
and the HR manager holds. So any foreman could delete any worker's day, and the
deleted day went into payroll. OVERRIDE_ATTENDANCE is the write half, split off
on 22.08.2026; these tests pin who ended up on each side of the split and that
reading was left alone.
"""

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import Attendance, AttendanceHistory

pytestmark = pytest.mark.asyncio

# Who is trusted with the whole plant's day. «Бригадир» is deliberately absent:
# he marks his own shift through the foreman panel, which has its own guard.
#
# «Керівник зміни» joined on 05.09.2026 («Ж-1b») and is the reason the list is
# worth parametrising rather than writing out twice: correcting attendance
# across every brigade is the sentence `core/permissions.py` uses to describe
# this right, and until that bundle existed nobody held it whose whole job that
# was. «Програміст» holds it too and is left out here on purpose -- these tests
# are about who runs the plant, and the maintenance account is exercised in
# tests/test_hr_authority_and_programmer.py.
CORRECTORS = ("super_admin", "hr", "shift_lead")


async def _open_panel(client, headers):
    resp = await client.get("/api/v1/foreman/shift/current", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _rows(db, worker_id):
    res = await db.execute(select(Attendance).where(Attendance.worker_id == worker_id))
    return res.scalars().all()


async def _mark_id(db, worker_id):
    res = await db.execute(select(Attendance).where(Attendance.worker_id == worker_id))
    row = res.scalars().first()
    assert row is not None, "the panel did not write the default row"
    return row.id


def _override_body(is_present=False):
    return {
        "is_present": is_present,
        "hours": 0 if not is_present else 8,
        "minutes": 0,
        "absence_reason": None if is_present else "sick",
    }


async def _reset(client, headers, worker_id):
    return await client.post(
        "/api/v1/director/attendance/reset",
        headers=headers,
        json={"worker_id": worker_id, "target_date": today_kyiv().isoformat()},
    )


async def _override_day(client, headers, worker_id):
    return await client.put(
        "/api/v1/director/attendance/override-day",
        headers=headers,
        json={
            "worker_id": worker_id,
            "target_date": today_kyiv().isoformat(),
            **_override_body(),
        },
    )


async def _override_one(client, headers, att_id, is_present=False):
    return await client.put(
        f"/api/v1/director/attendance/{att_id}/override",
        headers=headers,
        json=_override_body(is_present),
    )


async def test_a_foreman_cannot_erase_a_workers_day(db, client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    await _open_panel(client, auth_cookie(foreman))

    resp = await _reset(client, auth_cookie(foreman), worker.id)

    assert resp.status_code == 403, resp.text
    # And the marks are still there — a 403 that deleted the rows first would
    # be the same defect wearing a different status code.
    assert len(await _rows(db, worker.id)) == 1


async def test_a_foreman_cannot_rewrite_somebody_elses_mark(db, client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    await _open_panel(client, auth_cookie(foreman))
    att_id = await _mark_id(db, worker.id)

    resp = await _override_one(client, auth_cookie(foreman), att_id)

    assert resp.status_code == 403, resp.text


async def test_a_foreman_cannot_rewrite_the_whole_day(db, client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    await _open_panel(client, auth_cookie(foreman))

    resp = await _override_day(client, auth_cookie(foreman), worker.id)

    assert resp.status_code == 403, resp.text


async def test_the_split_took_nothing_a_foreman_could_read(db, client, make_worker, auth_cookie):
    """
    Only the write was moved. A foreman still sees the calendar, the output and
    a person's attendance history — that is VIEW_ALL_LOGS, and taking it away
    would blind the panel he works from every day.
    """
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")

    resp = await client.get(
        f"/api/v1/director/worker/{worker.id}/attendance-history",
        headers=auth_cookie(foreman),
    )

    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("role", CORRECTORS)
async def test_everyone_trusted_with_the_day_may_still_correct_it(
    db, client, make_worker, auth_cookie, role
):
    foreman = await make_worker("sub_admin")
    corrector = await make_worker(role)
    worker = await make_worker("worker")
    await _open_panel(client, auth_cookie(foreman))

    resp = await _override_day(client, auth_cookie(corrector), worker.id)

    assert resp.status_code == 200, f"{role}: {resp.text}"


@pytest.mark.parametrize("role", CORRECTORS)
async def test_everyone_trusted_with_the_day_may_still_erase_it(
    db, client, make_worker, auth_cookie, role
):
    foreman = await make_worker("sub_admin")
    corrector = await make_worker(role)
    worker = await make_worker("worker")
    await _open_panel(client, auth_cookie(foreman))

    resp = await _reset(client, auth_cookie(corrector), worker.id)

    assert resp.status_code == 200, f"{role}: {resp.text}"
    assert await _rows(db, worker.id) == []


async def test_a_single_row_override_reaches_the_dossier(db, client, make_worker, auth_cookie):
    """
    «Історія змін явки» in the dossier is keyed by worker and reads
    AttendanceHistory alone. The day-wide override and the reset both wrote
    there; the single-row override wrote only AttendanceAudit, which nothing
    renders — so one kind of correction was invisible on the exact screen a
    director opens to ask who changed this person's day.
    """
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin", full_name="Директор Тарас")
    worker = await make_worker("worker")
    await _open_panel(client, auth_cookie(foreman))
    att_id = await _mark_id(db, worker.id)

    assert (await _override_one(client, auth_cookie(director), att_id)).status_code == 200

    res = await db.execute(
        select(AttendanceHistory).where(AttendanceHistory.worker_id == worker.id)
    )
    entries = res.scalars().all()
    assert len(entries) == 1
    assert entries[0].actor_name == "Директор Тарас"
    assert entries[0].action == "override"
    assert entries[0].work_date == today_kyiv()
