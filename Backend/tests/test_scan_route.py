"""«Етапи зі сканером» on the floor and on the orders («ЗВ-0a», owner 12.11.2026).

The owner: until every bench has a scanner, scanners may go to the packers
only, or to the holder stage only. Since «ЗВ-5» (P-183, 06.12.2026) the ticks
are each order's own, so every case here ticks the ORDER a pack belongs to --
the meanings are the ones «ЗВ-0a» pinned. Through the service and the routes:
what a table takes under a short route, the new sentence for a pack that
skipped an unticked stage, the write-off on a pack's first scan wherever it
happens, the plant's old setting (410, and the settings keys kept full), two
orders with two routes at one table, a pack without an order on the whole
line, and an order that ships by assembly alone and still reads whole.
"""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy import text as sa_text
from stock_helpers import shelve

import services.production_service as production
from core.errors import ConflictError
from core.route import FULL_ROUTE, Route
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatterySpec,
    BatteryUnit,
    Material,
    MaterialTransaction,
    ProductionOrder,
    StageEvent,
    Workplace,
)
from services import scan_write_off
from services.order_route import route_values
from services.ws_manager import manager

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

API = "/api/v1/production"
ORDERS = "/api/v1/orders"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    async def swallow(*args, **kwargs) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)
    monkeypatch.setattr(manager, "notify_dashboard", swallow)


async def an_order(db, **ticks: bool) -> ProductionOrder:
    """An order in work whose own ticks are the four work stages changed by `ticks`."""
    route = Route(**{**FULL_ROUTE.flags(), **ticks})
    order = ProductionOrder(
        customer="ТОВ «Маршрут»", status="placed", placed_by_name="Т", **route_values(route)
    )
    db.add(order)
    await db.flush()
    return order


async def set_plant_route(db, **ticks: bool) -> None:
    """The plant's old row, ticked directly -- since «ЗВ-5» it decides nothing."""
    settings = await production.ensure_settings(db)
    route = Route(**{**FULL_ROUTE.flags(), **ticks})
    settings.scan_assembly = route.assembly
    settings.scan_welding = route.welding
    settings.scan_soldering = route.soldering
    settings.scan_testing = route.testing
    await db.flush()


async def a_table(db, kind: str) -> Workplace:
    table = Workplace(code=f"z_{uuid.uuid4().hex[:10]}", station_kind=kind, label_uk=f"Стіл {kind}")
    db.add(table)
    await db.flush()
    return table


async def a_card(db) -> BatteryConfig:
    card = BatteryConfig(name=f"3S4P-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def a_unit(
    db, card: BatteryConfig, stage: str = "printed", order_id: int | None = None
) -> BatteryUnit:
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=card.id,
        current_stage=stage,
        rework_pass=1,
        created_at=now_kyiv(),
        order_id=order_id,
    )
    db.add(unit)
    await db.flush()
    return unit


async def events_of(db, unit: BatteryUnit) -> list[StageEvent]:
    rows = await db.execute(
        select(StageEvent).where(StageEvent.unit_id == unit.id).order_by(StageEvent.id)
    )
    return list(rows.scalars().all())


# --------------------------------------------------------------------------
# The floor
# --------------------------------------------------------------------------


async def test_assembly_and_vtk_the_testing_table_takes_an_assembled_pack(db):
    order = await an_order(db, welding=False, soldering=False)
    unit = await a_unit(db, await a_card(db), "assembled", order.id)
    vtk = await a_table(db, "testing")

    result = await production.record_test_result(db, unit.serial, vtk.code, "ok")

    assert result["unit"]["current_stage"] == "ready"
    assert [e.stage for e in await events_of(db, unit)] == ["tested_ok"]


async def test_the_full_route_still_refuses_that_pack_at_vtk(db):
    order = await an_order(db)
    unit = await a_unit(db, await a_card(db), "assembled", order.id)
    vtk = await a_table(db, "testing")

    with pytest.raises(ConflictError) as refused:
        await production.record_test_result(db, unit.serial, vtk.code, "ok")
    assert refused.value.detail == production.NOT_SOLDERED


async def test_soldering_takes_a_printed_pack_when_nothing_before_it_is_ticked(db):
    order = await an_order(db, assembly=False, welding=False)
    unit = await a_unit(db, await a_card(db), "printed", order.id)
    soldering = await a_table(db, "soldering")

    result = await production.record_scan(db, unit.serial, soldering.code)

    assert result["unit"]["current_stage"] == "soldered"
    assert [e.stage for e in await events_of(db, unit)] == ["soldered"]


async def test_an_unticked_welding_scan_still_writes_its_event_and_credit(db, make_worker):
    order = await an_order(db, welding=False, soldering=False)
    welder = await make_worker("worker", specialization="welder")
    welding = await a_table(db, "welding")
    await production.bind_worker(db, welder, welding.code)
    unit = await a_unit(db, await a_card(db), "assembled", order.id)

    result = await production.record_scan(db, unit.serial, welding.code)

    assert result["unit"]["current_stage"] == "welded"
    assert result["credited"] == {"worker_id": welder.id, "full_name": welder.full_name}
    [event] = await events_of(db, unit)
    assert event.stage == "welded" and event.worker_id == welder.id


async def test_a_pack_that_skipped_an_unticked_stage_is_told_where_it_stands(db):
    order = await an_order(db, welding=False)
    unit = await a_unit(db, await a_card(db), "assembled", order.id)
    soldering = await a_table(db, "soldering")
    welding = await a_table(db, "welding")
    await production.record_scan(db, unit.serial, soldering.code)

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, welding.code)

    assert refused.value.detail == "Цей виріб уже пройшов далі — зараз він «Спаяно»."
    assert refused.value.detail not in production.CHAIN_REFUSALS


async def test_the_refusal_names_the_missing_ticked_stage(db):
    order = await an_order(db, assembly=False, soldering=False)
    unit = await a_unit(db, await a_card(db), "printed", order.id)
    vtk = await a_table(db, "testing")

    with pytest.raises(ConflictError) as refused:
        await production.record_test_result(db, unit.serial, vtk.code, "ok")
    assert refused.value.detail == production.NOT_WELDED


# --------------------------------------------------------------------------
# The write-off on the first scan
# --------------------------------------------------------------------------


async def test_the_write_off_fires_once_on_a_first_scan_at_a_non_assembly_table(db, make_worker):
    director = await make_worker("super_admin")
    await scan_write_off.set_auto_spend(db, True, director)
    order = await an_order(db, assembly=False, welding=False)
    strip = Material(name=f"Стрічка-{uuid.uuid4().hex[:4]}", unit="м", current_stock=Decimal(10))
    db.add(strip)
    await db.flush()
    await shelve(db, strip)
    card = await a_card(db)
    db.add(BatterySpec(battery_id=card.id, material_id=strip.id, quantity_per_unit=Decimal("0.3")))
    await db.flush()
    unit = await a_unit(db, card, "printed", order.id)
    soldering = await a_table(db, "soldering")
    vtk = await a_table(db, "testing")

    await production.record_scan(db, unit.serial, soldering.code)
    await production.record_test_result(db, unit.serial, vtk.code, "ok")

    spent = await db.scalar(
        select(func.count())
        .select_from(MaterialTransaction)
        .where(MaterialTransaction.unit_id == unit.id, MaterialTransaction.tx_type == "AUTO_SPEND")
    )
    assert spent == 1
    await db.refresh(strip)
    assert strip.current_stock == Decimal("9.7")


async def test_a_first_scan_at_vtk_writes_off_too(db, make_worker):
    director = await make_worker("super_admin")
    await scan_write_off.set_auto_spend(db, True, director)
    order = await an_order(db, assembly=False, welding=False, soldering=False)
    strip = Material(name=f"Стрічка-{uuid.uuid4().hex[:4]}", unit="м", current_stock=Decimal(10))
    db.add(strip)
    await db.flush()
    await shelve(db, strip)
    card = await a_card(db)
    db.add(BatterySpec(battery_id=card.id, material_id=strip.id, quantity_per_unit=Decimal("1")))
    await db.flush()
    unit = await a_unit(db, card, "printed", order.id)
    vtk = await a_table(db, "testing")

    result = await production.record_test_result(db, unit.serial, vtk.code, "ok")

    assert result["stock_shortage"] == []
    await db.refresh(strip)
    assert strip.current_stock == Decimal("9")


# --------------------------------------------------------------------------
# Two routes at one table, and a pack without an order («ЗВ-5»)
# --------------------------------------------------------------------------


async def test_two_orders_with_two_routes_are_judged_each_by_its_own_at_one_table(db):
    # The plant's old row says «Збірка» alone; it decides nothing any more.
    await set_plant_route(db, welding=False, soldering=False, testing=False)
    card = await a_card(db)
    quick = await an_order(db, welding=False, soldering=False)
    whole = await an_order(db)
    vtk = await a_table(db, "testing")
    by_quick = await a_unit(db, card, "assembled", quick.id)
    by_whole = await a_unit(db, card, "assembled", whole.id)

    result = await production.record_test_result(db, by_quick.serial, vtk.code, "ok")
    assert result["unit"]["current_stage"] == "ready"

    with pytest.raises(ConflictError) as refused:
        await production.record_test_result(db, by_whole.serial, vtk.code, "ok")
    assert refused.value.detail == production.NOT_SOLDERED
    assert [e.stage for e in await events_of(db, by_whole)] == []


async def test_a_pack_without_an_order_follows_the_whole_line(db):
    await set_plant_route(db, welding=False, soldering=False, testing=False)
    card = await a_card(db)
    vtk = await a_table(db, "testing")
    packing = await a_table(db, "packing")
    assembled = await a_unit(db, card, "assembled")

    with pytest.raises(ConflictError) as refused:
        await production.record_test_result(db, assembled.serial, vtk.code, "ok")
    assert refused.value.detail == production.NOT_SOLDERED

    soldered = await a_unit(db, card, "soldered")
    result = await production.record_test_result(db, soldered.serial, vtk.code, "ok")
    assert result["unit"]["current_stage"] == "ready"
    # «Пакування» is not part of the whole line, yet the packing table still
    # takes the pack past «ВТК».
    packed = await production.record_scan(db, soldered.serial, packing.code)
    assert packed["unit"]["current_stage"] == "packed"


# --------------------------------------------------------------------------
# The plant's old setting
# --------------------------------------------------------------------------


async def test_the_settings_keep_the_whole_line_and_the_orders_in_work(
    db, client, auth_cookie, make_worker
):
    lead = await make_worker("super_admin")
    # The plant's row ticked short: the answer is the whole line all the same.
    await set_plant_route(db, welding=False, soldering=False, testing=False)
    before = await db.scalar(
        select(func.count()).select_from(ProductionOrder).where(ProductionOrder.status == "placed")
    )
    db.add(ProductionOrder(customer="ТОВ «Тест»", status="placed", placed_by_name="Т"))
    await db.flush()

    data = (await client.get(f"{API}/settings", headers=auth_cookie(lead))).json()["data"]

    assert data["route"] == {
        "assembly": True,
        "welding": True,
        "soldering": True,
        "testing": True,
        "packing": False,
    }
    assert data["ready_stage"] == "ready"
    assert data["orders_in_work"] == before + 1


async def test_the_plants_route_answers_410_and_writes_nothing(
    db, client, auth_cookie, make_worker
):
    worker = await make_worker("worker")
    lead = await make_worker("super_admin", full_name="Керівник Маршруту")
    body = {"assembly": True, "welding": False, "soldering": False, "testing": True}

    refused = await client.put(f"{API}/route", json=body, headers=auth_cookie(worker))
    assert refused.status_code == 403

    gone = await client.put(f"{API}/route", json=body, headers=auth_cookie(lead))
    assert gone.status_code == 410, gone.text
    assert gone.json()["detail"] == "Етапи тепер задають у кожному замовленні — оновіть сторінку"
    assert gone.json()["detail"] == production.ROUTE_MOVED
    settings = await production.ensure_settings(db)
    await db.refresh(settings)
    assert settings.scan_welding is True and settings.scan_soldering is True
    lines = await db.scalar(
        select(func.count())
        .select_from(AdminActionLog)
        .where(AdminActionLog.admin_name == "Керівник Маршруту")
    )
    assert lines == 0


async def test_the_schema_refuses_an_empty_route_with_the_forms_sentence():
    from main import CONSTRAINT_MESSAGES
    from services.order_service import ROUTE_EMPTY

    assert CONSTRAINT_MESSAGES["ck_production_orders_route_not_empty"] == ROUTE_EMPTY
    assert ROUTE_EMPTY == "Позначте хоча б один етап зі сканером"
    assert (
        CONSTRAINT_MESSAGES["ck_production_orders_shipped_stage"] == "Невідомий етап відвантаження."
    )


# --------------------------------------------------------------------------
# An order shipped by assembly alone
# --------------------------------------------------------------------------


async def test_an_order_of_assembled_packs_ships_by_assembly_and_stays_whole(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", full_name="Директор Етапів")
    card = await a_card(db)
    order = await an_order(db, welding=False, soldering=False, testing=False)
    from database.models import ProductionOrderItem

    db.add(ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=3, position=0))
    await db.flush()
    for _ in range(2):
        await a_unit(db, card, "assembled", order.id)
    await a_unit(db, card, "printed", order.id)

    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["acts"]["may_ship"] is False
    assert page["acts"]["ship_refusal"] == (
        f"{card.name}: готово 2 з 3 — відвантажити можна після етапу «Збірка» решти"
    )
    assert page["ready_stage"] == "assembled"
    assert page["ready_stage_word"] == "Збірка"
    assert page["route_full"] is False
    assert page["route"] == {
        "assembly": True,
        "welding": False,
        "soldering": False,
        "testing": False,
        "packing": False,
    }

    await db.execute(
        sa_text("UPDATE battery_units SET current_stage = 'assembled' WHERE order_id = :o"),
        {"o": order.id},
    )
    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["acts"]["may_ship"] is True
    assert page["percent"] == 100.0
    assert page["items"][0]["ready"] == 3

    shipped = await client.post(f"{ORDERS}/{order.id}/ship", headers=auth_cookie(director))
    assert shipped.status_code == 200, shipped.text
    await db.refresh(order)
    assert order.shipped_stage == "assembled"
    line = (
        await db.execute(
            select(AdminActionLog.description).where(AdminActionLog.admin_name == "Директор Етапів")
        )
    ).scalar_one()
    assert line.endswith(": 3 шт, готовність за етапом «Збірка»")

    # The plant's old row moving changes nothing: the order reads by its own ticks.
    await set_plant_route(db, assembly=True, welding=True, soldering=True, testing=True)
    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["status"] == "shipped"
    assert page["ready"] == 3
    assert page["percent"] == 100.0
    assert page["ready_stage"] == "assembled"
    assert page["shipped_stage"] == "assembled"


async def test_an_order_shipped_through_vtk_keeps_the_old_sentence_and_journal(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", full_name="Директор ВТК")
    card = await a_card(db)
    order = await an_order(db)
    from database.models import ProductionOrderItem

    db.add(ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=1, position=0))
    await a_unit(db, card, "ready", order.id)

    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["route_full"] is True and page["ready_stage_word"] == "ВТК"
    assert page["route"] == FULL_ROUTE.view()
    shipped = await client.post(f"{ORDERS}/{order.id}/ship", headers=auth_cookie(director))
    assert shipped.status_code == 200, shipped.text
    await db.refresh(order)
    assert order.shipped_stage == "ready"
    line = (
        await db.execute(
            select(AdminActionLog.description).where(AdminActionLog.admin_name == "Директор ВТК")
        )
    ).scalar_one()
    assert line.endswith(": 1 шт")
