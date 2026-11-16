"""
The consolidation rule that decides how many hours a worker is paid for.

This is the arithmetic behind every payslip and it had no test at all. Several
foremen keep separate shift rows for the same date and mark overlapping sets of
workers, so a person routinely ends the day with two or three records that
disagree, and something has to choose. `core.timesheet` is that something.

The rule was also written twice -- in the 17:40 automated export and in the
admin's on-demand export -- so the same day could have been reported two
different ways. The last test here is the one that keeps the two documents
agreeing.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from core.timesheet import (
    ABSENCE_REASONS,
    DEFAULT_RULE,
    MergeRule,
    consolidate_attendance,
    records_disagree,
)

KYIV = ZoneInfo("Europe/Kyiv")
EARLY = datetime(2026, 8, 7, 17, 0, tzinfo=KYIV)
LATE = EARLY + timedelta(minutes=10)


def record(present, hours=0, minutes=0, reason=None, at=EARLY, auto=False, locked=None):
    return {
        "is_present": present,
        "hours": hours,
        "minutes": minutes,
        "absence_reason": reason,
        "submitted_at": at,
        "is_auto": auto,
        "locked_at": locked,
    }


class TestOneForeman:
    def test_a_single_record_is_paid_as_entered(self):
        paid = consolidate_attendance([record(True, 8, 30)])
        assert (paid["is_present"], paid["hours"], paid["minutes"]) == (True, 8, 30)

    def test_an_absence_is_paid_zero_and_keeps_its_reason(self):
        paid = consolidate_attendance([record(False, reason="sick")])
        assert (paid["is_present"], paid["hours"], paid["minutes"]) == (False, 0, 0)
        assert paid["absence_reason"] == "sick"

    def test_an_absence_carrying_leftover_hours_is_still_paid_zero(self):
        """
        is_present and hours are separate columns, and an old hours value survives
        being marked absent. Absence decides the pay, not the leftover number.
        """
        paid = consolidate_attendance([record(False, 9, 0, reason="truancy")])
        assert (paid["hours"], paid["minutes"]) == (0, 0)

    def test_no_records_is_not_the_same_as_absent(self):
        """
        Nobody submitted anything for this worker. Returning an absence record
        would have the export state, on a payroll document, that they did not turn
        up -- which the data does not say.
        """
        assert consolidate_attendance([]) is None


class TestTwoForemenDisagreeing:
    def test_the_lower_hours_win(self):
        """
        Conservative on purpose: a disagreement is resolved in the company's
        favour and raised with a person, rather than quietly paying the higher
        claim.
        """
        paid = consolidate_attendance(
            [
                record(True, 9, 0, at=EARLY),
                record(True, 4, 30, at=LATE),
            ]
        )
        assert (paid["hours"], paid["minutes"]) == (4, 30)

    def test_the_lower_hours_win_regardless_of_who_submitted_last(self):
        paid = consolidate_attendance(
            [
                record(True, 4, 30, at=EARLY),
                record(True, 9, 0, at=LATE),
            ]
        )
        assert (paid["hours"], paid["minutes"]) == (4, 30)

    def test_minutes_break_the_tie_on_equal_hours(self):
        paid = consolidate_attendance(
            [
                record(True, 8, 45, at=EARLY),
                record(True, 8, 15, at=LATE),
            ]
        )
        assert (paid["hours"], paid["minutes"]) == (8, 15)

    def test_an_absence_settles_the_day_even_when_submitted_first(self):
        """
        The rule the owner replaced the old one with on 18.08.2026, and the
        screenshot that prompted it: one foreman marked «Є 9г» while another
        marked «Відгул», and the day was paid according to whichever of them
        happened to press «Здати зміну» second.

        Zero hours is the smallest figure any record can carry, so the absence
        settles it regardless of submit order. The director's override is how a
        wrong absence gets corrected — deliberately, by a person, on the record.
        """
        paid = consolidate_attendance(
            [
                record(False, 0, 0, reason="personal", at=EARLY),
                record(True, 9, 0, at=LATE),
            ]
        )
        assert paid["is_present"] is False
        assert paid["absence_reason"] == "personal"
        assert (paid["hours"], paid["minutes"]) == (0, 0)

    def test_an_absence_settles_the_day_when_submitted_last(self):
        """The mirror of the above: the answer must not depend on the order."""
        paid = consolidate_attendance(
            [
                record(True, 9, 0, at=EARLY),
                record(False, reason="personal", at=LATE),
            ]
        )
        assert paid["is_present"] is False
        assert paid["absence_reason"] == "personal"
        assert (paid["hours"], paid["minutes"]) == (0, 0)

    def test_the_more_important_absence_reason_is_carried(self):
        """
        No minimum exists over «Лікарняний» and «Прогул» — a reason is a
        signature, not a quantity. Until 20.09.2026 the most recently submitted
        one was carried, which put the answer back in the hands of whoever
        pressed «Здати зміну» last. The owner's rule («Р-22», #32): a sick note
        outranks truancy whichever foreman submitted first.
        """
        paid = consolidate_attendance(
            [
                record(False, reason="sick", at=EARLY),
                record(False, reason="truancy", at=LATE),
            ]
        )
        assert paid["absence_reason"] == "sick"

    def test_one_absence_among_three_marks_settles_the_day(self):
        paid = consolidate_attendance(
            [
                record(True, 9, 0, at=EARLY),
                record(False, reason="truancy", at=EARLY + timedelta(minutes=5)),
                record(True, 6, 15, at=LATE),
            ]
        )
        assert paid["is_present"] is False
        assert (paid["hours"], paid["minutes"]) == (0, 0)

    def test_the_lowest_figure_wins_when_everyone_says_present(self):
        paid = consolidate_attendance(
            [
                record(True, 9, 0, at=EARLY),
                record(True, 6, 15, at=EARLY + timedelta(minutes=5)),
                record(True, 8, 0, at=LATE),
            ]
        )
        assert paid["is_present"] is True
        assert (paid["hours"], paid["minutes"]) == (6, 15)

    def test_a_present_day_carries_no_absence_reason(self):
        """
        The reason used to be copied off the latest record whatever it said, so
        a day resolved as present could print «Так» next to «Лікарняний» in the
        same export row — two columns contradicting each other on a document
        somebody is paid from.
        """
        paid = consolidate_attendance(
            [
                record(True, 8, 0, at=EARLY),
                record(True, 7, 0, reason="sick", at=LATE),
            ]
        )
        assert paid["is_present"] is True
        assert paid["absence_reason"] is None

    def test_a_null_hours_column_does_not_crash_the_export(self):
        """
        `hours` is nullable, and a None inside the sort key raises TypeError --
        which on this path takes down the whole 17:40 export for everybody, not
        just the one worker.
        """
        paid = consolidate_attendance(
            [
                record(True, None, None, at=EARLY),
                record(True, 8, 0, at=LATE),
            ]
        )
        assert (paid["hours"], paid["minutes"]) == (0, 0)


class TestMergeRule:
    """
    «Р-22» (owner #32, 20.09.2026): the two halves of the rule are a setting.

    `DEFAULT_RULE` is the owner's own order and the seed of `merge_settings`,
    so every other test in this file runs under it; the cases here pin the
    priority itself and the other hours rule the director may choose.
    """

    def test_the_default_order_is_sick_vacation_personal_truancy(self):
        assert ABSENCE_REASONS == ("sick", "vacation", "personal", "truancy")
        assert MergeRule("lowest", ABSENCE_REASONS) == DEFAULT_RULE

    @pytest.mark.parametrize(
        ("first", "second", "carried"),
        [
            ("sick", "vacation", "sick"),
            ("vacation", "personal", "vacation"),
            ("personal", "truancy", "personal"),
            ("truancy", "sick", "sick"),
        ],
    )
    def test_each_reason_outranks_the_one_after_it_whatever_the_order(self, first, second, carried):
        for early, late in ((first, second), (second, first)):
            paid = consolidate_attendance(
                [record(False, reason=early, at=EARLY), record(False, reason=late, at=LATE)]
            )
            assert paid["absence_reason"] == carried

    def test_two_statements_of_one_reason_fall_back_to_the_latest(self):
        """The one thing submit time still decides: which of two equals stands."""
        from core.timesheet import _absence_by_priority

        early = record(False, reason="vacation", at=EARLY)
        late = record(False, reason="vacation", at=LATE)
        assert _absence_by_priority([early, late], ABSENCE_REASONS) is late
        assert _absence_by_priority([late, early], ABSENCE_REASONS) is late

    def test_a_missing_reason_reads_as_truancy(self):
        """Everywhere else a blank reason is «Прогул»; the priority agrees."""
        paid = consolidate_attendance(
            [record(False, reason=None, at=LATE), record(False, reason="personal", at=EARLY)]
        )
        assert paid["absence_reason"] == "personal"

    def test_an_unknown_reason_ranks_after_all_four(self):
        """A word typed before the codes were fixed cannot jump the queue."""
        paid = consolidate_attendance(
            [record(False, reason="хворів", at=LATE), record(False, reason="truancy", at=EARLY)]
        )
        assert paid["absence_reason"] == "truancy"

    def test_the_directors_order_is_the_one_applied(self):
        reversed_order = MergeRule("lowest", tuple(reversed(ABSENCE_REASONS)))
        paid = consolidate_attendance(
            [record(False, reason="sick", at=LATE), record(False, reason="truancy", at=EARLY)],
            reversed_order,
        )
        assert paid["absence_reason"] == "truancy"

    def test_under_highest_a_presence_beats_an_absence(self):
        """«Більше»: the higher claim is paid, and zero is the lowest claim."""
        highest = MergeRule("highest")
        paid = consolidate_attendance(
            [record(False, reason="personal", at=LATE), record(True, 9, 0, at=EARLY)], highest
        )
        assert paid == {"is_present": True, "hours": 9, "minutes": 0, "absence_reason": None}

    def test_under_highest_the_larger_hours_are_paid(self):
        highest = MergeRule("highest")
        paid = consolidate_attendance(
            [record(True, 9, 0, at=EARLY), record(True, 9, 30, at=LATE), record(True, 4, 0)],
            highest,
        )
        assert (paid["hours"], paid["minutes"]) == (9, 30)

    def test_under_highest_an_all_absent_day_still_uses_the_priority(self):
        highest = MergeRule("highest")
        paid = consolidate_attendance(
            [record(False, reason="truancy", at=LATE), record(False, reason="vacation", at=EARLY)],
            highest,
        )
        assert paid["is_present"] is False
        assert paid["absence_reason"] == "vacation"

    def test_a_locked_mark_still_wins_under_highest(self):
        """The director's lock stands above either hours rule."""
        highest = MergeRule("highest")
        paid = consolidate_attendance(
            [
                record(True, 9, 0, at=EARLY),
                record(False, reason="sick", at=LATE, locked=LATE + timedelta(hours=1)),
            ],
            highest,
        )
        assert paid["is_present"] is False
        assert paid["absence_reason"] == "sick"


class TestForemanSelfAttendance:
    """
    A foreman cannot mark himself: his roster excludes him, and submitting his
    shift writes an *auto* presence record instead. The pool rule
    (`manual_records`) discards auto rows whenever a manual one exists, so a
    deliberate mark from anyone beats his submit-generated presence -- whichever
    order the shifts were submitted in.
    """

    def test_a_manual_absence_beats_the_auto_presence_even_when_auto_is_latest(self):
        """
        The owner's rule verbatim: another foreman marked him absent, then he
        submitted. Under the ordinary latest-submitter rule his auto row would
        win presence -- which is exactly the self-marking loophole.
        """
        paid = consolidate_attendance(
            [
                record(False, reason="truancy", at=EARLY),
                record(True, 9, 0, at=LATE, auto=True),
            ]
        )
        assert paid["is_present"] is False
        assert (paid["hours"], paid["minutes"]) == (0, 0)

    def test_an_auto_record_alone_stands(self):
        """A foreman who submitted, and about whom nobody said otherwise, was there."""
        paid = consolidate_attendance([record(True, 9, 0, auto=True)])
        assert paid["is_present"] is True
        assert (paid["hours"], paid["minutes"]) == (9, 0)

    def test_the_auto_record_is_discarded_not_minimised(self):
        """
        A manual 10h mark next to the auto 9h default pays 10 -- the auto row is
        out of the pool entirely, not competing in the minimum. Otherwise a
        foreman's real overtime would be silently clipped by his own submit.
        """
        paid = consolidate_attendance(
            [
                record(True, 10, 0, at=EARLY),
                record(True, 9, 0, at=LATE, auto=True),
            ]
        )
        assert (paid["hours"], paid["minutes"]) == (10, 0)

    def test_an_auto_row_next_to_a_manual_one_is_not_a_conflict(self):
        """The submit button next to a person is not two people disagreeing."""
        assert (
            records_disagree(
                [
                    record(False, reason="sick", at=EARLY),
                    record(True, 9, 0, at=LATE, auto=True),
                ]
            )
            is False
        )

    def test_two_manual_marks_still_conflict_with_an_auto_row_present(self):
        assert (
            records_disagree(
                [
                    record(True, 8, 0, at=EARLY),
                    record(False, reason="sick", at=EARLY),
                    record(True, 9, 0, at=LATE, auto=True),
                ]
            )
            is True
        )

    def test_records_without_the_key_are_manual(self):
        """
        Every record written before the column existed -- and every dict built by
        a caller that does not know about auto rows -- must behave exactly as it
        always did.
        """
        legacy = {
            "is_present": True,
            "hours": 8,
            "minutes": 0,
            "absence_reason": None,
            "submitted_at": EARLY,
        }
        paid = consolidate_attendance([legacy, record(True, 9, 0, at=LATE, auto=True)])
        assert (paid["hours"], paid["minutes"]) == (8, 0)


class TestDirectorsLock:
    """
    «Перезаписати явку в усіх бригадирів» — the one exception to "smallest wins".

    The button wrote its value into every foreman's shift and was then undone by
    the next tablet autosave, because nothing marked it as settled and the merge
    handed the day to whoever submitted last. It looked broken while doing
    exactly what it was written to do, which is the worst kind of broken.
    """

    LOCKED_AT = LATE + timedelta(hours=1)

    def test_a_locked_mark_beats_a_lower_one(self):
        """
        The whole point. A foreman says «Відгул», the director says «Є 9г» and
        locks it: nine hours are paid. Without this the override could only ever
        move a day downwards, so half the corrections it exists for were
        impossible.
        """
        paid = consolidate_attendance(
            [
                record(False, reason="truancy", at=EARLY),
                record(True, 9, 0, at=LATE, locked=self.LOCKED_AT),
            ]
        )
        assert paid["is_present"] is True
        assert (paid["hours"], paid["minutes"]) == (9, 0)

    def test_a_locked_absence_stands_against_a_present_mark(self):
        paid = consolidate_attendance(
            [
                record(True, 9, 0, at=LATE),
                record(False, reason="sick", at=EARLY, locked=self.LOCKED_AT),
            ]
        )
        assert paid["is_present"] is False
        assert paid["absence_reason"] == "sick"
        assert (paid["hours"], paid["minutes"]) == (0, 0)

    def test_a_second_override_replaces_the_first(self):
        """The director changed their mind. The newer stamp is the decision."""
        paid = consolidate_attendance(
            [
                record(True, 9, 0, at=EARLY, locked=self.LOCKED_AT),
                record(True, 4, 0, at=EARLY, locked=self.LOCKED_AT + timedelta(minutes=5)),
            ]
        )
        assert (paid["hours"], paid["minutes"]) == (4, 0)

    def test_an_unlocked_day_is_untouched_by_the_new_branch(self):
        """The ordinary path must not change shape because a column was added."""
        paid = consolidate_attendance(
            [
                record(True, 9, 0, at=EARLY),
                record(True, 4, 30, at=LATE),
            ]
        )
        assert (paid["hours"], paid["minutes"]) == (4, 30)

    def test_a_settled_day_is_not_reported_as_a_disagreement(self):
        """
        The rows underneath may still differ — a foreman's live mark lands
        beside the lock. Reporting that would send the director back to a
        decision they had already made, and it would keep the Friday conflict
        job messaging both foremen about it every week.
        """
        assert (
            records_disagree(
                [
                    record(False, reason="truancy", at=EARLY),
                    record(True, 9, 0, at=LATE, locked=self.LOCKED_AT),
                ]
            )
            is False
        )

    def test_an_auto_row_cannot_carry_a_lock(self):
        """
        manual_records runs first, so a lock on a foreman's own submit-generated
        row — which no writer produces, but the pool order decides what happens
        if one ever did — is discarded with the row rather than settling the day.
        """
        paid = consolidate_attendance(
            [
                record(False, reason="truancy", at=EARLY),
                record(True, 9, 0, at=LATE, auto=True, locked=self.LOCKED_AT),
            ]
        )
        assert paid["is_present"] is False


class TestConflictFlag:
    def test_two_identical_records_are_not_a_conflict(self):
        """Two foremen who both entered 8h00 agree; flagging that is noise."""
        assert (
            records_disagree(
                [
                    record(True, 8, 0, at=EARLY),
                    record(True, 8, 0, at=LATE),
                ]
            )
            is False
        )

    def test_different_hours_are_a_conflict(self):
        assert (
            records_disagree(
                [
                    record(True, 8, 0, at=EARLY),
                    record(True, 4, 0, at=LATE),
                ]
            )
            is True
        )

    def test_present_against_absent_is_a_conflict(self):
        assert (
            records_disagree(
                [
                    record(True, 8, 0, at=EARLY),
                    record(False, reason="sick", at=LATE),
                ]
            )
            is True
        )

    def test_two_absences_for_different_reasons_are_a_conflict(self):
        """
        Sick leave is paid and unauthorised absence is not, so which one it was
        matters as much as whether they were there.
        """
        assert (
            records_disagree(
                [
                    record(False, reason="sick", at=EARLY),
                    record(False, reason="truancy", at=LATE),
                ]
            )
            is True
        )

    def test_a_single_record_cannot_conflict(self):
        assert records_disagree([record(True, 8, 0)]) is False


class TestBothExportsAgree:
    """
    The 17:40 automated export and the admin's on-demand export are the same day's
    payroll in two documents. Each used to implement the consolidation itself, and
    nothing kept the two implementations in step -- a divergence would not crash,
    it would produce two authoritative-looking numbers.
    """

    def test_neither_export_carries_its_own_copy_of_the_rule(self):
        import inspect

        from services import admin_service, employment_exports, employment_history, export_job

        for module in (admin_service, export_job, employment_exports, employment_history):
            source = inspect.getsource(module)
            assert 'key=lambda x: (x["hours"]' not in source, (
                f"{module.__name__} has grown its own copy of the payroll rule "
                "again -- it belongs in core.timesheet, used by both exports"
            )

    def test_the_lists_by_employment_reread_no_mark(self):
        """«Ж-9»: the by-kind files filter the plain merge's rows; they never merge."""
        import inspect

        from services import employment_exports, employment_history

        for module in (employment_exports, employment_history):
            source = inspect.getsource(module)
            assert "consolidate_attendance" not in source
            assert "Attendance" not in source.replace("get_attendance_rows", "")

    @pytest.mark.db
    async def test_both_exports_report_the_same_hours_for_a_disputed_day(
        self, db, make_worker, make_shift
    ):
        """
        End to end, through both code paths, on the same rows: one worker, two
        foremen, 9h against 4h30.
        """
        from core.timeutils import today_kyiv
        from database.models import Attendance
        from services.admin_service import get_daily_shift_data

        worker = await make_worker(role="worker", full_name="Спірний Працівник")
        first = await make_shift(await make_worker("sub_admin"), status="closed")
        second = await make_shift(await make_worker("sub_admin"), status="closed")
        first.submitted_at = EARLY
        second.submitted_at = LATE

        db.add_all(
            [
                Attendance(
                    shift_id=first.id, worker_id=worker.id, is_present=True, hours=9, minutes=0
                ),
                Attendance(
                    shift_id=second.id, worker_id=worker.id, is_present=True, hours=4, minutes=30
                ),
            ]
        )
        await db.flush()

        attendance_rows, _logs = await get_daily_shift_data(db, today_kyiv())
        row = next(r for r in attendance_rows if r["Працівник"] == "Спірний Працівник")

        assert row["Явка"] == "Так"
        assert row["Відпрацьовані години"] == "4 год 30 хв", (
            f"the higher of the two claims was paid: {row}"
        )
