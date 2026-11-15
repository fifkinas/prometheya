"""«Етапи зі сканером» on the floor and on the orders («ЗВ-0a», owner 12.11.2026).

The owner: until every bench has a scanner, scanners may go to the packers
only, or to the holder stage only. Pinned here, through the
service and the routes: what a table takes under a short route, the new
sentence for a pack that skipped an unticked stage, the write-off on a pack's
first scan wherever it happens, the setting itself (rights, the empty set, the
journal, `orders_in_work`), and an order that ships by assembly alone and
still reads whole after the route goes back to four.
"""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy import text as sa_text
from stock_helpers import shelve

import services.production_service as production
from core.errors import ConflictError, ValidationError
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


async def set_route(db, **ticks: bool) -> None:
    """Tick the stages directly, as a migration-fresh row would hold them."""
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
    await set_route(db, welding=False, soldering=False)
    unit = await a_unit(db, await a_card(db), "assembled")
    vtk = await a_table(db, "testing")

    result = await production.record_test_result(db, unit.serial, vtk.code, "ok")

    assert result["unit"]["current_stage"] == "ready"
    assert [e.stage for e in await events_of(db, unit)] == ["tested_ok"]


async def test_the_full_route_still_refuses_that_pack_at_vtk(db):
    unit = await a_unit(db, await a_card(db), "assembled")
    vtk = await a_table(db, "testing")

    with pytest.raises(ConflictError) as refused:
        await production.record_test_result(db, unit.serial, vtk.code, "ok")
    assert refused.value.detail == production.NOT_SOLDERED


async def test_soldering_takes_a_printed_pack_when_nothing_before_it_is_ticked(db):
    await set_route(db, assembly=False, welding=False)
    unit = await a_unit(db, await a_card(db), "printed")
    soldering = await a_table(db, "soldering")

    result = await production.record_scan(db, unit.serial, soldering.code)

    assert result["unit"]["current_stage"] == "soldered"
    assert [e.stage for e in await events_of(db, unit)] == ["soldered"]


async def test_an_unticked_welding_scan_still_writes_its_event_and_credit(db, make_worker):
    await set_route(db, welding=False, soldering=False)
    welder = await make_worker("worker", specialization="welder")
    welding = await a_table(db, "welding")
    await production.bind_worker(db, welder, welding.code)
    unit = await a_unit(db, await a_card(db), "assembled")

    result = await production.record_scan(db, unit.serial, welding.code)

    assert result["unit"]["current_stage"] == "welded"
    assert result["credited"] == {"worker_id": welder.id, "full_name": welder.full_name}
    [event] = await events_of(db, unit)
    assert event.stage == "welded" and event.worker_id == welder.id


async def test_a_pack_that_skipped_an_unticked_stage_is_told_where_it_stands(db):
    await set_route(db, welding=False)
    unit = await a_unit(db, await a_card(db), "assembled")
    soldering = await a_table(db, "soldering")
    welding = await a_table(db, "welding")
    await production.record_scan(db, unit.serial, soldering.code)

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, welding.code)

    assert refused.value.detail == "Цей виріб уже пройшов далі — зараз він «Спаяно»."
    assert refused.value.detail not in production.CHAIN_REFUSALS


async def test_the_refusal_names_the_missing_ticked_stage(db):
    await set_route(db, assembly=False, soldering=False)
    unit = await a_unit(db, await a_card(db), "printed")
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
    await set_route(db, assembly=False, welding=False)
    strip = Material(name=f"Стрічка-{uuid.uuid4().hex[:4]}", unit="м", current_stock=Decimal(10))
    db.add(strip)
    await db.flush()
    await shelve(db, strip)
    card = await a_card(db)
    db.add(BatterySpec(battery_id=card.id, material_id=strip.id, quantity_per_unit=Decimal("0.3")))
    await db.flush()
    unit = await a_unit(db, card, "printed")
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
    await set_route(db, assembly=False, welding=False, soldering=False)
    strip = Material(name=f"Стрічка-{uuid.uuid4().hex[:4]}", unit="м", current_stock=Decimal(10))
    db.add(strip)
    await db.flush()
    await shelve(db, strip)
    card = await a_card(db)
    db.add(BatterySpec(battery_id=card.id, material_id=strip.id, quantity_per_unit=Decimal("1")))
    await db.flush()
    unit = await a_unit(db, card, "printed")
    vtk = await a_table(db, "testing")

    result = await production.record_test_result(db, unit.serial, vtk.code, "ok")

    assert result["stock_shortage"] == []
    await db.refresh(strip)
    assert strip.current_stock == Decimal("9")


# --------------------------------------------------------------------------
# The setting
# --------------------------------------------------------------------------


async def test_the_settings_say_the_route_the_ready_stage_and_the_orders_in_work(
    db, client, auth_cookie, make_worker
):
    lead = await make_worker("super_admin")
    before = await db.scalar(
        select(func.count()).select_from(ProductionOrder).where(ProductionOrder.status == "placed")
    )
    db.add(ProductionOrder(customer="ТОВ «Тест»", status="placed", placed_by_name="Т"))
    await db.flush()

    data = (await client.get(f"{API}/settings", headers=auth_cookie(lead))).json()["data"]

    # «ЗВ-3»: the fifth tick is off after the deploy.
    assert data["route"] == {
        "assembly": True,
        "welding": True,
        "soldering": True,
        "testing": True,
        "packing": False,
    }
    assert data["ready_stage"] == "ready"
    assert data["orders_in_work"] == before + 1


async def test_only_the_current_articles_holders_change_the_route(
    db, client, auth_cookie, make_worker
):
    worker = await make_worker("worker")
    lead = await make_worker("super_admin", full_name="Керівник Маршруту")
    body = {"assembly": True, "welding": False, "soldering": False, "testing": True}

    refused = await client.put(f"{API}/route", json=body, headers=auth_cookie(worker))
    assert refused.status_code == 403

    saved = await client.put(f"{API}/route", json=body, headers=auth_cookie(lead))
    assert saved.status_code == 200, saved.text
    data = saved.json()["data"]
    # A body without `packing` keeps the stored tick («ЗВ-3»): off.
    assert data["route"] == {**body, "packing": False}
    assert data["ready_stage"] == "ready"
    line = (
        await db.execute(
            select(AdminActionLog).where(AdminActionLog.admin_name == "Керівник Маршруту")
        )
    ).scalar_one()
    assert line.action_type == "Замовлення"
    assert line.description == (
        "Змінив етапи зі сканером: було Збірка · Зварювання · Паяння · ВТК, стало Збірка · ВТК"
    )

    again = await client.put(f"{API}/route", json=body, headers=auth_cookie(lead))
    assert again.status_code == 200
    lines = await db.scalar(
        select(func.count())
        .select_from(AdminActionLog)
        .where(AdminActionLog.admin_name == "Керівник Маршруту")
    )
    assert lines == 1


async def test_an_empty_route_is_refused_in_ukrainian(db, client, auth_cookie, make_worker):
    lead = await make_worker("super_admin")
    body = {"assembly": False, "welding": False, "soldering": False, "testing": False}

    refused = await client.put(f"{API}/route", json=body, headers=auth_cookie(lead))

    assert refused.status_code == 422
    assert refused.json()["detail"] == "Потрібен хоча б один етап зі сканером."
    with pytest.raises(ValidationError):
        await production.set_route(db, {}, lead)


async def test_the_schema_refuses_an_empty_route_with_the_same_sentence():
    from main import CONSTRAINT_MESSAGES

    assert CONSTRAINT_MESSAGES["ck_production_settings_route_not_empty"] == production.ROUTE_EMPTY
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
    order = ProductionOrder(customer="ТОВ «Холдер»", status="placed", placed_by_name="Т")
    db.add(order)
    await db.flush()
    from database.models import ProductionOrderItem

    db.add(ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=3, position=0))
    await db.flush()
    for _ in range(2):
        await a_unit(db, card, "assembled", order.id)
    await a_unit(db, card, "printed", order.id)
    await set_route(db, welding=False, soldering=False, testing=False)

    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["acts"]["may_ship"] is False
    assert page["acts"]["ship_refusal"] == (
        f"{card.name}: готово 2 з 3 — відвантажити можна після етапу «Збірка» решти"
    )
    assert page["ready_stage"] == "assembled"
    assert page["ready_stage_word"] == "Збірка"
    assert page["route_full"] is False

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

    # The route goes back to four: the shipped order still reads whole.
    await set_route(db, welding=True, soldering=True, testing=True)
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
    order = ProductionOrder(customer="ТОВ «ВТК»", status="placed", placed_by_name="Т")
    db.add(order)
    await db.flush()
    from database.models import ProductionOrderItem

    db.add(ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=1, position=0))
    await a_unit(db, card, "ready", order.id)

    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["route_full"] is True and page["ready_stage_word"] == "ВТК"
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
