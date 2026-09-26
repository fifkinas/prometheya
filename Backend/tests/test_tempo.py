"""The tempo from the median («П-6», owner 26.09.2026) — the pure half.

A lunch is one long gap among many short ones and moves the median by
nothing; a gap is a break past three medians and never under ten minutes; a
change of table or of stage family starts a new run; under two intervals there
is no tempo at all.
"""

from datetime import UTC, datetime, timedelta

from core import tempo
from core.tempo import BREAK_MIN_SECONDS, TempoEvent

T0 = datetime(2026, 9, 3, 5, 0, tzinfo=UTC)


def day(
    offsets_minutes: list[float], stage: str = "welded", workplace_id: int | None = 1
) -> list[TempoEvent]:
    return [
        TempoEvent(
            key=i,
            stage=stage,
            workplace_id=workplace_id,
            scanned_at=T0 + timedelta(minutes=m),
            source="station",
        )
        for i, m in enumerate(offsets_minutes)
    ]


def every(step: float, count: int, start: float = 0) -> list[float]:
    return [start + step * i for i in range(count)]


def test_one_lunch_does_not_move_the_median():
    # Ten two-minute packs, an hour's lunch, five more.
    morning = every(2, 11)
    afternoon = every(2, 5, start=morning[-1] + 60)
    summary = tempo.person_tempo(day(morning + afternoon))

    assert summary is not None
    assert summary["median_seconds"] == 120
    assert summary["breaks"] == 1
    assert summary["break_seconds"] == 3600
    assert summary["active_seconds"] == 14 * 120
    assert summary["n"] == 15


def test_a_twenty_minute_pack_day_cuts_no_break_at_forty_minutes():
    minutes = [*every(20, 6), 100 + 40]

    summary = tempo.summarise([i.seconds for i in tempo.intervals(tempo.runs(day(minutes)))])

    assert summary is not None
    assert summary["threshold_seconds"] == 3 * 1200
    assert summary["breaks"] == 0


def test_a_two_minute_pack_day_cuts_a_twelve_minute_gap():
    minutes = [*every(2, 7), 12 + 12]

    summary = tempo.summarise([i.seconds for i in tempo.intervals(tempo.runs(day(minutes)))])

    # Three medians would be six minutes; the floor is ten.
    assert summary is not None
    assert summary["threshold_seconds"] == BREAK_MIN_SECONDS
    assert summary["breaks"] == 1
    assert summary["break_seconds"] == 720


def test_a_table_change_splits_the_run():
    first = day([0, 2, 4], workplace_id=1)
    second = [
        TempoEvent(
            key=10 + e.key,
            stage="welded",
            workplace_id=2,
            scanned_at=e.scanned_at + timedelta(minutes=30),
            source="station",
        )
        for e in day([0, 2], workplace_id=2)
    ]

    runs = tempo.runs(first + second)

    assert [len(r) for r in runs] == [3, 2]
    # The walk between the two benches is never timed as a weld.
    assert [i.seconds for i in tempo.intervals(runs)] == [120, 120, 120]


def test_a_stage_change_splits_the_run_and_the_two_verdicts_are_one():
    events = [
        *day([0, 3], stage="soldered"),
        TempoEvent(
            key=5,
            stage="tested_ok",
            workplace_id=1,
            scanned_at=T0 + timedelta(minutes=10),
            source="station",
        ),
        TempoEvent(
            key=6,
            stage="tested_defect",
            workplace_id=1,
            scanned_at=T0 + timedelta(minutes=12),
            source="station",
        ),
    ]

    runs = tempo.runs(events)

    assert [[e.key for e in r] for r in runs] == [[0, 1], [5, 6]]
    assert {i.family for i in tempo.intervals(runs)} == {"soldered", "testing"}


def test_a_reprint_and_a_desk_decision_are_not_timed():
    events = [
        *day([0, 2, 4]),
        TempoEvent(
            key=7,
            stage="reprint",
            workplace_id=1,
            scanned_at=T0 + timedelta(minutes=3),
            source="station",
        ),
        TempoEvent(
            key=8,
            stage="tested_defect",
            workplace_id=None,
            scanned_at=T0 + timedelta(minutes=5),
            source="manual",
        ),
    ]

    runs = tempo.runs(events)

    assert [[e.key for e in r] for r in runs] == [[0, 1, 2]]


def test_a_serial_typed_in_at_a_table_is_timed_like_a_scan():
    typed = TempoEvent(
        key=9, stage="welded", workplace_id=1, scanned_at=T0 + timedelta(minutes=6), source="manual"
    )

    runs = tempo.runs([*day([0, 2, 4]), typed])

    assert [e.key for e in runs[0]] == [0, 1, 2, 9]


def test_under_two_intervals_there_is_no_tempo():
    assert tempo.summarise([]) is None
    assert tempo.summarise([120.0]) is None
    assert tempo.person_tempo(day([0, 2])) is None
    assert tempo.person_tempo([]) is None


def test_the_board_reads_the_family_the_person_scanned_most():
    events = [
        *day([0, 2, 4, 6], stage="welded"),
        *[
            TempoEvent(
                key=20 + i,
                stage="soldered",
                workplace_id=3,
                scanned_at=T0 + timedelta(minutes=30 + 5 * i),
                source="station",
            )
            for i in range(3)
        ],
    ]

    figure = tempo.person_tempo(events)

    assert figure is not None
    assert figure["stage"] == "welded"
    assert figure["median_seconds"] == 120


def test_each_row_is_marked_with_its_interval_and_whether_it_closed_a_break():
    events = day([0, 2, 4, 6, 40, 42])

    marks = tempo.marked_intervals(events)

    assert 0 not in marks  # the first scan of a run took no measured time
    assert marks[1] == (120, False)
    assert marks[4] == (34 * 60, True)
    assert marks[5] == (120, False)


def test_a_family_under_two_intervals_marks_no_break():
    marks = tempo.marked_intervals(day([0, 45]))

    assert marks == {1: (45 * 60, False)}
