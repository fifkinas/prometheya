"""The pilot's instrument («СК-3», 05.10.2026): bursts and beats read off the server.

What these tests hold the code to: a malformed burst is dropped and the beat is
kept; «good» is a shape the plant prints under a healthy wedge's 120 ms; the last ten
are the last ten by the moment; a silence counts the beats that should have
come inside it; the panel reads today in Kyiv, not the last 24 hours; Redis down
costs the measure and never the beat, and the panel says so instead of zeros.
"""

from datetime import UTC, datetime, timedelta

import pytest

from core.redis_client import redis_client
from core.security import create_kiosk_token
from database.models import Workplace
from services import pilot_meter
from services.pilot_meter import Beat, Burst

DEVICES = "/api/v1/admin/devices"
KIOSK_PASSWORD = "планшет-тест"

# Monday 05.10.2026, 12:00 Kyiv; Kyiv midnight is 21:00 UTC the day before.
NOW = datetime(2026, 10, 5, 9, 0, tzinfo=UTC)
NOW_MS = int(NOW.timestamp() * 1000)
MINUTE_MS = 60_000


def burst(**over) -> dict:
    return {"len": 10, "max_gap_ms": 8, "at": NOW_MS - 1000, "shape": "serial", **over}


@pytest.fixture
async def clean_pilot():
    async def wipe():
        async for key in redis_client.scan_iter("pilot:*"):
            await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


# --------------------------------------------------------------------------
# What the page may say
# --------------------------------------------------------------------------


def test_a_malformed_burst_is_dropped_and_a_wrong_clock_is_the_beats_moment():
    cleaned = pilot_meter.clean_bursts(
        [
            burst(),
            burst(len=0),
            burst(len=True),
            burst(max_gap_ms=-1),
            burst(shape="0000000017"),
            "not a burst",
            burst(at=NOW_MS + 60 * MINUTE_MS),
            burst(at=NOW_MS - 25 * 60 * MINUTE_MS),
            burst(at=None),
        ],
        NOW,
    )
    assert cleaned == [
        Burst(NOW_MS - 1000, 10, 8, "serial"),
        Burst(NOW_MS, 10, 8, "serial"),
        Burst(NOW_MS, 10, 8, "serial"),
        Burst(NOW_MS, 10, 8, "serial"),
    ]
    assert pilot_meter.clean_bursts("bursts", NOW) == []


def test_a_beat_keeps_at_most_what_the_page_queues():
    assert len(pilot_meter.clean_bursts([burst()] * 70, NOW)) == pilot_meter.BURSTS_PER_BEAT


# --------------------------------------------------------------------------
# The summaries
# --------------------------------------------------------------------------


def test_the_last_ten_are_the_last_ten_by_the_moment():
    rows = [Burst(i, 10, 200 if i < 2 else 10, "serial") for i in reversed(range(12))]
    assert pilot_meter.summarise_bursts(rows) == {
        "count": 12,
        "good": 10,
        "recent": 10,
        "recent_good": 10,
        "slowest_gap_ms": 200,
        "not_whole": 0,
    }


def test_good_is_a_printed_shape_under_the_hooks_pause():
    assert Burst(0, 10, 119, "serial").good
    assert not Burst(0, 10, 120, "serial").good, "120 ms is where the hook calls a scanner slow"
    assert not Burst(0, 5, 3, "other").good
    summary = pilot_meter.summarise_bursts(
        [Burst(1, 25, 4, "badge"), Burst(2, 5, 3, "other"), Burst(3, 27, 9, "table")]
    )
    assert (summary["good"], summary["not_whole"]) == (2, 1)


def test_a_day_without_a_scan_says_so():
    assert pilot_meter.summarise_bursts([]) == {
        "count": 0,
        "good": 0,
        "recent": 0,
        "recent_good": 0,
        "slowest_gap_ms": None,
        "not_whole": 0,
    }
    assert pilot_meter.summarise_beats([]) is None


@pytest.mark.parametrize(
    ("gap_ms", "missed"),
    [(0, 0), (60_000, 0), (89_000, 0), (90_000, 1), (120_000, 1), (180_000, 2)],
)
def test_a_silence_counts_the_beats_that_should_have_come(gap_ms, missed):
    assert pilot_meter.missed_in(gap_ms) == missed


def test_the_charge_runs_from_the_first_report_to_the_last():
    beats = [
        Beat(0, None, None),
        Beat(MINUTE_MS, 100, True),
        Beat(3 * MINUTE_MS, 90, True),
        Beat(4 * MINUTE_MS, 87, False),
    ]
    summary = pilot_meter.summarise_beats(beats)
    assert summary is not None
    assert (summary["received"], summary["missed"]) == (4, 1)
    assert (summary["first_battery"], summary["last_battery"], summary["min_battery"]) == (
        100,
        87,
        87,
    )
    assert summary["first_battery_at"] == datetime.fromtimestamp(60, tz=UTC).isoformat()


# --------------------------------------------------------------------------
# Redis
# --------------------------------------------------------------------------


@pytest.mark.db
async def test_the_panel_reads_today_in_kyiv_not_the_last_day(clean_pilot):
    tablet = 990_001
    yesterday = NOW - timedelta(hours=13)  # 23:00 Kyiv on 04.10
    await pilot_meter.record(
        tablet,
        battery=100,
        plugged=True,
        bursts=[Burst(int(yesterday.timestamp() * 1000), 10, 300, "serial")],
        now=yesterday,
    )
    morning = NOW - timedelta(hours=2)
    await pilot_meter.record(
        tablet,
        battery=96,
        plugged=True,
        bursts=[Burst(int(morning.timestamp() * 1000), 10, 7, "serial")],
        now=morning,
    )
    await pilot_meter.record(tablet, battery=91, plugged=True, bursts=[], now=NOW)

    pilot = (await pilot_meter.read([tablet], NOW))[tablet]
    assert pilot["available"] is True
    assert pilot["bursts"]["count"] == 1, "a burst before Kyiv midnight is yesterday's"
    assert pilot["bursts"]["slowest_gap_ms"] == 7
    beats = pilot["beats"]
    assert (beats["received"], beats["missed"]) == (2, 119)
    assert (beats["first_battery"], beats["last_battery"]) == (96, 91)
    assert await redis_client.ttl(f"pilot:beats:{tablet}") > 0


@pytest.mark.db
async def test_a_day_old_beat_is_trimmed_by_the_next_one(clean_pilot):
    tablet = 990_002
    await pilot_meter.record(
        tablet, battery=50, plugged=None, bursts=[], now=NOW - timedelta(hours=25)
    )
    await pilot_meter.record(tablet, battery=60, plugged=None, bursts=[], now=NOW)
    assert await redis_client.zcard(f"pilot:beats:{tablet}") == 1


@pytest.mark.db
async def test_a_forgotten_tablet_leaves_no_measure(clean_pilot):
    tablet = 990_003
    await pilot_meter.record(
        tablet, battery=70, plugged=True, bursts=[Burst(NOW_MS, 10, 5, "serial")], now=NOW
    )
    await pilot_meter.forget(tablet)
    assert await redis_client.exists(f"pilot:beats:{tablet}", f"pilot:bursts:{tablet}") == 0


async def test_redis_down_costs_the_measure_never_the_beat(monkeypatch):
    def broken(*_args, **_kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(pilot_meter.redis_client, "pipeline", broken)
    await pilot_meter.record(1, battery=50, plugged=True, bursts=[], now=NOW)
    assert await pilot_meter.read([1, 2], NOW) == {
        1: {"available": False},
        2: {"available": False},
    }


# --------------------------------------------------------------------------
# Through the routes
# --------------------------------------------------------------------------


@pytest.mark.db
async def test_a_beat_carries_its_bursts_to_the_devices_page(
    db, client, make_worker, auth_cookie, monkeypatch, clean_pilot
):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    async for key in redis_client.scan_iter("rl:tablet_*"):
        await redis_client.delete(key)
    boss = await make_worker(role="super_admin", tg_chat_id="3420106")
    db.add(Workplace(code="tb_1", station_kind="assembly", label_uk="Збирання 1"))
    await db.flush()

    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    resp = await client.post(
        "/api/v1/production/station/tb_1/tablet",
        json={
            "device_id": "a1b2c3d4e5f60718",
            "model": "SM-X230",
            "app": "Fully 1.56",
            "battery": 80,
            "plugged": True,
            "bursts": [
                {"len": 10, "max_gap_ms": 9, "at": now_ms - 3000, "shape": "serial"},
                {"len": 25, "max_gap_ms": 11, "at": now_ms - 2000, "shape": "badge"},
                {"len": 10, "max_gap_ms": 150, "at": now_ms - 1000, "shape": "serial"},
                {"bogus": 1},
            ],
        },
        headers={"Cookie": f"kiosk_token={create_kiosk_token()}"},
    )
    assert resp.status_code == 200, resp.text

    page = (await client.get(DEVICES, headers=auth_cookie(boss))).json()["data"]
    pilot = page["tablets"][0]["pilot"]
    assert pilot["available"] is True
    assert pilot["bursts"] == {
        "count": 3,
        "good": 2,
        "recent": 3,
        "recent_good": 2,
        "slowest_gap_ms": 150,
        "not_whole": 0,
    }
    assert (pilot["beats"]["received"], pilot["beats"]["missed"]) == (1, 0)
    assert pilot["beats"]["first_battery"] == 80
