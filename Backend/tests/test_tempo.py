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
    assert marks[1] == (120, False, 1)
    assert marks[4] == (34 * 60, True, 1)
    assert marks[5] == (120, False, 1)


def test_a_family_under_two_intervals_marks_no_break():
    marks = tempo.marked_intervals(day([0, 45]))

    assert marks == {1: (45 * 60, False, 1)}


# --- «КЯ-11»: piles scanned in one go (owner 29.10.2026) -------------------


def at_seconds(seconds: list[float], workplace_id: int = 1, first_key: int = 0) -> list[TempoEvent]:
    return [
        TempoEvent(
            key=first_key + i,
            stage="soldered",
            workplace_id=workplace_id,
            scanned_at=T0 + timedelta(seconds=s),
            source="station",
        )
        for i, s in enumerate(seconds)
    ]


def a_pile(after: float, size: int = 7, spread: float = 40) -> list[float]:
    """`size` scans within `spread` seconds, the first `after` seconds into the day."""
    return [after + spread * i / (size - 1) for i in range(size)]


def test_seven_packs_scanned_in_forty_seconds_after_35_minutes_are_300_s_each():
    events = at_seconds([0, *a_pile(35 * 60)])

    summary = tempo.person_tempo(events)

    assert summary is not None
    assert summary["median_seconds"] == 300
    assert summary["n"] == 7
    assert summary["breaks"] == 0
    marks = tempo.marked_intervals(events)
    assert marks[1] == (300, False, 7)
    assert all(marks[k] == (300, False, None) for k in range(2, 8))


def test_a_deducted_break_inside_the_gap_comes_off_before_the_pile_shares_it():
    events = at_seconds([0, *a_pile(60 * 60)])
    lunch = (T0 + timedelta(minutes=15), T0 + timedelta(minutes=45))

    summary = tempo.person_tempo(events, [lunch])

    assert summary is not None
    assert round(summary["median_seconds"]) == 257
    assert summary["breaks"] == 0


def test_one_pack_after_an_hour_against_a_300_s_median_is_a_break():
    events = at_seconds([0, 300, 600, 900, 1200, 1200 + 3600])

    summary = tempo.person_tempo(events)

    assert summary is not None
    assert summary["median_seconds"] == 300
    assert summary["breaks"] == 1
    assert summary["break_seconds"] == 3600


def test_a_pile_scanned_across_a_table_change_is_two_batches():
    first = at_seconds([0, 5, 10, 15], workplace_id=1)
    second = at_seconds([20, 25, 30], workplace_id=2, first_key=10)

    day_runs = tempo.runs(first + second)

    assert [len(r) for r in day_runs] == [4, 3]
    assert [[len(b) for b in tempo.batches(r)] for r in day_runs] == [[4], [3]]
    assert tempo.batch_sizes(first + second) == [4, 3]


def test_the_timeline_marks_one_break_before_a_pile_not_one_per_pack():
    events = at_seconds([*every(300, 10), *a_pile(2700 + 3 * 3600, size=3, spread=10)])

    marks = tempo.marked_intervals(events)
    summary = tempo.person_tempo(events)

    assert marks[10] == (3600, True, 3)
    assert marks[11] == (3600, False, None)
    assert marks[12] == (3600, False, None)
    assert summary is not None
    assert summary["breaks"] == 1
    assert summary["break_seconds"] == 3 * 3600


def test_a_day_scanned_pack_by_pack_reads_as_before():
    minutes = every(2, 11)
    events = day(minutes)

    assert tempo.batch_sizes(events) == []
    assert tempo.person_tempo(events) == tempo.person_tempo(events, [])
    assert all(i.batch_size == 1 for i in tempo.intervals(tempo.runs(events)))


def test_a_gap_wholly_inside_a_scheduled_break_keeps_its_seconds():
    lunch = (T0, T0 + timedelta(hours=1))

    assert (
        tempo.worked_seconds(T0 + timedelta(minutes=5), T0 + timedelta(minutes=9), [lunch]) == 240
    )
    assert (
        tempo.worked_seconds(T0 + timedelta(minutes=50), T0 + timedelta(minutes=70), [lunch]) == 600
    )


def test_a_pooled_median_cuts_a_piles_break_as_a_whole():
    events = at_seconds([*every(300, 10), *a_pile(2700 + 3 * 3600, size=3, spread=10)])

    kept = tempo.without_breaks(tempo.by_family(events)["soldered"])

    assert [i.seconds for i in kept] == [300] * 9
