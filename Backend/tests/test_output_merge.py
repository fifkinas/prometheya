"""
The arithmetic that decides how much the shop made, and how much of it was scrap.

The evening export used to answer both questions wrongly, and the two mistakes
hid each other. Output was summed across every foreman who had recorded it, so a
worker two people watched produced double; and there was no `is_defect` filter in
the export at all, so scrap counted as production. Both figures came out high,
consistently, in a document nobody had reason to doubt — and the director's phase
chart repeated the same `+=` expression, so the screen agreed with the file.

These tests pin the rule the owner set on 18.08.2026: rows add up inside one
shift, are minimised across shifts, and defects come out of the total.
"""

import pytest

from core.output import consolidate_output, defect_rate

# asyncio_mode is `auto` (pytest.ini); the DB tests below need the marker.
SHIFT_A = 1
SHIFT_B = 2


def row(key, shift_id, amount, defect=False, **extra):
    return {"key": key, "shift_id": shift_id, "amount": amount, "is_defect": defect, **extra}


class TestInsideOneShift:
    def test_rows_for_the_same_job_add_up(self):
        """
        A foreman records ten before lunch and fifteen after. That is twenty-five
        of the same work entered twice because the day is long, not two people
        disagreeing — the one case where adding is right.
        """
        merged = consolidate_output([row("A", SHIFT_A, 10), row("A", SHIFT_A, 15)])
        assert merged["A"]["good"] == 25
        assert merged["A"]["net"] == 25

    def test_different_jobs_stay_apart(self):
        merged = consolidate_output([row("A", SHIFT_A, 10), row("B", SHIFT_A, 15)])
        assert merged["A"]["net"] == 10
        assert merged["B"]["net"] == 15

    def test_defects_add_up_separately_and_subtract(self):
        """Owner decision: forty built with three bad is thirty-seven of output."""
        merged = consolidate_output(
            [row("A", SHIFT_A, 40), row("A", SHIFT_A, 2, defect=True), row("A", SHIFT_A, 1, True)]
        )
        assert merged["A"]["good"] == 40
        assert merged["A"]["defect"] == 3
        assert merged["A"]["net"] == 37

    def test_more_defect_than_output_floors_at_zero(self):
        """
        A miskeyed defect count must not put a negative into a production report.
        The two raw figures sit beside the net one, so the mistake stays visible.
        """
        merged = consolidate_output([row("A", SHIFT_A, 5), row("A", SHIFT_A, 9, defect=True)])
        assert merged["A"]["net"] == 0
        assert (merged["A"]["good"], merged["A"]["defect"]) == (5, 9)


class TestAcrossShifts:
    def test_two_foremen_recording_the_same_work_do_not_double_it(self):
        """
        THE bug. Both foremen watched the same welder finish forty batteries and
        both wrote it down; the report said eighty, and the extra forty were a
        number nobody had entered.
        """
        merged = consolidate_output([row("A", SHIFT_A, 40), row("A", SHIFT_B, 40)])
        assert merged["A"]["net"] == 40

    def test_the_smaller_claim_wins(self):
        merged = consolidate_output([row("A", SHIFT_A, 40), row("A", SHIFT_B, 30)])
        assert merged["A"]["good"] == 30
        assert merged["A"]["net"] == 30

    def test_the_answer_does_not_depend_on_row_order(self):
        forwards = consolidate_output([row("A", SHIFT_A, 40), row("A", SHIFT_B, 30)])
        backwards = consolidate_output([row("A", SHIFT_B, 30), row("A", SHIFT_A, 40)])
        assert forwards["A"]["net"] == backwards["A"]["net"] == 30

    def test_the_larger_defect_count_wins(self):
        """
        Least good, most defect — each column conservative on its own. A foreman
        who did not notice the scrap must not erase the one who did.
        """
        merged = consolidate_output(
            [
                row("A", SHIFT_A, 40),
                row("A", SHIFT_A, 3, defect=True),
                row("A", SHIFT_B, 40),
            ]
        )
        assert merged["A"]["defect"] == 3
        assert merged["A"]["net"] == 37

    def test_summing_inside_and_minimising_across_compose(self):
        """
        The two rules in one case: shift A recorded 10 + 15, shift B recorded 20.
        A totals 25, B totals 20, and the answer is the smaller of the totals —
        not the smallest single row, and not the sum of everything.
        """
        merged = consolidate_output(
            [row("A", SHIFT_A, 10), row("A", SHIFT_A, 15), row("A", SHIFT_B, 20)]
        )
        assert merged["A"]["net"] == 20


class TestCarriedFields:
    def test_display_fields_ride_along(self):
        """
        The callers hang names and labels off the row so the merge does not have
        to know what a battery is. Whatever is not part of the arithmetic is
        carried through from the first row seen for the key.
        """
        merged = consolidate_output(
            [row("A", SHIFT_A, 10, worker_name="Струмілова Л. О.", task="Зварювання")]
        )
        assert merged["A"]["worker_name"] == "Струмілова Л. О."
        assert merged["A"]["task"] == "Зварювання"

    def test_the_defect_flag_is_not_carried_as_a_field(self):
        """
        `is_defect` describes the row that was merged, not the merged figure —
        leaving it on the result would let a reader believe a whole (worker, job)
        line was scrap because its first row happened to be.
        """
        merged = consolidate_output([row("A", SHIFT_A, 3, defect=True), row("A", SHIFT_A, 40)])
        assert "is_defect" not in merged["A"]

    def test_nothing_in_means_nothing_out(self):
        assert consolidate_output([]) == {}


class TestNullSafety:
    def test_a_row_never_marked_either_way_is_good_output(self):
        """
        `is_defect` is nullable and years of rows predate it. Treating NULL as
        defect would retroactively turn the plant's history into scrap; treating
        it as good is what every other reader of that column already does.
        """
        merged = consolidate_output([{"key": "A", "shift_id": SHIFT_A, "amount": 10}])
        assert merged["A"]["good"] == 10
        assert merged["A"]["defect"] == 0

    def test_a_null_amount_counts_as_zero(self):
        merged = consolidate_output([row("A", SHIFT_A, None), row("A", SHIFT_A, 5)])
        assert merged["A"]["good"] == 5


class TestDefectRate:
    @pytest.mark.parametrize(
        ("net", "defect", "expected"),
        [
            (37, 3, 7.5),
            (40, 0, 0.0),
            (0, 5, 100.0),
            (0, 0, 0.0),
        ],
    )
    def test_the_rate_is_a_share_of_everything_built(self, net, defect, expected):
        """
        The denominator is total production, not what survived. Dividing by the
        thirty-seven good ones would report 8.1% for three bad out of forty — a
        rate that climbs the worse the day was, which is backwards for a figure
        meant to be compared week to week.
        """
        assert defect_rate(net, defect) == expected

    def test_an_empty_day_does_not_divide_by_zero(self):
        assert defect_rate(0, 0) == 0.0


@pytest.mark.db
class TestThePhaseChartUsesTheSameArithmetic:
    """
    The director's «Виробіток по етапах» donut, on the real tables.

    The rule above is pinned on `consolidate_output` in isolation, which proves
    the arithmetic and not the caller. This chart is the caller that used to
    carry its own `+=` -- a SUM in SQL that counted one welder's day once per
    foreman who had watched it -- so the screen and the evening export inflated
    together and agreed with each other, which is why nobody caught it. These
    go through `get_phases_analytics` itself.
    """

    @staticmethod
    async def _log(db, shift, worker, task, amount, defect=False):
        from database.models import WorkLog

        db.add(
            WorkLog(
                shift_id=shift.id,
                worker_id=worker.id,
                battery_name="6СТ-190",
                task_type=task,
                amount=amount,
                is_defect=defect,
                **({"defect_reason": "Погана пайка"} if defect else {}),
            )
        )
        await db.flush()

    async def test_two_foremen_watching_one_welder_do_not_double_the_phase(
        self, db, make_worker, make_shift
    ):
        from services.director_service import get_phases_analytics

        first = await make_worker("sub_admin")
        second = await make_worker("sub_admin")
        welder = await make_worker("worker", specialization="welder")
        await self._log(db, await make_shift(first), welder, "Зварювання", 40)
        await self._log(db, await make_shift(second), welder, "Зварювання", 40)

        totals = {row["name"]: row["Кількість"] for row in await get_phases_analytics(db)}

        assert totals["Зварювання"] == 40, "the chart counted the same day twice"

    async def test_one_foreman_writing_it_up_twice_adds_up(self, db, make_worker, make_shift):
        """Ten before lunch and fifteen after is twenty-five, not ten."""
        from services.director_service import get_phases_analytics

        foreman = await make_worker("sub_admin")
        solderer = await make_worker("worker")
        shift = await make_shift(foreman)
        await self._log(db, shift, solderer, "Паяння", 10)
        await self._log(db, shift, solderer, "Паяння", 15)

        totals = {row["name"]: row["Кількість"] for row in await get_phases_analytics(db)}

        assert totals["Паяння"] == 25

    async def test_scrap_comes_out_of_the_phase_it_was_made_in(self, db, make_worker, make_shift):
        from services.director_service import get_phases_analytics

        foreman = await make_worker("sub_admin")
        assembler = await make_worker("worker", specialization="assembler")
        shift = await make_shift(foreman)
        await self._log(db, shift, assembler, "Збірка", 40)
        await self._log(db, shift, assembler, "Збірка", 3, defect=True)

        totals = {row["name"]: row["Кількість"] for row in await get_phases_analytics(db)}

        assert totals["Збірка"] == 37

    async def test_the_biggest_phase_is_drawn_first(self, db, make_worker, make_shift):
        from services.director_service import get_phases_analytics

        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker")
        shift = await make_shift(foreman)
        await self._log(db, shift, worker, "Паяння", 5)
        await self._log(db, shift, worker, "Зварювання", 50)

        names = [row["name"] for row in await get_phases_analytics(db)]

        assert names.index("Зварювання") < names.index("Паяння")

    async def test_yesterdays_work_is_not_on_todays_chart(self, db, make_worker, make_shift):
        from datetime import timedelta

        from core.timeutils import today_kyiv
        from services.director_service import get_phases_analytics

        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker")
        yesterday = await make_shift(foreman, date=today_kyiv() - timedelta(days=1))
        await self._log(db, yesterday, worker, "Паяння", 99)

        totals = {row["name"]: row["Кількість"] for row in await get_phases_analytics(db)}

        assert totals.get("Паяння", 0) == 0
