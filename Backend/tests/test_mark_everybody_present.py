"""«Скинути явку» — the whole roster present, nine hours («Р-6», owner 20.09.2026).

The ordinary morning is a full brigade, and the panel asked for a tap per name.
A reset rather than an «all present» button: it overwrites what each row already
says, so a morning marked in the wrong direction is repaired by the same tap.

Two rows it does not touch, and neither is a preference. A day the director
settled belongs to the director — the rule every other writer here honours. And
the foreman's own «Моя явка» stays his own answer: the submit refuses a day he
has not answered for, and a bulk control answering it for him would take that
refusal away.
"""

import pytest
from sqlalchemy import select

from database.models import AdminActionLog, Attendance

pytestmark = pytest.mark.asyncio


async def _rows(db, shift) -> dict[int, Attendance]:
    res = await db.execute(select(Attendance).where(Attendance.shift_id == shift.id))
    return {row.worker_id: row for row in res.scalars().all()}


async def _all_present(client, headers, shift):
    return await client.post(
        f"/api/v1/foreman/shift/{shift.id}/attendance/all-present", headers=headers
    )


async def _mark(client, headers, shift, worker, **data):
    return await client.put(
        f"/api/v1/foreman/shift/{shift.id}/attendance/{worker.id}",
        headers=headers,
        json={"is_present": True, "hours": 9, "minutes": 0, "absence_reason": None, **data},
    )


async def test_every_unmarked_worker_becomes_present_for_nine_hours(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    one = await make_worker("worker")
    two = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")

    response = await _all_present(client, auth_cookie(foreman), shift)

    assert response.status_code == 200, response.text
    assert response.json()["marked"] >= 2
    rows = await _rows(db, shift)
    for worker in (one, two):
        assert rows[worker.id].is_present is True
        assert rows[worker.id].hours == 9
        assert rows[worker.id].minutes == 0
        assert rows[worker.id].absence_reason is None


async def test_it_overwrites_an_absence_because_it_is_a_reset(
    db, client, make_worker, make_shift, auth_cookie
):
    """A morning marked in the wrong direction is what this repairs."""
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)
    await _mark(client, headers, shift, worker, is_present=False, hours=0, absence_reason="sick")

    await _all_present(client, headers, shift)

    row = (await _rows(db, shift))[worker.id]
    assert row.is_present is True and row.hours == 9 and row.absence_reason is None


async def test_it_leaves_a_mark_the_director_settled_alone(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    locked = await make_worker("worker")
    ordinary = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)
    await _mark(client, headers, shift, locked, is_present=False, hours=0, absence_reason="sick")
    row = (await _rows(db, shift))[locked.id]
    row.locked_at = row.marked_at
    await db.commit()

    await _all_present(client, headers, shift)

    rows = await _rows(db, shift)
    assert rows[locked.id].is_present is False, "the director's answer stood"
    assert rows[ordinary.id].is_present is True


async def test_it_does_not_answer_the_foremans_own_day_for_him(
    db, client, make_worker, make_shift, auth_cookie
):
    """The submit refuses a day he has not answered; that refusal is the point."""
    foreman = await make_worker("sub_admin")
    await make_worker("worker")
    shift = await make_shift(foreman, status="draft")

    await _all_present(client, auth_cookie(foreman), shift)

    assert foreman.id not in await _rows(db, shift)


async def test_it_writes_one_journal_line_naming_the_day_and_the_count(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    await make_worker("worker")
    shift = await make_shift(foreman, status="draft")

    await _all_present(client, auth_cookie(foreman), shift)

    said = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == foreman.full_name,
                    AdminActionLog.action_type == "Явка",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(said) == 1, said
    assert "9 годин" in said[0]
    assert shift.date.strftime("%d.%m.%Y") in said[0]


async def test_a_submitted_shift_refuses_it_the_way_it_refuses_every_edit(
    client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    await make_worker("worker")
    shift = await make_shift(foreman, status="closed")

    response = await _all_present(client, auth_cookie(foreman), shift)

    assert response.status_code == 409, response.text


async def test_a_foreman_cannot_reset_another_foremans_shift(
    db, client, make_worker, make_shift, auth_cookie
):
    mine = await make_worker("sub_admin")
    theirs = await make_worker("sub_admin")
    await make_worker("worker")
    their_shift = await make_shift(theirs, status="draft")

    response = await _all_present(client, auth_cookie(mine), their_shift)

    assert response.status_code in (403, 404), response.text
    assert await _rows(db, their_shift) == {}
