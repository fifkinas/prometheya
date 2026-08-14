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

from core.timesheet import consolidate_attendance, records_disagree

KYIV = ZoneInfo("Europe/Kyiv")
EARLY = datetime(2026, 8, 7, 17, 0, tzinfo=KYIV)
LATE = EARLY + timedelta(minutes=10)


def record(present, hours=0, minutes=0, reason=None, at=EARLY, auto=False):
    return {
        "is_present": present,
        "hours": hours,
        "minutes": minutes,
        "absence_reason": reason,
        "submitted_at": at,
        "is_auto": auto,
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

    def test_the_latest_submission_decides_presence(self):
        """Whoever closes last has seen more of the day -- someone sent home at noon."""
        paid = consolidate_attendance(
            [
                record(True, 9, 0, at=EARLY),
                record(False, reason="personal", at=LATE),
            ]
        )
        assert paid["is_present"] is False
        assert paid["absence_reason"] == "personal"
        assert (paid["hours"], paid["minutes"]) == (0, 0)

    def test_an_earlier_absence_does_not_drag_the_hours_to_zero(self):
        """
        The subtle one, and the reason the minimum is taken over the present
        records only.

        One foreman marked the worker absent, a later one marked them present for
        a full day. A minimum over *all* records would pick the absence's zero:
        the timesheet would show a full day present and pay nothing for it, with
        no error anywhere.
        """
        paid = consolidate_attendance(
            [
                record(False, 0, 0, reason="sick", at=EARLY),
                record(True, 9, 0, at=LATE),
            ]
        )
        assert paid["is_present"] is True
        assert (paid["hours"], paid["minutes"]) == (9, 0)

    def test_three_foremen_take_the_lowest_present_figure(self):
        paid = consolidate_attendance(
            [
                record(True, 9, 0, at=EARLY),
                record(False, reason="truancy", at=EARLY + timedelta(minutes=5)),
                record(True, 6, 15, at=LATE),
            ]
        )
        assert paid["is_present"] is True
        assert (paid["hours"], paid["minutes"]) == (6, 15)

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

        from services import admin_service, export_job

        for module in (admin_service, export_job):
            source = inspect.getsource(module)
            assert 'key=lambda x: (x["hours"]' not in source, (
                f"{module.__name__} has grown its own copy of the payroll rule "
                "again -- it belongs in core.timesheet, used by both exports"
            )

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
