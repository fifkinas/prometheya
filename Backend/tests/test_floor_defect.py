"""«Брак» at a work table and on the holder's phone («КЯ-1», 25.10.2026).

A welder or a solderer who picks up a bad pack records it at their own table:
a `tested_defect` event with source `found`, the table, its holder, the pass,
the reason and the stage. The stage may be the table's own or one before it.
The event is nobody's testing work — norms, productivity, the tempo and the
board leave it out — while the producer of the named stage is charged exactly
as for a verdict («П-5»), and the shelf and the timeline name the table.

Every refusal sentence is asserted verbatim: the station shows `detail` as it is.
"""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy import text as sa_text

import services.production_service as production
from core import tempo
from core.errors import ConflictError, ValidationError
from core.redis_client import redis_client
from core.security import FLOOR_PROOF_REFUSAL, create_kiosk_token
from core.serials import mint_serial
from core.timeutils import now_kyiv, today_kyiv
from database.models import BatteryConfig, BatteryUnit, DefectReason, StageEvent, Workplace
from services import norms_service, production_reads, productivity, scan_refusals
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
WAN = {"X-Forwarded-For": "203.0.113.7"}
KIOSK_PASSWORD = "брак-на-столі"
UNATTRIBUTED = (
    "Стіл не закріплений - виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном."
)
AT_TESTING = "На столі ВТК брак ставлять на екрані столу: спершу «Брак», потім скан виробу."
IN_DEFECT = "Виріб у браку. Бригадир відкриває його на повторний прохід."
SCRAPPED = "Виріб списаний - сканування не зараховується."
NOT_WELDED = "Цей виріб ще не зварений. Спершу зварювання."
NOT_BOUND = "Ви не закріплені за жодним столом. Відскануйте QR столу своїм телефоном."


def wrong_stage(allowed: str) -> str:
    return f"На цьому столі етап браку - лише: {allowed}. Виберіть етап, на якому пакет зіпсували."


def past_table(serial: str) -> str:
    return (
        f"Пакет {serial} уже пройшов цей стіл - брак ставить стіл, на якому пакет зараз, "
        "а після ВТК - ВТК або панель «Виробництво»."
    )


def not_reached(serial: str, stage: str) -> str:
    return f"Пакет {serial} ще не пройшов етап «{stage}» - виберіть етап, який він уже пройшов."


def blank(serial: str) -> str:
    return (
        f"Номер {serial} - ще не зібраний пакет: етикетку надруковано, але на столі збирання "
        "її не сканували. Брак ставлять на зібраний пакет; "
        "якщо номер набрано помилково - перевірте етикетку."
    )


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest_asyncio.fixture(autouse=True)
async def fresh_budgets():
    """The route tests spend the scan and phone buckets; each test starts full."""
    for prefix in ("rl:production_scan*", "rl:my_table_units*", "scan_refusals:*"):
        async for key in redis_client.scan_iter(prefix):
            await redis_client.delete(key)


def station() -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


async def make_workplace(db, kind: str | None) -> Workplace:
    workplace = Workplace(
        code=f"d_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-FD-{uuid.uuid4().hex[:8]}", norm=4)
    db.add(battery)
    await db.flush()
    return battery


async def make_unit(db, stage: str = "assembled", rework_pass: int = 1) -> BatteryUnit:
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=(await make_battery(db)).id,
        current_stage=stage,
        rework_pass=rework_pass,
        created_at=now_kyiv(),
    )
    db.add(unit)
    await db.flush()
    return unit


async def make_reason(db) -> str:
    reason = DefectReason(code=f"Пробій {uuid.uuid4().hex[:6]}")
    db.add(reason)
    await db.flush()
    return reason.code


async def found_event(db, unit: BatteryUnit) -> StageEvent:
    return (
        await db.execute(
            select(StageEvent)
            .where(StageEvent.unit_id == unit.id, StageEvent.stage == "tested_defect")
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


# --------------------------------------------------------------------------
# What it writes
# --------------------------------------------------------------------------


async def test_a_welder_records_a_defect_with_the_table_the_holder_and_the_pass(db, make_worker):
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "welding")
    seat = (await production.bind_worker(db, welder, table.code))["binding"]
    unit = await make_unit(db, rework_pass=2)
    reason = await make_reason(db)

    result = await production.record_floor_defect(db, unit.serial, table.code, reason, "Збірка")

    event = await found_event(db, unit)
    assert event.source == "found"
    assert event.workplace_id == table.id
    assert event.worker_id == welder.id
    assert event.specialization_code == "welder"
    assert event.pass_no == 2
    assert (event.defect_reason, event.defect_stage) == (reason, "Збірка")
    assert result["unit"]["current_stage"] == "defect"
    assert result["unit"]["defect_reason"] == reason
    assert result["event"]["source"] == "found"
    assert result["credited"] == {
        "seat_id": seat["seat_id"],
        "worker_id": welder.id,
        "full_name": welder.full_name,
    }
    assert result["message"] == (
        f"Брак записано: {unit.serial}, {reason}, етап Збірка. Пакет - на полицю браку."
    )


@pytest.mark.parametrize(
    ("kind", "held", "default"),
    [
        ("assembly", "assembled", "Збірка"),
        ("welding", "assembled", "Збірка"),
        ("welding", "welded", "Збірка"),
        ("soldering", "welded", "Зварювання"),
        ("soldering", "soldered", "Зварювання"),
    ],
)
async def test_the_stage_defaults_to_the_one_before_the_table(db, kind, held, default):
    table = await make_workplace(db, kind)
    unit = await make_unit(db, stage=held)

    result = await production.record_floor_defect(db, unit.serial, table.code)

    assert result["unit"]["defect_stage"] == default
    assert result["unit"]["defect_reason"] is None
    assert "без причини" in result["message"]


@pytest.mark.parametrize(
    ("kind", "stage", "allowed"),
    [
        ("assembly", "Зварювання", "Збірка"),
        ("welding", "Паяння", "Збірка, Зварювання"),
        ("welding", "ВТК", "Збірка, Зварювання"),
        ("soldering", "ВТК", "Збірка, Зварювання, Паяння"),
    ],
)
async def test_a_stage_after_the_table_is_refused_with_the_allowed_ones(db, kind, stage, allowed):
    table = await make_workplace(db, kind)
    unit = await make_unit(db)

    with pytest.raises(ValidationError) as refused:
        await production.record_floor_defect(db, unit.serial, table.code, None, stage)

    assert refused.value.detail == wrong_stage(allowed)


@pytest.mark.parametrize(
    ("kind", "held", "stage"),
    [
        ("soldering", "soldered", "Паяння"),
        ("soldering", "welded", "Збірка"),
        ("welding", "welded", "Зварювання"),
    ],
)
async def test_the_tables_own_stage_and_those_before_it_are_accepted(db, kind, held, stage):
    table = await make_workplace(db, kind)
    unit = await make_unit(db, stage=held)

    result = await production.record_floor_defect(db, unit.serial, table.code, None, stage)

    assert result["unit"]["defect_stage"] == stage


async def test_a_free_table_still_writes_the_defect_and_says_nobody_holds_it(db):
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="welded")

    result = await production.record_floor_defect(db, unit.serial, table.code)

    event = await found_event(db, unit)
    assert event.worker_id is None and event.workplace_id == table.id
    assert result["credited"] is None
    assert result["message"].endswith(UNATTRIBUTED)
    assert result["message"].startswith(f"Брак записано: {unit.serial}, без причини")


async def test_the_testing_bench_is_sent_to_its_own_button(db):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db, stage="soldered")

    with pytest.raises(ConflictError) as refused:
        await production.record_floor_defect(db, unit.serial, table.code)

    assert refused.value.detail == AT_TESTING


@pytest.mark.parametrize(
    ("stage", "sentence"),
    [("defect", IN_DEFECT), ("scrapped", SCRAPPED), ("printed", None)],
)
async def test_a_pack_that_cannot_be_put_aside_is_refused(db, stage, sentence):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage=stage)

    with pytest.raises(ConflictError) as refused:
        await production.record_floor_defect(db, unit.serial, table.code)

    assert refused.value.detail == (sentence or blank(unit.serial))


@pytest.mark.parametrize("kind", ["assembly", "welding", "soldering"])
async def test_a_ready_pack_is_vtks_and_no_work_table_puts_it_aside(db, kind):
    table = await make_workplace(db, kind)
    unit = await make_unit(db, stage="ready")

    with pytest.raises(ConflictError) as refused:
        await production.record_floor_defect(db, unit.serial, table.code)

    assert refused.value.detail == past_table(unit.serial)
    assert (await found_event_or_none(db, unit)) is None
    assert unit.current_stage == "ready"


@pytest.mark.parametrize(
    ("kind", "held"),
    [
        ("assembly", "welded"),
        ("assembly", "soldered"),
        ("welding", "soldered"),
    ],
)
async def test_a_pack_already_past_the_table_is_refused(db, make_worker, kind, held):
    # The holder of an earlier table must not charge anybody for a pack that
    # has left it -- held or free, the refusal is the same.
    holder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, kind)
    if kind == "welding":
        await production.bind_worker(db, holder, table.code)
    unit = await make_unit(db, stage=held)

    with pytest.raises(ConflictError) as refused:
        await production.record_floor_defect(db, unit.serial, table.code)

    assert refused.value.detail == past_table(unit.serial)
    assert (await found_event_or_none(db, unit)) is None


async def test_a_pack_short_of_the_table_keeps_the_scans_refusal(db):
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, stage="assembled")

    with pytest.raises(ConflictError) as refused:
        await production.record_floor_defect(db, unit.serial, table.code)

    assert refused.value.detail == NOT_WELDED
    assert (await found_event_or_none(db, unit)) is None


@pytest.mark.parametrize(
    ("kind", "held", "rework_pass", "stage"),
    [
        ("welding", "assembled", 1, "Зварювання"),
        # A second pass starts over: the first pass's weld is not this one's.
        ("welding", "assembled", 2, "Зварювання"),
        ("soldering", "welded", 1, "Паяння"),
    ],
)
async def test_a_stage_the_pack_has_not_reached_is_refused(db, kind, held, rework_pass, stage):
    table = await make_workplace(db, kind)
    unit = await make_unit(db, stage=held, rework_pass=rework_pass)

    with pytest.raises(ConflictError) as refused:
        await production.record_floor_defect(db, unit.serial, table.code, None, stage)

    assert refused.value.detail == not_reached(unit.serial, stage)
    assert (await found_event_or_none(db, unit)) is None
    assert unit.current_stage == held


async def test_an_unknown_reason_is_refused_and_nothing_is_written(db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db)

    with pytest.raises(ValidationError):
        await production.record_floor_defect(db, unit.serial, table.code, "Такої немає")

    count = (
        await db.execute(
            select(StageEvent.id).where(StageEvent.unit_id == unit.id, StageEvent.source == "found")
        )
    ).all()
    assert count == []


# --------------------------------------------------------------------------
# Nobody's testing work; the producer still answers for it
# --------------------------------------------------------------------------


async def test_a_found_defect_counts_for_nobody_and_charges_the_welder(db, make_worker):
    welder = await make_worker("worker", specialization="welder")
    solderer = await make_worker("worker", specialization="solderer")
    weld_table = await make_workplace(db, "welding")
    solder_table = await make_workplace(db, "soldering")
    await production.bind_worker(db, welder, weld_table.code)
    unit = await make_unit(db)
    await production.record_scan(db, unit.serial, weld_table.code)
    await production.bind_worker(db, solderer, solder_table.code)

    await production.record_floor_defect(db, unit.serial, solder_table.code, None, "Зварювання")

    today = today_kyiv()
    start, end = norms_service.day_bounds(today)

    # The board: no «Перевірено» for the solderer, the welder charged.
    board = await production_reads.dashboard(db, today)
    rows = {row["worker_id"]: row for row in board["people"]}
    assert rows[solderer.id]["counts"]["tested_defect"] == 0
    assert rows[welder.id]["defects_made"] == 1
    assert rows[welder.id]["counts"]["welded"] == 1
    # Not a scan nobody was bound for, either.
    assert board["unattributed"] == 0

    [made] = [
        d for d in await production_reads.defects_made(db, start, end) if d["serial"] == unit.serial
    ]
    assert made["made_by_id"] == welder.id
    assert made["found_by_name"] == solderer.full_name

    # The person's day lists it and counts nothing for it.
    day = await production_reads.worker_day(db, solderer.id, today)
    assert day is not None
    assert day["counts"]["tested_defect"] == 0
    assert [e["source"] for e in day["events"]] == ["found"]

    # The norm has no testing task for him.
    norms = await norms_service.day_norms(db, today, [solderer.id])
    assert [task["task"] for task in norms[solderer.id]["tasks"]] == []

    # Productivity has no row for him at all.
    people = await productivity.people(db, today, today)
    assert solderer.id not in {p["worker_id"] for p in people}


def test_the_tempo_never_times_a_found_defect():
    from datetime import datetime

    event = tempo.TempoEvent(
        key=1,
        stage="tested_defect",
        workplace_id=7,
        scanned_at=datetime(2026, 10, 25, 10, 0, tzinfo=now_kyiv().tzinfo),
        source="found",
    )
    verdict = tempo.TempoEvent(**{**event.__dict__, "source": "station"})

    assert tempo.family_of(event) is None
    assert tempo.family_of(verdict) == "testing"


async def test_the_shelf_and_the_timeline_name_the_table(db, make_worker):
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, welder, table.code)
    unit = await make_unit(db)

    await production.record_floor_defect(db, unit.serial, table.code)

    shelf = {
        row["serial"]: row
        for row in (await production_reads.dashboard(db, today_kyiv()))["defect_shelf"]
    }
    assert shelf[unit.serial]["found_at_table"] == table.label_uk
    assert shelf[unit.serial]["found_by_name"] == welder.full_name

    timeline = await production_reads.unit_timeline(db, unit.serial)
    [event] = timeline["events"]
    assert event["source"] == "found"
    assert event["workplace_label"] == table.label_uk
    assert event["worker_name"] == welder.full_name
    # «КЯ-10»: by id too, so «Зарахувати іншому» leaves this person out.
    assert event["worker_id"] == welder.id


async def test_a_testing_verdict_on_the_shelf_names_no_table(db, make_worker):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db, stage="soldered")

    await production.record_test_result(db, unit.serial, table.code, "defect")

    shelf = {
        row["serial"]: row
        for row in (await production_reads.dashboard(db, today_kyiv()))["defect_shelf"]
    }
    assert shelf[unit.serial]["found_at_table"] is None


# --------------------------------------------------------------------------
# The two doors
# --------------------------------------------------------------------------


async def test_the_station_door_answers_the_scan_shape(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="welded")
    await db.commit()

    resp = await client.post(
        f"{API}/defect",
        json={"serial": unit.serial, "workplace_code": table.code, "defect_stage": "Зварювання"},
        headers=station(),
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["event"]["stage"] == "tested_defect"
    assert data["event"]["source"] == "found"
    assert data["unit"]["defect_stage"] == "Зварювання"


async def test_a_refusal_at_the_station_door_is_counted_for_the_table(client, db):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db, stage="soldered")
    await db.commit()

    resp = await client.post(
        f"{API}/defect",
        json={"serial": unit.serial, "workplace_code": table.code},
        headers=station(),
    )

    assert resp.status_code == 409 and resp.json()["detail"] == AT_TESTING
    counted = (await scan_refusals.read([table.code]))[table.code]
    assert counted["by_reason"] == {"stage": 1}


async def test_the_station_door_needs_the_kiosk_cookie(client, db, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    table = await make_workplace(db, "welding")
    unit = await make_unit(db)
    await db.commit()

    resp = await client.post(
        f"{API}/defect", json={"serial": unit.serial, "workplace_code": table.code}
    )

    assert resp.status_code == 401
    assert (await found_event_or_none(db, unit)) is None


async def found_event_or_none(db, unit: BatteryUnit) -> StageEvent | None:
    return (
        await db.execute(
            select(StageEvent).where(StageEvent.unit_id == unit.id, StageEvent.source == "found")
        )
    ).scalar_one_or_none()


async def test_the_phone_records_a_defect_at_its_own_table(client, db, make_worker, device_cookie):
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, welder, table.code)
    unit = await make_unit(db)
    await db.commit()

    resp = await client.post(
        f"{API}/my-table/defect", json={"serial": unit.serial}, headers=await device_cookie(welder)
    )

    assert resp.status_code == 200, resp.text
    event = await found_event(db, unit)
    assert (event.worker_id, event.workplace_id, event.source) == (welder.id, table.id, "found")
    assert event.defect_stage == "Збірка"


async def test_the_phone_needs_a_table_and_a_fresh_table_code(
    client, db, make_worker, device_cookie, unproved_cookie
):
    worker = await make_worker("worker")
    unit = await make_unit(db)
    await db.commit()

    unbound = await client.post(
        f"{API}/my-table/defect", json={"serial": unit.serial}, headers=await device_cookie(worker)
    )
    # «СК-24»: the network is no longer the proof -- a device no table's
    # code proved today is refused wherever it stands.
    unproved = await client.post(
        f"{API}/my-table/defect",
        json={"serial": unit.serial},
        headers={**await unproved_cookie(worker), **WAN},
    )

    assert unbound.status_code == 409 and unbound.json()["detail"] == NOT_BOUND
    assert unproved.status_code == 403 and unproved.json()["detail"] == FLOOR_PROOF_REFUSAL
    assert (await found_event_or_none(db, unit)) is None


async def test_the_phone_reads_the_reasons_with_its_own_cookie(
    client, db, make_worker, device_cookie, unproved_cookie
):
    """«КЯ-10» (F1): the phone's «Брак» read the station's list and got a 401."""
    worker = await make_worker("worker", specialization="welder")
    reason = DefectReason(code=f"Причина {uuid.uuid4().hex[:6]}", display_order=1)
    db.add(reason)
    await db.commit()

    signed_in = await client.get(
        f"{API}/my-table/defect-reasons", headers=await device_cookie(worker)
    )
    anonymous = await client.get(f"{API}/my-table/defect-reasons")
    from_outside = await client.get(
        f"{API}/my-table/defect-reasons", headers={**await device_cookie(worker), **WAN}
    )
    unproved = await client.get(
        f"{API}/my-table/defect-reasons", headers=await unproved_cookie(worker)
    )
    kiosk_only = await client.get(f"{API}/my-table/defect-reasons", headers=station())

    assert signed_in.status_code == 200, signed_in.text
    codes = [r["code"] for r in signed_in.json()["data"]["reasons"]]
    assert reason.code in codes
    assert anonymous.status_code == 401
    # «СК-24»: a proved phone off the plant's network reads; an unproved one does not.
    assert from_outside.status_code == 200, from_outside.text
    assert unproved.status_code == 403 and unproved.json()["detail"] == FLOOR_PROOF_REFUSAL
    assert kiosk_only.status_code == 401


async def test_the_station_list_keeps_its_kiosk_gate(
    client, db, monkeypatch, make_worker, auth_cookie
):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    worker = await make_worker("worker")
    await db.commit()

    by_cookie = await client.get(f"{API}/defect-reasons", headers=auth_cookie(worker))
    by_kiosk = await client.get(f"{API}/defect-reasons", headers=station())

    assert by_cookie.status_code == 401
    assert by_kiosk.status_code == 200, by_kiosk.text


async def test_the_new_source_is_a_schema_value_and_a_stranger_is_not(db):
    unit = await make_unit(db)
    await db.execute(
        sa_text(
            "INSERT INTO stage_events (unit_id, stage, pass_no, source) "
            "VALUES (:u, 'tested_defect', 1, 'found')"
        ),
        {"u": unit.id},
    )
    with pytest.raises(Exception, match="ck_stage_events_source"):
        async with db.begin_nested():
            await db.execute(
                sa_text(
                    "INSERT INTO stage_events (unit_id, stage, pass_no, source) "
                    "VALUES (:u, 'tested_defect', 1, 'phone')"
                ),
                {"u": unit.id},
            )
