"""
Two counts of one person's day, side by side, each named.

The shop board and every roster in the panel showed `today_total` — the sum of
`print_logs.amount`, which is LABELS PRINTED. Payroll is computed from
`work_logs`, which is WORK RECORDED. They are two different questions and they
disagree all day by design: the label is printed before the battery is built,
the work is written up after it. One number quietly meaning the first while the
whole plant read it as the second is what these tests close.

Owner decision, 22.08.2026: «оба числа рядом». Not a replacement — the printed
figure is the live one and the only thing worth watching while a batch runs.
"""

import pytest

from database.models import PrintLog, WorkLog
from services import admin_service, director_service

pytestmark = pytest.mark.asyncio


async def _recorded(db, shift, worker, amount, *, defect=False):
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="6СТ-190",
            task_type="Паяння",
            amount=amount,
            is_defect=defect,
            **({"defect_reason": "Погана пайка"} if defect else {}),
        )
    )
    await db.flush()


async def _printed(db, worker, amount):
    db.add(PrintLog(worker_id=worker.id, role="solderer", amount=amount))
    await db.flush()


async def test_the_roster_carries_both_counts(db, make_worker, make_shift):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="Іваненко Іван")
    shift = await make_shift(foreman, status="draft")

    await _printed(db, worker, 40)
    await _recorded(db, shift, worker, 25)

    row = next(
        r
        for r in await admin_service.get_leaderboard_data(db)
        if r["unique_code"] == worker.unique_code
    )

    assert row["today_total"] == 40, "labels printed"
    assert row["today_output"] == 25, "work recorded"


async def test_the_shop_board_carries_both_counts(db, make_worker, make_shift):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="Петренко Петро")
    shift = await make_shift(foreman, status="draft")

    await _printed(db, worker, 12)
    await _recorded(db, shift, worker, 9)

    row = next(
        r
        for r in await admin_service.get_public_leaderboard(db)
        if r["full_name"] == "Петренко Петро"
    )

    assert row["today_total"] == 12
    assert row["today_output"] == 9


async def test_a_day_with_no_paperwork_yet_reads_zero_and_not_the_printed_figure(db, make_worker):
    """
    The ordinary state for most of the shift: labels are out on the line and
    nobody has written the day up. Falling back to the printed number here is
    exactly the confusion this replaces — an empty column is the truth.
    """
    worker = await make_worker("worker", full_name="Яременко Юрій")
    await _printed(db, worker, 30)

    row = next(
        r
        for r in await admin_service.get_public_leaderboard(db)
        if r["full_name"] == "Яременко Юрій"
    )

    assert row["today_total"] == 30
    assert row["today_output"] == 0


async def test_the_recorded_figure_is_net_of_scrap(db, make_worker, make_shift):
    """`net`, like everywhere else: forty built with three defective is
    thirty-seven of production (owner decision, 18.08.2026). The roster must not
    become the one screen that counts the shop's own scrap as output."""
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")

    await _recorded(db, shift, worker, 40)
    await _recorded(db, shift, worker, 3, defect=True)

    row = next(
        r
        for r in await admin_service.get_leaderboard_data(db)
        if r["unique_code"] == worker.unique_code
    )

    assert row["today_output"] == 37


async def test_the_roster_and_the_report_cannot_disagree(db, make_worker, make_shift):
    """
    Two foremen filing the same work is a disagreement, and core/output.py
    resolves it downwards. The roster gets that answer because it is built on
    the very same merge — a second way of summing work_logs is how a doubled
    total stayed invisible for months.
    """
    from core.timeutils import today_kyiv

    first = await make_worker("sub_admin")
    second = await make_worker("sub_admin")
    worker = await make_worker("worker")

    await _recorded(db, await make_shift(first, status="draft"), worker, 40)
    await _recorded(db, await make_shift(second, status="draft"), worker, 25)

    report = next(
        r
        for r in await director_service.get_worker_output(db, today_kyiv())
        if r["worker_id"] == worker.id
    )
    row = next(
        r
        for r in await admin_service.get_leaderboard_data(db)
        if r["unique_code"] == worker.unique_code
    )

    assert row["today_output"] == report["good"] == 25


async def test_the_board_is_still_ranked_by_what_was_printed(db, make_worker, make_shift):
    """
    The shop watches this all day, and for most of the day the recorded column
    is honestly empty. Ranking by it would leave the wall looking broken until
    the evening, so the order stays on the live figure.
    """
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="draft")
    behind = await make_worker("worker", full_name="Ааа Друкує Мало")
    ahead = await make_worker("worker", full_name="Яяя Друкує Багато")

    await _printed(db, ahead, 100)
    await _recorded(db, shift, behind, 90)

    board = [r["full_name"] for r in await admin_service.get_public_leaderboard(db)]

    assert board.index("Яяя Друкує Багато") < board.index("Ааа Друкує Мало")


async def test_the_totals_the_roster_reads_are_the_same_ones_the_export_writes(
    db, make_worker, make_shift
):
    """
    `worker_output_totals` is not a second way of adding the day up -- it is
    `get_worker_output` keyed by person. That is the whole reason it exists:
    the plant already reads two different counts of one day as if they were
    one number, and a third summation would make it worse. Pinned by comparing
    the two, so the day either function starts doing its own arithmetic, this
    fails.
    """
    foreman = await make_worker("sub_admin")
    other = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="Мельник Олег")
    first = await make_shift(foreman, status="draft")
    second = await make_shift(other, status="draft")

    await _recorded(db, first, worker, 40)
    await _recorded(db, second, worker, 40)
    await _recorded(db, first, worker, 3, defect=True)

    totals = await director_service.worker_output_totals(db, first.date)
    listed = next(
        r
        for r in await director_service.get_worker_output(db, first.date)
        if r["worker_id"] == worker.id
    )

    assert totals[worker.id] == {"good": listed["good"], "defect": listed["defect"]}
    # Forty built and three scrapped, written up by two foremen who both watched
    # it: one day, not two. And «good» here is NET — what is left after the
    # scrap comes out — which is the figure the export writes and therefore the
    # figure the roster must show, whatever the key is called.
    assert totals[worker.id] == {"good": 37, "defect": 3}


async def test_a_deleted_worker_has_no_roster_row_to_put_their_output_on(
    db, make_worker, make_shift
):
    """The pooled «deleted» bucket belongs in the export, not in a dict keyed
    by worker id -- a roster row belongs to somebody who still has an id."""
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="draft")
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=None,
            battery_name="6СТ-190",
            task_type="Паяння",
            amount=17,
        )
    )
    await db.flush()

    totals = await director_service.worker_output_totals(db, shift.date)

    assert None not in totals
