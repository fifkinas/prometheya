"""The days of one payment named as they are («Щ-7», P-162 D4).

The same cases as the frontend twin's (`payments.utils.test.ts`, «daysPhrase»):
the journal line and the screen must name one receipt in one sentence.
"""

from datetime import date, timedelta

import pytest

from core.days_phrase import day_runs, days_phrase


def nov(*days: int) -> list[date]:
    return [date(2026, 11, d) for d in days]


def stretch(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


@pytest.mark.parametrize(
    ("dates", "phrase"),
    [
        pytest.param(nov(14), "14.11.2026", id="one day"),
        pytest.param(nov(3, 4, 5, 6, 7), "03.11–07.11.2026", id="a run"),
        pytest.param(
            nov(3, 4, 5, 10, 14, 15), "03.11–05.11, 10.11, 14.11–15.11.2026", id="three runs"
        ),
        pytest.param(
            nov(1, 3, 5, 7, 9, 11, 13, 15),
            "01.11, 03.11, 05.11, 07.11, 09.11, 11.11.2026 … і ще 2 дн. "
            "(усього 8 дн. з 01.11.2026 по 15.11.2026)",
            id="eight runs",
        ),
        pytest.param(
            stretch(date(2026, 12, 30), date(2027, 1, 2)),
            "30.12.2026–02.01.2027",
            id="a run across the new year",
        ),
        pytest.param(
            [date(2026, 12, 28), *stretch(date(2026, 12, 30), date(2027, 1, 2))],
            "28.12.2026, 30.12.2026–02.01.2027",
            id="two years, every date with its year",
        ),
        pytest.param(nov(5, 3, 4, 4), "03.11–05.11.2026", id="unsorted, a duplicate"),
        pytest.param([], "", id="nothing"),
    ],
)
def test_the_days_read_as_their_calendar_runs(dates, phrase):
    assert days_phrase(dates) == phrase


def test_runs_are_by_the_calendar_not_by_working_days():
    # A Friday and the Monday after are two runs: no schedule is consulted.
    assert day_runs(nov(20, 23)) == [(date(2026, 11, 20),) * 2, (date(2026, 11, 23),) * 2]
