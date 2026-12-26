"""
A scan at a welding or soldering table («З-4»): the transition table, who is
credited, and the duplicate sentence.

Driven through the service with the test's session for the rule itself, and
through the route for the shape a station receives. Every refusal sentence is
asserted verbatim: the station shows `detail` as it is, and a sentence that
drifted would be a sentence nobody approved.
"""

import uuid
from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text

import services.production_service as production
from core.errors import ConflictError, NotFoundError, ValidationError
from core.serials import mint_serial
from core.timeutils import KYIV_TZ, now_kyiv
from database.models import BatteryConfig, BatteryUnit, StageEvent, Workplace
from services.ws_manager import manager

pytestmark = pytest.mark.db

NOT_WELDED = "Цей виріб ще не зварений. Спершу зварювання."
NOT_SOLDERED = "Цей виріб ще не пройшов паяння - відправте його на ділянку паяння."
ALREADY_READY = "Цей виріб уже готовий. Для повторної перевірки скануйте на столі ВТК."
IN_DEFECT = "Виріб у браку. Бригадир відкриває його на повторний прохід."
SCRAPPED = "Виріб списаний - сканування не зараховується."
UNATTRIBUTED = (
    "Стіл не закріплений - виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном."
)


def duplicate(time: str, name: str) -> str:
    return (
        f"Цей номер уже відсканований на цьому етапі о {time}, {name}. "
        "Якщо це інший акумулятор - скануйте його власну етикетку; "
        "якщо цей пішов на переробку - бригадир відкриває його на повторний прохід."
    )


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    """No socket is listening; the signals are asserted in test_production_routes.py."""

    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


async def make_workplace(db, kind: str | None, *, active: bool = True) -> Workplace:
    workplace = Workplace(
        code=f"t_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {kind or 'без типу'}",
        is_active=active,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-SCAN-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(battery)
    await db.flush()
    return battery


async def make_unit(
    db, battery: BatteryConfig, stage: str = "assembled", rework_pass: int = 1
) -> BatteryUnit:
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=battery.id,
        current_stage=stage,
        rework_pass=rework_pass,
        created_at=now_kyiv(),
        defect_reason=None,
    )
    db.add(unit)
    await db.flush()
    return unit


async def events_of(db, unit: BatteryUnit) -> list[StageEvent]:
    return list(
        (
            await db.execute(
                select(StageEvent).where(StageEvent.unit_id == unit.id).order_by(StageEvent.id)
            )
        )
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------
# The accepted transitions
# --------------------------------------------------------------------------


async def test_an_assembled_pack_scanned_at_welding_is_welded_and_credits_the_bound_worker(
    db, make_worker
):
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "welding")
    seat = (await production.bind_worker(db, welder, table.code))["binding"]
    unit = await make_unit(db, await make_battery(db))

    result = await production.record_scan(db, unit.serial, table.code)

    assert result["unit"]["current_stage"] == "welded"
    assert result["event"]["stage"] == "welded"
    assert result["event"]["pass_no"] == 1
    assert result["event"]["worker_id"] == welder.id
    assert result["event"]["workplace_code"] == table.code
    assert result["credited"] == {
        "seat_id": seat["seat_id"],
        "worker_id": welder.id,
        "full_name": welder.full_name,
    }
    assert result["message"] == f"Зараховано: {welder.full_name}."


async def test_a_welded_pack_scanned_at_soldering_is_soldered(db):
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, await make_battery(db), stage="welded")

    result = await production.record_scan(db, unit.serial, table.code)

    assert result["unit"]["current_stage"] == "soldered"
    assert result["event"]["stage"] == "soldered"


# --------------------------------------------------------------------------
# The refusals, one row of the contract's table each
# --------------------------------------------------------------------------


async def test_an_assembled_pack_at_soldering_is_told_to_weld_first(db):
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, await make_battery(db))

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == NOT_WELDED
    assert await events_of(db, unit) == []


@pytest.mark.parametrize("stage", ["assembled", "welded"])
async def test_an_unsoldered_pack_at_testing_is_sent_to_soldering(db, stage):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db, await make_battery(db), stage=stage)

    with pytest.raises(ConflictError) as refused:
        await production.record_test_result(db, unit.serial, table.code, "ok")

    assert refused.value.detail == NOT_SOLDERED


@pytest.mark.parametrize("kind", ["welding", "soldering"])
async def test_a_ready_pack_is_refused_at_welding_and_soldering(db, kind):
    table = await make_workplace(db, kind)
    unit = await make_unit(db, await make_battery(db), stage="ready")

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == ALREADY_READY


async def test_the_testing_table_takes_a_ready_pack_for_a_second_check(db):
    """The refusal above sends the pack to the testing table «для повторної перевірки»."""
    table = await make_workplace(db, "testing")
    unit = await make_unit(db, await make_battery(db), stage="ready")

    again = await production.record_test_result(db, unit.serial, table.code, "ok")
    assert again["unit"]["current_stage"] == "ready"

    failed = await production.record_test_result(db, unit.serial, table.code, "defect")
    assert failed["unit"]["current_stage"] == "defect"
    assert [e.stage for e in await events_of(db, unit)] == ["tested_ok", "tested_defect"]


@pytest.mark.parametrize("kind", ["welding", "soldering"])
async def test_a_defect_pack_is_refused_at_welding_and_soldering(db, kind):
    table = await make_workplace(db, kind)
    unit = await make_unit(db, await make_battery(db), stage="defect")

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == IN_DEFECT


@pytest.mark.parametrize("kind", ["welding", "soldering", "testing"])
async def test_a_scrapped_pack_is_refused_at_every_table(db, kind):
    table = await make_workplace(db, kind)
    unit = await make_unit(db, await make_battery(db), stage="scrapped")

    with pytest.raises(ConflictError) as refused:
        if kind == "testing":
            await production.record_test_result(db, unit.serial, table.code, "defect")
        else:
            await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == SCRAPPED


async def test_a_second_scan_names_the_time_and_the_person(db, make_worker, monkeypatch):
    welder = await make_worker("worker", full_name="Зварник Перший")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, welder, table.code)
    unit = await make_unit(db, await make_battery(db))
    monkeypatch.setattr(
        production, "now_kyiv", lambda: datetime(2026, 9, 11, 14, 32, 5, tzinfo=KYIV_TZ)
    )
    await production.record_scan(db, unit.serial, table.code)

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == duplicate("14:32", "Зварник Перший")
    assert len(await events_of(db, unit)) == 1


async def test_a_soldered_pack_back_at_welding_names_its_weld(db, make_worker, monkeypatch):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, await make_battery(db))
    monkeypatch.setattr(production, "now_kyiv", lambda: datetime(2026, 9, 11, 8, 5, tzinfo=KYIV_TZ))
    await production.record_scan(db, unit.serial, table.code)
    unit.current_stage = "soldered"
    await db.flush()

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == duplicate("08:05", "невідомо ким")


async def test_the_unique_index_backstop_answers_the_same_sentence(db, monkeypatch):
    """A pack whose stage cache disagrees with its events reaches the insert.

    The pre-check never sees a duplicate here (the cache says «assembled»), so
    it is the partial unique index that refuses — and the station must still
    read the sentence with the time, not the index's bare one.
    """
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, await make_battery(db))
    monkeypatch.setattr(
        production, "now_kyiv", lambda: datetime(2026, 9, 11, 9, 41, tzinfo=KYIV_TZ)
    )
    await production.record_scan(db, unit.serial, table.code)
    unit.current_stage = "assembled"
    await db.flush()

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == duplicate("09:41", "невідомо ким")
    assert len(await events_of(db, unit)) == 1


# --------------------------------------------------------------------------
# Who is credited
# --------------------------------------------------------------------------


async def test_an_unattributed_scan_is_written_and_says_so(db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, await make_battery(db))

    result = await production.record_scan(db, unit.serial, table.code)

    assert result["credited"] is None
    assert result["message"] == UNATTRIBUTED
    [event] = await events_of(db, unit)
    assert event.worker_id is None
    assert event.specialization_code is None
    assert result["unit"]["current_stage"] == "welded"


async def test_credit_goes_to_whoever_holds_the_table_at_scan_time(db, make_worker):
    first = await make_worker("worker")
    second = await make_worker("worker")
    table = await make_workplace(db, "welding")
    battery = await make_battery(db)
    early = await make_unit(db, battery)
    late = await make_unit(db, battery)
    nobody = await make_unit(db, battery)

    await production.record_scan(db, nobody.serial, table.code)
    await production.bind_worker(db, first, table.code)
    await production.record_scan(db, early.serial, table.code)
    await production.bind_worker(db, second, table.code, displace=True)
    await production.record_scan(db, late.serial, table.code)

    [before] = await events_of(db, nobody)
    [by_first] = await events_of(db, early)
    [by_second] = await events_of(db, late)
    # No retro-credit: the scan before anybody bound stays unpaid.
    assert before.worker_id is None
    assert by_first.worker_id == first.id
    assert by_second.worker_id == second.id


async def test_the_post_is_copied_at_scan_time(db, make_worker):
    worker = await make_worker("worker", specialization="solderer")
    table = await make_workplace(db, "soldering")
    await production.bind_worker(db, worker, table.code)
    unit = await make_unit(db, await make_battery(db), stage="welded")

    await production.record_scan(db, unit.serial, table.code)
    worker.specialization = "welder"
    await db.flush()

    [event] = await events_of(db, unit)
    assert event.specialization_code == "solderer"


# --------------------------------------------------------------------------
# Tables and serials that cannot be scanned at all
# --------------------------------------------------------------------------


async def test_a_plain_scan_at_the_testing_table_points_to_the_buttons(db):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db, await make_battery(db), stage="soldered")

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert "«Готово»" in refused.value.detail
    assert "«Брак»" in refused.value.detail


async def test_the_assembly_table_records_a_blank_as_a_pack(db):
    """«П-1» (20.09.2026): the bench that only minted now also scans.

    Until then this test asserted «На цьому столі не сканують етапи». A serial
    is paper from the moment it is printed; it becomes a pack when somebody
    puts the label on a filled holder and scans it here, and nobody is bound at
    this table, so the event is written with no name on it -- the rule that
    keeps a scan from being skipped for want of a phone.
    """
    table = await make_workplace(db, "assembly")
    unit = await make_unit(db, await make_battery(db), stage="printed")

    result = await production.record_scan(db, unit.serial, table.code)

    assert result["unit"]["current_stage"] == "assembled"
    [event] = await events_of(db, unit)
    assert event.stage == "assembled"
    assert event.worker_id is None


async def test_a_switched_off_table_is_refused(db):
    table = await make_workplace(db, "welding", active=False)
    unit = await make_unit(db, await make_battery(db))

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == (
        f"Стіл «{table.label_uk}» вимкнено. Попросіть керівника зміни увімкнути його."
    )


async def test_an_unknown_table_is_named(db):
    unit = await make_unit(db, await make_battery(db))

    with pytest.raises(NotFoundError) as refused:
        await production.record_scan(db, unit.serial, "no_such_table")

    assert refused.value.detail == "Стіл «no_such_table» не знайдено. Перевірте QR на столі."


async def test_a_short_a_misread_and_an_unknown_serial_each_get_their_sentence(db):
    table = await make_workplace(db, "welding")
    good = mint_serial(987_654_321)
    wrong_digit = good[:-1] + str((int(good[-1]) + 1) % 10)

    with pytest.raises(ValidationError) as short:
        await production.record_scan(db, "12345", table.code)
    assert short.value.detail == "Номер виробу - рівно 10 цифр. Відскануйте етикетку ще раз."

    with pytest.raises(ValidationError) as luhn:
        await production.record_scan(db, wrong_digit, table.code)
    assert luhn.value.detail == (
        f"Номер {wrong_digit} не пройшов перевірку контрольної цифри. "
        "Відскануйте етикетку ще раз або введіть номер уважно."
    )

    with pytest.raises(NotFoundError) as unknown:
        await production.record_scan(db, good + "\n", table.code)
    assert unknown.value.detail == f"Виріб з номером {good} не знайдено. Перевірте етикетку."


# --------------------------------------------------------------------------
# Through the route
# --------------------------------------------------------------------------


async def test_the_station_receives_the_scan_result_in_the_envelope(client, db, make_worker):
    worker = await make_worker("worker")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)
    unit = await make_unit(db, await make_battery(db))

    resp = await client.post(
        "/api/v1/production/scan", json={"serial": unit.serial, "workplace_code": table.code}
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "success"
    data = body["data"]
    # «battery» since «У-4»: the card the station draws under the result line.
    assert set(data) == {"unit", "event", "credited", "message", "battery", "stock_shortage"}
    assert data["stock_shortage"] == []
    assert data["battery"]["id"] == unit.battery_id
    assert data["event"]["source"] == "station"
    assert data["event"]["serial"] == unit.serial
    assert data["message"] == f"Зараховано: {worker.full_name}."


async def test_a_refused_scan_reaches_the_station_as_its_sentence(client, db):
    table = await make_workplace(db, "soldering")
    unit = await make_unit(db, await make_battery(db))

    resp = await client.post(
        "/api/v1/production/scan", json={"serial": unit.serial, "workplace_code": table.code}
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == NOT_WELDED
