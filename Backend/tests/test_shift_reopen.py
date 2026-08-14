"""
«Відкликати звіти»: POST /foreman/shift/{id}/reopen, closed → draft.

The HTTP twin of the bot's "reject report" button. The state rules are the
shift lifecycle's: a draft has nothing to recall, and an exported shift is
already part of a report on Google Drive -- recalling it would let the
boot-time catch-up export the date a second time.

Ownership mirrors shift editing: supervisor roles recall any shift, a foreman
only his own. assert_can_edit_shift is deliberately not reused by the service:
it refuses owners on closed shifts, which is the exact state this endpoint
exists to undo.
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
    director = await make_worker("director")
    shift = await make_shift(foreman, status="closed")

    response = await _reopen(client, auth_cookie(director), shift.id)

    assert response.status_code == 200, response.text
    assert await _shift_status(db, shift.id) == "draft"


async def test_an_exported_shift_cannot_be_recalled(
    db, client, make_worker, make_shift, auth_cookie
):
    """Exported means a report on Drive already carries this day's numbers."""
    foreman = await make_worker("sub_admin")
    director = await make_worker("director")
    shift = await make_shift(foreman, status="exported")

    response = await _reopen(client, auth_cookie(director), shift.id)

    assert response.status_code == 409, response.text
    assert "вивантажено" in response.json()["detail"]
    assert await _shift_status(db, shift.id) == "exported"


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
