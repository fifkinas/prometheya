"""Every device's contact by day and every silence («ЗС-1a», P-250).

The question behind it is the owner's: can the tables hang on Wi-Fi, or does a
zone need a cable. What would make the answer wrong without each rule: a living
tablet hiding the dead PC beside it; a table that never beat counted as one
«без обривів»; one outage written twice; a silence charged to the bench a tablet
was carried to; every planned night read as a loss; and, worst, a beat refused
because its contact record failed.
"""

import asyncio
import inspect
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import delete, event, func, select, text, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError

import main
from core.redis_client import redis_client
from core.security import create_kiosk_token
from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.config import AsyncSessionLocal, engine
from database.models import (
    BackendStart,
    StationContactDay,
    StationContactLoss,
    StationTablet,
    TabletScreenSettings,
    Workplace,
)
from services import changes as changes_service
from services import contact_losses, tablet_screen
from services import station_tablets as tablets

pytestmark = pytest.mark.db

KIOSK_PASSWORD = "зв'язок-тест"
STATION = "/api/v1/production/station"
TABLET = "a1b2c3d4e5f60718"
PC = "0a1b2c3d4e5f6a7b"
OTHER_PC = "f7e6d5c4b3a29180"

FRIDAY = date(2026, 12, 18)
SATURDAY = date(2026, 12, 19)
MONDAY = date(2026, 12, 21)


def at(clock: str, day: date = FRIDAY) -> datetime:
    return datetime.combine(day, time.fromisoformat(clock), tzinfo=KYIV_TZ)


def station(bound: str | None = None) -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token(table=bound)}"}


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
async def nothing_is_carried_between_tests():
    async def wipe():
        tablets.reset()
        contact_losses._ceiling_said = None
        contact_losses._owed.clear()
        contact_losses._writing.clear()
        for pattern in ("pc:*", "rl:tablet_*", "rl:pc_beat*"):
            async for key in redis_client.scan_iter(pattern):
                await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


@pytest.fixture
async def a_real_device():
    """An id for a test that commits, and nothing of it left behind."""
    device = f"real-{uuid.uuid4().hex[:12]}"
    yield device
    async with AsyncSessionLocal() as session:
        for model in (StationContactDay, StationContactLoss):
            await session.execute(delete(model).where(model.device_id == device))
        await session.commit()


@asynccontextmanager
async def the_table_is_held(monkeypatch):
    """A real lock on the days, against a limit of a third of a second."""
    async with engine.connect() as holder:
        await holder.execute(text("LOCK TABLE station_contact_days IN ACCESS EXCLUSIVE MODE"))
        with monkeypatch.context() as patch:
            patch.setattr(contact_losses, "WRITE_SECONDS_MAX", 0.3)
            async with asyncio.timeout(20):
                yield
        await holder.rollback()


async def a_table(db, code: str, *, active: bool = True) -> Workplace:
    table = Workplace(code=code, station_kind="assembly", label_uk=code, is_active=active)
    db.add(table)
    await db.flush()
    return table


async def tablet_beat(client, code: str, **fields):
    body = {
        "device_id": TABLET,
        "model": "SM-X230",
        "app": "Fully 1.56",
        "battery": 80,
        "plugged": True,
        **fields,
    }
    answer = await client.post(f"{STATION}/{code}/tablet", json=body, headers=station())
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


async def home_beat(client, bound: str | None = None):
    body = {"device_id": TABLET, "model": "SM-X230", "app": "", "battery": 40, "plugged": False}
    answer = await client.post(f"{STATION}/tablet-beat", json=body, headers=station(bound))
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


async def pc_beat(client, code: str, device: str = PC):
    answer = await client.post(
        f"{STATION}/{code}/pc-beat", json={"device_id": device}, headers=station()
    )
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


async def gone_quiet(db, device: str, **ago) -> None:
    """The device's last beat was this long ago, on whatever day that is."""
    back = timedelta(**ago)
    row = (
        await db.execute(select(StationContactDay).where(StationContactDay.device_id == device))
    ).scalar_one()
    moment = row.last_beat_at - back
    await db.execute(
        update(StationContactDay)
        .where(StationContactDay.device_id == device)
        .values(first_beat_at=moment, last_beat_at=moment, day=moment.astimezone(KYIV_TZ).date())
    )
    await db.execute(
        update(StationTablet).where(StationTablet.device_id == device).values(last_seen_at=moment)
    )
    await db.flush()


async def days_of(db, device: str) -> list[StationContactDay]:
    return list(
        (
            await db.execute(
                select(StationContactDay)
                .where(StationContactDay.device_id == device)
                .order_by(StationContactDay.first_beat_at)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )


async def losses_of(db, device: str) -> list[StationContactLoss]:
    return list(
        (
            await db.execute(
                select(StationContactLoss)
                .where(StationContactLoss.device_id == device)
                .order_by(StationContactLoss.started_at)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )


def a_beat(device: str, code: str, moment: datetime, **fields) -> contact_losses.Beat:
    """One beat as a service hands it out, at a moment of the test's choosing."""
    said = {k: fields.pop(k) for k in ("battery", "plugged", "screen_on") if k in fields}
    return contact_losses.Beat(
        device_id=device,
        kind=fields.pop("kind", contact_losses.TABLET),
        at=moment,
        workplace_id=fields.pop("workplace_id", None),
        workplace_code=code,
        now=contact_losses.Said(**said),
        **fields,
    )


async def beaten(db, device: str, code: str, moment: datetime, **fields) -> None:
    await contact_losses.record(db, a_beat(device, code, moment, **fields))


# --------------------------------------------------------------------------
# The day row
# --------------------------------------------------------------------------


async def test_every_beat_of_a_seated_device_is_counted_in_its_day(client, db):
    table = await a_table(db, "cl_1")
    for _ in range(3):
        await tablet_beat(client, "cl_1")
    await pc_beat(client, "cl_1")

    (tablet,) = await days_of(db, TABLET)
    assert (tablet.beats, tablet.device_kind, tablet.workplace_code) == (3, "tablet", "cl_1")
    assert (tablet.workplace_id, tablet.day) == (table.id, today_kyiv())
    assert tablet.first_beat_at < tablet.last_beat_at
    # A tablet has a row of its own on «Пристрої»; what no beat carries yet stays
    # at its default, and nobody guesses it.
    assert tablet.last_addr is None
    assert (tablet.boot_id, tablet.boots, tablet.reports_losses) == (None, 0, False)
    assert (tablet.records_dropped, tablet.rssi_min, tablet.rssi_sum, tablet.rssi_n) == (
        0,
        None,
        None,
        None,
    )
    (pc,) = await days_of(db, PC)
    assert (pc.beats, pc.device_kind, pc.workplace_code) == (1, "pc", "cl_1")
    # The one tie between a silent page and its PC on «Пристрої».
    assert pc.last_addr
    assert await losses_of(db, TABLET) == await losses_of(db, PC) == []


async def test_the_day_is_the_kyiv_day_of_the_beat(db):
    # 22:30 UTC on the 17th is 00:30 of the 18th in the hall.
    await beaten(db, TABLET, "cl_1", datetime(2026, 12, 17, 22, 30, tzinfo=UTC))
    (row,) = await days_of(db, TABLET)
    assert row.day == date(2026, 12, 18)


async def test_a_moved_tablet_has_two_rows_that_day(client, db):
    await a_table(db, "cl_1")
    await a_table(db, "cl_2")
    await tablet_beat(client, "cl_1")
    await tablet_beat(client, "cl_2")
    await tablet_beat(client, "cl_2")
    assert [(r.workplace_code, r.beats) for r in await days_of(db, TABLET)] == [
        ("cl_1", 1),
        ("cl_2", 2),
    ]
    assert await losses_of(db, TABLET) == []


async def test_the_stored_code_is_kept_and_not_the_path(client, db):
    await a_table(db, "cl_1")
    await pc_beat(client, "CL_1")
    assert [row.workplace_code for row in await days_of(db, PC)] == ["cl_1"]


async def test_two_beats_that_commit_in_the_wrong_order_move_nothing_back(db):
    await beaten(db, PC, "cl_1", at("10:01"), kind="pc")
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc")
    (row,) = await days_of(db, PC)
    assert (row.first_beat_at, row.last_beat_at, row.beats) == (at("10:00"), at("10:01"), 2)
    assert await losses_of(db, PC) == []


async def test_the_row_names_the_address_of_its_last_beat(db):
    for clock, address in (("10:00", "10.0.0.5"), ("10:01", "10.0.0.6")):
        await beaten(db, PC, "cl_1", at(clock), kind="pc", address=address)
    assert [row.last_addr for row in await days_of(db, PC)] == ["10.0.0.6"]


# --------------------------------------------------------------------------
# A PC page that shows no table
# --------------------------------------------------------------------------


async def unseated_beat(client, device: str = PC) -> None:
    answer = await client.post(f"{STATION}/pc-beat", json={"device_id": device})
    assert answer.status_code == 200, answer.text


async def test_the_page_of_no_table_leaves_no_row(client, db):
    """It holds no cookie, so its device id proves nothing."""
    await unseated_beat(client)
    assert await days_of(db, PC) == []


async def test_a_pc_that_lost_its_table_today_is_still_heard(client, db):
    await a_table(db, "cl_1")
    await pc_beat(client, "cl_1")
    (row,) = await days_of(db, PC)
    heard, row.last_beat_at = row.last_beat_at, row.first_beat_at
    await db.flush()
    await unseated_beat(client)
    (row,) = await days_of(db, PC)
    assert row.last_beat_at > heard
    # Heard, and nothing else: no beat at the table, no other table.
    assert (row.beats, row.workplace_code) == (1, "cl_1")
    assert await losses_of(db, PC) == []


@pytest.mark.parametrize(
    ("address", "day", "moved"),
    [
        ("10.0.0.5", FRIDAY, True),
        ("10.0.0.6", FRIDAY, False),
        (None, FRIDAY, False),
        ("10.0.0.5", SATURDAY, False),
    ],
)
async def test_an_unseated_beat_moves_only_todays_row_of_its_address(db, address, day, moved):
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc", address="10.0.0.5")
    await contact_losses.heard_unseated(db, PC, address, at("10:09", day))
    (row,) = await days_of(db, PC)
    assert row.last_beat_at == (at("10:09") if moved else at("10:00"))


async def test_an_unseated_beat_is_answered_when_its_record_fails(client, db, monkeypatch, caplog):
    def broken(*_):
        raise RuntimeError("no such luck")

    monkeypatch.setattr(contact_losses, "update", broken)
    await unseated_beat(client)
    assert "An unseated beat of" in caplog.text


async def test_an_unseated_beat_is_kept_when_its_request_is_over(a_real_device):
    async with AsyncSessionLocal() as session:
        await beaten(session, a_real_device, "real", at("10:00"), kind="pc", address="10.0.0.5")
        await contact_losses.heard_unseated(session, a_real_device, "10.0.0.5", at("10:01"))
    async with AsyncSessionLocal() as session:
        assert [row.last_beat_at for row in await days_of(session, a_real_device)] == [at("10:01")]


async def test_a_held_unseated_beat_is_given_up(monkeypatch, caplog, a_real_device):
    async with AsyncSessionLocal() as session, the_table_is_held(monkeypatch):
        await contact_losses.heard_unseated(session, a_real_device, None)
    assert "was not kept: TimeoutError" in caplog.text


# --------------------------------------------------------------------------
# The ceiling of PC ids
# --------------------------------------------------------------------------


async def test_a_page_that_mints_ids_cannot_fill_the_table(client, db, monkeypatch, caplog):
    assert (contact_losses.PC_IDS_MAX, contact_losses.PC_IDS_DAYS) == (300, 30)
    monkeypatch.setattr(contact_losses, "PC_IDS_MAX", 2)
    await a_table(db, "cl_1")
    await pc_beat(client, "cl_1", PC)
    await pc_beat(client, "cl_1", OTHER_PC)
    # Answered as ever, twice, and said once.
    for fresh in ("minted0000000001", "minted0000000002"):
        assert (await pc_beat(client, "cl_1", fresh))["command"] is None
        assert await days_of(db, fresh) == []
    assert caplog.text.count("a new one is answered and not recorded") == 1
    # Those that are known go on, and a tablet has a ceiling of its own.
    await pc_beat(client, "cl_1", PC)
    await tablet_beat(client, "cl_1")
    assert [row.beats for row in await days_of(db, PC)] == [2]
    assert len(await days_of(db, TABLET)) == 1


async def test_the_ceiling_counts_pcs_and_not_their_days(db, monkeypatch):
    monkeypatch.setattr(contact_losses, "PC_IDS_MAX", 2)
    await beaten(db, TABLET, "cl_1", at("10:00"))
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc")
    await beaten(db, PC, "cl_1", at("10:00", SATURDAY), kind="pc")
    await beaten(db, OTHER_PC, "cl_1", at("10:01", SATURDAY), kind="pc")
    assert len(await days_of(db, OTHER_PC)) == 1


async def test_an_id_unseen_for_a_month_is_a_new_one(db, monkeypatch):
    monkeypatch.setattr(contact_losses, "PC_IDS_MAX", 1)
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc")
    await beaten(db, OTHER_PC, "cl_1", at("10:00", FRIDAY + timedelta(days=29)), kind="pc")
    assert await days_of(db, OTHER_PC) == []
    late = at("10:00", FRIDAY + timedelta(days=30))
    await beaten(db, OTHER_PC, "cl_1", late, kind="pc")
    await beaten(db, PC, "cl_1", late, kind="pc")
    assert len(await days_of(db, OTHER_PC)) == 1
    assert (len(await days_of(db, PC)), await losses_of(db, PC)) == (1, [])


async def test_a_quiet_beat_costs_one_read_and_one_upsert(db):
    await beaten(db, TABLET, "cl_1", at("10:00"))
    said: list[str] = []

    def listen(conn, cursor, statement, parameters, context, executemany):
        if not statement.upper().startswith(("SAVEPOINT", "RELEASE", "ROLLBACK")):
            said.append(statement.split()[0].upper())

    event.listen(engine.sync_engine, "before_cursor_execute", listen)
    try:
        await beaten(db, TABLET, "cl_1", at("10:01"))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", listen)
    assert said == ["SELECT", "INSERT"]


# --------------------------------------------------------------------------
# The silence
# --------------------------------------------------------------------------


async def test_the_tablets_silence_is_seen_while_the_pc_of_its_table_beats(client, db):
    table = await a_table(db, "cl_1")
    await tablet_beat(client, "cl_1", battery=64, plugged=False, screen_on=True)
    await pc_beat(client, "cl_1")
    await gone_quiet(db, TABLET, minutes=10)
    await pc_beat(client, "cl_1")
    await tablet_beat(client, "cl_1", battery=61, plugged=True)

    (loss,) = await losses_of(db, TABLET)
    assert 600 <= (loss.ended_at - loss.started_at).total_seconds() < 660
    assert (loss.source, loss.client_id) == ("server", None)
    assert (loss.workplace_code, loss.workplace_id, loss.device_kind) == (
        "cl_1",
        table.id,
        "tablet",
    )
    assert (loss.battery_before, loss.plugged_before) == (64, False)
    assert (loss.battery_after, loss.plugged_after) == (61, True)
    # The page said nothing of its screen this time, and nothing is made up for it.
    assert (loss.screen_before, loss.screen_after) == (True, None)
    assert await losses_of(db, PC) == []


async def test_the_pcs_silence_is_seen_while_the_tablet_of_its_table_beats(client, db):
    await a_table(db, "cl_1")
    await pc_beat(client, "cl_1")
    await tablet_beat(client, "cl_1")
    await gone_quiet(db, PC, hours=3)
    await tablet_beat(client, "cl_1")
    await pc_beat(client, "cl_1")

    (loss,) = await losses_of(db, PC)
    assert (loss.device_kind, loss.workplace_code, loss.cause) == ("pc", "cl_1", "unknown")
    # A PC says nothing of a battery, and nothing is made up for it.
    assert (loss.battery_before, loss.battery_after) == (None, None)
    assert (loss.plugged_before, loss.plugged_after) == (None, None)
    assert await losses_of(db, TABLET) == []


async def test_two_pcs_at_one_table_are_two_devices(client, db):
    await a_table(db, "cl_1")
    await pc_beat(client, "cl_1", PC)
    await pc_beat(client, "cl_1", OTHER_PC)
    await gone_quiet(db, OTHER_PC, minutes=5)
    await pc_beat(client, "cl_1", PC)
    await pc_beat(client, "cl_1", OTHER_PC)
    assert await losses_of(db, PC) == []
    assert len(await losses_of(db, OTHER_PC)) == 1


async def test_a_tablet_back_after_days_is_one_silence_of_that_length(client, db):
    await a_table(db, "cl_1")
    await tablet_beat(client, "cl_1")
    await gone_quiet(db, TABLET, days=5, hours=2)
    await tablet_beat(client, "cl_1")
    await tablet_beat(client, "cl_1")
    (loss,) = await losses_of(db, TABLET)
    assert (
        timedelta(days=5, hours=2) <= loss.ended_at - loss.started_at < timedelta(days=5, hours=3)
    )
    assert len(await days_of(db, TABLET)) == 2


@pytest.mark.parametrize(("seconds", "rows"), [(60, 0), (150, 0), (151, 1)])
async def test_a_silence_is_longer_than_a_hundred_and_fifty_seconds(db, seconds, rows):
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc")
    await beaten(db, PC, "cl_1", at("10:00") + timedelta(seconds=seconds), kind="pc")
    assert len(await losses_of(db, PC)) == rows


async def test_a_restart_that_comes_back_through_the_bare_page_is_judged(client, db):
    """A rebooted tablet starts on `/station`; the table is the one its cookie names."""
    await a_table(db, "cl_1")
    await tablet_beat(client, "cl_1")
    await gone_quiet(db, TABLET, minutes=4)
    await home_beat(client, bound="cl_1")
    (loss,) = await losses_of(db, TABLET)
    assert loss.workplace_code == "cl_1"
    # A set: just after midnight the silence began on another day's row.
    assert {row.workplace_code for row in await days_of(db, TABLET)} == {"cl_1"}


async def test_an_unbound_tablet_has_a_day_and_never_a_loss(client, db):
    await a_table(db, "cl_1")
    await home_beat(client)
    await gone_quiet(db, TABLET, minutes=30)
    await home_beat(client)
    assert {r.workplace_code for r in await days_of(db, TABLET)} == {""}
    assert await losses_of(db, TABLET) == []
    # Nor when it gets its table: the silence began at none.
    half_an_hour = timedelta(minutes=30)
    for row in await days_of(db, TABLET):
        row.first_beat_at -= half_an_hour
        row.last_beat_at -= half_an_hour
    await db.execute(
        update(StationTablet).values(last_seen_at=StationTablet.last_seen_at - half_an_hour)
    )
    await db.flush()
    await tablet_beat(client, "cl_1")
    assert await losses_of(db, TABLET) == []


async def test_a_silence_belongs_to_the_table_where_it_began(client, db):
    began = await a_table(db, "cl_1")
    await a_table(db, "cl_2")
    await tablet_beat(client, "cl_1")
    await gone_quiet(db, TABLET, minutes=30)
    await tablet_beat(client, "cl_2")
    (loss,) = await losses_of(db, TABLET)
    assert (loss.workplace_code, loss.workplace_id) == ("cl_1", began.id)


@pytest.mark.parametrize(("first", "second"), [("cl_1", "cl_2"), ("cl_2", "cl_1")])
async def test_a_tablet_carried_there_and_back_fell_silent_where_it_beat_last(db, first, second):
    """Its two rows of the day are told apart by their last beats, not by their codes."""
    for clock, code in (("10:00", first), ("10:01", second), ("10:02", first), ("10:30", first)):
        await beaten(db, TABLET, code, at(clock))
    silences = [(row.workplace_code, row.started_at) for row in await losses_of(db, TABLET)]
    assert silences == [(first, at("10:02"))]


@pytest.mark.parametrize("ahead", [timedelta(days=1), timedelta(days=365)])
async def test_a_clock_ahead_for_one_beat_hides_no_silence_after_it(db, ahead):
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc")
    await beaten(db, PC, "cl_1", at("10:01") + ahead, kind="pc")
    await beaten(db, PC, "cl_1", at("10:02"), kind="pc")
    await beaten(db, PC, "cl_1", at("10:30"), kind="pc")
    silences = [(loss.started_at, loss.ended_at) for loss in await losses_of(db, PC)]
    assert (at("10:02"), at("10:30")) in silences


async def test_a_beat_written_late_is_not_judged_by_yesterday(db):
    """Today's row already names a later moment; it is still the previous one."""
    await beaten(db, PC, "cl_1", at("23:59"), kind="pc")
    for clock in ("00:01", "00:03", "00:05", "00:04"):
        await beaten(db, PC, "cl_1", at(clock, SATURDAY), kind="pc")
    assert await losses_of(db, PC) == []


async def test_forgetting_a_tablet_keeps_its_days_and_its_losses(client, db, make_worker):
    await a_table(db, "cl_1")
    await tablet_beat(client, "cl_1")
    await gone_quiet(db, TABLET, minutes=30)
    await tablet_beat(client, "cl_1")
    row = (
        await db.execute(select(StationTablet).where(StationTablet.device_id == TABLET))
    ).scalar_one()
    # «Забути» takes only a tablet that is silent.
    row.last_seen_at = now_kyiv() - timedelta(hours=1)
    await db.flush()
    await tablets.forget_tablet(db, row.id, await make_worker("super_admin"))
    assert (await db.execute(select(func.count(StationTablet.id)))).scalar_one() == 0
    assert len(await losses_of(db, TABLET)) == 1
    assert len(await days_of(db, TABLET)) >= 1


async def test_a_deleted_table_leaves_its_code_on_the_rows(db):
    table = await a_table(db, "cl_1")
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc", workplace_id=table.id)
    await beaten(db, PC, "cl_1", at("10:30"), kind="pc", workplace_id=table.id)
    await db.execute(delete(Workplace).where(Workplace.id == table.id))
    (loss,) = await losses_of(db, PC)
    (row,) = await days_of(db, PC)
    assert (loss.workplace_id, loss.workplace_code) == (None, "cl_1")
    assert (row.workplace_id, row.workplace_code) == (None, "cl_1")


async def test_two_beats_at_once_write_one_silence(a_real_device):
    """Two real transactions: both read the same previous beat, both judge the silence."""
    start = now_kyiv() - timedelta(minutes=30)
    both_have_read = asyncio.Barrier(2)

    class Meeting:
        """The session, held after its first statement until the other beat has read too."""

        def __init__(self, session):
            self._session = session
            self._read = False

        async def execute(self, *args, **kwargs):
            result = await self._session.execute(*args, **kwargs)
            if not self._read:
                self._read = True
                await both_have_read.wait()
            return result

    async def one(moment: datetime, session) -> None:
        await contact_losses._record(session, a_beat(a_real_device, "real", moment, kind="pc"))

    async def beat(moment: datetime) -> None:
        async with AsyncSessionLocal() as session:
            await one(moment, Meeting(session))
            await session.commit()

    async with AsyncSessionLocal() as session:
        await one(start, session)
        await session.commit()
    back = start + timedelta(minutes=20)
    async with asyncio.timeout(20):
        await asyncio.gather(beat(back), beat(back + timedelta(milliseconds=40)))
    async with AsyncSessionLocal() as session:
        losses = await losses_of(session, a_real_device)
        beats = sum(row.beats for row in await days_of(session, a_real_device))
    assert [loss.started_at for loss in losses] == [start]
    assert beats == 3


@pytest.fixture
def the_database_has_no_time(monkeypatch):
    """`record` runs out of time while the switch is on."""
    real, state = contact_losses._record, {"away": False, "says": TimeoutError()}

    async def slow(db, beat):
        if state["away"]:
            raise state["says"]
        await real(db, beat)

    monkeypatch.setattr(contact_losses, "_record", slow)
    return state


@pytest.mark.parametrize("kind", ["tablet", "pc"])
async def test_beats_not_recorded_in_time_are_not_a_silence(db, the_database_has_no_time, kind):
    await beaten(db, PC, "cl_1", at("10:00"), kind=kind)
    the_database_has_no_time["away"] = True
    for clock in ("10:01", "10:02", "10:03"):
        await beaten(db, PC, "cl_1", at(clock), kind=kind)
    the_database_has_no_time["away"] = False
    await beaten(db, PC, "cl_1", at("10:04"), kind=kind)
    assert await losses_of(db, PC) == []
    assert [row.beats for row in await days_of(db, PC)] == [5]
    assert contact_losses._owed == {}


@pytest.mark.parametrize("kind", [OperationalError, InterfaceError])
async def test_a_beat_the_database_was_away_for_is_owed(db, the_database_has_no_time, kind):
    """A lock timeout or a lost connection says nothing against the beat itself."""
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc")
    the_database_has_no_time.update(away=True, says=kind("INSERT", {}, Exception("away")))
    await beaten(db, PC, "cl_1", at("10:02"), kind="pc")
    the_database_has_no_time["away"] = False
    await beaten(db, PC, "cl_1", at("10:04"), kind="pc")
    assert [row.beats for row in await days_of(db, PC)] == [3]
    assert await losses_of(db, PC) == []


async def test_two_windows_of_a_pc_that_owes_beats_write_no_silence(
    the_database_has_no_time, a_real_device
):
    """Two real requests: the second must not judge its beat before the owed ones are down."""
    async with AsyncSessionLocal() as one, AsyncSessionLocal() as other:
        await beaten(one, a_real_device, "real", at("10:00"), kind="pc")
        the_database_has_no_time["away"] = True
        for clock in ("10:02", "10:04"):
            await beaten(one, a_real_device, "real", at(clock), kind="pc")
        the_database_has_no_time["away"] = False
        await asyncio.gather(
            beaten(one, a_real_device, "real", at("10:06"), kind="pc"),
            beaten(other, a_real_device, "real", at("10:06:01"), kind="pc"),
        )
        assert await losses_of(one, a_real_device) == []
        assert [row.beats for row in await days_of(one, a_real_device)] == [5]


async def test_a_refused_beat_takes_no_good_one_with_it(db, the_database_has_no_time):
    await beaten(db, TABLET, "cl_1", at("10:00"))
    the_database_has_no_time["away"] = True
    await beaten(db, TABLET, "cl_1", at("11:00"), battery=900)
    await beaten(db, TABLET, "cl_1", at("11:01"), battery=41)
    the_database_has_no_time["away"] = False
    await beaten(db, TABLET, "cl_1", at("11:02"), battery=42)
    (loss,) = await losses_of(db, TABLET)
    assert (loss.started_at, loss.ended_at, loss.battery_after) == (at("10:00"), at("11:01"), 41)
    assert [row.beats for row in await days_of(db, TABLET)] == [3]


async def test_a_request_cut_off_loses_no_beat(db, monkeypatch, the_database_has_no_time):
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc")
    the_database_has_no_time["away"] = True
    await beaten(db, PC, "cl_1", at("10:02"), kind="pc")
    the_database_has_no_time["away"] = False
    asked = asyncio.Event()

    async def never(*_):
        asked.set()
        await asyncio.Event().wait()

    with monkeypatch.context() as patch:
        patch.setattr(contact_losses, "_record", never)
        request = asyncio.create_task(beaten(db, PC, "cl_1", at("10:04"), kind="pc"))
        async with asyncio.timeout(20):
            await asked.wait()
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
    await beaten(db, PC, "cl_1", at("10:06"), kind="pc")
    assert [row.beats for row in await days_of(db, PC)] == [4]
    assert await losses_of(db, PC) == []


async def test_the_silence_an_unrecorded_beat_ended_is_still_written(db, the_database_has_no_time):
    await beaten(db, TABLET, "cl_1", at("10:00"))
    the_database_has_no_time["away"] = True
    await beaten(db, TABLET, "cl_2", at("10:20"), battery=40)
    the_database_has_no_time["away"] = False
    await beaten(db, TABLET, "cl_2", at("10:21"), battery=41)
    (loss,) = await losses_of(db, TABLET)
    assert (loss.started_at, loss.ended_at) == (at("10:00"), at("10:20"))
    assert (loss.workplace_code, loss.battery_after) == ("cl_1", 40)


async def test_beats_owed_are_few(db, the_database_has_no_time, monkeypatch):
    """The earliest beats of a device, and the devices that failed last."""
    monkeypatch.setattr(contact_losses, "OWED_DEVICES_MAX", 1)
    monkeypatch.setattr(contact_losses, "OWED_BEATS_MAX", 3)
    the_database_has_no_time["away"] = True
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc")
    for clock in ("10:00", "10:01", "10:02", "10:03"):
        await beaten(db, TABLET, "cl_1", at(clock))
    kept = {device: [beat.at for beat in beats] for device, beats in contact_losses._owed.items()}
    assert kept == {TABLET: [at("10:00"), at("10:01"), at("10:02")]}


async def test_a_beat_beside_one_that_fails_is_owed_too(db, monkeypatch):
    asked, beside = asyncio.Event(), asyncio.Event()

    async def slow(*_):
        asked.set()
        await beside.wait()
        raise TimeoutError

    await beaten(db, PC, "cl_1", at("10:00"), kind="pc")
    with monkeypatch.context() as patch:
        patch.setattr(contact_losses, "_record", slow)
        first = asyncio.create_task(beaten(db, PC, "cl_1", at("10:02"), kind="pc"))
        async with asyncio.timeout(20):
            await asked.wait()
        await beaten(db, PC, "cl_1", at("10:01"), kind="pc")
        beside.set()
        await first
    await beaten(db, PC, "cl_1", at("10:03"), kind="pc")
    assert [row.beats for row in await days_of(db, PC)] == [4]
    assert await losses_of(db, PC) == []


async def test_what_was_written_of_the_owed_beats_is_not_owed_again(db, monkeypatch):
    """Time that runs out half way through an hour of beats still brings them on."""
    for minute in range(3):
        contact_losses._owe(a_beat(PC, "cl_1", at(f"10:0{minute}"), kind="pc"))
    real, left = contact_losses._record, [2]

    async def two_and_no_more(db, beat):
        if not left[0]:
            raise TimeoutError
        left[0] -= 1
        await real(db, beat)

    monkeypatch.setattr(contact_losses, "_record", two_and_no_more)
    await beaten(db, PC, "cl_1", at("10:03"), kind="pc")
    assert [beat.at for beat in contact_losses._owed[PC]] == [at("10:02"), at("10:03")]
    assert [row.beats for row in await days_of(db, PC)] == [2]


async def test_the_night_the_clocks_change_is_no_silence(db):
    # 29.03.2026: 02:59 is followed by 04:00, a minute later. The database
    # answers in the session's zone, on the plant's as in this one.
    await db.execute(select(func.set_config("TimeZone", "Europe/Kyiv", True)))
    await beaten(db, TABLET, "cl_1", datetime(2026, 3, 29, 2, 59, tzinfo=KYIV_TZ))
    await beaten(db, TABLET, "cl_1", datetime(2026, 3, 29, 4, 0, tzinfo=KYIV_TZ))
    assert await losses_of(db, TABLET) == []


# --------------------------------------------------------------------------
# A screen dark by the plan
# --------------------------------------------------------------------------

PLAN = tablet_screen.DEFAULTS
PRESSED_OFF = replace(PLAN, override="off", updated_at=at("15:00"))
PRESSED_ON = replace(
    PLAN,
    override="on",
    override_until=at("08:30", SATURDAY),
    updated_at=at("06:30", SATURDAY),
)


@pytest.mark.parametrize(
    ("plan", "start", "end", "dark"),
    [
        # The last beat of the evening and the first one of the morning are lit.
        (PLAN, at("18:59"), at("07:01", SATURDAY), True),
        (PLAN, at("18:59", SATURDAY), at("07:01", MONDAY), True),
        (PLAN, at("22:00"), at("23:00"), True),
        (PLAN, at("18:50"), at("07:01", SATURDAY), False),
        (PLAN, at("18:59"), at("07:10", SATURDAY), False),
        (PLAN, at("06:59:30"), at("07:02:55"), False),
        (PLAN, at("10:00"), at("10:10"), False),
        (PLAN, at("18:59"), at("07:01", MONDAY), False),
        (replace(PLAN, by_schedule=False), at("22:00"), at("23:00"), False),
        (replace(PLAN, weekdays=0), at("10:00"), at("16:00"), True),
        # «Вимкнути всі екрани», with no end, from the moment it was pressed.
        (PRESSED_OFF, at("15:00"), at("16:00"), True),
        (PRESSED_OFF, at("14:00"), at("16:00"), False),
        # «Увімкнути всі екрани» before the hour does not light the night behind it.
        (PRESSED_ON, at("18:59"), at("06:31", SATURDAY), True),
        (PRESSED_ON, at("18:59"), at("06:50", SATURDAY), False),
        # Two lit pieces that touch are one: the override's end, then the schedule.
        (
            replace(PRESSED_ON, override_until=at("07:00", SATURDAY)),
            at("06:58", SATURDAY),
            at("07:02", SATURDAY),
            False,
        ),
    ],
)
def test_what_the_screen_plan_kept_dark(plan, start, end, dark):
    lit_at_most = timedelta(seconds=contact_losses.SILENCE_SECONDS)
    assert tablet_screen.dark_through(plan, start, end, lit_at_most) is dark


def test_the_repeated_hour_ends():
    """25.10.2026, 03:00 to 04:00 comes twice: a boundary may lie behind the moment asked."""
    plan = replace(
        PLAN,
        on_at=time(3, 11),
        off_at=time(3, 13),
        weekdays=127,
        override="off",
        override_until=datetime(2026, 10, 25, 3, 11, tzinfo=KYIV_TZ),
        updated_at=datetime(2026, 10, 25, 1, 3, tzinfo=UTC),
    )
    asked = datetime(2026, 10, 25, 0, 59, tzinfo=UTC)
    lit_at_most = timedelta(seconds=contact_losses.SILENCE_SECONDS)
    assert tablet_screen.dark_through(plan, asked, asked + timedelta(hours=2), lit_at_most)


async def the_plan(db, **values) -> None:
    fields = ("by_schedule", "on_at", "off_at", "weekdays", "override", "override_until")
    whole = {name: getattr(PLAN, name) for name in fields} | values
    await db.execute(delete(TabletScreenSettings))
    db.add(TabletScreenSettings(id=1, **whole))
    await db.flush()


async def test_a_planned_night_is_dark_and_a_silent_evening_is_not(db):
    await the_plan(db)
    lit = {"before": contact_losses.Said(screen_on=True), "screen_on": True}
    for clock, day in (("18:40", FRIDAY), ("18:59", FRIDAY), ("07:01", SATURDAY)):
        await beaten(db, TABLET, "cl_1", at(clock, day), can_darken=True, **lit)
    losses = await losses_of(db, TABLET)
    assert [loss.cause for loss in losses] == ["unknown", "dark"]
    assert (losses[1].screen_before, losses[1].screen_after) == (True, True)
    # Of the tablets the site can darken: a PC, or a tablet in a bare browser,
    # off for the night is only a silence.
    await beaten(db, PC, "cl_1", at("18:59"), kind="pc")
    await beaten(db, PC, "cl_1", at("07:01", SATURDAY), kind="pc")
    assert [loss.cause for loss in await losses_of(db, PC)] == ["unknown"]


@pytest.mark.parametrize(
    ("app", "can_darken"), [("Прометея 1.0.0", True), ("Fully 1.61", True), ("", False)]
)
async def test_the_program_that_fell_silent_says_whether_it_can_go_dark(
    client, db, monkeypatch, app, can_darken
):
    """Asked of the beat before the silence, not of the one that ended it."""
    await a_table(db, "cl_1")
    await tablet_beat(client, "cl_1", app=app)
    handed: list[contact_losses.Beat] = []

    async def keep(_db, beat):
        handed.append(beat)

    monkeypatch.setattr(contact_losses, "record", keep)
    await tablet_beat(client, "cl_1", app="" if can_darken else "Fully 1.61")
    assert [beat.can_darken for beat in handed] == [can_darken]


async def test_a_start_of_the_backend_inside_a_silence_is_marked_on_it(db):
    db.add(BackendStart(started_at=at("10:05"), version="1.02.80"))
    await db.flush()
    await beaten(db, PC, "cl_1", at("10:00"), kind="pc")
    await beaten(db, PC, "cl_1", at("10:10"), kind="pc")
    await beaten(db, PC, "cl_1", at("10:20"), kind="pc")
    marks = [(loss.cause, loss.backend_started_inside) for loss in await losses_of(db, PC)]
    assert marks == [("unknown", True), ("unknown", False)]


# --------------------------------------------------------------------------
# Never the beat's price
# --------------------------------------------------------------------------


async def test_a_failed_contact_record_leaves_the_beat_answered(client, db, monkeypatch, caplog):
    await a_table(db, "cl_1")

    async def broken(*_):
        raise RuntimeError("the journal is away")

    monkeypatch.setattr(contact_losses, "_record", broken)
    assert "screen" in await tablet_beat(client, "cl_1")
    assert "command" in await pc_beat(client, "cl_1")
    assert (await home_beat(client, bound="cl_1"))["bound"] == "cl_1"
    # The beat's own row was committed before the record was tried.
    assert (await db.execute(select(func.count(StationTablet.id)))).scalar_one() == 1
    assert caplog.text.count("was not recorded") == 3


async def test_a_held_contact_record_is_given_up(monkeypatch, caplog, a_real_device):
    """A real lock and a real session: the beat waits a moment for it, and goes on."""
    async with AsyncSessionLocal() as session:
        async with the_table_is_held(monkeypatch):
            await beaten(session, a_real_device, "real", at("10:00"))
        assert "was not recorded: TimeoutError" in caplog.text
        # The request's session lives on, and the next beat brings the lost one.
        monkeypatch.setattr(contact_losses, "WRITE_SECONDS_MAX", 20)
        await beaten(session, a_real_device, "real", at("10:01"))
        assert [row.beats for row in await days_of(session, a_real_device)] == [2]


async def test_a_refused_record_undoes_itself_alone(db, caplog):
    """A row the schema refuses: the count goes with it, the session's earlier work stays."""
    await a_table(db, "cl_1")
    await db.commit()
    await beaten(db, TABLET, "cl_1", at("10:00"))
    await beaten(db, TABLET, "cl_1", at("11:00"), battery=900)
    assert "was not recorded" in caplog.text
    assert await losses_of(db, TABLET) == []
    assert [row.beats for row in await days_of(db, TABLET)] == [1]
    tables = await db.execute(select(Workplace.code).where(Workplace.code == "cl_1"))
    assert tables.scalars().all() == ["cl_1"]
    # It would be refused again, so the device's next beat does not wait for it.
    assert contact_losses._owed == {}


# --------------------------------------------------------------------------
# The backend's starts
# --------------------------------------------------------------------------


async def test_a_start_of_the_backend_is_one_row(db, monkeypatch):
    @asynccontextmanager
    async def the_tests_session():
        yield db

    before = now_kyiv()
    monkeypatch.setattr(main, "AsyncSessionLocal", the_tests_session)
    await main.record_backend_start()
    rows = await db.execute(select(BackendStart).where(BackendStart.started_at >= before))
    (row,) = rows.scalars()
    assert row.version == changes_service.app_version()


async def test_a_start_that_cannot_be_written_stops_nothing(monkeypatch, caplog):
    def broken():
        raise RuntimeError("the database is away")

    monkeypatch.setattr(main, "AsyncSessionLocal", broken)
    await main.record_backend_start()
    assert "This start of the backend was not recorded" in caplog.text


def test_the_app_records_its_start():
    assert "await record_backend_start()" in inspect.getsource(main.lifespan)


# --------------------------------------------------------------------------
# The schema
# --------------------------------------------------------------------------

LOSS = {
    "device_id": "schema-check",
    "device_kind": "tablet",
    "workplace_code": "cl_1",
    "started_at": at("10:00"),
    "ended_at": at("10:10"),
    "cause": "unknown",
    "source": "server",
}
DAY = {
    "device_id": "schema-check",
    "day": FRIDAY,
    "workplace_code": "cl_1",
    "device_kind": "pc",
    "beats": 1,
    "first_beat_at": at("10:00"),
    "last_beat_at": at("10:00"),
}


@pytest.mark.parametrize(
    ("model", "row", "constraint"),
    [
        (StationContactLoss, {"cause": "network"}, "ck_station_contact_losses_cause_source"),
        (
            StationContactLoss,
            {"source": "page", "client_id": uuid.UUID(int=1)},
            "ck_station_contact_losses_cause_source",
        ),
        (
            StationContactLoss,
            {"source": "page", "cause": "network"},
            "ck_station_contact_losses_client_iff_page",
        ),
        (
            StationContactLoss,
            {"client_id": uuid.UUID(int=1)},
            "ck_station_contact_losses_client_iff_page",
        ),
        (StationContactLoss, {"cause": "ghost"}, "ck_station_contact_losses_cause"),
        (StationContactLoss, {"source": "robot"}, "ck_station_contact_losses_source"),
        (StationContactLoss, {"device_kind": "phone"}, "ck_station_contact_losses_kind"),
        (StationContactLoss, {"workplace_code": ""}, "ck_station_contact_losses_table"),
        (StationContactLoss, {"ended_at": at("09:59")}, "ck_station_contact_losses_order"),
        (StationContactLoss, {"battery_after": 101}, "ck_station_contact_losses_battery"),
        (StationContactLoss, {"ap_before": "5C:62:8B:0A:1F:E2"}, "ck_station_contact_losses_ap"),
        (StationContactLoss, {"ap_after": "5c-62-8b-0a-1f"}, "ck_station_contact_losses_ap"),
        (StationContactDay, {"device_kind": "phone"}, "ck_station_contact_days_kind"),
        (StationContactDay, {"beats": 0}, "ck_station_contact_days_beats"),
        (StationContactDay, {"last_beat_at": at("09:59")}, "ck_station_contact_days_order"),
        (StationContactDay, {"boots": -1}, "ck_station_contact_days_counts"),
        (StationContactDay, {"rssi_min": 1}, "ck_station_contact_days_rssi"),
        (StationContactDay, {"rssi_min": -121}, "ck_station_contact_days_rssi"),
    ],
)
async def test_the_schema_refuses(db, model, row, constraint):
    whole = {**(LOSS if model is StationContactLoss else DAY), **row}
    with pytest.raises(IntegrityError) as refused:
        async with db.begin_nested():
            db.add(model(**whole))
            await db.flush()
    assert refused.value.orig.diag.constraint_name == constraint
    assert constraint in main.CONSTRAINT_MESSAGES


async def test_the_server_may_say_what_only_it_knows(db):
    for minute, cause in enumerate(("restart", "dark", "unknown")):
        moment = {"started_at": at(f"10:0{minute}"), "ap_after": "5c:62:8b:0a:1f:e2"}
        db.add(StationContactLoss(**{**LOSS, "cause": cause, **moment}))
    await db.flush()


async def test_a_page_may_record_what_only_a_page_knows(db):
    for number, cause in enumerate(("network", "server", "stall"), start=1):
        db.add(
            StationContactLoss(
                **{**LOSS, "cause": cause, "source": "page", "client_id": uuid.UUID(int=number)}
            )
        )
    # Two records of one stretch by two windows are the page's to make.
    await db.flush()


def test_no_person_is_on_any_row():
    """Tables and devices only (P-250 D10): this is a measure of the Wi-Fi, not of people."""
    for model in (StationContactDay, BackendStart, StationContactLoss):
        columns = {column.name for column in model.__table__.columns}
        assert not {
            name for name in columns if any(w in name for w in ("worker", "person", "name", "user"))
        }
        assert {key.column.table.name for key in model.__table__.foreign_keys} <= {"workplaces"}


async def test_the_newest_beat_is_found_through_the_key(db):
    """The one read of every beat of 128 devices must not walk the table.

    Asked of a table with two months of them, measured: of an empty one the
    planner takes whichever index comes first, once autovacuum has been there.
    """
    await db.execute(
        text(
            "INSERT INTO station_contact_days"
            " (device_id, day, workplace_code, device_kind, beats, first_beat_at, last_beat_at)"
            " SELECT 'device-' || d, date '2026-12-18' - n, 'cl_1', 'tablet', 1, now(), now()"
            " FROM generate_series(1, 128) d, generate_series(0, 59) n"
        )
    )
    await db.execute(text("ANALYZE station_contact_days"))
    read = contact_losses._newest_row("device-7", FRIDAY).compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    plan = "\n".join((await db.execute(text(f"EXPLAIN {read}"))).scalars())
    assert "using station_contact_days_pkey" in plan, plan
