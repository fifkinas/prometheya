"""The repair of the drafts «ДФ-1» left behind (`services/self_mark_repair.py`).

Four shifts on the plant (2110, 1563, 624, 599) hold the programmer's own mark
inside a draft that a look at the foreman panel created and nobody submitted.
The repair is a production write the owner runs by hand, so what is pinned here
is exactly what it may and may not touch: the defaults the look inserted go,
anything a person marked or the director locked stays and is named, the shift
returns to `closed`, one journal row — and a shift of any other shape is
refused whole, with nothing written.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from core.timeutils import now_kyiv, today_kyiv
from database.models import AdminActionLog, Attendance, Shift
from services.self_mark_repair import apply_repair, plan_repair, report_line

pytestmark = pytest.mark.asyncio


async def _phantom_draft(db, make_worker, make_shift):
    """The «ДФ-1» shape: the holder's own mark, the look's defaults, two rows that are not defaults."""
    holder = await make_worker("programmer", can_mark_self=True, full_name="Програміст Тест")
    default_a = await make_worker("worker", full_name="Паяльник Один")
    default_b = await make_worker("worker", full_name="Паяльник Два")
    by_hand = await make_worker("worker", full_name="Зварник Вручну")
    locked = await make_worker("worker", full_name="Зварник Закріплений")
    shift = await make_shift(holder, date=today_kyiv() - timedelta(days=3))

    db.add_all(
        [
            Attendance(shift_id=shift.id, worker_id=holder.id, hours=5, edited_by_id=holder.id),
            Attendance(shift_id=shift.id, worker_id=default_a.id),
            Attendance(shift_id=shift.id, worker_id=default_b.id),
            Attendance(shift_id=shift.id, worker_id=by_hand.id, hours=7, edited_by_id=holder.id),
            Attendance(shift_id=shift.id, worker_id=locked.id, locked_at=now_kyiv()),
        ]
    )
    # Committed, not flushed: a refused repair rolls its session back, and in
    # the test session that would take the fixture's own rows with it.
    await db.commit()
    return {
        "shift": shift.id,
        "holder": holder.id,
        "kept": {by_hand.id, locked.id},
    }


async def _rows(db, shift_id: int) -> set[int | None]:
    res = await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == shift_id))
    return set(res.scalars().all())


async def test_the_plan_reads_and_writes_nothing(db, make_worker, make_shift):
    ids = await _phantom_draft(db, make_worker, make_shift)

    report = await plan_repair(db, ids["shift"])

    assert report.refusal is None
    assert report.removed == 2
    assert report.kept == ["Зварник Вручну", "Зварник Закріплений"]
    assert report.own_mark == "5 год"
    assert not report.applied
    assert len(await _rows(db, ids["shift"])) == 5
    shift = await db.get(Shift, ids["shift"])
    assert shift is not None and shift.status == "draft"
    line = report_line(report)
    assert "буде знято 2 типових рядків" in line and "Зварник Вручну" in line


async def test_the_repair_closes_the_shift_and_keeps_what_a_person_marked(
    db, make_worker, make_shift
):
    ids = await _phantom_draft(db, make_worker, make_shift)

    report = await apply_repair(db, ids["shift"])

    assert report.applied and report.refusal is None and report.removed == 2
    assert await _rows(db, ids["shift"]) == {ids["holder"], *ids["kept"]}
    shift = await db.get(Shift, ids["shift"])
    assert shift is not None
    await db.refresh(shift)
    assert (shift.status, shift.submitted_at) == ("closed", None)
    journal = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Зміна")))
        .scalars()
        .all()
    )
    assert [j.description for j in journal] == [
        f"Ремонт ДФ-1: зміна #{ids['shift']} закрита з однією відміткою, знято 2 типових рядків"
    ]


async def test_a_second_run_is_refused(db, make_worker, make_shift):
    ids = await _phantom_draft(db, make_worker, make_shift)
    await apply_repair(db, ids["shift"])

    again = await apply_repair(db, ids["shift"])

    assert not again.applied
    assert again.refusal is not None and "уже не чернетка" in again.refusal
    assert await _rows(db, ids["shift"]) == {ids["holder"], *ids["kept"]}


async def test_a_shift_once_handed_in_is_refused(db, make_worker, make_shift):
    ids = await _phantom_draft(db, make_worker, make_shift)
    shift = await db.get(Shift, ids["shift"])
    assert shift is not None
    shift.submitted_at = now_kyiv()
    await db.commit()

    report = await apply_repair(db, ids["shift"])

    assert report.refusal is not None and "колись здавали" in report.refusal
    assert len(await _rows(db, ids["shift"])) == 5


async def test_a_foremans_ordinary_draft_is_refused(db, make_worker, make_shift):
    """post_10's 896 on the plant: auto rows only, no own mark — a foreman who never submitted."""
    foreman = await make_worker("sub_admin")
    crew = await make_worker("worker")
    shift = await make_shift(foreman, date=today_kyiv() - timedelta(days=2))
    shift_id = shift.id
    db.add(Attendance(shift_id=shift_id, worker_id=crew.id))
    await db.commit()

    report = await apply_repair(db, shift_id)

    assert report.refusal is not None and "немає власної відмітки" in report.refusal
    assert len(await _rows(db, shift_id)) == 1


async def test_an_own_row_somebody_else_wrote_is_refused(db, make_worker, make_shift):
    holder = await make_worker("programmer", can_mark_self=True)
    other = await make_worker("sub_admin")
    shift = await make_shift(holder, date=today_kyiv() - timedelta(days=1))
    shift_id = shift.id
    db.add(Attendance(shift_id=shift_id, worker_id=holder.id, edited_by_id=other.id))
    await db.flush()

    report = await plan_repair(db, shift_id)

    assert report.refusal is not None and "записала інша людина" in report.refusal


async def test_a_missing_shift_is_refused(db):
    report = await plan_repair(db, 987654321)

    assert report.refusal == "Зміни #987654321 немає."
    assert "ВІДМОВА" in report_line(report)
