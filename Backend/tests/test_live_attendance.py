"""
The live attendance board must identify workers by id, not display name.

The rows used to carry only worker_name, and the director dashboard matched
them to the staff roster by full_name — two people sharing a name (nothing
prevents that; ix_workers_full_name_lower is not unique) collapsed into one
card, and the dossier showed one person's marks under the other's profile
(A-36 tail). The payload now carries worker_id so the frontend keys by it.
"""

import pytest

from core.timeutils import today_kyiv
from database.models import Attendance
from services import director_service

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


async def test_same_named_workers_stay_separate_rows(db, make_worker, make_shift):
    foreman = await make_worker(role="sub_admin")
    first = await make_worker(role="worker", full_name="Коваль Іван Тезка")
    double = await make_worker(role="worker", full_name="Коваль Іван Тезка")
    shift = await make_shift(foreman, status="closed")

    db.add(Attendance(shift_id=shift.id, worker_id=first.id, is_present=True, hours=9, minutes=0))
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=double.id,
            is_present=False,
            hours=0,
            minutes=0,
            absence_reason="sick",
        )
    )
    await db.flush()

    is_empty, rows = await director_service.get_live_attendance_board(db, today_kyiv())

    assert not is_empty
    ours = [r for r in rows if r["worker_name"] == "Коваль Іван Тезка"]
    assert {r["worker_id"] for r in ours} == {first.id, double.id}, (
        "two workers sharing a name must stay two distinguishable rows"
    )
    # The two rows must not have bled into each other: one is present, the
    # other is on sick leave, and each mark stays with its own worker id.
    by_id = {r["worker_id"]: r for r in ours}
    assert by_id[first.id]["marks"][0]["is_present"] is True
    assert by_id[double.id]["marks"][0]["absence_reason"] == "sick"
