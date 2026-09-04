"""
What a worker sees on their own phone about the day they just worked.

The cabinet used to show three counters and all three counted printed labels.
The question a person at a machine actually has is «мені явку поставили?», and
until this existed the answer lived only inside a foreman's tablet, which is
why disagreements about a missing mark were settled by voice, days later.

The whole risk of this screen is that it disagrees with payroll. Several
foremen keep separate shift rows for one date and one person can appear in more
than one of them, so a plain SUM pays twice for a day two people watched — and
a phone saying nine hours next to an export saying eight is worse than a phone
that says nothing. These tests exist mostly to hold that line: the same merge
rules, the same answers.
"""

from datetime import timedelta

import pytest

from core.timeutils import today_kyiv
from database.models import Attendance, WorkLog
from services.stats_service import get_work_summary


async def mark(db, shift, worker, *, hours=8, minutes=0, present=True, reason=None, auto=False):
    row = Attendance(
        shift_id=shift.id,
        worker_id=worker.id,
        is_present=present,
        hours=hours,
        minutes=minutes,
        absence_reason=reason,
        is_auto_self=auto,
    )
    db.add(row)
    await db.flush()
    return row


async def output(db, shift, worker, amount, *, defect=False, battery="PRO-3S9P", task="Паяння"):
    row = WorkLog(
        shift_id=shift.id,
        worker_id=worker.id,
        battery_name=battery,
        task_type=task,
        amount=amount,
        is_defect=defect,
    )
    db.add(row)
    await db.flush()
    return row


# ---------------------------------------------------------------------------
# The question the screen exists to answer
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_day_nobody_has_marked_says_so_rather_than_reporting_zero(
    db, make_worker, make_shift
):
    # Zero hours and «nobody has decided yet» are different statements, and the
    # difference is the whole point: at nine in the morning every worker is
    # unmarked, and a screen reading «0 год» would send the entire plant to the
    # foreman's desk before he has opened the shift.
    worker = await make_worker()
    foreman = await make_worker("sub_admin")
    await make_shift(foreman)

    summary = await get_work_summary(worker, db)

    assert summary["today"]["state"] == "unmarked"
    assert summary["today"]["hours"] == 0
    assert summary["month"]["days"] == 0


@pytest.mark.asyncio
async def test_a_marked_day_reports_the_hours_that_were_credited(db, make_worker, make_shift):
    worker = await make_worker()
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman)
    await mark(db, shift, worker, hours=8, minutes=30)

    summary = await get_work_summary(worker, db)

    assert summary["today"]["state"] == "present"
    assert summary["today"]["hours"] == 8
    assert summary["today"]["minutes"] == 30


@pytest.mark.asyncio
async def test_an_absence_carries_its_reason(db, make_worker, make_shift):
    worker = await make_worker()
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman)
    await mark(db, shift, worker, present=False, hours=9, reason="sick")

    summary = await get_work_summary(worker, db)

    assert summary["today"]["state"] == "absent"
    assert summary["today"]["absence_reason"] == "sick"
    # The 9 left in the row is not paid: absence is zero hours, and asserting
    # that here is what stops the phone contradicting the payroll sheet.
    assert summary["today"]["hours"] == 0


# ---------------------------------------------------------------------------
# Agreeing with payroll, which is the only thing that makes this safe to show
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_two_foremen_marking_the_same_day_do_not_pay_it_twice(db, make_worker, make_shift):
    # A plain SUM over attendances is the obvious way to write this screen and
    # it is wrong: one person can be in two foremen's shifts on one date. The
    # lowest figure is what payroll pays, so it is what the phone must show.
    worker = await make_worker()
    first = await make_shift(await make_worker("sub_admin"))
    second = await make_shift(await make_worker("sub_admin"))
    await mark(db, first, worker, hours=9)
    await mark(db, second, worker, hours=7, minutes=15)

    summary = await get_work_summary(worker, db)

    assert (summary["today"]["hours"], summary["today"]["minutes"]) == (7, 15)
    assert summary["month"]["hours"] == 7


@pytest.mark.asyncio
async def test_one_absence_settles_the_day_even_against_a_full_shift(db, make_worker, make_shift):
    worker = await make_worker()
    first = await make_shift(await make_worker("sub_admin"))
    second = await make_shift(await make_worker("sub_admin"))
    await mark(db, first, worker, hours=9)
    await mark(db, second, worker, present=False, reason="truancy")

    summary = await get_work_summary(worker, db)

    assert summary["today"]["state"] == "absent"
    assert summary["month"]["days"] == 0


@pytest.mark.asyncio
async def test_two_foremen_recording_the_same_output_do_not_double_it(db, make_worker, make_shift):
    # The defect core/output.py was written to kill, arriving on a new screen.
    # Forty batteries watched by two people is forty.
    worker = await make_worker()
    first = await make_shift(await make_worker("sub_admin"))
    second = await make_shift(await make_worker("sub_admin"))
    await output(db, first, worker, 40)
    await output(db, second, worker, 40)

    summary = await get_work_summary(worker, db)

    assert summary["today"]["pieces"] == 40


@pytest.mark.asyncio
async def test_rows_inside_one_shift_add_up(db, make_worker, make_shift):
    # Ten before lunch and fifteen after is twenty-five of the same work,
    # entered twice because the day is long, not because anyone disagreed.
    worker = await make_worker()
    shift = await make_shift(await make_worker("sub_admin"))
    await output(db, shift, worker, 10)
    await output(db, shift, worker, 15)

    summary = await get_work_summary(worker, db)

    assert summary["today"]["pieces"] == 25


@pytest.mark.asyncio
async def test_scrap_is_not_counted_as_output(db, make_worker, make_shift):
    worker = await make_worker()
    shift = await make_shift(await make_worker("sub_admin"))
    await output(db, shift, worker, 40)
    await output(db, shift, worker, 3, defect=True)

    summary = await get_work_summary(worker, db)

    assert summary["today"]["pieces"] == 37


@pytest.mark.asyncio
async def test_a_deliberate_mark_beats_the_auto_row_a_submit_writes(db, make_worker, make_shift):
    # Submitting a shift writes an auto presence row for the foreman himself.
    # That row is a side effect of pressing a button, not anybody's judgement,
    # and core/timesheet drops it the moment a person has marked him by hand.
    foreman = await make_worker("sub_admin")
    own = await make_shift(foreman)
    other = await make_shift(await make_worker("sub_admin"))
    await mark(db, own, foreman, hours=9, auto=True)
    await mark(db, other, foreman, hours=6)

    summary = await get_work_summary(foreman, db)

    assert summary["today"]["hours"] == 6


# ---------------------------------------------------------------------------
# The month
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_month_adds_the_days_up_and_carries_the_minutes(db, make_worker, make_shift):
    worker = await make_worker()
    foreman = await make_worker("sub_admin")
    today = today_kyiv()
    first_of_month = today.replace(day=1)

    days = [today] if today == first_of_month else [today, first_of_month]

    for day in days:
        shift = await make_shift(foreman, date=day)
        await mark(db, shift, worker, hours=7, minutes=45)
        await output(db, shift, worker, 20)

    summary = await get_work_summary(worker, db)

    expected_minutes = len(days) * (7 * 60 + 45)
    assert summary["month"]["days"] == len(days)
    assert summary["month"]["hours"] == expected_minutes // 60
    assert summary["month"]["minutes"] == expected_minutes % 60
    assert summary["month"]["pieces"] == len(days) * 20


@pytest.mark.asyncio
async def test_last_month_is_not_counted(db, make_worker, make_shift):
    # The figure is «за цей місяць», and a running total that quietly included
    # the previous one is the kind of wrong number nobody checks.
    worker = await make_worker()
    foreman = await make_worker("sub_admin")
    last_month = today_kyiv().replace(day=1) - timedelta(days=1)

    shift = await make_shift(foreman, date=last_month)
    await mark(db, shift, worker, hours=9)
    await output(db, shift, worker, 100)

    summary = await get_work_summary(worker, db)

    assert summary["month"]["days"] == 0
    assert summary["month"]["pieces"] == 0


@pytest.mark.asyncio
async def test_a_picked_day_counts_its_month_up_to_it_and_no_further(db, make_worker, make_shift):
    # «Дані за день» slides the whole card, the month block with it: the figure
    # beside a Tuesday is that month up to and including Tuesday. Counting
    # Wednesday into it would be today's month wearing Tuesday's label, and the
    # only reason to open the picker is to see the day as it stood.
    worker = await make_worker()
    foreman = await make_worker("sub_admin")
    # A month that has certainly ended, so both days are in the past whatever
    # day of the month the suite runs on. The shortest month is 28 days, so the
    # day before its last is still inside it.
    month_end = today_kyiv().replace(day=1) - timedelta(days=1)
    picked, after = month_end - timedelta(days=1), month_end

    picked_shift = await make_shift(foreman, date=picked)
    await mark(db, picked_shift, worker, hours=8)
    await output(db, picked_shift, worker, 30)

    after_shift = await make_shift(foreman, date=after)
    await mark(db, after_shift, worker, hours=8)
    await output(db, after_shift, worker, 55)

    summary = await get_work_summary(worker, db, picked)

    assert summary["today"]["state"] == "present"
    assert summary["today"]["pieces"] == 30
    # One day, not two: the day after the picked one is in the same month and
    # must stay out of it.
    assert summary["month"]["days"] == 1
    assert summary["month"]["hours"] == 8
    assert summary["month"]["pieces"] == 30


@pytest.mark.asyncio
async def test_this_summary_never_reports_money(db, make_worker, make_shift):
    # Money is no longer absent from the cabinet — the owner reversed the
    # 25.08.2026 decision on 03.09.2026, and a person's own pay is one tab away
    # on «Оплата», priced by services/payments.py. It stays absent from THIS
    # summary, which answers «мені явку поставили?»: the two tabs answer two
    # questions, and a sum beside the hours would answer neither well.
    # tests/test_worker_requests.py is where the sums are pinned.
    worker = await make_worker()
    shift = await make_shift(await make_worker("sub_admin"))
    await mark(db, shift, worker, hours=9)

    summary = await get_work_summary(worker, db)

    flat = repr(summary)
    for forbidden in ("rate", "salary", "pay", "грн"):
        assert forbidden not in flat
