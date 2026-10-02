"""The percent-norm engine.

Every rule `core/norms.py` states is pinned here against numbers small enough
to check by hand, with no database, no settings and no clock: these tests are
about what is done with the counts once they arrive. Where the counts come
from (`services/norms_service.py`: scan events or the foreman's book) is the
service's concern, and those cases need a database.
"""

from datetime import UTC, datetime, timedelta

import pytest

from core.norms import (
    ClockScan,
    UnitTick,
    bonus_kopecks,
    clock_norm,
    norm_clock,
    norm_for,
    over_norm_units,
    percent_of_norm,
)

MORNING = datetime(2026, 9, 11, 5, 0, tzinfo=UTC)


def tick(
    battery_id: int,
    minute: int,
    norm: int | None,
    spec: str | None = "welder",
) -> UnitTick:
    return UnitTick(
        battery_id=battery_id,
        specialization_code=spec,
        scanned_at=MORNING + timedelta(minutes=minute),
        norm=norm,
    )


# --- which norm, and when there is none -----------------------------------


def test_a_null_welding_norm_reports_no_percentage():
    # The card has a soldering norm and no welding one. Welding must not fall
    # back to the soldering column, and must not read NULL as 1.
    assert norm_for("welding", norm=30, norm_weld=None) is None
    assert norm_for("soldering", norm=30, norm_weld=None) == 30
    assert norm_for("welding", norm=30, norm_weld=40) == 40

    welding_norm = norm_for("welding", norm=30, norm_weld=None)
    assert percent_of_norm({7: 40}, {7: welding_norm}) == (None, 40)


def test_a_norm_at_or_below_zero_counts_as_missing():
    assert norm_for("soldering", norm=0, norm_weld=None) is None
    assert norm_for("welding", norm=30, norm_weld=-3) is None

    assert percent_of_norm({1: 4, 2: 10}, {1: 0, 2: 20}) == (50.0, 4)
    assert over_norm_units([tick(1, m, norm=0) for m in range(50)], threshold=105) == []


def test_an_unknown_task_is_refused():
    with pytest.raises(ValueError, match="packing"):
        norm_for("packing", norm=30, norm_weld=40)  # type: ignore[arg-type]


def test_assembly_and_testing_read_their_own_columns():
    """«У-5a»: four tasks, four columns, none falling back to another's."""
    assert norm_for("assembly", 30, 40, norm_assemble=120, norm_test=200) == 120
    assert norm_for("testing", 30, 40, norm_assemble=120, norm_test=200) == 200
    assert norm_for("assembly", 30, 40) is None
    assert norm_for("testing", 30, 40, norm_assemble=120) is None


# --- the day's percentage -------------------------------------------------


def test_the_shares_of_several_articles_add_up():
    # Half of one article's norm and half of another's is one full norm.
    assert percent_of_norm({1: 10, 2: 7}, {1: 20, 2: 14}) == (100.0, 0)


def test_the_mixed_article_rule():
    # Article 1 has a norm of 40; article 2 has none. The percentage is over
    # article 1 alone, and article 2's seven units are reported beside it.
    assert percent_of_norm({1: 20, 2: 7}, {1: 40, 2: None}) == (50.0, 7)


def test_every_article_without_a_norm_gives_no_percentage():
    # Article 2 is not in the norms mapping at all — the same as a NULL.
    assert percent_of_norm({1: 5, 2: 3}, {1: None}) == (None, 8)


def test_an_empty_day_has_no_percentage():
    assert percent_of_norm({}, {}) == (None, 0)


def test_the_percentage_is_exact_until_it_is_rounded_once():
    # 3/16 + 4/125 of a norm is exactly 21.95 %, which is 22.0 whichever way a
    # half is rounded. The double nearest 21.95 sits just below it, so round()
    # over a float sum of the same shares says 21.9.
    assert percent_of_norm({1: 3, 2: 4}, {1: 16, 2: 125}) == (22.0, 0)
    assert percent_of_norm({1: 2}, {1: 3}) == (66.7, 0)


def test_a_half_rounds_away_from_zero():
    # One unit of sixteen is 6.25 %: the half rounds up, as it does on paper,
    # where Python's round() would give the even 6.2.
    assert percent_of_norm({1: 1}, {1: 16}) == (6.3, 0)


# --- the chronological tail -----------------------------------------------


def test_exactly_the_threshold_is_not_over_and_the_unit_that_crosses_it_is():
    # A norm of 20 makes each unit 5 %: the 21st unit lands on 105 % exactly,
    # which is still the norm; the 22nd is the first unit above it.
    units = [tick(1, m, norm=20) for m in range(22)]
    assert over_norm_units(units, threshold=105) == [units[21]]


def test_the_threshold_survives_a_share_that_floats_cannot_hold():
    # 63 units at a norm of 60 are exactly 105 %. Summed in floats they come
    # to 105.00000000000009, which would pay the 63rd unit.
    units = [tick(1, m, norm=60) for m in range(64)]
    assert over_norm_units(units, threshold=105) == [units[63]]


def test_the_tail_is_chronological_not_by_article():
    # Article 1 at 10 % a unit, article 2 at 5 %. By the clock: six of article
    # 1 (60 %), eight of article 2 (100 %), then one of each. The two units
    # after 100 % are the tail, whichever article they are.
    first = [tick(1, m, norm=10) for m in range(6)]
    second = [tick(2, 10 + m, norm=20) for m in range(8)]
    late_first = tick(1, 30, norm=10)
    late_second = tick(2, 31, norm=20)

    # Handed over grouped by article, as a query ordered by battery would.
    by_article = [*first, late_first, *second, late_second]
    assert over_norm_units(by_article, threshold=100) == [late_first, late_second]


def test_the_tail_is_decided_on_the_exact_figure_not_the_displayed_one():
    # Eight units at a norm of 9 and five at a norm of 31 are 105.018 %: the
    # screen reads 105.0, yet the last unit took the day past 105 %.
    units = [tick(1, m, norm=9) for m in range(8)] + [tick(2, 10 + m, norm=31) for m in range(5)]
    assert percent_of_norm({1: 8, 2: 5}, {1: 9, 2: 31}) == (105.0, 0)
    assert over_norm_units(units, threshold=105) == [units[-1]]


def test_units_scanned_at_the_same_moment_keep_their_order():
    units = [tick(1, 0, norm=1, spec="welder"), tick(2, 0, norm=1, spec="senior_welder")]
    assert over_norm_units(units, threshold=100) == [units[1]]
    assert over_norm_units(list(reversed(units)), threshold=100) == [units[0]]


def test_units_without_a_norm_are_never_over():
    # Article 2 has no norm: far past the threshold by count, yet it adds
    # nothing and none of its units is in the tail.
    unpriced = [tick(2, m, norm=None) for m in range(100)]
    priced = [tick(1, 200 + m, norm=10) for m in range(11)]
    assert over_norm_units([*unpriced, *priced], threshold=100) == [priced[10]]


# --- the premium ----------------------------------------------------------


def test_a_missing_rate_pays_nothing():
    over = [
        tick(1, 0, norm=10, spec="welder"),
        tick(2, 1, norm=10, spec="welder"),  # no rate for this battery
        tick(1, 2, norm=10, spec=None),  # scanned with no post on record
        tick(1, 3, norm=10, spec="welder"),
    ]
    assert bonus_kopecks(over, {(1, "welder"): 1500, (2, "solderer"): 900}) == 3000


def test_nothing_over_the_norm_pays_nothing():
    assert bonus_kopecks([], {(1, "welder"): 1500}) == 0


# --- the norm clock («У-5», «У-5a») ----------------------------------------


def unit(task, battery_id: int, minute: int, norm: int | None, name: str = "") -> ClockScan:
    return ClockScan(
        task=task,
        battery_id=battery_id,
        battery_name=name or f"A{battery_id}",
        scanned_at=MORNING + timedelta(minutes=minute),
        norm=norm,
    )


def test_a_mixed_day_counts_down_in_units_of_the_article_in_hand():
    # The plan's example: 60 of a 150-norm article, then 27 of a 90-norm one,
    # is 0.40 + 0.30 = 0.70 of the day; the rest, 0.30, is 27 units of the
    # second article at its norm of 90.
    morning = [unit("welding", 1, m, 150) for m in range(60)]
    afternoon = [unit("welding", 2, 60 + m, 90) for m in range(27)]

    clock = norm_clock(morning + afternoon, median_seconds=150.0, threshold=105)

    assert clock is not None
    assert clock["battery_id"] == 2
    assert clock["norm"] == 90
    assert clock["packs_left"] == 27
    assert clock["seconds_left"] == 27 * 150
    assert clock["packs_to_premium"] is None


def test_a_clock_without_a_tempo_says_so_instead_of_guessing_one():
    clock = norm_clock([unit("assembly", 1, 0, 100)], median_seconds=None, threshold=105)

    assert clock is not None
    assert clock["packs_left"] == 99
    assert clock["seconds_left"] is None
    assert clock["tempo_seconds"] is None


def test_an_article_without_a_norm_draws_no_clock_but_keeps_its_segment():
    clock = norm_clock([unit("testing", 1, 0, None)], median_seconds=60.0, threshold=105)

    assert clock is not None
    assert clock["norm"] is None
    assert clock["packs_left"] is None
    assert clock["seconds_left"] is None
    assert clock["segments"][0]["fraction"] is None


def test_the_soldering_placeholder_is_not_a_norm_to_the_clock():
    assert clock_norm("soldering", 1) is None
    assert clock_norm("welding", 1) == 1
    clock = norm_clock([unit("soldering", 1, 0, 1)], median_seconds=60.0, threshold=105)

    assert clock is not None
    assert clock["norm"] is None
    assert clock["packs_left"] is None


def test_between_the_norm_and_the_threshold_it_counts_to_the_first_premium_unit():
    # Norm 20, threshold 105 %: twenty units close the norm, the 22nd is the
    # first one strictly above 105 % (21/20 = 105 % is still the norm).
    clock = norm_clock(
        [unit("welding", 1, m, 20) for m in range(20)], median_seconds=60.0, threshold=105
    )

    assert clock is not None
    assert clock["packs_left"] == 0
    assert clock["seconds_left"] == 0
    assert clock["packs_to_premium"] == 2


def test_past_the_threshold_there_is_nothing_left_to_count():
    clock = norm_clock(
        [unit("welding", 1, m, 20) for m in range(25)], median_seconds=60.0, threshold=105
    )

    assert clock is not None
    assert clock["packs_left"] == 0
    assert clock["packs_to_premium"] is None


def test_the_clock_follows_the_task_of_the_last_unit():
    # Welded all morning, then went to testing: the clock is the testing one,
    # and the morning's welding does not count towards it.
    welding = [unit("welding", 1, m, 10) for m in range(10)]
    testing = [unit("testing", 2, 30 + m, 100) for m in range(4)]

    clock = norm_clock(welding + testing, median_seconds=30.0, threshold=105)

    assert clock is not None
    assert clock["task"] == "testing"
    assert clock["packs_left"] == 96


def test_the_day_reads_as_segments_and_a_return_opens_a_new_one():
    day = (
        [unit("welding", 1, m, 10, "3S4P") for m in range(3)]
        + [unit("welding", 2, 10 + m, 20, "8S4P") for m in range(2)]
        + [unit("welding", 1, 20 + m, 10, "3S4P") for m in range(4)]
    )

    clock = norm_clock(day, median_seconds=60.0, threshold=105)

    assert clock is not None
    assert [(s["battery_name"], s["packs"], s["fraction"]) for s in clock["segments"]] == [
        ("3S4P", 3, 0.3),
        ("8S4P", 2, 0.1),
        ("3S4P", 4, 0.4),
    ]
    first = clock["segments"][0]
    assert first["start"] == MORNING
    assert first["end"] == MORNING + timedelta(minutes=2)


def test_no_units_no_clock():
    assert norm_clock([], median_seconds=60.0, threshold=105) is None
