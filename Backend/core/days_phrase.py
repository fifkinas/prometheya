"""The days of one payment, named as they are («Щ-7», P-162 D4).

Before this a receipt with gaps was written «{first}–{last}» — five days paid
out of a fortnight read as the whole fortnight settled, and the journal is
what an argument about money is settled with. The phrase lists the calendar
runs instead:

- one day: «14.11.2026»;
- one run: «03.11–07.11.2026»;
- runs with gaps: «03.11–05.11, 10.11, 14.11–15.11.2026» — the year once, at
  the end, when every day is in one year; otherwise every date carries it;
- more than six runs: the first six, then the tail
  «… і ще N дн. (усього n дн. з {first} по {last})».

Runs are by the calendar — consecutive dates — never by the person's working
days: exact, and independent of any schedule. The frontend twin is
`daysPhrase` in `payments.utils.ts`; the two are tested on the same cases.
"""

from collections.abc import Iterable
from datetime import date, timedelta

# More runs than this and the phrase stops listing: a journal line is read,
# not parsed, and the count with the bounds says the rest.
MAX_RUNS = 6


def day_runs(dates: Iterable[date]) -> list[tuple[date, date]]:
    """The dates as calendar runs, oldest first; duplicates count once."""
    runs: list[tuple[date, date]] = []
    for day in sorted(set(dates)):
        if runs and day - runs[-1][1] == timedelta(days=1):
            runs[-1] = (runs[-1][0], day)
        else:
            runs.append((day, day))
    return runs


def _run_text(run: tuple[date, date], with_year: bool) -> str:
    fmt = "%d.%m.%Y" if with_year else "%d.%m"
    start, end = run
    if start == end:
        return f"{start:{fmt}}"
    if not with_year and start.year != end.year:
        # Unreachable through days_phrase (one year means no run crosses it),
        # kept honest for a direct caller.
        return f"{start:%d.%m.%Y}-{end:%d.%m.%Y}"
    return f"{start:{fmt}}-{end:{fmt}}"


def days_phrase(dates: Iterable[date]) -> str:
    """«03.11–05.11, 10.11, 14.11.2026» — the days as runs; "" for none."""
    days = sorted(set(dates))
    if not days:
        return ""
    runs = day_runs(days)
    one_year = days[0].year == days[-1].year
    shown = runs[:MAX_RUNS]
    parts = [_run_text(run, with_year=not one_year) for run in shown]
    text = ", ".join(parts)
    if one_year:
        text = f"{text}.{days[0].year}"
    if len(runs) > MAX_RUNS:
        shown_days = sum((end - start).days + 1 for start, end in shown)
        text = (
            f"{text} … і ще {len(days) - shown_days} дн. "
            f"(усього {len(days)} дн. з {days[0]:%d.%m.%Y} по {days[-1]:%d.%m.%Y})"
        )
    return text
