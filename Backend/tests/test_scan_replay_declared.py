"""
The replay believes only declared scans from the same device («СК-20c», P-32 amendment 4).

The third review of 31.10.2026: with a recorded gap as the only evidence, any
client that knew a table had been silent could backdate any number of scans
into that silence -- and the backdated time decides who is paid. The ruling:
the station's first beat after the outage declares the scans it holds
(`outbox_ids`), and a backdated time is believed only for a declared
`client_id`, sent by the device that declared it, once per declaration. What
would go wrong without each rule:

- a scan nobody declared, or one declared by another device, would buy the
  holder of the table at a past minute a pack;
- one declaration could serve many scans -- the cap is the count;
- a resend of a written scan would be told «час сервера» once its declaration
  was spent, for a time it was in fact given;
- the tablet's beat, which has no outbox, would be a second door to declare;
- a trusted time on a day already shipped to Drive would change the day's
  output without the office ever learning the file is stale (card «В-65» ★ a).
"""

import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy import text as sa_text

import services.production_service as production
from core.redis_client import redis_client
from core.security import create_access_token, kiosk_password_fingerprint
from core.serials import mint_serial
from core.timeutils import now_kyiv, to_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    Shift,
    StageEvent,
    Workplace,
    WorkplaceBinding,
)
from services import exported_day, scan_replay
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
KIOSK_PASSWORD = "оголошена-черга"
DEVICE = "page-declared-01"
OTHER_DEVICE = "page-declared-02"
# The page's kiosk cookie's `tid`, the device the server knows («СК-27»).
TID = "declared-tid-01"
TABLET = "a1b2c3d4e5f60719"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
def told(monkeypatch):
    """The days a scan marked, instead of the supervisors' Telegram."""
    marked: list[exported_day.Correction] = []

    async def note(db, correction) -> None:
        marked.append(correction)

    monkeypatch.setattr(exported_day, "tell_day_marked", note)
    return marked


@pytest_asyncio.fixture(autouse=True)
async def clean_counts():
    async def wipe() -> None:
        for prefix in (
            "scan_refusals:*",
            "scan_refusals_kept:*",
            "rl:production_scan*",
            "rl:pc_beat*",
            "rl:tablet_beat*",
            "pc:*",
            "station:lastbeat:d_*",
            "station:gaps:d_*",
            "station:declared:d_*",
            "station:seen:d_*",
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


async def make_workplace(db, kind: str = "welding") -> Workplace:
    workplace = Workplace(
        code=f"d_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_unit(db, *, stage: str = "assembled") -> BatteryUnit:
    battery = BatteryConfig(name=f"PRO-DC-{uuid.uuid4().hex[:8]}", norm=1)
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


async def the_event(db, unit) -> StageEvent:
    [event] = (await db.execute(select(StageEvent).where(StageEvent.unit_id == unit.id))).scalars()
    return event


def queued(minutes: int, *, device: str | None = DEVICE) -> dict:
    """One held beep as the outbox sends it, `minutes` old."""
    beep = {
        "client_id": str(uuid.uuid4()),
        "scanned_at": (now_kyiv() - timedelta(minutes=minutes)).isoformat(),
    }
    if device is not None:
        beep["device_id"] = device
    return beep


async def outage(
    table,
    *,
    hours: int = 3,
    declares: tuple[dict, ...] = (),
    device: str = DEVICE,
    closed: bool = True,
) -> None:
    """Two beats `hours` ago, silence, and -- when `closed` -- the beat that declares the queue.

    The page's `tid` beat for the table before the silence began («СК-27»).
    """
    now = now_kyiv()
    start = now - timedelta(hours=hours)
    await scan_replay.record_contact(table.code, start - timedelta(minutes=1), tid=TID)
    await scan_replay.record_contact(table.code, start, tid=TID)
    if closed:
        await scan_replay.record_contact(
            table.code,
            now - timedelta(seconds=30),
            device_id=device,
            tid=TID,
            declared=[uuid.UUID(beep["client_id"]) for beep in declares],
        )


async def scan(client, unit, table, beep: dict):
    return await client.post(
        f"{API}/scan",
        json={"serial": unit.serial, "workplace_code": table.code, **beep},
        headers=station(table.code),
    )


async def declared_ids(table) -> set[str]:
    return set(await redis_client.hkeys(f"station:declared:{table.code}"))


def stored_at_the_bench(event: StageEvent, beep: dict) -> bool:
    bench = beep["scanned_at"]
    return abs((to_kyiv(event.scanned_at) - to_kyiv_iso(bench)).total_seconds()) < 1


def to_kyiv_iso(value: str):
    from datetime import datetime

    return to_kyiv(datetime.fromisoformat(value))


# --------------------------------------------------------------------------
# The trust rule
# --------------------------------------------------------------------------


async def test_a_declared_scan_from_the_declaring_device_keeps_its_bench_time(client, db):
    table = await make_workplace(db)
    unit = await make_unit(db)
    await db.commit()
    beep = queued(40)
    await outage(table, declares=(beep,))

    resp = await scan(client, unit, table, beep)

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["time_corrected"] is False
    assert stored_at_the_bench(await the_event(db, unit), beep)
    # One declaration serves one scan: it is spent.
    assert await declared_ids(table) == set()


async def test_a_scan_declared_by_another_device_gets_the_arrival_time(client, db):
    table = await make_workplace(db)
    unit = await make_unit(db)
    await db.commit()
    beep = queued(40, device=OTHER_DEVICE)
    await outage(table, declares=(beep,), device=DEVICE)
    before = now_kyiv()

    resp = await scan(client, unit, table, beep)

    assert resp.json()["data"]["time_corrected"] is True
    assert (await the_event(db, unit)).scanned_at >= before - timedelta(seconds=1)
    # Not spent: the declaring device may still send it.
    assert await declared_ids(table) == {beep["client_id"]}


async def test_an_undeclared_scan_gets_the_arrival_time(client, db):
    table = await make_workplace(db)
    unit = await make_unit(db)
    await db.commit()
    await outage(table, declares=(queued(50),))
    beep = queued(40)
    before = now_kyiv()

    resp = await scan(client, unit, table, beep)

    assert resp.json()["data"]["time_corrected"] is True
    assert (await the_event(db, unit)).scanned_at >= before - timedelta(seconds=1)


async def test_a_declared_scan_without_a_device_id_gets_the_arrival_time(client, db):
    table = await make_workplace(db)
    unit = await make_unit(db)
    await db.commit()
    beep = queued(40, device=None)
    await outage(table, declares=(beep,))

    resp = await scan(client, unit, table, beep)

    assert resp.json()["data"]["time_corrected"] is True


async def test_a_declaration_without_a_closed_gap_buys_nothing(client, db):
    table = await make_workplace(db)
    unit = await make_unit(db)
    await db.commit()
    beep = queued(40)
    # The silence never closed: no beat after it -- the declaration came first.
    await scan_replay.record_contact(
        table.code,
        now_kyiv() - timedelta(hours=3),
        device_id=DEVICE,
        tid=TID,
        declared=[uuid.UUID(beep["client_id"])],
    )
    before = now_kyiv()

    resp = await scan(client, unit, table, beep)

    assert resp.json()["data"]["time_corrected"] is True
    assert (await the_event(db, unit)).scanned_at >= before - timedelta(seconds=1)


async def test_a_declaration_made_before_the_silence_closed_buys_nothing(client, db):
    table = await make_workplace(db)
    unit = await make_unit(db)
    await db.commit()
    beep = queued(40)
    now = now_kyiv()
    # Declared by the beat before the outage, then a silence closed by a beat
    # that declared nothing: the declaration predates the gap.
    await scan_replay.record_contact(
        table.code,
        now - timedelta(hours=3),
        device_id=DEVICE,
        tid=TID,
        declared=[uuid.UUID(beep["client_id"])],
    )
    await scan_replay.record_contact(
        table.code, now - timedelta(seconds=30), device_id=DEVICE, tid=TID
    )

    resp = await scan(client, unit, table, beep)

    assert resp.json()["data"]["time_corrected"] is True


async def test_two_declarations_buy_two_backdated_scans_and_the_third_is_at_the_arrival(client, db):
    table = await make_workplace(db)
    units = [await make_unit(db) for _ in range(3)]
    await db.commit()
    first, second, third = queued(50), queued(45), queued(40)
    await outage(table, declares=(first, second))
    before = now_kyiv()

    answers = [
        await scan(client, unit, table, beep)
        for unit, beep in zip(units, (first, second, third), strict=True)
    ]

    assert [r.json()["data"]["time_corrected"] for r in answers] == [False, False, True]
    assert stored_at_the_bench(await the_event(db, units[0]), first)
    assert stored_at_the_bench(await the_event(db, units[1]), second)
    assert (await the_event(db, units[2])).scanned_at >= before - timedelta(seconds=1)
    # Both spent; the read itself now says no for either.
    assert await declared_ids(table) == set()
    clock = await scan_replay.read_clock(
        table.code,
        uuid.UUID(first["client_id"]),
        to_kyiv_iso(first["scanned_at"]),
        None,
        device_id=DEVICE,
    )
    assert clock is not None and not clock.taken and clock.corrected


async def test_the_resend_of_a_written_scan_answers_the_original_whatever_the_declaration(
    client, db, make_worker
):
    table = await make_workplace(db)
    welder = await make_worker(full_name="Савчук Тарас")
    await bind(db, table, welder, since=timedelta(hours=4))
    unit = await make_unit(db)
    await db.commit()
    beep = queued(40)
    await outage(table, declares=(beep,))

    first = await scan(client, unit, table, beep)
    # The declaration is spent; the same beep again, and from another device too.
    again = await scan(client, unit, table, beep)
    foreign = await scan(client, unit, table, {**beep, "device_id": OTHER_DEVICE})

    one = first.json()["data"]
    for resp in (again, foreign):
        data = resp.json()["data"]
        assert resp.status_code == 200
        assert data["replayed"] is True
        assert data["event"]["id"] == one["event"]["id"]
        assert data["time_corrected"] is False
        assert data["credited"] == one["credited"]
    assert stored_at_the_bench(await the_event(db, unit), beep)


# --------------------------------------------------------------------------
# The declaration on the wire
# --------------------------------------------------------------------------


async def test_the_pc_beat_declares_its_outbox_for_72_hours(client, db):
    table = await make_workplace(db)
    await db.commit()
    held = [str(uuid.uuid4()) for _ in range(3)]

    resp = await client.post(
        f"{API}/station/{table.code}/pc-beat",
        json={"device_id": DEVICE, "outbox": 3, "outbox_ids": held},
        headers=station(table.code),
    )

    assert resp.status_code == 200, resp.text
    key = f"station:declared:{table.code}"
    stored = await redis_client.hgetall(key)
    assert set(stored) == set(held)
    # «СК-27»: three fields -- the page's id, the cookie's `tid`, the stamp.
    assert all(value.startswith(f"{DEVICE} {TID} ") for value in stored.values())
    ttl = await redis_client.ttl(key)
    assert 72 * 3600 - 10 <= ttl <= 72 * 3600


async def test_the_pc_beat_takes_an_empty_list_and_refuses_more_than_the_cap(client, db):
    table = await make_workplace(db)
    await db.commit()

    empty = await client.post(
        f"{API}/station/{table.code}/pc-beat",
        json={"device_id": DEVICE, "outbox_ids": []},
        headers=station(table.code),
    )
    full = await client.post(
        f"{API}/station/{table.code}/pc-beat",
        json={"device_id": DEVICE, "outbox_ids": [str(uuid.uuid4()) for _ in range(500)]},
        headers=station(table.code),
    )
    over = await client.post(
        f"{API}/station/{table.code}/pc-beat",
        json={"device_id": DEVICE, "outbox_ids": [str(uuid.uuid4()) for _ in range(501)]},
        headers=station(table.code),
    )

    assert empty.status_code == 200 and full.status_code == 200
    assert over.status_code == 422
    assert len(await declared_ids(table)) == 500


async def test_the_tablet_beat_declares_nothing(client, db, monkeypatch):
    table = await make_workplace(db)
    await db.commit()
    seen: list[dict] = []
    original = scan_replay.record_contact

    async def spy(code, now=None, **kwargs):
        seen.append(kwargs)
        await original(code, now, **kwargs)

    monkeypatch.setattr(scan_replay, "record_contact", spy)

    resp = await client.post(
        f"{API}/station/{table.code}/tablet",
        json={"device_id": TABLET, "outbox_ids": [str(uuid.uuid4())]},
        headers=station(table.code),
    )

    assert resp.status_code == 200, resp.text
    assert seen == [{}]
    assert await declared_ids(table) == set()


# --------------------------------------------------------------------------
# A trusted time on a day already exported (card «В-65» ★ a)
# --------------------------------------------------------------------------


async def exported_shift(db, beep: dict) -> Shift:
    shift = Shift(date=to_kyiv_iso(beep["scanned_at"]).date(), status="exported")
    db.add(shift)
    await db.flush()
    return shift


async def lines(db, action: str, like: str) -> list[AdminActionLog]:
    rows = await db.execute(
        select(AdminActionLog).where(
            AdminActionLog.action_type == action, AdminActionLog.description.like(like)
        )
    )
    return list(rows.scalars().all())


async def test_a_trusted_time_on_an_exported_day_is_written_and_marks_the_day(
    client, db, make_worker, told
):
    table = await make_workplace(db)
    welder = await make_worker(full_name="Литвин Ольга")
    await bind(db, table, welder, since=timedelta(hours=4))
    unit = await make_unit(db)
    beep = queued(90)
    shift = await exported_shift(db, beep)
    await db.commit()
    await outage(table, declares=(beep,))

    resp = await scan(client, unit, table, beep)

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["time_corrected"] is False
    assert data["credited"]["worker_id"] == welder.id
    assert stored_at_the_bench(await the_event(db, unit), beep)
    # The mark «Х-9» sets: the day back to `closed` for a correction, journalled.
    await db.refresh(shift)
    assert shift.status == "closed" and shift.reopened_at is not None
    day = to_kyiv_iso(beep["scanned_at"]).strftime("%d.%m.%Y")
    [unlock] = await lines(db, "Табель", f"Розблокував вивантажений табель за {day}%")
    assert unlock.admin_name == production.SYSTEM_ACTOR
    assert f"скан {unit.serial} із черги пристрою" in unlock.description
    # The same holder still at the table: no credit line, so a line of its own.
    [line] = await lines(db, production.JOURNAL_ACTION, f"Скан {unit.serial} %")
    assert line.admin_name == production.SYSTEM_ACTOR
    assert day in line.description
    assert line.description.endswith("позначено «змінено після вивантаження»")
    assert [c.work_date for c in told] == [shift.date]


async def test_on_an_exported_day_the_credit_line_says_the_day_was_exported(
    client, db, make_worker
):
    table = await make_workplace(db)
    gone = await make_worker(full_name="Кравець Іван")
    there = await make_worker(full_name="Мороз Дарина")
    await bind(db, table, gone, since=timedelta(hours=3), until=timedelta(minutes=60))
    await bind(db, table, there, since=timedelta(minutes=30))
    unit = await make_unit(db)
    beep = queued(90)
    await exported_shift(db, beep)
    await db.commit()
    await outage(table, declares=(beep,))

    resp = await scan(client, unit, table, beep)

    assert resp.json()["data"]["credited"]["worker_id"] == gone.id
    [line] = await lines(db, production.JOURNAL_ACTION, f"Скан {unit.serial} %")
    assert line.description.startswith(f"Скан {unit.serial} зараховано Кравець Іван за прив'язкою")
    assert "за столом зараз Мороз Дарина; день " in line.description
    assert line.description.endswith("уже вивантажено - позначено «змінено після вивантаження»")


async def test_an_untrusted_time_on_an_exported_day_marks_nothing(client, db, told):
    table = await make_workplace(db)
    unit = await make_unit(db)
    beep = queued(90)
    shift = await exported_shift(db, beep)
    await db.commit()
    # A silence, but the scan was never declared: stored at the arrival, today.
    await outage(table)

    resp = await scan(client, unit, table, beep)

    assert resp.json()["data"]["time_corrected"] is True
    # Only a trusted bench time marks a shipped day; an arrival never does.
    await db.refresh(shift)
    assert shift.status == "exported"
    assert told == []
