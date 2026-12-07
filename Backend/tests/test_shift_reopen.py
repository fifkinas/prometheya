"""
«Відкликати звіти»: POST /foreman/shift/{id}/reopen, closed → draft.

The HTTP twin of the bot's "reject report" button. A draft has nothing to
recall. An exported shift is already part of a report on Google Drive, and only
its own foreman may pull it back (owner decision) -- that is the single way to
fix a mistake noticed after the evening export without editing the database by
hand. Doing so stamps reopened_at, which keeps the hourly catch-up off the date
until somebody deliberately re-exports it.

Ownership mirrors shift editing: supervisor roles recall any *closed* shift, a
foreman only his own. assert_can_edit_shift is deliberately not reused by the
service: it refuses owners on closed shifts, which is the exact state this
endpoint exists to undo.
"""

import pytest
from sqlalchemy import select

from core.timeutils import now_kyiv
from database.models import AdminActionLog, Shift

pytestmark = pytest.mark.asyncio


async def _reopen(client, headers, shift_id):
    return await client.post(f"/api/v1/foreman/shift/{shift_id}/reopen", headers=headers)


async def _shift_status(db, shift_id) -> str:
    res = await db.execute(select(Shift.status).where(Shift.id == shift_id))
    return res.scalar_one()


async def test_the_owner_recalls_his_own_closed_shift(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="closed")
    shift.submitted_at = now_kyiv()
    await db.flush()

    response = await _reopen(client, auth_cookie(foreman), shift.id)

    assert response.status_code == 200, response.text
    await db.refresh(shift)
    assert shift.status == "draft"
    # Bot parity: submitted_at survives the recall -- the merge orders records
    # by it, and the next submit overwrites it anyway.
    assert shift.submitted_at is not None

    log = await db.execute(
        select(AdminActionLog).where(AdminActionLog.description.contains(f"#{shift.id}"))
    )
    assert log.scalars().first() is not None, "the recall left no audit trail"


async def test_another_foreman_cannot_recall_someone_elses_shift(
    db, client, make_worker, make_shift, auth_cookie
):
    owner = await make_worker("sub_admin")
    rival = await make_worker("sub_admin")
    shift = await make_shift(owner, status="closed")

    response = await _reopen(client, auth_cookie(rival), shift.id)

    assert response.status_code == 403, response.text
    assert await _shift_status(db, shift.id) == "closed"


async def test_a_director_recalls_any_foremans_shift(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    shift = await make_shift(foreman, status="closed")

    response = await _reopen(client, auth_cookie(director), shift.id)

    assert response.status_code == 200, response.text
    assert await _shift_status(db, shift.id) == "draft"


async def test_a_director_cannot_recall_someone_elses_exported_shift(
    db, client, make_worker, make_shift, auth_cookie
):
    """An exported day belongs to a file on Drive.

    Unlocking one shift of it from the outside would leave the rest of the date
    frozen and the uploaded file half-true, so the supervisor path is the
    whole-day unlock instead -- and the message says so.
    """
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    shift = await make_shift(foreman, status="exported")

    response = await _reopen(client, auth_cookie(director), shift.id)

    assert response.status_code == 409, response.text
    assert "Розблокуйте день цілком" in response.json()["detail"]
    assert await _shift_status(db, shift.id) == "exported"


async def test_the_owner_recalls_his_own_exported_shift(
    db, client, make_worker, make_shift, auth_cookie
):
    """Owner decision: the foreman who submitted the figures may pull them back.

    Before this the only way out of `exported` was an UPDATE typed into the
    database by hand.
    """
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="exported")

    response = await _reopen(client, auth_cookie(foreman), shift.id)

    assert response.status_code == 200, response.text
    await db.refresh(shift)
    assert shift.status == "draft"
    # Without the stamp the hourly catch-up would find the date closed again
    # and ship a file in the middle of the correction.
    assert shift.reopened_at is not None

    log = await db.execute(
        select(AdminActionLog)
        .where(AdminActionLog.description.contains(f"#{shift.id}"))
        .order_by(AdminActionLog.id)
    )
    entry = log.scalars().first()
    assert entry is not None, "recalling an exported report left no audit trail"
    assert "корекція" in entry.description.lower()


async def test_recalling_a_closed_shift_leaves_no_correction_mark(
    db, client, make_worker, make_shift, auth_cookie
):
    """Only a recall out of `exported` stamps reopened_at.

    An ordinary closed shift has never been in a file; marking it would stop
    the catch-up from exporting a day that simply has not been exported yet.
    """
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="closed")

    response = await _reopen(client, auth_cookie(foreman), shift.id)

    assert response.status_code == 200, response.text
    await db.refresh(shift)
    assert shift.reopened_at is None


async def test_a_draft_has_nothing_to_recall(client, make_worker, make_shift, auth_cookie):
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="draft")

    response = await _reopen(client, auth_cookie(foreman), shift.id)

    assert response.status_code == 409, response.text
    assert "не здано" in response.json()["detail"]


async def test_a_missing_shift_is_a_404(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    response = await _reopen(client, auth_cookie(foreman), 99_999_999)

    assert response.status_code == 404, response.text
