"""The roster's day line («Р-27» pass 2) — output, the norm's hour, the evening ratio.

The pure half: no database. The ratio is the median of the newest ten working
days' (afternoon median ÷ morning median); until ten such days exist it is
1,15 and `ratio_days` counts the days that did exist. The forecast is None
whenever the clock has nothing to say, and every hour is the Kyiv wall clock.
"""

from datetime import UTC, date, datetime, timedelta

import pytest

from core.tempo import TempoEvent
from core.timeutils import KYIV_TZ
from services import forecast
from services.forecast import DEFAULT_RATIO, RATIO_DAYS


def kyiv(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=KYIV_TZ)


def scans(day: date, start_hour: int, step_minutes: float, count: int, key0: int = 0):
    start = kyiv(day, start_hour)
    return [
        TempoEvent(
            key=key0 + i,
            stage="welded",
            workplace_id=1,
            scanned_at=start + timedelta(minutes=step_minutes * i),
            source="station",
        )
        for i in range(count)
    ]


def working_day(day: date, morning_step: float, evening_step: float, key0: int):
    """Ten packs before 14:00 and ten after, each side at its own pace."""
    return scans(day, 9, morning_step, 10, key0) + scans(day, 15, evening_step, 10, key0 + 100)


def clock(**overrides):
    base = {
        "task": "welding",
        "norm": 160,
        "packs_left": 48,
        "seconds_left": 3 * 3600,
        "finish_at": datetime(2026, 11, 6, 13, 10, tzinfo=UTC).isoformat(),
    }
    return {**base, **overrides}


def test_fewer_than_ten_days_gives_one_fifteen_and_counts_the_days():
    days = [date(2026, 10, d) for d in range(1, 8)]
    events = [e for i, d in enumerate(days) for e in working_day(d, 3, 6, i * 1000)]
    ratios = forecast.ratios_by_family(events, [])
    assert ratios["welded"] == {"ratio": DEFAULT_RATIO, "days": 7}


def test_no_days_at_all_is_one_fifteen_backed_by_nothing():
    assert forecast.evening_ratio([]) == {"ratio": DEFAULT_RATIO, "days": 0}


def test_ten_days_give_the_median_of_the_day_ratios():
    # Day ratios 1.0, 1.1, … 1.9 (newest first is the caller's order); the
    # median of ten is the mean of the middle two.
    values = [1.0 + i / 10 for i in range(RATIO_DAYS)]
    assert forecast.evening_ratio(values) == {"ratio": pytest.approx(1.45), "days": 10}


def test_only_the_newest_ten_days_count():
    newest = [2.0] * RATIO_DAYS
    older = [1.0] * 5
    assert forecast.evening_ratio(newest + older)["ratio"] == pytest.approx(2.0)


def test_a_measured_day_is_its_afternoon_over_its_morning():
    days = [date(2026, 10, d) for d in range(1, 13)]
    events = [e for i, d in enumerate(days) for e in working_day(d, 4, 5, i * 1000)]
    ratio = forecast.ratios_by_family(events, [])["welded"]
    assert ratio["days"] == RATIO_DAYS
    assert ratio["ratio"] == pytest.approx(1.25)


def test_a_day_with_no_afternoon_backs_nothing():
    events = scans(date(2026, 10, 1), 8, 3, 20)
    assert forecast.ratios_by_family(events, []) == {}


def test_no_clock_no_forecast():
    now = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)
    ratio = {"ratio": DEFAULT_RATIO, "days": 0}
    assert forecast.forecast_of(None, now, ratio) is None
    assert forecast.forecast_of(clock(norm=None), now, ratio) is None
    assert forecast.forecast_of(clock(seconds_left=None), now, ratio) is None
    assert forecast.forecast_of(clock(finish_at=None), now, ratio) is None
    assert forecast.forecast_of(clock(packs_left=0), now, ratio) is None


def test_the_hours_are_kyiv_and_only_the_afternoon_is_stretched():
    # 10:10 UTC is 12:10 in Kyiv (EET, +2). Three hours left: 1 h 50 min
    # before 14:00 at the plain tempo, 1 h 10 min after it × 1,15 = 80,5 min.
    now = datetime(2026, 11, 6, 10, 10, tzinfo=UTC)
    out = forecast.forecast_of(clock(), now, {"ratio": DEFAULT_RATIO, "days": 3})
    assert out == {"at_tempo": "15:10", "with_evening": "15:20", "ratio_days": 3}


def test_after_two_the_whole_remainder_is_stretched():
    now = datetime(2026, 11, 6, 13, 0, tzinfo=UTC)  # 15:00 in Kyiv
    finish = forecast.with_evening(now, 3600, 1.5)
    assert finish.astimezone(KYIV_TZ).strftime("%H:%M") == "16:30"


def test_the_main_task_is_the_larger_count():
    norm_day = {
        "tasks": [
            {"task": "welding", "articles": [{"count": 12}, {"count": 3}]},
            {"task": "soldering", "articles": [{"count": 20}]},
        ]
    }
    assert forecast.main_output(norm_day) == {"task": "soldering", "count": 20}


def test_a_tie_keeps_the_line_order_and_nothing_credited_is_none():
    tie = {
        "tasks": [
            {"task": "welding", "articles": [{"count": 5}]},
            {"task": "soldering", "articles": [{"count": 5}]},
        ]
    }
    assert forecast.main_output(tie) == {"task": "welding", "count": 5}
    assert forecast.main_output({"tasks": []}) is None
    assert (
        forecast.main_output({"tasks": [{"task": "welding", "articles": [{"count": 0}]}]}) is None
    )


# --- The route: one answer for the whole roster, keyed by worker id. ---


@pytest.mark.asyncio
async def test_the_day_route_answers_every_roster_id_with_the_mark(
    client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))
    assert shift.status_code == 200, shift.text
    marked = await client.put(
        f"/api/v1/foreman/shift/{shift.json()['shift_id']}/attendance/{worker.id}",
        headers=auth_cookie(foreman),
        json={"is_present": True, "hours": 8, "minutes": 30},
    )
    assert marked.status_code == 200, marked.text

    resp = await client.get("/api/v1/foreman/shift/current/day", headers=auth_cookie(foreman))
    assert resp.status_code == 200, resp.text
    rows = {row["worker_id"]: row for row in resp.json()["workers"]}
    assert worker.id in rows
    row = rows[worker.id]
    # Nothing scanned today: no output, no forecast, and no table.
    assert row["today_output"] is None
    assert row["forecast"] is None
    assert row["table"] is None
    # The foreman marked him, not he himself.
    assert row["mark"]["self"] is False
    assert row["mark"]["at"]


@pytest.mark.asyncio
async def test_the_day_route_is_the_foremans_only(client, make_worker, auth_cookie):
    worker = await make_worker("worker")
    resp = await client.get("/api/v1/foreman/shift/current/day", headers=auth_cookie(worker))
    assert resp.status_code == 403
