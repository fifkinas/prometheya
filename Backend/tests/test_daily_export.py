"""
The project's central regression test: the "Виробіток" sheet in the daily report.

For half a year the export produced it empty. The cause was an inner join from
WorkLog to ProductionOrder on order_id, a column the foreman panel never fills
in (it is nullable). So every output row created the normal way silently fell
out of the report. There was no error -- there was an empty sheet.

Which is why this test checks not "the function did not crash" but "the rows
are there and the totals add up".
"""

import pytest
from sqlalchemy import delete, select

from database.models import Attendance, Worker, WorkLog
from services.admin_service import get_daily_shift_data

pytestmark = pytest.mark.db


@pytest.fixture
async def closed_shift_with_output(db, make_worker, make_shift):
    """A closed shift: one worker, two batches of output and one defect."""
    foreman = await make_worker(role="sub_admin", full_name="Бригадир Тестовий")
    worker = await make_worker(role="worker", full_name="Паяльщик Тестовий")
    shift = await make_shift(foreman, status="closed")

    db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9, minutes=0))
    db.add_all(
        [
            # Both rows have NO order_id -- exactly as the foreman panel creates them.
            WorkLog(
                shift_id=shift.id,
                worker_id=worker.id,
                battery_name="PRO-6S3P",
                task_type="Паяння",
                amount=7,
                time_period="MORNING",
                is_defect=False,
            ),
            WorkLog(
                shift_id=shift.id,
                worker_id=worker.id,
                battery_name="PRO-6S3P",
                task_type="Паяння",
                amount=3,
                time_period="EVENING",
                is_defect=False,
            ),
            WorkLog(
                shift_id=shift.id,
                worker_id=worker.id,
                battery_name="PRO-13S4P",
                task_type="Зварювання",
                amount=4,
                time_period="MORNING",
                is_defect=False,
            ),
        ]
    )
    await db.flush()
    return shift, worker


async def test_output_sheet_is_not_empty(db, closed_shift_with_output):
    shift, _ = closed_shift_with_output

    _attendance, logs = await get_daily_shift_data(db, shift.date)

    assert logs, "лист «Виробіток» порожній — повернувся inner join по order_id"


async def test_output_rows_are_labelled_by_battery_when_there_is_no_order(
    db, closed_shift_with_output
):
    """
    With no order attached, the row is labelled with the battery the foreman
    actually chose. An empty label would make the report technically non-empty and
    useless for reconciliation at the same time.
    """
    shift, _ = closed_shift_with_output

    _attendance, logs = await get_daily_shift_data(db, shift.date)
    labels = {row["Виріб (Батарея)"] for row in logs}

    assert "PRO-6S3P" in labels
    assert "PRO-13S4P" in labels


async def test_identical_rows_are_summed_not_duplicated(db, closed_shift_with_output):
    shift, _ = closed_shift_with_output

    _attendance, logs = await get_daily_shift_data(db, shift.date)
    solder = [r for r in logs if r["Виріб (Батарея)"] == "PRO-6S3P" and r["Тип роботи"] == "Паяння"]

    assert len(solder) == 1, "однакові записи мали злитися в один рядок"
    # One foreman entering the same job twice in one shift is a long day, not a
    # disagreement — inside a shift the rows still add up. The column is now
    # «Придатних», because the old single «Кількість» silently counted scrap.
    assert solder[0]["Придатних (шт)"] == 10, "7 + 3 має дати 10"


async def test_attendance_sheet_matches_the_shift(db, closed_shift_with_output):
    shift, worker = closed_shift_with_output

    attendance, _logs = await get_daily_shift_data(db, shift.date)
    names = {row["Працівник"] for row in attendance}

    assert worker.full_name in names
    row = next(r for r in attendance if r["Працівник"] == worker.full_name)
    assert row["Явка"] == "Так"
    assert "9 год" in row["Відпрацьовані години"]


async def test_output_of_a_deleted_worker_still_reaches_the_report(db, make_worker, make_shift):
    """
    A worker leaves and is deleted, but their output for the shift remains and must
    reach the report: they were paid for it. An inner join with Worker removed
    those rows without so much as an error.
    """
    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman, status="closed")

    # worker_id = NULL -- precisely the state ondelete="SET NULL" leaves behind.
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=None,
            battery_name="PRO-ГОСТ",
            task_type="Паяння",
            amount=6,
            time_period="MORNING",
            is_defect=False,
        )
    )
    await db.flush()

    _attendance, logs = await get_daily_shift_data(db, shift.date)

    assert any(r["Працівник"] == "Видалений працівник" for r in logs), (
        "виробіток звільненого працівника зник зі звіту"
    )


async def test_attendance_of_a_deleted_worker_survives_and_reaches_the_report(
    db, make_worker, make_shift
):
    """
    Deleting a worker must not destroy the record that they showed up (D-3).
    Under the old ON DELETE CASCADE the attendance row died with the worker,
    and the day's timesheet quietly lost paid hours.
    """
    foreman = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker", full_name="Звільнений Тестовий")
    shift = await make_shift(foreman, status="closed")

    att = Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=8, minutes=30)
    db.add(att)
    await db.flush()

    # A Core DELETE so the database-level ON DELETE fires -- the point of the
    # test is the foreign key itself, not any Python-side cleanup.
    await db.execute(delete(Worker).where(Worker.id == worker.id))

    kept = await db.execute(select(Attendance.worker_id).where(Attendance.id == att.id))
    assert kept.scalar_one() is None, "рядок явки мав лишитися з worker_id = NULL"

    attendance, _logs = await get_daily_shift_data(db, shift.date)
    row = next((r for r in attendance if r["Працівник"] == "Видалений працівник"), None)
    assert row is not None, "явка звільненого працівника зникла зі звіту"
    assert row["Явка"] == "Так"
    assert "8 год" in row["Відпрацьовані години"]


async def test_draft_shifts_are_not_exported(db, make_worker, make_shift):
    """Only closed shifts go into the report: a draft is still being edited."""
    from fastapi import HTTPException

    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman, status="draft")

    with pytest.raises(HTTPException) as exc:
        await get_daily_shift_data(db, shift.date)
    assert exc.value.status_code == 404
