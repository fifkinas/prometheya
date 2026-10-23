"""The write-off by scan («У-7», plan «Batch У», 02.10.2026).

With `warehouse_settings.auto_spend_by_scan` on, the `assembled` scan takes the
pack's components off the shelf in its own transaction, and the foreman's book
stops charging the same output a second time. Pinned here: nothing moves while
the switch is off; on, the rows carry the pack and its order and the shelf
falls by the bill of material; a pack writes off once; only assembly writes; a
short shelf gives what it has, says the rest and never refuses the scan; the
book charges while off and writes one journal line instead while on; the
switch belongs to MANAGE_WAREHOUSE; the day summary counts packs and material.
"""

import logging
import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update
from stock_helpers import shelve

from core.timeutils import today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatterySpec,
    BatteryUnit,
    Material,
    MaterialTransaction,
    ProductionOrder,
    StageEvent,
    Warehouse,
    Workplace,
)
from services import director_batteries, foreman_service, scan_write_off, unit_labels
from services import production_service as production
from services.unit_labels import LabelRun
from services.ws_manager import manager

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

SETTINGS = "/api/v1/director/warehouse-settings"
SUMMARY = "/api/v1/director/scan-write-offs"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    async def swallow(*args, **kwargs) -> None:
        return None

    async def queue(db, serials, battery, made_on, printer=None):
        return LabelRun("spec", "Принтер", None, [], None)

    monkeypatch.setattr(manager, "notify_topic", swallow)
    monkeypatch.setattr(manager, "notify_dashboard", swallow)
    monkeypatch.setattr(unit_labels, "queue_unit_labels", queue)


async def a_material(db, name: str, unit: str, stock: str) -> Material:
    material = Material(
        name=f"{name}-{uuid.uuid4().hex[:4]}", unit=unit, current_stock=Decimal(stock)
    )
    db.add(material)
    await db.flush()
    # «Ж-4a»: the stock lies on the default warehouse's shelf.
    await shelve(db, material)
    return material


async def a_card(db, bom: list[tuple[Material, str]]) -> BatteryConfig:
    card = BatteryConfig(name=f"3S4P-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    for material, per_unit in bom:
        db.add(
            BatterySpec(
                battery_id=card.id,
                material_id=material.id,
                quantity_per_unit=Decimal(per_unit),
            )
        )
    await db.flush()
    return card


async def a_table(db, kind: str) -> Workplace:
    table = Workplace(code=f"w_{uuid.uuid4().hex[:10]}", station_kind=kind, label_uk=f"Стіл {kind}")
    db.add(table)
    await db.flush()
    return table


async def a_pack(db, card: BatteryConfig, table: Workplace) -> str:
    minted = await production.create_units(db, table.code, card.id, 1)
    return minted["units"][0]["serial"]


async def switch(db, make_worker, on: bool) -> None:
    director = await make_worker("super_admin")
    await scan_write_off.set_auto_spend(db, on, director)


async def spends_of(db, material: Material) -> list[MaterialTransaction]:
    rows = await db.execute(
        select(MaterialTransaction)
        .where(MaterialTransaction.material_id == material.id)
        .order_by(MaterialTransaction.id)
    )
    return list(rows.scalars().all())


async def test_off_the_scan_moves_nothing(db):
    strip = await a_material(db, "Стрічка", "м", "100")
    card = await a_card(db, [(strip, "0.3")])
    assembly = await a_table(db, "assembly")
    serial = await a_pack(db, card, assembly)

    result = await production.record_scan(db, serial, assembly.code)

    await db.refresh(strip)
    assert strip.current_stock == Decimal("100")
    assert await spends_of(db, strip) == []
    assert result["stock_shortage"] == []


async def test_on_the_assembly_scan_writes_the_pack_off_with_its_order(db, make_worker):
    await switch(db, make_worker, True)
    strip = await a_material(db, "Стрічка", "м", "100")
    wire = await a_material(db, "Провід", "шт", "50")
    card = await a_card(db, [(strip, "0.3"), (wire, "2")])
    assembly = await a_table(db, "assembly")
    serial = await a_pack(db, card, assembly)
    order = ProductionOrder(customer="ТОВ «Дніпро-Енерго»", status="placed")
    db.add(order)
    await db.flush()
    unit = (await db.execute(select(BatteryUnit).where(BatteryUnit.serial == serial))).scalar_one()
    unit.order_id = order.id
    await db.flush()

    result = await production.record_scan(db, serial, assembly.code)

    await db.refresh(strip)
    await db.refresh(wire)
    assert strip.current_stock == Decimal("99.7")
    assert wire.current_stock == Decimal("48")
    rows = await spends_of(db, strip) + await spends_of(db, wire)
    assert [(row.tx_type, row.unit_id, row.order_id, row.shift_id) for row in rows] == [
        ("AUTO_SPEND", unit.id, order.id, None),
        ("AUTO_SPEND", unit.id, order.id, None),
    ]
    assert sorted(row.amount for row in rows) == [Decimal("-2"), Decimal("-0.3")]
    assert result["stock_shortage"] == []


async def test_a_pack_writes_off_once(db, make_worker):
    """A rework writes no second `assembled`; a repeat that did would find its own rows."""
    await switch(db, make_worker, True)
    strip = await a_material(db, "Стрічка", "м", "10")
    card = await a_card(db, [(strip, "1")])
    assembly = await a_table(db, "assembly")
    serial = await a_pack(db, card, assembly)
    await production.record_scan(db, serial, assembly.code)
    unit = (await db.execute(select(BatteryUnit).where(BatteryUnit.serial == serial))).scalar_one()

    assert await scan_write_off.write_off_unit(db, unit) == []

    await db.refresh(strip)
    assert strip.current_stock == Decimal("9")
    assert len(await spends_of(db, strip)) == 1


async def test_only_the_assembly_scan_writes_off(db, make_worker):
    await switch(db, make_worker, True)
    strip = await a_material(db, "Стрічка", "м", "10")
    card = await a_card(db, [(strip, "1")])
    assembly = await a_table(db, "assembly")
    welding = await a_table(db, "welding")
    serial = await a_pack(db, card, assembly)
    await production.record_scan(db, serial, assembly.code)

    result = await production.record_scan(db, serial, welding.code)

    await db.refresh(strip)
    assert strip.current_stock == Decimal("9")
    assert result["stock_shortage"] == []


async def test_a_short_shelf_gives_what_it_has_and_never_refuses_the_scan(db, make_worker):
    await switch(db, make_worker, True)
    wire = await a_material(db, "Провід", "шт", "1")
    card = await a_card(db, [(wire, "4")])
    assembly = await a_table(db, "assembly")
    serial = await a_pack(db, card, assembly)

    result = await production.record_scan(db, serial, assembly.code)

    await db.refresh(wire)
    assert wire.current_stock == Decimal("0")
    (row,) = await spends_of(db, wire)
    assert row.amount == Decimal("-1")
    assert "списано 1 з 4 шт — на складі 1" in row.comment
    assert result["stock_shortage"] == [f"{wire.name}: списано 1 з 4 шт — на складі 1"]
    unit = (await db.execute(select(BatteryUnit).where(BatteryUnit.serial == serial))).scalar_one()
    assert unit.current_stage == "assembled"
    events = await db.execute(select(StageEvent).where(StageEvent.unit_id == unit.id))
    assert [event.stage for event in events.scalars()] == ["assembled"]


async def test_an_empty_shelf_still_names_the_pack_in_the_ledger(db, make_worker):
    await switch(db, make_worker, True)
    wire = await a_material(db, "Провід", "шт", "0")
    card = await a_card(db, [(wire, "2")])
    assembly = await a_table(db, "assembly")
    serial = await a_pack(db, card, assembly)

    result = await production.record_scan(db, serial, assembly.code)

    (row,) = await spends_of(db, wire)
    assert row.amount == Decimal("0")
    assert result["stock_shortage"] == [f"{wire.name}: списано 0 з 2 шт — на складі 0"]


async def test_no_default_warehouse_writes_nothing_off_and_never_refuses_the_scan(
    db, make_worker, caplog
):
    await switch(db, make_worker, True)
    wire = await a_material(db, "Провід", "шт", "10")
    card = await a_card(db, [(wire, "2")])
    assembly = await a_table(db, "assembly")
    serial = await a_pack(db, card, assembly)
    await db.execute(update(Warehouse).values(is_default=False))

    with caplog.at_level(logging.WARNING, logger="prometheya"):
        result = await production.record_scan(db, serial, assembly.code)

    await db.refresh(wire)
    assert wire.current_stock == Decimal("10")
    assert await spends_of(db, wire) == []
    assert result["stock_shortage"] == []
    unit = (await db.execute(select(BatteryUnit).where(BatteryUnit.serial == serial))).scalar_one()
    assert unit.current_stage == "assembled"
    assert any(
        "основний склад не визначено" in record.getMessage() and serial in record.getMessage()
        for record in caplog.records
    )


async def test_the_book_charges_while_off_and_steps_aside_while_on(db, make_worker, make_shift):
    lead = await a_material(db, "Свинець", "кг", "100")
    card = await a_card(db, [(lead, "2")])
    foreman = await make_worker("sub_admin")
    logs = [SimpleNamespace(battery_name=card.name, amount=5)]

    first = await make_shift(foreman)
    await foreman_service._charge_shift_for_output(db, first, logs, foreman.full_name)
    await db.flush()
    await db.refresh(lead)
    assert lead.current_stock == Decimal("90")

    await switch(db, make_worker, True)
    second = await make_shift(foreman, date=today_kyiv() - timedelta(days=1))
    await foreman_service._charge_shift_for_output(db, second, logs, foreman.full_name)
    await db.flush()
    await db.refresh(lead)
    assert lead.current_stock == Decimal("90")
    journal = await db.execute(
        select(AdminActionLog.description).where(
            AdminActionLog.action_type == "Склад",
            AdminActionLog.admin_name == foreman.full_name,
        )
    )
    assert list(journal.scalars()) == [
        f"Списання за сканами увімкнено — книга бригадира склад не списує (зміна #{second.id})"
    ]


async def test_the_book_finds_a_renamed_card_by_either_name(db, make_worker, make_shift):
    """«Ж-4e»: the bill of material is the card's, whatever the report calls it.

    Before, the book read the lines by `battery_name`, so a rename had to
    rewrite every line or the card's materials stopped being charged. Now the
    lines are keyed by the card's id and the book turns each recorded name into
    a card. A report recorded under the old name and replayed after the rename
    charges what it charged the first time — no «Коригування» hands the lead
    back — and new output under the new name charges the same lines.
    """
    lead = await a_material(db, "Свинець", "кг", "100")
    card = await a_card(db, [(lead, "2")])
    old_name = card.name
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")

    first = await make_shift(foreman)
    before = [SimpleNamespace(battery_name=old_name, amount=5)]
    await foreman_service._charge_shift_for_output(db, first, before, foreman.full_name)
    await db.flush()
    await db.refresh(lead)
    assert lead.current_stock == Decimal("90")

    new_name = f"{old_name}-Н"
    await director_batteries.rename_battery_config(db, card.id, new_name, None, director)

    # The tablet's retry of the report it sent before the rename.
    await foreman_service._charge_shift_for_output(db, first, before, foreman.full_name)
    await db.flush()
    await db.refresh(lead)
    assert lead.current_stock == Decimal("90"), "a replay under the old name moved the stock"

    second = await make_shift(foreman, date=today_kyiv() - timedelta(days=1))
    after = [SimpleNamespace(battery_name=new_name, amount=3)]
    await foreman_service._charge_shift_for_output(db, second, after, foreman.full_name)
    await db.flush()
    await db.refresh(lead)
    assert lead.current_stock == Decimal("84"), "the renamed card stopped charging its materials"
    lines = await db.execute(
        select(BatterySpec.battery_id).where(BatterySpec.material_id == lead.id)
    )
    assert list(lines.scalars()) == [card.id]


async def test_the_switch_belongs_to_the_warehouse(client, db, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")

    read = await client.get(SETTINGS, headers=auth_cookie(director))
    assert read.status_code == 200, read.text
    assert read.json()["data"] == {"auto_spend_by_scan": False}

    refused = await client.put(
        SETTINGS, json={"auto_spend_by_scan": True}, headers=auth_cookie(foreman)
    )
    assert refused.status_code == 403

    flipped = await client.put(
        SETTINGS, json={"auto_spend_by_scan": True}, headers=auth_cookie(director)
    )
    assert flipped.status_code == 200, flipped.text
    assert flipped.json()["data"] == {"auto_spend_by_scan": True}
    assert await scan_write_off.auto_spend_on(db)
    journal = await db.execute(
        select(AdminActionLog.description).where(
            AdminActionLog.action_type == "Склад",
            AdminActionLog.admin_name == director.full_name,
        )
    )
    assert [line.startswith("Увімкнено списання") for line in journal.scalars()] == [True]


async def test_the_day_summary_counts_packs_and_material(client, db, make_worker, auth_cookie):
    await switch(db, make_worker, True)
    strip = await a_material(db, "Стрічка", "м", "100")
    card = await a_card(db, [(strip, "0.3")])
    assembly = await a_table(db, "assembly")
    for _ in range(3):
        await production.record_scan(db, await a_pack(db, card, assembly), assembly.code)
    director = await make_worker("super_admin")

    response = await client.get(SUMMARY, headers=auth_cookie(director))

    assert response.status_code == 200, response.text
    today = response.json()["data"][0]
    assert today["packs"] >= 3
    mine = [row for row in today["materials"] if row["name"] == strip.name]
    assert mine == [{"name": strip.name, "unit": "м", "amount": "0,9"}]
