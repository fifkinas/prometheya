"""
Minting serials at the assembly table, reprinting one, and the station's screen
(«З-4»).

The printer is replaced by a recorder: what a label looks like is
test_unit_label.py's subject. What is pinned here is the book-keeping around
it — one `nextval` per pack, labels queued before the commit so a printer that
refuses leaves no packs behind, and a reprint that repeats the serial and says
so in the events.
"""

import asyncio
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select

import services.production_service as production
from core.errors import ConflictError, NotFoundError, ValidationError
from core.serials import serial_is_wellformed
from core.timeutils import today_kyiv
from database.config import AsyncSessionLocal
from database.models import BatteryConfig, BatteryUnit, StageEvent, Workplace
from database.models import LabelRun as LabelRunRow
from services import unit_labels
from services.unit_labels import LabelRun
from services.ws_manager import manager

pytestmark = pytest.mark.db

PRINTER_LABEL = "Принтер специфікацій"
NO_CURRENT = (
    "Поточний виріб не вибрано. "
    "Виберіть батарею зі списку або попросіть керівника зміни встановити поточну."
)


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture
def printer(monkeypatch) -> list[tuple[list[str], str, object]]:
    """What would have been queued: (serials, article, made_on) per call.

    Answers what a printer on this server's own USB answers: `printed` is None,
    because nothing there acks and a number nobody measured is not written down.
    """
    calls: list[tuple[list[str], str, object]] = []

    async def queue(db, serials, battery, made_on, printer=None):
        calls.append((list(serials), battery.name, made_on))
        return LabelRun("spec", PRINTER_LABEL, None, [], None)

    monkeypatch.setattr(unit_labels, "queue_unit_labels", queue)
    return calls


async def make_workplace(db, kind: str | None = "assembly") -> Workplace:
    workplace = Workplace(
        code=f"u_{uuid.uuid4().hex[:10]}", station_kind=kind, label_uk=f"Стіл {kind}"
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db, *, active: bool = True) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-UNIT-{uuid.uuid4().hex[:8]}", norm=1, is_active=active)
    db.add(battery)
    await db.flush()
    return battery


async def units_of(db, battery_id: int) -> list[BatteryUnit]:
    return list(
        (await db.execute(select(BatteryUnit).where(BatteryUnit.battery_id == battery_id)))
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------
# Minting
# --------------------------------------------------------------------------


async def test_a_run_mints_distinct_checked_serials_and_queues_one_label_each(db, printer):
    table = await make_workplace(db)
    battery = await make_battery(db)

    result = await production.create_units(db, table.code, battery.id, 3)

    serials = [unit["serial"] for unit in result["units"]]
    assert len(set(serials)) == 3
    assert all(serial_is_wellformed(serial) for serial in serials)
    assert result["printer_label"] == PRINTER_LABEL
    assert result["battery"]["id"] == battery.id
    assert printer == [(serials, battery.name, today_kyiv())]
    stored = await units_of(db, battery.id)
    assert sorted(u.serial for u in stored) == sorted(serials)
    # A run makes paper, not packs: since «П-1» (20.09.2026) the row is born
    # «printed» and becomes «assembled» only when the assembly table scans the
    # label on a filled holder.
    assert {(u.current_stage, u.rework_pass) for u in stored} == {("printed", 1)}


async def test_no_battery_named_takes_the_current_one(db, make_worker, printer):
    lead = await make_worker("shift_lead")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await production.set_current_battery(db, battery.id, lead)

    result = await production.create_units(db, table.code, None, 1)

    assert result["battery"]["id"] == battery.id


async def test_no_battery_and_no_current_one_is_refused_with_the_contracts_sentence(
    db, make_worker, printer
):
    lead = await make_worker("shift_lead")
    table = await make_workplace(db)
    await production.set_current_battery(db, None, lead)

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, None, 1)

    assert refused.value.detail == NO_CURRENT
    assert printer == []


async def test_a_card_out_of_production_is_refused(db, printer):
    table = await make_workplace(db)
    retired = await make_battery(db, active=False)

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, retired.id, 1)

    assert refused.value.detail.startswith(f"Картку «{retired.name}» знято з виробництва.")


@pytest.mark.parametrize("kind", ["welding", "soldering", "testing", None])
async def test_only_the_assembly_table_mints(db, printer, kind):
    table = await make_workplace(db, kind)
    battery = await make_battery(db)

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, battery.id, 1)

    assert refused.value.detail == (
        f"Номери виробів друкують лише на столі складання - це стіл «{table.label_uk}»."
    )


@pytest.mark.parametrize("quantity", [0, -1, 201])
async def test_the_run_is_one_to_two_hundred_labels(db, printer, quantity):
    table = await make_workplace(db)
    battery = await make_battery(db)

    with pytest.raises(ValidationError) as refused:
        await production.create_units(db, table.code, battery.id, quantity)

    assert refused.value.detail == "Кількість етикеток - від 1 до 200 за раз."


async def test_a_printer_that_refuses_leaves_no_packs_behind(db, monkeypatch):
    table = await make_workplace(db)
    battery = await make_battery(db)
    battery_id, code = battery.id, table.code
    # Committed, so the service's rollback cannot take the table and card with it.
    await db.commit()

    async def refuse(db, serials, battery, made_on, printer=None):
        raise HTTPException(status_code=503, detail="Пристрій не існує на сервері.")

    monkeypatch.setattr(unit_labels, "queue_unit_labels", refuse)

    with pytest.raises(HTTPException) as refused:
        await production.create_units(db, code, battery_id, 4)

    assert refused.value.status_code == 503
    assert await units_of(db, battery_id) == []


async def test_whoever_holds_the_assembly_table_is_recorded_as_the_maker(db, make_worker, printer):
    assembler = await make_worker("worker")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await production.bind_worker(db, assembler, table.code)

    await production.create_units(db, table.code, battery.id, 1)

    [unit] = await units_of(db, battery.id)
    assert unit.created_by_id == assembler.id


async def test_two_stations_minting_at_once_get_distinct_serials(printer):
    """Two sessions, two transactions, one sequence. A Python max+1 would collide."""
    async with AsyncSessionLocal() as setup:
        battery = BatteryConfig(name=f"PRO-RACE-{uuid.uuid4().hex[:8]}", norm=1)
        table = Workplace(
            code=f"race_{uuid.uuid4().hex[:8]}", station_kind="assembly", label_uk="Складання"
        )
        setup.add_all([battery, table])
        await setup.commit()
        battery_id, table_id, code = battery.id, table.id, table.code

    async def station() -> dict:
        async with AsyncSessionLocal() as session:
            return await production.create_units(session, code, battery_id, 5)

    try:
        first, second = await asyncio.gather(station(), station())
        serials = [u["serial"] for u in first["units"] + second["units"]]
        assert len(set(serials)) == 10
        assert all(serial_is_wellformed(serial) for serial in serials)
    finally:
        async with AsyncSessionLocal() as cleaner:
            await cleaner.execute(delete(BatteryUnit).where(BatteryUnit.battery_id == battery_id))
            await cleaner.execute(delete(LabelRunRow).where(LabelRunRow.workplace_id == table_id))
            await cleaner.execute(delete(Workplace).where(Workplace.id == table_id))
            await cleaner.execute(delete(BatteryConfig).where(BatteryConfig.id == battery_id))
            await cleaner.commit()


# --------------------------------------------------------------------------
# Reprint
# --------------------------------------------------------------------------


async def test_a_reprint_repeats_the_serial_and_records_the_event(db, printer):
    table = await make_workplace(db)
    battery = await make_battery(db)
    [minted] = (await production.create_units(db, table.code, battery.id, 1))["units"]
    printer.clear()

    result = await production.reprint_unit(db, minted["serial"], table.code)

    # Since «М-1» a reprint answers what the run did, not only where it went:
    # `printed` is None here because a server printer never acks.
    # A reprint is a run of its own, so it answers a row id of its own — the
    # one «Надрукувати решту» would press if this label had not come out.
    run_id = result.pop("run_id")
    assert (
        run_id
        == (
            await db.execute(select(func.max(LabelRunRow.id)).where(LabelRunRow.requested == 1))
        ).scalar_one()
    )
    assert result == {
        "serial": minted["serial"],
        "printer_label": PRINTER_LABEL,
        "printed": None,
        "unprinted": [],
        "detail": None,
    }
    assert printer == [([minted["serial"]], battery.name, today_kyiv())]
    assert len(await units_of(db, battery.id)) == 1
    [event] = (
        (
            await db.execute(
                select(StageEvent).join(BatteryUnit).where(BatteryUnit.serial == minted["serial"])
            )
        )
        .scalars()
        .all()
    )
    assert (event.stage, event.workplace_id, event.source) == ("reprint", table.id, "station")


async def test_a_reprint_of_an_unknown_serial_is_named(db, printer):
    table = await make_workplace(db)

    with pytest.raises(NotFoundError) as refused:
        await production.reprint_unit(db, "0000000000", table.code)

    assert refused.value.detail == "Виріб з номером 0000000000 не знайдено. Перевірте етикетку."


# --------------------------------------------------------------------------
# Through the route, and the station's screen
# --------------------------------------------------------------------------


async def test_the_units_route_answers_the_envelope(client, db, printer):
    table = await make_workplace(db)
    battery = await make_battery(db)

    resp = await client.post(
        "/api/v1/production/units",
        json={"workplace_code": table.code, "battery_id": battery.id, "quantity": 2},
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert set(data) == {
        "units",
        "battery",
        # «У-4»: the order the run was picked by; null on «За виробом».
        "order_id",
        # «У-8»: what the order still needs after the run; null here too.
        "order_left",
        "run_id",
        "printer_label",
        "printed",
        "unprinted",
        "detail",
    }
    assert len(data["units"]) == 2
    assert data["battery"]["name"] == battery.name


async def test_the_station_screen_counts_today_at_its_own_table(db, make_worker, printer):
    """A reprint at the table is a label, not a scan: it is in neither the counts nor last_scan."""
    welder = await make_worker("worker")
    assembly = await make_workplace(db)
    welding = await make_workplace(db, "welding")
    battery = await make_battery(db)
    await production.bind_worker(db, welder, welding.code)
    before = (await db.execute(select(func.count(BatteryUnit.id)))).scalar_one()
    minted = (await production.create_units(db, assembly.code, battery.id, 2))["units"]
    # Since «П-1» (20.09.2026) welding refuses a label no assembly table has
    # scanned, so the pack is assembled first — at the other table, which is
    # why nothing below counts it here.
    await production.record_scan(db, minted[0]["serial"], assembly.code)
    await production.record_scan(db, minted[0]["serial"], welding.code)
    await production.reprint_unit(db, minted[1]["serial"], welding.code)

    view = await production.station_view(db, welding.code)

    assert view["workplace"]["code"] == welding.code
    assert view["binding"]["worker_id"] == welder.id
    assert view["today"]["welded"] == 1
    assert view["today"]["soldered"] == 0
    assert view["today"]["printed"] >= 2
    assert view["today"]["printed"] <= before + 2
    assert view["last_scan"]["serial"] == minted[0]["serial"]
    assert view["last_scan"]["worker_name"] == welder.full_name
    # «У-5»: the seated welder's clock, and no money on a shared screen.
    assert view["norm_clock"]["task"] == "welding"
    assert "bonus_kopecks" not in view["norm_clock"]
    assert "rate_missing" not in view["norm_clock"]

    at_assembly = await production.station_view(db, assembly.code)
    assert at_assembly["today"]["welded"] == 0
    assert at_assembly["binding"] is None
    assert at_assembly["norm_clock"] is None


async def test_the_assembly_screen_offers_the_article_last_assembled_at_its_own_table(db, printer):
    """«СК-19»: the first offer is THIS table's last «Зібрано», never another table's."""
    assembly = await make_workplace(db)
    other = await make_workplace(db)
    welding = await make_workplace(db, "welding")
    older = await make_battery(db)
    newer = await make_battery(db)
    elsewhere = await make_battery(db)

    view = await production.station_view(db, assembly.code)
    assert view["table_last_battery"] is None

    first = (await production.create_units(db, assembly.code, older.id, 1))["units"][0]
    await production.record_scan(db, first["serial"], assembly.code)
    second = (await production.create_units(db, assembly.code, newer.id, 1))["units"][0]
    await production.record_scan(db, second["serial"], assembly.code)
    # Minted here but assembled at the other table: that table's fact, not this one's.
    third = (await production.create_units(db, assembly.code, elsewhere.id, 1))["units"][0]
    await production.record_scan(db, third["serial"], other.code)

    last = (await production.station_view(db, assembly.code))["table_last_battery"]
    assert last is not None
    assert (last["id"], last["name"]) == (newer.id, newer.name)
    assert last["at"].endswith(("+02:00", "+03:00"))
    other_last = (await production.station_view(db, other.code))["table_last_battery"]
    assert other_last is not None and other_last["id"] == elsewhere.id
    # A table that mints nothing is offered nothing.
    assert (await production.station_view(db, welding.code))["table_last_battery"] is None
