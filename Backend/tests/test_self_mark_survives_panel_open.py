"""«ДФ-1» (owner, 02.10.2026): a self mark must survive a look at the foreman panel.

The programmer marks himself present for nine hours from the control panel,
opens «Панель бригадира» to check for conflicts, leaves it at once — and the
control panel then reads him as «Без відмітки». The mark is still in the
database; what moved is the shift around it. `mark_own_attendance` closes the
shift it had to create (the 17:40 export claims `closed` only), and the panel's
`GET /foreman/shift/current` put that shift back to `draft` on the way in and
filled it with the whole plant at nine hours — a read that rewrote a statement.
Nothing re-closes it when no crew follows, so the board (closed and exported
shifts only) loses the mark, and so would the export.

Written as the behaviour the owner expects; it fails on dev `d88a899` and
documents the defect until the fix lands.
"""

import pytest
from sqlalchemy import select

from core.schemas import AttendanceUpdate
from core.timeutils import today_kyiv
from database.models import Attendance, Shift
from services import self_attendance
from services.director_live import get_live_attendance_board
from services.foreman_service import get_or_create_shift

pytestmark = pytest.mark.asyncio


async def _own_shift(db, worker_id: int) -> Shift:
    res = await db.execute(
        select(Shift).where(Shift.foreman_id == worker_id, Shift.date == today_kyiv())
    )
    shift = res.scalar_one()
    # `get_or_create_shift` commits; the identity map may still hold the row
    # as it was before, so read the columns back from the database.
    await db.refresh(shift)
    return shift


async def test_a_self_mark_survives_a_look_at_the_foreman_panel(db, make_worker):
    programmer = await make_worker("programmer", can_mark_self=True)
    programmer_id, code = programmer.id, programmer.unique_code
    # Two line workers: the programmer's roster is the whole plant, so a panel
    # open that prefills rows would write two «present, 9 h» claims he never made.
    await make_worker("worker", full_name="Паяльник Один")
    await make_worker("worker", full_name="Паяльник Два")

    await self_attendance.mark_own_attendance(
        db, programmer, AttendanceUpdate(is_present=True, hours=9, minutes=0)
    )
    before = await _own_shift(db, programmer_id)
    assert before.status == "closed", "the self mark closes its empty shift for the export"

    # «Захожу в панель бригадира и выхожу моментально» — one GET, nothing else.
    await get_or_create_shift(code, db)

    after = await _own_shift(db, programmer_id)
    assert after.status == "closed", (
        "opening the panel is a read; it must not demote the self-marked shift to draft"
    )
    rows = (
        (await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == after.id)))
        .scalars()
        .all()
    )
    assert rows == [programmer_id], (
        "a look at the panel must not seed a statement about the whole plant"
    )

    _, board = await get_live_attendance_board(db, today_kyiv())
    mine = [w for w in board if w["worker_id"] == programmer_id]
    assert mine, "the control panel read him as «Без відмітки» — the mark fell out of the board"
    mark = mine[0]["marks"][0]
    assert (mark["hours"], mark["is_self"], mark["is_preliminary"]) == (9, True, False)
