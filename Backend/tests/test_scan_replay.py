"""
Scans that survive an outage («СК-20») and the ready verdict given twice («СК-22»), 30.10.2026.

The owner, 29.10.2026: the server dies or deploys, the station keeps the
scans and sends them by itself when the server is back -- credited to the
right person at the right minute. What would go wrong without each rule:

- a resend of a scan whose answer was lost would meet «вже відсканований о …»
  for the device's own earlier write, and the outbox would show a refusal for
  a scan that was in fact recorded;
- a scan flushed an hour late would pay whoever sits at the table when the
  server returns, not the person who beeped it;
- a soldering scan flushed before the welding scan of the same pack (two
  devices, two queues) would be refused and kept as a mistake nobody made;
- a device's word about when it beeped decides who is paid, so it is believed
  only inside a silence the server itself saw in the station beats -- a
  made-up old time from a device in contact is stored at its arrival;
- a packer's second beep on a pack at the testing table wrote a second ready verdict.
"""

import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy import text as sa_text

import core.ratelimit as ratelimit_module
import services.production_service as production
from core.redis_client import redis_client
from core.security import create_access_token, kiosk_password_fingerprint
from core.serials import mint_serial
from core.timeutils import now_kyiv, to_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    ProductionOrder,
    ScanRefusal,
    StageEvent,
    Workplace,
    WorkplaceBinding,
)
from services import health_service, production_reads, scan_refusals, scan_replay
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
KIOSK_PASSWORD = "черга-на-пристрої"
# The PC page's id, the one it beats with and sends with every scan («СК-20c»).
DEVICE = "page-sk20c-0001"
# The page's kiosk cookie's `tid`, the device the server knows («СК-27»).
TID = "replay-tid-0001"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest_asyncio.fixture(autouse=True)
async def clean_counts():
    async def wipe() -> None:
        for prefix in (
            "scan_refusals:*",
            "scan_refusals_kept:*",
            "rl:production_scan*",
            "station:lastbeat:r_*",
            "station:gaps:r_*",
            "station:declared:r_*",
            "station:seen:r_*",
            "scan:chainwait:*",
        ):
            async for key in redis_client.scan_iter(prefix):
                await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


def station(code: str, tid: str = TID) -> dict:
    """The page's kiosk cookie, one `tid` for the whole test («СК-27»).

    «СК-28»: bound to the table the test beats and scans for, as the lock
    card at that table would have minted it.
    """
    token = create_access_token(
        {
            "sub": "kiosk",
            "typ": "kiosk",
            "tid": tid,
            "tbl": code,
            "kiosk_ver": kiosk_password_fingerprint(),
        },
        expires_delta=timedelta(hours=1),
    )
    return {"Cookie": f"kiosk_token={token}"}


async def make_workplace(db, kind: str) -> Workplace:
    workplace = Workplace(
        code=f"r_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_unit(db, *, stage: str) -> BatteryUnit:
    battery = BatteryConfig(name=f"PRO-RP-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(battery)
    await db.flush()
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=battery.id,
        current_stage=stage,
        rework_pass=1,
        created_at=now_kyiv(),
    )
    db.add(unit)
    await db.flush()
    return unit


async def bind(db, workplace, worker, *, since: timedelta, until: timedelta | None = None):
    now = now_kyiv()
    db.add(
        WorkplaceBinding(
            workplace_id=workplace.id,
            worker_id=worker.id,
            bound_at=now - since,
            released_at=now - until if until is not None else None,
            release_reason="left" if until is not None else None,
        )
    )
    await db.flush()


async def events_of(db, unit) -> list[StageEvent]:
    return list(
        (
            await db.execute(
                select(StageEvent).where(StageEvent.unit_id == unit.id).order_by(StageEvent.id)
            )
        )
        .scalars()
        .all()
    )


async def refusals_at(db, workplace) -> list[ScanRefusal]:
    code = workplace.code
    return list(
        (
            await db.execute(
                select(ScanRefusal)
                .where(ScanRefusal.workplace_code == code)
                .order_by(ScanRefusal.id)
            )
        )
        .scalars()
        .all()
    )


def ago(**delta) -> str:
    return (now_kyiv() - timedelta(**delta)).isoformat()


async def scan(client, unit, table, **fields):
    return await client.post(
        f"{API}/scan",
        json={"serial": unit.serial, "workplace_code": table.code, **fields},
        headers=station(table.code),
    )


async def out_of_contact(
    table,
    *,
    since: timedelta,
    until: timedelta | None = timedelta(seconds=30),
    declares: tuple[dict, ...] = (),
    device: str = DEVICE,
) -> None:
    """The evidence of a queue: a beat `since` ago, silence, and a beat `until` ago.

    The closing beat stands for the page beat the station sends, and has
    answered, before it flushes, and it declares the beeps in `declares`
    («СК-20c»); `until=None` leaves the gap open -- no evidence. The page
    beat a minute before the silence too, so the table saw its `tid` before
    the gap began («СК-27»).
    """
    now = now_kyiv()
    await scan_replay.record_contact(table.code, now - since - timedelta(minutes=1), tid=TID)
    await scan_replay.record_contact(table.code, now - since, tid=TID)
    if until is not None:
        await scan_replay.record_contact(
            table.code,
            now - until,
            device_id=device,
            tid=TID,
            declared=[uuid.UUID(held["client_id"]) for held in declares],
        )


def queued(at: str, *, device: str = DEVICE) -> dict:
    """One held beep as the outbox sends it: its id, its bench time, the page's id."""
    return {"client_id": str(uuid.uuid4()), "scanned_at": at, "device_id": device}


async def credit_notes(db, unit) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description).where(
            AdminActionLog.admin_name == production.SYSTEM_ACTOR,
            AdminActionLog.description.like(f"Скан {unit.serial} %"),
        )
    )
    return list(rows.scalars().all())


# --------------------------------------------------------------------------
# The bench clock, on its own
# --------------------------------------------------------------------------


def test_a_body_without_the_fields_has_no_clock():
    assert scan_replay.bench_clock(None, None, None) is None


def test_the_device_time_is_taken_only_inside_the_window_and_the_silence():
    now = now_kyiv()

    def clock(at, *, silent=True, declared=True):
        made = scan_replay.bench_clock(
            uuid.uuid4(), at, None, now, silent=silent, declared=declared
        )
        assert made is not None
        return made

    inside = clock(now - timedelta(hours=71))
    assert inside.taken and inside.at == now - timedelta(hours=71)
    assert inside.fields() == {
        "time_corrected": False,
        "queued_seconds": 71 * 3600,
        "drift_seconds": 0,
    }
    heard = clock(now - timedelta(hours=1), silent=False)
    # «СК-20c»: a silence alone is not enough -- the device must have declared the scan.
    undeclared = clock(now - timedelta(hours=1), declared=False)
    # Never a time later than the arrival, however silent the device was.
    future = clock(now + timedelta(minutes=2))
    past = clock(now - timedelta(hours=73))
    for made in (heard, undeclared, future, past):
        assert made.corrected and not made.taken and made.at == now
    # A live send is the arrival as today, and nothing to correct.
    live = clock(now - timedelta(seconds=60), silent=False)
    assert (live.taken, live.corrected, live.at) == (False, False, now)


def test_the_drift_comes_from_sent_at_and_moves_the_bench_time():
    now = now_kyiv()
    # The device's clock runs 90 s ahead: it beeped «10 minutes ago» by its own clock.
    clock = scan_replay.bench_clock(
        uuid.uuid4(),
        now + timedelta(seconds=90) - timedelta(minutes=10),
        now + timedelta(seconds=90),
        now,
        silent=True,
        declared=True,
    )
    assert clock is not None
    assert clock.at == now - timedelta(minutes=10)
    assert clock.fields()["drift_seconds"] == 90
    assert clock.fields()["queued_seconds"] == 600


def test_the_chain_wait_is_between_ten_minutes_and_a_day_and_needs_the_silence():
    now = now_kyiv()

    def waits(age: timedelta, *, silent: bool = True, declared: bool = True) -> bool:
        clock = scan_replay.bench_clock(
            uuid.uuid4(), now - age, None, now, silent=silent, declared=declared
        )
        assert clock is not None
        return clock.waits_for_chain()

    assert not waits(timedelta(minutes=9))
    assert waits(timedelta(minutes=11))
    assert waits(timedelta(hours=23))
    assert not waits(timedelta(hours=25))
    assert not waits(timedelta(hours=2), silent=False)
    assert not waits(timedelta(hours=2), declared=False)


async def test_the_evidence_is_a_recorded_closed_gap_only():
    code = f"r_{uuid.uuid4().hex[:10]}"
    now = now_kyiv()

    assert not await scan_replay.device_was_silent_at(redis_client, code, now)
    await scan_replay.record_contact(code, now - timedelta(hours=3))
    await scan_replay.record_contact(code, now - timedelta(hours=2))
    for minutes in range(119, 0, -1):
        await scan_replay.record_contact(code, now - timedelta(minutes=minutes))

    def at(**delta):
        return now - timedelta(**delta)

    assert await scan_replay.device_was_silent_at(redis_client, code, at(minutes=150))
    assert not await scan_replay.device_was_silent_at(redis_client, code, at(hours=4))
    assert not await scan_replay.device_was_silent_at(redis_client, code, at(minutes=30))
    # The last beat a minute ago: silence only past it plus the gap.
    assert not await scan_replay.device_was_silent_at(redis_client, code, now)
    # Nor a moment after the server's now: the device's future is no silence.
    assert not await scan_replay.device_was_silent_at(redis_client, code, at(seconds=-90))

    quiet = f"r_{uuid.uuid4().hex[:10]}"
    await scan_replay.record_contact(quiet, now - timedelta(minutes=10))
    # Quiet since a beat ten minutes ago: a page that merely stopped is no evidence.
    assert not await scan_replay.device_was_silent_at(redis_client, quiet, at(minutes=5), now)
    assert not await scan_replay.device_was_silent_at(redis_client, quiet, at(minutes=9), now)
    # The beat after it closes the gap, and only then the minutes between are silent.
    await scan_replay.record_contact(quiet, now - timedelta(seconds=30))
    assert await scan_replay.device_was_silent_at(redis_client, quiet, at(minutes=5), now)
    assert not await scan_replay.device_was_silent_at(redis_client, quiet, at(seconds=10), now)
    assert not await scan_replay.device_was_silent_at(redis_client, quiet, at(seconds=-90), now)


# --------------------------------------------------------------------------
# Today's path is untouched
# --------------------------------------------------------------------------


async def test_a_scan_without_the_fields_answers_exactly_as_before(client, db, make_worker):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()

    resp = await scan(client, unit, table)

    assert resp.status_code == 200
    data = resp.json()["data"]
    for key in ("replayed", "time_corrected", "queued_seconds", "drift_seconds"):
        assert key not in data
    [event] = await events_of(db, unit)
    assert event.client_id is None


# --------------------------------------------------------------------------
# The replay
# --------------------------------------------------------------------------


async def test_a_resend_answers_the_original_event_and_writes_no_second_row(
    client, db, make_worker
):
    table = await make_workplace(db, "welding")
    welder = await make_worker(full_name="Коваль Петро")
    await bind(db, table, welder, since=timedelta(hours=1))
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    beep = str(uuid.uuid4())
    at = ago(minutes=3)

    first = await scan(client, unit, table, client_id=beep, scanned_at=at)
    again = await scan(client, unit, table, client_id=beep, scanned_at=at)

    assert first.status_code == 200 and again.status_code == 200
    one, two = first.json()["data"], again.json()["data"]
    assert (one["replayed"], two["replayed"]) == (False, True)
    assert two["event"]["id"] == one["event"]["id"]
    assert two["credited"] == one["credited"]
    assert (two["credited"]["worker_id"], two["credited"]["full_name"]) == (
        welder.id,
        "Коваль Петро",
    )
    [event] = await events_of(db, unit)
    assert str(event.client_id) == beep


async def test_a_resend_of_a_refused_scan_answers_the_kept_refusal(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="printed")
    await db.commit()
    beep = str(uuid.uuid4())
    at = ago(seconds=20)

    first = await scan(client, unit, table, client_id=beep, scanned_at=at)
    # The pack moves on meanwhile: a fresh scan would now be accepted.
    unit.current_stage = "assembled"
    await db.commit()
    again = await scan(client, unit, table, client_id=beep, scanned_at=at)

    assert first.status_code == 409 and first.json()["detail"] == production.NOT_ASSEMBLED
    assert again.status_code == 409
    assert again.json() == {"detail": production.NOT_ASSEMBLED, "replayed": True}
    [row] = await refusals_at(db, table)
    assert (str(row.client_id), row.http_status, row.reason) == (beep, 409, "stage")
    assert await events_of(db, unit) == []
    # Counted once, not once per resend.
    assert (await scan_refusals.read([table.code]))[table.code]["total"] == 1


async def test_a_rate_refusal_keeps_no_client_id(client, db):
    # `client` puts the refusal row's own session on the test's connection.
    table = await make_workplace(db, "welding")
    await db.commit()

    await scan_refusals.keep(
        scan_refusals.ROUTE_SCAN,
        scan_refusals.RATE,
        "Забагато спроб. Спробуйте пізніше.",
        {"serial": "1", "workplace_code": table.code, "client_id": str(uuid.uuid4())},
        "192.168.0.50",
        429,
    )

    [row] = await refusals_at(db, table)
    assert (row.client_id, row.http_status) == (None, 429)


# --------------------------------------------------------------------------
# The time and the credit
# --------------------------------------------------------------------------


async def test_a_device_the_server_kept_hearing_gets_the_arrival_time(client, db, make_worker):
    table = await make_workplace(db, "welding")
    gone = await make_worker(full_name="Мельник Ігор")
    there = await make_worker(full_name="Ткачук Ліна")
    await bind(db, table, gone, since=timedelta(hours=3), until=timedelta(hours=1))
    await bind(db, table, there, since=timedelta(minutes=30))
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    await scan_replay.record_contact(table.code, now_kyiv() - timedelta(seconds=30))
    before = now_kyiv()

    resp = await scan(client, unit, table, client_id=str(uuid.uuid4()), scanned_at=ago(hours=2))

    data = resp.json()["data"]
    assert data["time_corrected"] is True
    assert data["credited"]["worker_id"] == there.id
    [event] = await events_of(db, unit)
    assert event.scanned_at >= before - timedelta(seconds=1)
    assert await credit_notes(db, unit) == []


async def test_a_bench_time_in_the_future_gets_the_arrival_time(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    await out_of_contact(table, since=timedelta(hours=1))
    before = now_kyiv()

    resp = await scan(client, unit, table, client_id=str(uuid.uuid4()), scanned_at=ago(minutes=-2))

    assert resp.json()["data"]["time_corrected"] is True
    [event] = await events_of(db, unit)
    assert before - timedelta(seconds=1) <= event.scanned_at <= now_kyiv()


async def test_a_device_beating_all_along_gets_the_arrival_time(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    now = now_kyiv()
    for minutes in range(15, 0, -1):
        await scan_replay.record_contact(table.code, now - timedelta(minutes=minutes))
    await scan_replay.record_contact(table.code, now - timedelta(seconds=20))

    resp = await scan(client, unit, table, client_id=str(uuid.uuid4()), scanned_at=ago(minutes=10))

    assert resp.json()["data"]["time_corrected"] is True
    [event] = await events_of(db, unit)
    assert event.scanned_at >= now - timedelta(seconds=1)


async def test_a_device_with_no_beat_history_gets_the_arrival_time(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    before = now_kyiv()

    resp = await scan(client, unit, table, client_id=str(uuid.uuid4()), scanned_at=ago(hours=1))

    assert resp.json()["data"]["time_corrected"] is True
    [event] = await events_of(db, unit)
    assert event.scanned_at >= before - timedelta(seconds=1)


async def test_a_bench_time_since_the_last_beat_with_no_beat_after_is_corrected(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    await out_of_contact(table, since=timedelta(hours=1), until=None)
    before = now_kyiv()

    resp = await scan(client, unit, table, client_id=str(uuid.uuid4()), scanned_at=ago(minutes=40))

    assert resp.json()["data"]["time_corrected"] is True
    [event] = await events_of(db, unit)
    assert event.scanned_at >= before - timedelta(seconds=1)


async def test_a_bench_time_in_a_closed_gap_is_stored(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    beep_at = now_kyiv() - timedelta(minutes=40)
    held = queued(beep_at.isoformat())
    await out_of_contact(table, since=timedelta(hours=1), declares=(held,))

    resp = await scan(client, unit, table, **held)

    data = resp.json()["data"]
    assert data["time_corrected"] is False
    assert 40 * 60 - 5 <= data["queued_seconds"] <= 40 * 60 + 5
    [event] = await events_of(db, unit)
    assert abs((event.scanned_at - beep_at).total_seconds()) < 1


async def test_a_bench_time_outside_the_window_is_corrected_and_flagged(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    await out_of_contact(table, since=timedelta(days=5))
    before = now_kyiv()

    resp = await scan(client, unit, table, client_id=str(uuid.uuid4()), scanned_at=ago(days=4))

    assert resp.json()["data"]["time_corrected"] is True
    [event] = await events_of(db, unit)
    assert event.scanned_at >= before - timedelta(seconds=1)


async def test_in_a_recorded_gap_the_credit_goes_to_the_holder_then_and_the_journal_says_so(
    client, db, make_worker
):
    table = await make_workplace(db, "welding")
    gone = await make_worker(full_name="Бондар Олег")
    there = await make_worker(full_name="Шевчук Анна")
    await bind(db, table, gone, since=timedelta(hours=3), until=timedelta(hours=1))
    await bind(db, table, there, since=timedelta(minutes=30))
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    beep_at = now_kyiv() - timedelta(hours=2)
    held = queued(beep_at.isoformat())
    await out_of_contact(
        table, since=timedelta(hours=3), until=timedelta(minutes=1), declares=(held,)
    )

    resp = await scan(client, unit, table, **held)

    data = resp.json()["data"]
    assert data["time_corrected"] is False
    assert data["credited"]["worker_id"] == gone.id
    [event] = await events_of(db, unit)
    assert event.worker_id == gone.id
    [note] = await credit_notes(db, unit)
    assert note.startswith(f"Скан {unit.serial} зараховано Бондар Олег за прив'язкою на ")
    assert to_kyiv(beep_at).strftime("%H:%M") in note
    assert note.endswith("за столом зараз Шевчук Анна")
    # And the read itself: nobody between the two seats, the newcomer now.
    assert (
        await production_reads.binding_at(db, table.id, now_kyiv() - timedelta(minutes=45)) is None
    )
    assert (await production_reads.binding_at(db, table.id, now_kyiv())).id == there.id


async def test_no_journal_line_when_the_same_person_still_holds_the_table(client, db, make_worker):
    table = await make_workplace(db, "welding")
    welder = await make_worker(full_name="Гнатюк Марко")
    await bind(db, table, welder, since=timedelta(hours=3))
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    held = queued(ago(hours=2))
    await out_of_contact(table, since=timedelta(hours=3), declares=(held,))

    resp = await scan(client, unit, table, **held)

    assert resp.json()["data"]["credited"]["worker_id"] == welder.id
    assert resp.json()["data"]["time_corrected"] is False
    assert await credit_notes(db, unit) == []


async def test_a_bench_time_before_the_previous_step_is_clamped_to_it(client, db):
    weld = await make_workplace(db, "welding")
    solder = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    welded = await scan(client, unit, weld)
    assert welded.status_code == 200
    held = queued(ago(minutes=20))
    await out_of_contact(solder, since=timedelta(hours=1), declares=(held,))

    resp = await scan(client, unit, solder, **held)

    assert resp.status_code == 200
    assert resp.json()["data"]["time_corrected"] is True
    first, second = await events_of(db, unit)
    assert second.scanned_at == first.scanned_at


# --------------------------------------------------------------------------
# The chain rule
# --------------------------------------------------------------------------


async def test_a_fresh_chain_refusal_is_kept_as_today(client, db):
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="assembled")
    await db.commit()

    resp = await scan(client, unit, table, client_id=str(uuid.uuid4()), scanned_at=ago(minutes=2))

    assert resp.status_code == 409 and resp.json()["detail"] == production.NOT_WELDED
    assert len(await refusals_at(db, table)) == 1


async def test_a_queued_chain_refusal_with_the_evidence_waits_and_counts_attempts(client, db):
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    beep = queued(ago(hours=2))
    await out_of_contact(table, since=timedelta(hours=3), declares=(beep,))

    first = await scan(client, unit, table, **beep)
    second = await scan(client, unit, table, **beep)

    for resp, attempts in ((first, 1), (second, 2)):
        assert resp.status_code == 409
        assert resp.json() == {
            "detail": scan_replay.CHAIN_WAIT,
            "code": "chain_wait",
            "retry_after": scan_replay.CHAIN_RETRY_SECONDS,
            "attempts": attempts,
        }
    assert await refusals_at(db, table) == []
    assert await events_of(db, unit) == []
    assert (await scan_refusals.read([table.code]))[table.code]["total"] == 0


async def test_the_routes_missing_stage_waits_as_a_chain_refusal(client, db):
    """«ЗВ-0a»: with assembly unticked a blank at soldering lacks the weld, and a
    queued scan meeting that sentence waits like any chain refusal. Since «ЗВ-5»
    the tick is the pack's order's."""
    order = ProductionOrder(
        customer="ТОВ «Черга»", status="placed", placed_by_name="Т", scan_assembly=False
    )
    db.add(order)
    await db.flush()
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="printed")
    unit.order_id = order.id
    await db.commit()
    beep = queued(ago(hours=2))
    await out_of_contact(table, since=timedelta(hours=3), declares=(beep,))

    held = await scan(client, unit, table, **beep)
    fresh = await scan(client, unit, table, client_id=str(uuid.uuid4()), scanned_at=ago(minutes=2))

    assert held.status_code == 409 and held.json()["code"] == "chain_wait"
    assert fresh.status_code == 409 and fresh.json()["detail"] == production.NOT_WELDED


async def test_the_fifth_wait_keeps_one_refusal_row_and_a_sixth_adds_none(client, db):
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    beep = queued(ago(hours=2))
    await out_of_contact(table, since=timedelta(hours=3), declares=(beep,))

    for attempt in range(1, scan_replay.CHAIN_WAIT_KEEP_AT):
        resp = await scan(client, unit, table, **beep)
        assert resp.status_code == 409 and resp.json()["attempts"] == attempt
    assert await refusals_at(db, table) == []

    fifth = await scan(client, unit, table, **beep)
    sixth = await scan(client, unit, table, **beep)

    # The answer is the wait as before; the shelf has the waiting once.
    for resp, attempts in ((fifth, 5), (sixth, 6)):
        assert resp.status_code == 409
        assert resp.json() == {
            "detail": scan_replay.CHAIN_WAIT,
            "code": "chain_wait",
            "retry_after": scan_replay.CHAIN_RETRY_SECONDS,
            "attempts": attempts,
        }
    [row] = await refusals_at(db, table)
    assert row.detail == "чекає на попередній етап: 5 спроб"
    assert row.reason == "stage" and row.route == "scan" and row.http_status == 409
    assert row.serial == unit.serial and row.workplace_id == table.id
    # No `client_id`: the beep's retries are not answered with this row.
    assert row.client_id is None
    assert await events_of(db, unit) == []


async def test_an_accepted_replay_after_the_waits_keeps_the_waiting_row(client, db):
    weld = await make_workplace(db, "welding")
    solder = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    solder_beep = queued(ago(minutes=50))
    weld_beep = queued(ago(hours=1), device="page-sk20c-0002")
    await out_of_contact(
        weld, since=timedelta(hours=3), declares=(weld_beep,), device="page-sk20c-0002"
    )
    await out_of_contact(solder, since=timedelta(hours=3), declares=(solder_beep,))

    for _ in range(scan_replay.CHAIN_WAIT_KEEP_AT):
        held = await scan(client, unit, solder, **solder_beep)
        assert held.status_code == 409 and held.json()["code"] == "chain_wait"
    welded = await scan(client, unit, weld, **weld_beep)
    landed = await scan(client, unit, solder, **solder_beep)

    assert welded.status_code == 200 and landed.status_code == 200
    assert landed.json()["data"]["replayed"] is False
    assert [e.stage for e in await events_of(db, unit)] == ["welded", "soldered"]
    # History is never deleted: the waiting stays on the shelf.
    [row] = await refusals_at(db, solder)
    assert row.detail == scan_replay.CHAIN_WAIT_KEPT


async def test_a_queued_chain_refusal_without_the_evidence_is_kept(client, db):
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    await scan_replay.record_contact(table.code, now_kyiv() - timedelta(seconds=30))

    resp = await scan(client, unit, table, client_id=str(uuid.uuid4()), scanned_at=ago(hours=2))

    assert resp.status_code == 409 and resp.json()["detail"] == production.NOT_WELDED
    [row] = await refusals_at(db, table)
    assert row.client_id is not None
    # Kept at the arrival: the device's time was not believed.
    assert row.at >= now_kyiv() - timedelta(minutes=1)


async def test_the_queued_scan_lands_once_its_previous_stage_does(client, db, make_worker):
    weld = await make_workplace(db, "welding")
    solder = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    solder_beep = queued(ago(minutes=50))
    weld_beep = queued(ago(hours=1), device="page-sk20c-0002")
    await out_of_contact(
        weld, since=timedelta(hours=2), declares=(weld_beep,), device="page-sk20c-0002"
    )
    await out_of_contact(solder, since=timedelta(hours=2), declares=(solder_beep,))

    held = await scan(client, unit, solder, **solder_beep)
    welded = await scan(client, unit, weld, **weld_beep)
    retried = await scan(client, unit, solder, **solder_beep)

    assert held.status_code == 409 and held.json()["code"] == "chain_wait"
    assert welded.status_code == 200 and retried.status_code == 200
    assert retried.json()["data"]["time_corrected"] is False
    assert [e.stage for e in await events_of(db, unit)] == ["welded", "soldered"]


async def test_a_chain_refusal_older_than_a_day_is_kept(client, db):
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    held = queued(ago(hours=30))
    await out_of_contact(table, since=timedelta(hours=48), declares=(held,))

    resp = await scan(client, unit, table, **held)

    assert resp.status_code == 409 and resp.json()["detail"] == production.NOT_WELDED
    [row] = await refusals_at(db, table)
    assert row.client_id is not None
    # Kept at the bench time, not at the arrival.
    assert row.at <= now_kyiv() - timedelta(hours=29)


# --------------------------------------------------------------------------
# The ready verdict twice at the testing table («СК-22»)
# --------------------------------------------------------------------------


async def _ready_since(db, table, minutes: int) -> BatteryUnit:
    unit = await make_unit(db, stage="ready")
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="tested_ok",
            pass_no=1,
            workplace_id=table.id,
            scanned_at=now_kyiv() - timedelta(minutes=minutes),
            source="station",
        )
    )
    await db.commit()
    return unit


async def verdict(client, unit, table):
    return await client.post(
        f"{API}/test-result",
        json={"serial": unit.serial, "workplace_code": table.code, "verdict": "ok"},
        headers=station(table.code),
    )


async def test_a_second_ready_within_ten_minutes_is_refused_and_kept(client, db):
    table = await make_workplace(db, "testing")
    unit = await _ready_since(db, table, 9)

    resp = await verdict(client, unit, table)

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail.startswith("Виріб уже готовий о ")
    assert detail.endswith("повторний тест можливий через 1 хв")
    assert len(await events_of(db, unit)) == 1
    [row] = await refusals_at(db, table)
    assert (row.route, row.reason) == ("test-result", "duplicate")


async def test_a_ready_retest_after_ten_minutes_is_allowed(client, db):
    table = await make_workplace(db, "testing")
    unit = await _ready_since(db, table, 11)

    resp = await verdict(client, unit, table)

    assert resp.status_code == 200
    assert [e.stage for e in await events_of(db, unit)] == ["tested_ok", "tested_ok"]


# --------------------------------------------------------------------------
# The deploy's quiet floor, and Redis down under the scan
# --------------------------------------------------------------------------


async def test_the_floor_is_loud_after_a_scan_and_quiet_a_minute_later(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    await scan(client, unit, table)

    loud = await client.get("/api/v1/health/floor-quiet")
    later = await health_service.floor_quiet(db, now=now_kyiv() + timedelta(seconds=61))

    assert loud.status_code == 200
    # Yes or no and nothing else: no count, no table, no time (the security review).
    assert loud.json() == {"quiet": False}
    assert later["quiet"] is True and later["seconds_since"] >= 60


async def test_a_dead_redis_never_costs_a_scan(client, db, monkeypatch):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()

    def dead(*args, **kwargs):
        raise ConnectionError("Redis is down")

    monkeypatch.setattr(ratelimit_module.redis_client, "pipeline", dead)

    resp = await scan(client, unit, table, client_id=str(uuid.uuid4()), scanned_at=ago(seconds=5))

    assert resp.status_code == 200
    count = await db.execute(select(func.count()).where(StageEvent.unit_id == unit.id))
    assert count.scalar_one() == 1
