"""A person who left the plant stops appearing in the plant's paperwork.

The rule the owner set on 27.08.2026 has two halves and they pull opposite
ways: an archived person is out of every list and every day's sheet, AND the
days they worked before the archive are still paid. So the filter cannot be
`archived_at IS NULL` — that would erase the morning somebody worked on the day
they were let go — and it cannot be absent either, or a leaver from March keeps
turning up in every export after.

`had_left_before` is that line, and these tests are it from both sides.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance, Worker
from services.employment_dates import had_left_before

pytestmark = pytest.mark.db


async def _mark(db, shift, worker, hours=9):
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=worker.id,
            is_present=True,
            hours=hours,
            minutes=0,
        )
    )
    await db.flush()


class _Row:
    """Only the column `had_left_before` reads, so the unit test states no more."""

    def __init__(self, archived_at):
        self.archived_at = archived_at


def test_the_day_somebody_left_is_still_their_day():
    today = today_kyiv()
    assert had_left_before(_Row(now_kyiv()), today) is False


def test_a_day_after_they_left_is_not():
    today = today_kyiv()
    assert had_left_before(_Row(now_kyiv() - timedelta(days=1)), today) is True


def test_somebody_still_employed_is_never_filtered():
    assert had_left_before(_Row(None), today_kyiv()) is False


def test_a_deleted_worker_is_not_judged_at_all():
    """Invariant 3: SET NULL erased who it was, and the hours still count."""
    assert had_left_before(None, today_kyiv()) is False


async def test_the_evening_export_keeps_the_morning_of_the_day_somebody_left(
    db, make_worker, make_shift
):
    from services.export_job import _consolidate_shift_attendance

    foreman = await make_worker("sub_admin")
    leaver = await make_worker("worker", full_name="Пішов Сьогодні")
    leaver.archived_at = now_kyiv()
    shift = await make_shift(foreman, status="closed")
    await _mark(db, shift, leaver)

    consolidated, _ = await _consolidate_shift_attendance(db, [shift.id], today_kyiv())

    assert leaver.id in consolidated, "the hours worked before the archive are paid"
    assert consolidated[leaver.id]["hours"] == 9


async def test_the_evening_export_drops_a_mark_left_behind_by_an_older_leaver(
    db, make_worker, make_shift
):
    """A row that outlived the employment — a draft nobody submitted, a tablet
    that still had the person cached — is not a line in today's sheet."""
    from services.export_job import _consolidate_shift_attendance

    foreman = await make_worker("sub_admin")
    present = await make_worker("worker", full_name="Працює Далі")
    gone = await make_worker("worker", full_name="Пішов Учора")
    gone.archived_at = now_kyiv() - timedelta(days=1)
    shift = await make_shift(foreman, status="closed")
    await _mark(db, shift, present)
    await _mark(db, shift, gone)

    consolidated, _ = await _consolidate_shift_attendance(db, [shift.id], today_kyiv())

    assert present.id in consolidated
    assert gone.id not in consolidated


async def test_the_manual_download_answers_the_same_way(db, make_worker, make_shift):
    """This download and the 17:40 file are one day's payroll in two documents."""
    from services import admin_reports

    foreman = await make_worker("sub_admin")
    gone = await make_worker("worker", full_name="Пішов Учора")
    gone.archived_at = now_kyiv() - timedelta(days=1)
    stays = await make_worker("worker", full_name="Працює Далі")
    shift = await make_shift(foreman, status="closed")
    await _mark(db, shift, gone)
    await _mark(db, shift, stays)

    rows = await admin_reports.get_attendance_rows(db, today_kyiv())

    names = {row["Працівник"] for row in rows}
    assert names == {"Працює Далі"}


async def test_the_staff_sheet_is_who_works_here_now(db, make_worker):
    from services import admin_reports

    working = await make_worker("worker", full_name="Працює Далі")
    left = await make_worker("worker", full_name="Пішов Давно")
    left.archived_at = now_kyiv() - timedelta(days=200)
    starting = await make_worker("worker", full_name="Вийде В Понеділок")
    starting.archived_at = now_kyiv()
    starting.starts_on = today_kyiv() + timedelta(days=4)
    await db.flush()

    frame = await admin_reports.get_workers_dataframe(db)

    names = set(frame["ПІБ"])
    assert working.full_name in names
    assert left.full_name not in names
    # `on_the_books`, not a plain archive filter: a future hire IS on the books,
    # and this sheet is the list HR entered them into.
    assert starting.full_name in names


async def test_the_money_for_a_leavers_earlier_days_is_untouched(db, make_worker, make_shift):
    """Invariant 3, restated where it is easiest to break: nothing here deletes
    an attendance row, so «Зарплата» still finds every day the person worked."""
    foreman = await make_worker("sub_admin")
    gone = await make_worker("worker")
    gone.archived_at = now_kyiv() - timedelta(days=1)
    yesterday = await make_shift(foreman, status="exported", date=today_kyiv() - timedelta(days=2))
    await _mark(db, yesterday, gone)

    rows = (
        (
            await db.execute(
                select(Attendance)
                .join(Worker, Attendance.worker_id == Worker.id)
                .where(Worker.id == gone.id)
            )
        )
        .scalars()
        .all()
    )

    assert len(rows) == 1
    assert rows[0].hours == 9
