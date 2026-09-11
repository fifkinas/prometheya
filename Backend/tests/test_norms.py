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
    UnitTick,
    bonus_kopecks,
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
    with pytest.raises(ValueError, match="assembly"):
        norm_for("assembly", norm=30, norm_weld=40)  # type: ignore[arg-type]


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
