"""
Universal visibility and the two-level stealth switch.

The old roster hardcoded an exclusion for management roles, so a group leader
could not mark a director present at all. Now everyone is visible to everyone,
and hiding a person is an explicit per-person decision made in the director
panel:

- level 1 (`is_hidden_from_status`) -- hidden only from the board named
  «Статуси бригадирів»; still in rosters, reports and exports;
- level 2 (`is_hidden`) -- hidden everywhere and unmarkable.

Management roles get no auto-created 'present 9h' row when a shift opens
(owner decision): they appear on «Явка» only when someone deliberately marks
them, or via their own submit-generated auto row.
"""

import pytest
from sqlalchemy import select

from database.models import Attendance

pytestmark = pytest.mark.asyncio


async def _roster_ids(client, headers) -> set[int]:
    response = await client.get("/api/v1/foreman/workers", headers=headers)
    assert response.status_code == 200, response.text
    return {w["id"] for w in response.json()}


async def test_management_is_visible_in_a_foremans_roster(client, make_worker, auth_cookie):
    """The hardcoded management exclusion is gone: a director can be marked."""
    foreman = await make_worker("sub_admin")
    director = await make_worker("director", full_name="Директор Видимий")
    hr = await make_worker("hr")

    ids = await _roster_ids(client, auth_cookie(foreman))

    assert director.id in ids, "the director is still excluded from the roster"
    assert hr.id in ids


async def test_full_stealth_removes_the_worker_from_rosters(client, make_worker, auth_cookie):
    """Level 2 is the old is_hidden: out of every list, nobody can mark them."""
    foreman = await make_worker("sub_admin")
    ghost = await make_worker("director", is_hidden=True)
    visible = await make_worker("worker")

    ids = await _roster_ids(client, auth_cookie(foreman))

    assert ghost.id not in ids, "a fully hidden worker leaked into the roster"
    assert visible.id in ids


async def test_level_one_stealth_hides_only_from_the_status_board(
    client, make_worker, auth_cookie
):
    """
    Level 1 removes the person from «Статуси бригадирів» and nothing else:
    they stay in rosters, so their day can still be marked by anyone.
    """
    director = await make_worker("director")
    foreman = await make_worker("sub_admin")
    shy_foreman = await make_worker("sub_admin", is_hidden_from_status=True)

    # Still in a colleague's roster...
    ids = await _roster_ids(client, auth_cookie(foreman))
    assert shy_foreman.id in ids, "level-1 stealth must not touch rosters"

    # ...but gone from the live status board.
    response = await client.get("/api/v1/director/shifts/live", headers=auth_cookie(director))
    assert response.status_code == 200, response.text
    board_ids = {row["foreman_id"] for row in response.json()["data"]}

    assert shy_foreman.id not in board_ids, "level-1 stealth leaked onto the status board"
    assert foreman.id in board_ids


async def test_a_director_persists_both_stealth_levels(db, client, make_worker, auth_cookie):
    """
    Stealth used to sit inside the super_admin-only branch, so a director's
    toggle was silently dropped -- the switch looked flipped and did nothing.
    """
    director = await make_worker("director")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json={"specialization": "solderer", "is_hidden_from_status": True},
    )
    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.is_hidden_from_status is True
    assert worker.is_hidden is False, "level 1 must not switch level 2 on"

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json={"specialization": "solderer", "is_hidden": True, "is_hidden_from_status": False},
    )
    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.is_hidden is True
    assert worker.is_hidden_from_status is False


async def test_a_foreman_cannot_touch_stealth(db, client, make_worker, auth_cookie):
    """A sub_admin may edit a worker's post, but hiding people is not his call."""
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(foreman),
        json={"specialization": "solderer", "is_hidden": True},
    )

    assert response.status_code == 403, response.text
    assert "директор" in response.json()["detail"]
    await db.refresh(worker)
    assert worker.is_hidden is False, "the refused write still landed"


async def test_an_omitted_stealth_field_is_left_alone(db, client, make_worker, auth_cookie):
    """
    The old payload model defaulted the flag to False, so ANY partial profile
    edit silently un-hid the worker. None now means "not in this payload".
    """
    director = await make_worker("director")
    ghost = await make_worker("worker", is_hidden=True)

    response = await client.put(
        f"/api/v1/admin/worker/{ghost.id}/specialization",
        headers=auth_cookie(director),
        json={"specialization": "welder"},
    )

    assert response.status_code == 200, response.text
    await db.refresh(ghost)
    assert ghost.is_hidden is True, "a rates/post-only edit un-hid the worker again"


async def test_management_gets_no_default_attendance_row(
    db, client, make_worker, auth_cookie
):
    """
    Opening a shift auto-fills 'present 9h' for the crew -- but not for
    management: nobody decided a director was present just because a foreman
    opened his panel. They enter «Явка» only via a deliberate mark.
    """
    foreman = await make_worker("sub_admin")
    director = await make_worker("director")
    worker = await make_worker("worker")

    response = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))
    assert response.status_code == 200, response.text
    shift_id = response.json()["shift_id"]

    res = await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == shift_id))
    marked_ids = {row[0] for row in res}

    assert director.id not in marked_ids, "a director got an automatic presence row"
    assert worker.id in marked_ids, "the plain crew must still be auto-filled"
