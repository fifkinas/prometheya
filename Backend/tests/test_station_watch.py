"""The station PC that went silent in shift hours («С-2», 27.09.2026).

Once per silence, inside the plant's hours only, and cleared by the PC's next
poll -- a PC switched off at the end of the day is not a fault, and a foreman
who gets the same line every minute mutes the kind.
"""

from datetime import UTC, datetime, timedelta

import pytest

from core.permissions import Permission
from core.timeutils import KYIV_TZ
from database.models import PrintAgent, Printer, Workplace
from services import device_inventory, station_watch
from services import print_agent_service as agents
from services.printer_service import TRANSPORT_AGENT

# Monday 28.09.2026, 10:00 Kyiv.
MONDAY_MORNING = datetime(2026, 9, 28, 10, 0, tzinfo=KYIV_TZ)


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def told(db, monkeypatch):
    """The job's own session is the test's, and what it sends is kept here."""
    sent: list = []

    async def capture(_db, notice):
        sent.append(notice)
        return True

    monkeypatch.setattr(station_watch, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(station_watch, "deliver_now", capture)
    return sent


async def a_silent_pc(db, *, minutes: int, name: str = "station-1") -> PrintAgent:
    agent = PrintAgent(
        label_uk="",
        hostname=name,
        registered_at=MONDAY_MORNING - timedelta(days=3),
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(agents.new_key()),
        enrolled_at=MONDAY_MORNING - timedelta(days=3),
        last_seen_at=MONDAY_MORNING - timedelta(minutes=minutes),
    )
    db.add(agent)
    await db.flush()
    return agent


def test_the_watch_keeps_the_plants_hours_and_days():
    assert station_watch.in_watch_hours(MONDAY_MORNING)
    assert station_watch.in_watch_hours(datetime(2026, 10, 3, 18, 59, tzinfo=KYIV_TZ))  # Sat
    assert not station_watch.in_watch_hours(datetime(2026, 9, 27, 10, 0, tzinfo=KYIV_TZ))  # Sun
    assert not station_watch.in_watch_hours(datetime(2026, 9, 28, 5, 59, tzinfo=KYIV_TZ))
    assert not station_watch.in_watch_hours(datetime(2026, 9, 28, 19, 0, tzinfo=KYIV_TZ))
    # The clock is read in Kyiv whatever zone the caller holds.
    assert station_watch.in_watch_hours(datetime(2026, 9, 28, 4, 0, tzinfo=UTC))


def test_the_numbers_are_the_ones_the_design_named():
    assert station_watch.STATION_OFFLINE_AFTER_SECONDS == 300
    assert station_watch.STATION_WATCH_HOURS == (6, 19)


@pytest.mark.asyncio
async def test_a_pc_silent_for_five_minutes_is_told_once_with_its_table(db, told):
    agent = await a_silent_pc(db, minutes=7)
    card = Printer(
        code="st_watch",
        label_uk="Принтер столу",
        usb_serial="",
        device_fallback="MOCK",
        width_mm=30,
        height_mm=20,
        gap_mm=2,
        darkness=12,
        speed=5,
        transport=TRANSPORT_AGENT,
        agent_id=agent.id,
    )
    db.add(card)
    await db.flush()
    db.add(
        Workplace(code="wt_1", station_kind="assembly", label_uk="Збирання 7", printer_id=card.id)
    )
    await db.flush()

    assert await station_watch.watch_stations(MONDAY_MORNING) == 1
    assert await station_watch.watch_stations(MONDAY_MORNING + timedelta(minutes=1)) == 0

    assert [n.code for n in told] == ["station_offline"]
    assert told[0].audience == Permission.MANAGE_SYSTEM
    assert "station-1" in told[0].text
    assert "Збирання 7" in told[0].text
    assert "09:53" in told[0].text
    assert agent.offline_notified_at == MONDAY_MORNING


@pytest.mark.asyncio
async def test_a_silence_from_an_earlier_day_carries_its_date(db, told):
    # Monday's first minute reports Sunday: a bare «з 10:00» read as this morning.
    await a_silent_pc(db, minutes=24 * 60)

    assert await station_watch.watch_stations(MONDAY_MORNING) == 1

    assert "не на зв'язку з 27.09 о 10:00" in told[0].text


def test_a_day_is_read_in_kyiv_whatever_zone_the_clocks_hold():
    # 23:30 UTC on the 27th is already 02:30 on the 28th in Kyiv: the same day as the notice.
    seen = datetime(2026, 9, 27, 23, 30, tzinfo=UTC)
    assert station_watch.silent_since(seen, MONDAY_MORNING) == "02:30"
    assert station_watch.silent_since(seen, datetime(2026, 9, 29, 6, 0, tzinfo=KYIV_TZ)) == (
        "28.09 о 02:30"
    )


@pytest.mark.asyncio
async def test_four_minutes_is_not_a_silence_yet(db, told):
    await a_silent_pc(db, minutes=4)

    assert await station_watch.watch_stations(MONDAY_MORNING) == 0
    assert told == []


@pytest.mark.asyncio
async def test_nothing_is_said_on_sunday_or_at_night(db, told):
    await a_silent_pc(db, minutes=600)

    assert await station_watch.watch_stations(datetime(2026, 9, 27, 12, 0, tzinfo=KYIV_TZ)) == 0
    assert await station_watch.watch_stations(datetime(2026, 9, 28, 22, 0, tzinfo=KYIV_TZ)) == 0
    assert told == []


@pytest.mark.asyncio
async def test_a_revoked_or_never_enrolled_pc_is_not_watched(db, told):
    revoked = await a_silent_pc(db, minutes=30)
    revoked.revoked_at = MONDAY_MORNING
    revoked.revoked_by_name = "Тест Директор"
    db.add(
        PrintAgent(
            label_uk="",
            registered_at=MONDAY_MORNING - timedelta(days=1),
            registered_by_name="Тест Директор",
        )
    )
    await db.flush()

    assert await station_watch.watch_stations(MONDAY_MORNING) == 0
    assert told == []


@pytest.mark.asyncio
async def test_the_next_poll_ends_the_silence_and_the_one_after_is_new(db, told):
    agent = await a_silent_pc(db, minutes=10)
    assert await station_watch.watch_stations(MONDAY_MORNING) == 1

    await device_inventory.record_poll(
        db,
        agent,
        printer_report={"present": False, "device": ""},
        agent_version="1.1",
        station=None,
        devices=None,
        address="192.168.0.245",
    )
    assert agent.offline_notified_at is None

    agent.last_seen_at = MONDAY_MORNING
    await db.flush()
    assert await station_watch.watch_stations(MONDAY_MORNING + timedelta(minutes=6)) == 1
    assert len(told) == 2
