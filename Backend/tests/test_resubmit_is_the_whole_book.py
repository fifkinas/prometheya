"""A second submit is the whole book, and a mark can be taken off («Р-5»).

The owner's report, 20.09.2026: recall a shift, hand in fewer people, and the
first version's marks are still there. Two halves to it, and only the second one
is what the panel could actually reach.

- **The server kept every row it had ever been told about.** Attendance was
  upserted by `(shift_id, worker_id)` and nothing ever deleted one, so a person
  named in the first submit and left out of the second stayed in the shift, in
  the export and in payroll. That is now a delete, with the four exclusions
  `_upsert_attendance` documents.
- **The panel had no way to leave anybody out.** The switch flips present
  against absent and every write path upserts; «marked by mistake» could only be
  recorded as an absence, which is a different fact and one payroll pays out.
  `DELETE /shift/{id}/attendance/{worker_id}` is the way back, and «Не відмічено»
  is a state the tablet already draws.
"""

import pytest
from sqlalchemy import select

from database.models import AdminActionLog, Attendance

pytestmark = pytest.mark.asyncio


async def _submit(client, headers, shift, marks):
    """What `executeCloseShift` sends: the marks it has, and no output."""
    return await client.post(
        "/api/v1/foreman/sync-shift",
        headers=headers,
        json={
            "shift_date": shift.date.isoformat(),
            "foreman_code": "ignored -- identity comes from the cookie",
            "attendances": [
                {"worker_id": w.id, "is_present": True, "hours": 8, "minutes": 0} for w in marks
            ],
            "work_logs": [],
        },
    )


async def _reopen(client, headers, shift):
    """«Відкликати звіти» — the way back to draft, and the owner's own step."""
    return await client.post(f"/api/v1/foreman/shift/{shift.id}/reopen", headers=headers)


async def _marked(db, shift) -> set[int]:
    rows = await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == shift.id))
    return set(rows.scalars().all())


# ---------------------------------------------------------------------------
# The submit
# ---------------------------------------------------------------------------


async def test_a_second_submit_removes_whoever_it_leaves_out(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    stays = await make_worker("worker")
    goes = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)

    assert (await _submit(client, headers, shift, [stays, goes])).status_code == 200
    assert {stays.id, goes.id} <= await _marked(db, shift)

    assert (await _reopen(client, headers, shift)).status_code == 200
    assert (await _submit(client, headers, shift, [stays])).status_code == 200

    marked = await _marked(db, shift)
    assert stays.id in marked
    assert goes.id not in marked, "the first version's mark outlived the second submit"


async def test_the_removal_leaves_a_line_in_the_journal(
    db, client, make_worker, make_shift, auth_cookie
):
    """A mark that vanishes with no record is the defect in the other direction.

    The plant journal and not the dossier's attendance history:
    `ck_attendance_history_action` admits four literals, all the director's, and
    widening it is a migration this batch does not carry.
    """
    foreman = await make_worker("sub_admin")
    goes = await make_worker("worker")
    stays = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)

    await _submit(client, headers, shift, [goes])
    await _reopen(client, headers, shift)
    await _submit(client, headers, shift, [stays])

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
    assert goes.full_name in said[0] and "8 год" in said[0]
    assert stays.full_name not in said[0], "only the marks that went"


async def test_the_foremans_own_row_survives_a_submit_that_omits_him(
    db, client, make_worker, make_shift, auth_cookie
):
    """The client filters him out of the payload; `_ensure_self_attendance` owns his row."""
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)

    await _submit(client, headers, shift, [worker])
    await _reopen(client, headers, shift)
    await _submit(client, headers, shift, [worker])

    assert foreman.id in await _marked(db, shift)


async def test_a_row_the_director_locked_is_not_deleted_either(
    db, client, make_worker, make_shift, auth_cookie
):
    """The same rule the upsert's own WHERE carries, and the louder half of it."""
    foreman = await make_worker("sub_admin")
    locked = await make_worker("worker")
    other = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)

    await _submit(client, headers, shift, [locked, other])
    row = (
        await db.execute(
            select(Attendance).where(
                Attendance.shift_id == shift.id, Attendance.worker_id == locked.id
            )
        )
    ).scalar_one()
    row.locked_at = row.marked_at
    await db.commit()

    await _reopen(client, headers, shift)
    await _submit(client, headers, shift, [other])

    assert locked.id in await _marked(db, shift)


# ---------------------------------------------------------------------------
# «Зняти відмітку»
# ---------------------------------------------------------------------------


async def test_a_mark_can_be_taken_off_and_the_person_is_unmarked_again(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)
    await _submit(client, headers, shift, [worker])
    await _reopen(client, headers, shift)

    response = await client.delete(
        f"/api/v1/foreman/shift/{shift.id}/attendance/{worker.id}", headers=headers
    )

    assert response.status_code == 200, response.text
    assert worker.id not in await _marked(db, shift)
    said = (
        (
            await db.execute(
                select(AdminActionLog.description).where(AdminActionLog.action_type == "Явка")
            )
        )
        .scalars()
        .all()
    )
    assert len(said) == 1 and worker.full_name in said[0]
    assert "Не відмічена" in said[0], "the journal says what state the person is in now"


async def test_taking_off_a_mark_that_is_not_there_is_not_an_error(
    client, make_worker, make_shift, auth_cookie
):
    """The button is one tap from a row somebody else may have cleared a second ago."""
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")

    response = await client.delete(
        f"/api/v1/foreman/shift/{shift.id}/attendance/{worker.id}",
        headers=auth_cookie(foreman),
    )

    assert response.status_code == 200, response.text


async def test_a_locked_mark_refuses_to_be_taken_off_and_says_who_may(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)
    await _submit(client, headers, shift, [worker])
    row = (
        await db.execute(
            select(Attendance).where(
                Attendance.shift_id == shift.id, Attendance.worker_id == worker.id
            )
        )
    ).scalar_one()
    row.locked_at = row.marked_at
    await db.commit()
    await _reopen(client, headers, shift)

    response = await client.delete(
        f"/api/v1/foreman/shift/{shift.id}/attendance/{worker.id}", headers=headers
    )

    assert response.status_code == 409, response.text
    assert "керівник" in response.json()["detail"]
    assert worker.id in await _marked(db, shift)


async def test_a_foreman_cannot_take_a_mark_off_another_foremans_shift(
    db, client, make_worker, make_shift, auth_cookie
):
    mine = await make_worker("sub_admin")
    theirs = await make_worker("sub_admin")
    worker = await make_worker("worker")
    their_shift = await make_shift(theirs, status="draft")
    await _submit(client, auth_cookie(theirs), their_shift, [worker])

    response = await client.delete(
        f"/api/v1/foreman/shift/{their_shift.id}/attendance/{worker.id}",
        headers=auth_cookie(mine),
    )

    assert response.status_code in (403, 404), response.text
    assert worker.id in await _marked(db, their_shift)
