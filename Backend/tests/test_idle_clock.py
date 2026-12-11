"""The silent table, counted inside the shift and outside the breaks («АВ-2», P-78).

«Р-18» measured the silence as plain minutes from the later of the bind and the
last scan, so a lunch was a line on every foreman's phone. Now every break in
force that day pauses the clock (deducted or not), nothing counts before the
day's `shift_start`, and the quarter-hour pass sends nothing outside the plant's
week (`station_watch.in_watch_hours`: Monday to Saturday, 06:00-18:59).

Every moment here is fixed -- a Monday, a Saturday and a Sunday of November
2026 -- so no outcome depends on when CI runs.
"""

import uuid
from datetime import datetime, time, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

import services.idle_watch as idle_watch
import services.production_service as production
from core.redis_client import redis_client
from core.serials import mint_serial
from core.timeutils import KYIV_TZ
from database.models import BatteryConfig, BatteryUnit, StageEvent, WorkBreak, Workplace
from database.models import WorkplaceBinding as Binding
from services.presence import BreakRule, seconds_in_breaks
from services.production_service import IdleClock, idle_minutes
from services.ws_manager import manager

MONDAY = datetime(2026, 11, 2, tzinfo=KYIV_TZ).date()
SATURDAY = datetime(2026, 11, 7, tzinfo=KYIV_TZ).date()
SUNDAY = datetime(2026, 11, 8, tzinfo=KYIV_TZ).date()

LUNCH = BreakRule(starts=time(12, 0), ends=time(12, 30), name="Обід")
SHIFT = time(8, 0)


def at(day, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=KYIV_TZ)


# --------------------------------------------------------------------------
# The arithmetic
# --------------------------------------------------------------------------


def test_a_lunch_inside_a_45_minute_gap_leaves_15_minutes():
    clock = IdleClock(SHIFT, [LUNCH])

    assert idle_minutes(at(MONDAY, 11, 50), at(MONDAY, 12, 35), clock) == 15


def test_a_silence_that_began_inside_a_break_starts_at_its_end():
    clock = IdleClock(SHIFT, [LUNCH])

    assert idle_minutes(at(MONDAY, 12, 10), at(MONDAY, 12, 50), clock) == 20
    assert idle_minutes(at(MONDAY, 12, 10), at(MONDAY, 12, 25), clock) == 0


def test_nothing_is_counted_before_the_shift_starts():
    clock = IdleClock(SHIFT, [])

    assert idle_minutes(at(MONDAY, 6, 30), at(MONDAY, 7, 55), clock) == 0
    assert idle_minutes(at(MONDAY, 6, 30), at(MONDAY, 8, 20), clock) == 20


def test_a_paid_break_pauses_the_clock_as_a_deducted_one_does():
    tea = BreakRule(starts=time(10, 0), ends=time(10, 15), deducted=False, name="Чай")

    assert idle_minutes(at(MONDAY, 9, 50), at(MONDAY, 10, 30), IdleClock(SHIFT, [tea])) == 25


def test_a_break_out_of_force_that_weekday_pauses_nothing():
    weekdays = BreakRule(starts=time(12, 0), ends=time(12, 30), days_mask=0b11111, name="Обід")
    clock = IdleClock(SHIFT, [weekdays])

    assert idle_minutes(at(MONDAY, 11, 50), at(MONDAY, 12, 35), clock) == 15
    assert idle_minutes(at(SATURDAY, 11, 50), at(SATURDAY, 12, 35), clock) == 45


def test_two_overlapping_breaks_take_their_minutes_once():
    late = BreakRule(starts=time(12, 20), ends=time(12, 40), name="Обід 2")

    assert seconds_in_breaks(at(MONDAY, 11, 50), at(MONDAY, 13, 0), [LUNCH, late]) == 40 * 60
    assert (
        idle_minutes(at(MONDAY, 11, 50), at(MONDAY, 13, 0), IdleClock(SHIFT, [LUNCH, late])) == 30
    )


# --------------------------------------------------------------------------
# The seats and the notice
# --------------------------------------------------------------------------

needs_db = pytest.mark.db


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture
def sent(monkeypatch):
    messages: list[tuple[set[str], str]] = []

    async def record(chat_ids, body):
        messages.append((set(chat_ids), body))

    monkeypatch.setattr(idle_watch, "notify_chats", record)
    return messages


@pytest.fixture
def lunch_clock(monkeypatch):
    """The plant's breaks as this test states them, whatever the database holds."""

    async def clock(db, settings):
        return IdleClock(SHIFT, [LUNCH])

    monkeypatch.setattr(production, "idle_clock", clock)


@pytest_asyncio.fixture
async def threshold(db):
    settings = await production.ensure_settings(db)
    settings.idle_after_minutes = 20
    await db.flush()
    return settings


@pytest_asyncio.fixture(autouse=True)
async def forget_notices():
    """A notice key outlives the database. A rerun on a fresh schema mints the same binding ids
    for the same fixed moments, so a key left by the last run would read as «told already»
    (two builders' second full runs on 11.12.2026 saw `told == 0`)."""
    async for key in redis_client.scan_iter("idle_notice:[0-9]*"):
        await redis_client.delete(key)


@pytest_asyncio.fixture
async def fresh_count():
    key = idle_watch.count_key(MONDAY.isoformat())
    await redis_client.delete(key)
    yield key
    await redis_client.delete(key)


async def seat(db, worker, *, bound_at: datetime) -> Workplace:
    table = Workplace(
        code=f"av2_{uuid.uuid4().hex[:9]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(table)
    await db.flush()
    db.add(Binding(workplace_id=table.id, worker_id=worker.id, bound_at=bound_at))
    await db.flush()
    return table


async def welded(db, worker, table, *, scanned_at: datetime) -> BatteryConfig:
    card = BatteryConfig(name=f"PRO-AV2-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(card)
    await db.flush()
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(serial=mint_serial(int(n)), battery_id=card.id, current_stage="welded")
    db.add(unit)
    await db.flush()
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="welded",
            worker_id=worker.id,
            specialization_code=worker.specialization,
            workplace_id=table.id,
            scanned_at=scanned_at,
            source="station",
        )
    )
    await db.flush()
    return card


async def idle_of(db, worker, moment: datetime) -> production.IdleSeat | None:
    _, seats = await production.idle_seats(db, moment)
    return next((s for s in seats if s.worker.id == worker.id), None)


@needs_db
async def test_a_lunch_inside_the_gap_is_no_line(db, make_worker, threshold, lunch_clock):
    welder = await make_worker("worker", specialization="welder")
    await seat(db, welder, bound_at=at(MONDAY, 11, 50))

    assert await idle_of(db, welder, at(MONDAY, 12, 35)) is None
    found = await idle_of(db, welder, at(MONDAY, 12, 55))
    assert found is not None and found.minutes == 35


@needs_db
async def test_the_clock_reads_the_shift_start_and_every_break_in_the_database(db):
    settings = await production.ensure_settings(db)
    row = WorkBreak(
        name=f"Перерва {uuid.uuid4().hex[:4]}",
        starts=time(15, 0),
        ends=time(15, 10),
        deducted=False,
        valid_from=MONDAY,
    )
    db.add(row)
    await db.flush()

    clock = await production.idle_clock(db, settings)

    assert clock.shift_start == settings.shift_start
    assert (time(15, 0), time(15, 10)) in {(rule.starts, rule.ends) for rule in clock.breaks}


@needs_db
async def test_the_line_names_the_last_scan_and_its_article_and_is_counted(
    db, make_worker, threshold, lunch_clock, sent, fresh_count
):
    await make_worker("sub_admin", tg_chat_id="7820001")
    welder = await make_worker("worker", specialization="welder")
    table = await seat(db, welder, bound_at=at(MONDAY, 8, 0))
    card = await welded(db, welder, table, scanned_at=at(MONDAY, 9, 5))

    told = await idle_watch.notify_idle_workers(db, at(MONDAY, 9, 40))

    assert told >= 1
    [body] = [b for chats, b in sent if "7820001" in chats and welder.full_name in b]
    assert (
        f"{welder.full_name} за столом «{table.label_uk}»: 35 хв без сканувань "
        f"(перерви не рахую). Останній скан: 09:05, {card.name}."
    ) in body
    # Every crossing told is one more on the day's tally the digest reads.
    assert await redis_client.get(fresh_count) == str(told)


@needs_db
@pytest.mark.parametrize(
    "moment",
    [at(SUNDAY, 11, 0), at(MONDAY, 19, 30), at(MONDAY, 5, 45)],
    ids=["sunday", "evening", "before-six"],
)
async def test_outside_the_plants_week_nothing_is_sent(
    db, make_worker, threshold, lunch_clock, sent, moment
):
    await make_worker("sub_admin", tg_chat_id="7820002")
    welder = await make_worker("worker", specialization="welder")
    await seat(db, welder, bound_at=moment - timedelta(hours=10))

    assert await idle_watch.notify_idle_workers(db, moment) == 0
    assert not [b for chats, b in sent if "7820002" in chats]
