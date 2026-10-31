"""
A backdated scan is believed only from the device the server knows («СК-27», 31.10.2026).

The automated review of `f1c3be57` (finding 1, MEDIUM; plan P-46, card «В-67»
★ a′): the declaration was keyed by `device_id`, the page's own word, so a
holder of any kiosk cookie on the LAN could declare up to 500 ids a beat for
ANY table and backdate that many scans into its last closed silence --
credited by the binding in force then. The identity the page cannot forge is
the kiosk cookie's `tid` (`core.security.kiosk_device_id`). What would go
wrong without each rule:

- a declaration made under one cookie would buy a scan sent under another;
- a cookie that first beat for the table only after the silence -- the
  device that was never there -- would backdate into it;
- a first-seen stamp overwritten by the next beat would be the post-outage
  beat, and nobody would ever be seen before a silence (or everybody would);
- a stack with no kiosk password lets every device through the gate, and a
  bench time believed there is believed from anybody;
- two sends of one beep that miss each other's row would answer the second
  with a 500 instead of the replay (finding 3).
"""

import uuid
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy import text as sa_text

import services.production_service as production
from core.redis_client import redis_client
from core.security import create_access_token, kiosk_device_id, kiosk_password_fingerprint
from core.serials import mint_serial
from core.timeutils import now_kyiv, to_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    StageEvent,
    Workplace,
    WorkplaceBinding,
)
from services import scan_replay
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
KIOSK_PASSWORD = "відомий-пристрій"
DEVICE = "page-known-0001"
TID = "known-tid-0001"
OTHER_TID = "known-tid-0002"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest_asyncio.fixture(autouse=True)
async def clean_keys():
    async def wipe() -> None:
        for prefix in (
            "scan_refusals:*",
            "scan_refusals_kept:*",
            "rl:production_scan*",
            "rl:pc_beat*",
            "pc:*",
            "station:lastbeat:k_*",
            "station:gaps:k_*",
            "station:declared:k_*",
            "station:seen:k_*",
            "scan:chainwait:*",
        ):
            async for key in redis_client.scan_iter(prefix):
                await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


def kiosk_token(tid: str | None = TID, table: str | None = None) -> str:
    """A kiosk cookie; `tid=None` is one minted before the claim existed (legacy).

    `table` is the «СК-28» bond (`tbl`): the table whose lock card minted it.
    """
    claims = {"sub": "kiosk", "typ": "kiosk", "kiosk_ver": kiosk_password_fingerprint()}
    if tid is not None:
        claims["tid"] = tid
    if table is not None:
        claims["tbl"] = table
    return create_access_token(claims, expires_delta=timedelta(hours=1))


def cookie(token: str) -> dict:
    return {"Cookie": f"kiosk_token={token}"}


async def make_workplace(db) -> Workplace:
    workplace = Workplace(
        code=f"k_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_unit(db) -> BatteryUnit:
    battery = BatteryConfig(name=f"PRO-DC-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(battery)
    await db.flush()
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=battery.id,
        current_stage="assembled",
        rework_pass=1,
        created_at=now_kyiv(),
    )
    db.add(unit)
    await db.flush()
    return unit


def queued(minutes: int) -> dict:
    return {
        "client_id": str(uuid.uuid4()),
        "scanned_at": (now_kyiv() - timedelta(minutes=minutes)).isoformat(),
        "device_id": DEVICE,
    }


async def outage(
    table,
    beep: dict,
    *,
    before_tid: str | None = TID,
    declare_tid: str = TID,
) -> None:
    """Beats by `before_tid` until three hours ago, silence, and the beat that declares `beep`."""
    now = now_kyiv()
    start = now - timedelta(hours=3)
    await scan_replay.record_contact(table.code, start - timedelta(minutes=1), tid=before_tid)
    await scan_replay.record_contact(table.code, start, tid=before_tid)
    await scan_replay.record_contact(
        table.code,
        now - timedelta(seconds=30),
        device_id=DEVICE,
        tid=declare_tid,
        declared=[uuid.UUID(beep["client_id"])],
    )


async def scan(client, unit, table, beep: dict, headers: dict | None):
    return await client.post(
        f"{API}/scan",
        json={"serial": unit.serial, "workplace_code": table.code, **beep},
        headers=headers or {},
    )


async def events_of(db, unit) -> list[StageEvent]:
    rows = await db.execute(select(StageEvent).where(StageEvent.unit_id == unit.id))
    return list(rows.scalars().all())


def at_the_bench(event: StageEvent, beep: dict) -> bool:
    bench = to_kyiv(datetime.fromisoformat(beep["scanned_at"]))
    return abs((to_kyiv(event.scanned_at) - bench).total_seconds()) < 1


# --------------------------------------------------------------------------
# The trust rule
# --------------------------------------------------------------------------


async def test_a_scan_declared_under_one_cookie_and_sent_under_another_gets_the_arrival(client, db):
    table = await make_workplace(db)
    unit = await make_unit(db)
    await db.commit()
    beep = queued(40)
    await outage(table, beep, declare_tid=TID)
    # The other cookie was at the table before the silence too: only the tid differs.
    await scan_replay.record_contact(table.code, now_kyiv() - timedelta(hours=4), tid=OTHER_TID)
    before = now_kyiv()

    resp = await scan(client, unit, table, beep, cookie(kiosk_token(OTHER_TID, table.code)))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["time_corrected"] is True
    [event] = await events_of(db, unit)
    assert event.scanned_at >= before - timedelta(seconds=1)
    # Not spent: the declaring device may still send it.
    assert set(await redis_client.hkeys(f"station:declared:{table.code}")) == {beep["client_id"]}


async def test_a_cookie_first_seen_after_the_silence_began_gets_the_arrival(client, db):
    table = await make_workplace(db)
    unit = await make_unit(db)
    await db.commit()
    beep = queued(40)
    # The beats before the silence carried no cookie of this device: its first
    # beat for the table is the one that closed the gap and declared the scan.
    await outage(table, beep, before_tid=None, declare_tid=TID)
    before = now_kyiv()

    resp = await scan(client, unit, table, beep, cookie(kiosk_token(TID, table.code)))

    assert resp.json()["data"]["time_corrected"] is True
    [event] = await events_of(db, unit)
    assert event.scanned_at >= before - timedelta(seconds=1)


async def test_the_device_seen_before_the_silence_keeps_its_bench_time_and_the_journal_line(
    client, db, make_worker
):
    table = await make_workplace(db)
    gone = await make_worker(full_name="Бондар Олег")
    there = await make_worker(full_name="Гуменюк Зоя")
    now = now_kyiv()
    db.add_all(
        [
            WorkplaceBinding(
                workplace_id=table.id,
                worker_id=gone.id,
                bound_at=now - timedelta(hours=4),
                released_at=now - timedelta(minutes=20),
                release_reason="left",
            ),
            WorkplaceBinding(
                workplace_id=table.id, worker_id=there.id, bound_at=now - timedelta(minutes=10)
            ),
        ]
    )
    unit = await make_unit(db)
    await db.commit()
    beep = queued(40)
    await outage(table, beep)

    resp = await scan(client, unit, table, beep, cookie(kiosk_token(TID, table.code)))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["time_corrected"] is False
    assert data["credited"]["worker_id"] == gone.id
    [event] = await events_of(db, unit)
    assert at_the_bench(event, beep)
    [line] = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == production.SYSTEM_ACTOR,
                    AdminActionLog.description.like(f"Скан {unit.serial} %"),
                )
            )
        )
        .scalars()
        .all()
    )
    assert "Бондар Олег" in line and "Гуменюк Зоя" in line


async def test_no_kiosk_password_means_no_bench_time_with_or_without_a_cookie(
    client, db, monkeypatch
):
    table = await make_workplace(db)
    bare, carried = await make_unit(db), await make_unit(db)
    await db.commit()
    first, second = queued(40), queued(35)
    await outage(table, first)
    await scan_replay.record_contact(
        table.code,
        now_kyiv() - timedelta(seconds=20),
        device_id=DEVICE,
        tid=TID,
        declared=[uuid.UUID(second["client_id"])],
    )
    # A stack with no kiosk password: the gate lets any device through.
    token = kiosk_token(TID, table.code)
    monkeypatch.delenv("TABLET_KIOSK_PASSWORD")

    no_cookie = await scan(client, bare, table, first, None)
    with_cookie = await scan(client, carried, table, second, cookie(token))

    for resp in (no_cookie, with_cookie):
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["time_corrected"] is True


async def test_a_legacy_cookie_is_unbound_and_its_rebound_copy_keeps_the_legacy_id(client, db):
    """«СК-28»: a cookie minted before `tid` carries no `tbl` either, so it
    backdates nothing; the copy the server re-mints for it (`tid` = the
    legacy id, `tbl` = the table) is the same device, trusted at that table."""
    table = await make_workplace(db)
    unit = await make_unit(db)
    await db.commit()
    legacy = kiosk_token(None)
    legacy_id = kiosk_device_id(legacy)
    assert legacy_id is not None and legacy_id.startswith("legacy-")
    beep = queued(40)
    await outage(table, beep, before_tid=legacy_id, declare_tid=legacy_id)

    unbound = await scan(client, unit, table, beep, cookie(legacy))
    assert unbound.json()["data"]["time_corrected"] is True

    other_unit = await make_unit(db)
    await db.commit()
    other_beep = queued(30)
    await scan_replay.record_contact(
        table.code,
        now_kyiv() - timedelta(seconds=10),
        device_id=DEVICE,
        tid=legacy_id,
        declared=[uuid.UUID(other_beep["client_id"])],
    )
    rebound = kiosk_token(legacy_id, table.code)
    assert kiosk_device_id(rebound) == legacy_id
    trusted = await scan(client, other_unit, table, other_beep, cookie(rebound))
    assert trusted.json()["data"]["time_corrected"] is False
    [event] = await events_of(db, other_unit)
    assert at_the_bench(event, other_beep)

    # Another legacy cookie is another device, bound or not.
    stranger = create_access_token(
        {
            "sub": "kiosk",
            "typ": "kiosk",
            "kiosk_ver": kiosk_password_fingerprint(),
            "tbl": table.code,
            "n": 2,
        },
        expires_delta=timedelta(hours=2),
    )
    assert kiosk_device_id(stranger) != legacy_id


async def test_a_declaration_from_before_the_rule_has_two_fields_and_never_matches(client, db):
    table = await make_workplace(db)
    unit = await make_unit(db)
    await db.commit()
    beep = queued(40)
    await outage(table, beep)
    # The value a beat wrote before «СК-27»: "{device_id} {stamp}".
    await redis_client.hset(
        f"station:declared:{table.code}",
        beep["client_id"],
        f"{DEVICE} {(now_kyiv() - timedelta(seconds=30)).timestamp()!r}",
    )

    resp = await scan(client, unit, table, beep, cookie(kiosk_token(TID, table.code)))

    assert resp.json()["data"]["time_corrected"] is True


# --------------------------------------------------------------------------
# The record on the wire
# --------------------------------------------------------------------------


async def test_the_first_seen_stamp_survives_later_beats(client, db):
    table = await make_workplace(db)
    await db.commit()
    first = now_kyiv() - timedelta(hours=2)
    await scan_replay.record_contact(table.code, first, tid=TID)
    await scan_replay.record_contact(table.code, first + timedelta(hours=1), tid=TID)

    resp = await client.post(
        f"{API}/station/{table.code}/pc-beat",
        json={"device_id": DEVICE, "outbox_ids": [str(uuid.uuid4())]},
        headers=cookie(kiosk_token(TID, table.code)),
    )

    assert resp.status_code == 200, resp.text
    seen = await redis_client.hgetall(f"station:seen:{table.code}")
    assert seen == {TID: repr(first.timestamp())}
    ttl = await redis_client.ttl(f"station:seen:{table.code}")
    assert 72 * 3600 - 10 <= ttl <= 72 * 3600
    [stored] = (await redis_client.hgetall(f"station:declared:{table.code}")).values()
    assert stored.startswith(f"{DEVICE} {TID} ")


async def test_the_seen_hash_stops_at_its_cap(db):
    code = f"k_{uuid.uuid4().hex[:10]}"
    stamp = now_kyiv() - timedelta(hours=1)
    for n in range(scan_replay.SEEN_MAX + 3):
        await scan_replay.record_contact(code, stamp + timedelta(seconds=n), tid=f"tid-{n:04d}")

    seen = await redis_client.hgetall(f"station:seen:{code}")
    assert len(seen) == scan_replay.SEEN_MAX
    assert f"tid-{scan_replay.SEEN_MAX:04d}" not in seen


async def test_a_beat_without_a_cookie_tid_declares_nothing_and_notes_nobody(db):
    code = f"k_{uuid.uuid4().hex[:10]}"
    await scan_replay.record_contact(code, device_id=DEVICE, declared=[uuid.uuid4()])

    assert await redis_client.hgetall(f"station:declared:{code}") == {}
    assert await redis_client.hgetall(f"station:seen:{code}") == {}


# --------------------------------------------------------------------------
# Two sends of one beep (finding 3)
# --------------------------------------------------------------------------


async def test_a_client_id_written_meanwhile_is_answered_as_the_replay_not_a_500(
    client, db, monkeypatch
):
    table = await make_workplace(db)
    first_unit, second_unit = await make_unit(db), await make_unit(db)
    await db.commit()
    beep = {"client_id": str(uuid.uuid4()), "scanned_at": now_kyiv().isoformat()}
    headers = cookie(kiosk_token(TID, table.code))
    written = await scan(client, first_unit, table, beep, headers)
    assert written.status_code == 200, written.text

    # The second send passed both of its replay checks before the first send's
    # row was there: forced here by letting those two checks miss.
    real = production._replayed
    calls = {"n": 0}

    async def missed_twice(db_, clock, *, scan):
        calls["n"] += 1
        if calls["n"] <= 2:
            return None
        return await real(db_, clock, scan=scan)

    monkeypatch.setattr(production, "_replayed", missed_twice)

    again = await scan(client, second_unit, table, beep, headers)

    assert again.status_code == 200, again.text
    data = again.json()["data"]
    assert data["replayed"] is True
    assert data["event"]["id"] == written.json()["data"]["event"]["id"]
    assert calls["n"] == 3
    count = (
        await db.execute(
            select(func.count())
            .select_from(StageEvent)
            .where(StageEvent.client_id == uuid.UUID(beep["client_id"]))
        )
    ).scalar_one()
    assert count == 1
    assert await events_of(db, second_unit) == []
