"""Packing as a scan, the fifth route stage («ЗВ-3», P-91 §3 and P-127 §1).

The owner, 12.11.2026: while there are not enough scanners, packs may be
scanned at the packers only, and an order must still ship by them. Pinned
here, through the service and the routes: what the packing table takes and
refuses, in which sentence, with the fifth tick on and off and alone; that it
records no verdict and no defect; the write-off on a first scan there; the
ticks (an order placed with packing alone, the schema's sentence); an order
read, dated, capped and closed by packing; and that a packed event moves no
credit, no norm, no clock, no tempo and no productivity figure. Since «ЗВ-5»
(P-183) the ticks are the order's own: every case ticks the pack's order.
"""

import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError
from stock_helpers import shelve

import services.production_service as production
from core import credit, tempo
from core.errors import ConflictError
from core.route import FULL_ROUTE, Route
from core.serials import mint_serial
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    BatterySpec,
    BatteryUnit,
    Material,
    MaterialTransaction,
    ProductionOrder,
    ProductionOrderItem,
    ProductionSettings,
    StageEvent,
    Workplace,
)
from main import CONSTRAINT_MESSAGES
from services import norms_service, productivity, scan_write_off
from services.order_route import order_route, route_values
from services.order_service import ROUTE_EMPTY
from services.ws_manager import manager

# `asyncio_mode = auto` runs the async tests; the two pure ones below stay plain.
pytestmark = [pytest.mark.db]

API = "/api/v1/production"
ORDERS = "/api/v1/orders"


def _clear_order_budgets() -> None:
    import redis as redis_sync

    client = redis_sync.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
    try:
        for key in client.scan_iter("rl:orders_*"):
            client.delete(key)
    finally:
        client.close()


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    async def swallow(*args, **kwargs) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)
    monkeypatch.setattr(manager, "notify_dashboard", swallow)
    # Trucks are order writes; Redis is not rolled back between tests.
    _clear_order_budgets()
    yield
    _clear_order_budgets()


async def tick(db, order: ProductionOrder, **ticks: bool) -> None:
    """Tick the order's stages directly, the fifth included: the four work stages changed by `ticks`."""
    route = Route(**{**FULL_ROUTE.flags(), **ticks})
    for column, value in route_values(route).items():
        setattr(order, column, value)
    await db.flush()


async def a_ticked_order(db, **ticks: bool) -> ProductionOrder:
    """An order in work with no rows, only its ticks -- what a pack on the floor belongs to."""
    order = ProductionOrder(customer="ТОВ «Стіл»", status="placed", placed_by_name="Т")
    db.add(order)
    await db.flush()
    await tick(db, order, **ticks)
    return order


ALONE = {"assembly": False, "welding": False, "soldering": False, "testing": False, "packing": True}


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


async def an_order(db, card: BatteryConfig, quantity: int, **ticks: bool) -> ProductionOrder:
    order = ProductionOrder(customer="ТОВ «Пакування»", status="placed", placed_by_name="Т")
    db.add(order)
    await db.flush()
    await tick(db, order, **ticks)
    db.add(
        ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=quantity, position=0)
    )
    await db.flush()
    return order


# --------------------------------------------------------------------------
# The packing table
# --------------------------------------------------------------------------


@pytest.mark.parametrize("ticked", [True, False], ids=["ticked", "unticked"])
async def test_the_packing_table_takes_a_checked_pack(db, ticked):
    order = await a_ticked_order(db, packing=ticked)
    unit = await a_unit(db, await a_card(db), "ready", order.id)
    packing = await a_table(db, "packing")

    result = await production.record_scan(db, unit.serial, packing.code)

    assert result["unit"]["current_stage"] == "packed"
    assert [e.stage for e in await events_of(db, unit)] == ["packed"]


@pytest.mark.parametrize("ticked", [True, False], ids=["ticked", "unticked"])
async def test_an_unchecked_pack_is_sent_to_vtk_first(db, ticked):
    order = await a_ticked_order(db, packing=ticked)
    unit = await a_unit(db, await a_card(db), "soldered", order.id)
    packing = await a_table(db, "packing")

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, packing.code)

    assert refused.value.detail == "Цей виріб ще не пройшов ВТК — спершу ВТК, потім пакування."
    assert await events_of(db, unit) == []


async def test_a_second_packing_scan_is_the_duplicate(db):
    unit = await a_unit(db, await a_card(db), "ready")
    packing = await a_table(db, "packing")
    await production.record_scan(db, unit.serial, packing.code)

    with pytest.raises(ConflictError):
        await production.record_scan(db, unit.serial, packing.code)
    assert [e.stage for e in await events_of(db, unit)] == ["packed"]


async def test_packing_alone_takes_a_blank_and_writes_it_off_once(db, make_worker):
    director = await make_worker("super_admin")
    await scan_write_off.set_auto_spend(db, True, director)
    order = await a_ticked_order(db, **ALONE)
    strip = Material(name=f"Стрічка-{uuid.uuid4().hex[:4]}", unit="м", current_stock=Decimal(10))
    db.add(strip)
    await db.flush()
    await shelve(db, strip)
    card = await a_card(db)
    db.add(BatterySpec(battery_id=card.id, material_id=strip.id, quantity_per_unit=Decimal("1")))
    await db.flush()
    unit = await a_unit(db, card, "printed", order.id)
    packing = await a_table(db, "packing")

    result = await production.record_scan(db, unit.serial, packing.code)

    assert result["unit"]["current_stage"] == "packed"
    assert result["stock_shortage"] == []
    spent = await db.scalar(
        select(func.count())
        .select_from(MaterialTransaction)
        .where(MaterialTransaction.unit_id == unit.id, MaterialTransaction.tx_type == "AUTO_SPEND")
    )
    assert spent == 1
    await db.refresh(strip)
    assert strip.current_stock == Decimal("9")


async def test_no_verdict_and_no_defect_at_the_packing_table(db):
    unit = await a_unit(db, await a_card(db), "ready")
    packing = await a_table(db, "packing")

    with pytest.raises(ConflictError) as verdict:
        await production.record_test_result(db, unit.serial, packing.code, "ok")
    assert verdict.value.detail.startswith("Результат перевірки ставлять лише на столі ВТК")
    with pytest.raises(ConflictError) as defect:
        await production.record_floor_defect(db, unit.serial, packing.code, "Вм'ятина")
    assert defect.value.detail == (
        "На столі пакування брак не записують — віднесіть виріб на стіл ВТК, там його перевірять."
    )
    assert await events_of(db, unit) == []


async def test_a_packed_pack_rechecked_at_vtk_is_ready_again(db):
    unit = await a_unit(db, await a_card(db), "packed")
    vtk = await a_table(db, "testing")

    result = await production.record_test_result(db, unit.serial, vtk.code, "ok")

    assert result["unit"]["current_stage"] == "ready"


async def test_the_packing_screen_has_no_day_and_no_clock_and_counts_its_packs(db, make_worker):
    packer = await make_worker("worker")
    packing = await a_table(db, "packing")
    await production.bind_worker(db, packer, packing.code)
    unit = await a_unit(db, await a_card(db), "ready")
    await production.record_scan(db, unit.serial, packing.code)

    view = await production.station_view(db, packing.code)

    assert view["effective_kind"] == "packing"
    assert view["day"] is None
    assert view["norm_clock"] is None
    assert view["today"]["packed"] == 1


# --------------------------------------------------------------------------
# The ticks
# --------------------------------------------------------------------------


async def test_an_order_placed_with_packing_alone_is_ready_by_packing(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin")
    card = await a_card(db)
    body = {
        "customer": "ТОВ «Лише пакування»",
        "items": [{"battery_id": card.id, "quantity": 2}],
        "route": ALONE,
    }

    placed = await client.post(ORDERS, json=body, headers=auth_cookie(director))

    assert placed.status_code == 200, placed.text
    data = placed.json()["data"]
    assert data["route"] == ALONE
    assert data["ready_stage"] == "packed" and data["ready_stage_word"] == "Пакування"
    order = await db.get(ProductionOrder, data["id"])
    assert order is not None
    assert order_route(order) == Route.from_flags(ALONE)


async def test_the_schema_takes_packing_alone_and_refuses_no_tick_with_the_sentence(db):
    card = await a_card(db)
    order = await an_order(db, card, 1, **ALONE)
    with pytest.raises(IntegrityError) as refused:
        async with db.begin_nested():
            await db.execute(
                sa_text("UPDATE production_orders SET scan_packing = false WHERE id = :o"),
                {"o": order.id},
            )
    assert "ck_production_orders_route_not_empty" in str(refused.value)
    assert CONSTRAINT_MESSAGES["ck_production_orders_route_not_empty"] == ROUTE_EMPTY
    stored = await db.scalar(
        select(ProductionOrder.scan_packing).where(ProductionOrder.id == order.id)
    )
    assert stored is True
    # The plant's own row keeps its CHECK until «ЗВ-5c» drops the columns.
    assert "ck_production_settings_route_not_empty" in CONSTRAINT_MESSAGES
    assert ProductionSettings.__table__.c.scan_packing is not None


# --------------------------------------------------------------------------
# An order read, dated, capped and closed by packing
# --------------------------------------------------------------------------


async def test_an_order_is_ready_and_80_percent_by_packing(db, client, auth_cookie, make_worker):
    director = await make_worker("super_admin")
    card = await a_card(db)
    order = await an_order(db, card, 10)
    for _ in range(6):
        await a_unit(db, card, "ready", order.id)
    for _ in range(4):
        await a_unit(db, card, "packed", order.id)

    # Unticked: «Упаковано» is a number, readiness is by «ВТК».
    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["ready"] == 10 and page["percent"] == 100.0
    assert page["packed"] == 4 and page["items"][0]["packed"] == 4
    assert page["bar"]["packed"] == 4
    assert page["route_full"] is True
    # The four stage keys every older bundle parses, never a fifth.
    assert set(page["passed"]) == {"assembled", "welded", "soldered", "testing"}
    assert set(page["items"][0]["passed"]) == {"assembled", "welded", "soldered", "testing"}

    await tick(db, order, packing=True)
    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["ready"] == 4
    assert page["percent"] == 88.0  # (6 × 80 % + 4 × 100 %) ÷ 10
    assert page["stage_percent"]["ready"] == 100.0
    assert page["stage_percent"]["packed"] == 40.0
    assert page["ready_stage"] == "packed" and page["ready_stage_word"] == "Пакування"
    assert page["route_full"] is False
    assert page["route_stages"][-1] == "packed"
    assert page["bar"]["done"] == 4 and page["bar"]["packed"] == 4
    assert page["bar"]["waiting"][0] == {"stage": "ready", "next": "packed", "packs": 6}

    # Packing alone: a checked pack counts for nothing until it is packed.
    await tick(db, order, **ALONE)
    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["ready"] == 4 and page["percent"] == 40.0


async def test_the_date_is_unknown_naming_packing_until_it_is_timed(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin")
    card = await a_card(db)
    order = await an_order(db, card, 2, packing=True)
    for _ in range(2):
        await a_unit(db, card, "ready", order.id)

    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]

    assert page["eta"]["state"] == "unknown"
    assert page["eta"]["unknown_stage"] == "packed"
    assert "packed" in page["eta"]["articles"][0]["stages"]


async def test_a_truck_is_capped_by_packed_packs_and_the_last_closes_by_packing(
    db, client, auth_cookie, make_worker
):
    lead = await make_worker("super_admin", full_name="Директор Пакування")
    card = await a_card(db)
    order = await an_order(db, card, 5, packing=True)
    for _ in range(3):
        await a_unit(db, card, "packed", order.id)
    for _ in range(2):
        await a_unit(db, card, "ready", order.id)
    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(lead))).json()["data"]
    item = page["items"][0]["item_id"]
    assert page["items"][0]["on_shelf"] == 3

    def truck(packs: int):
        body = {"lines": [{"item_id": item, "quantity": packs}], "note": None}
        return client.post(f"{ORDERS}/{order.id}/shipments", json=body, headers=auth_cookie(lead))

    over = await truck(4)
    assert over.status_code == 409
    assert over.json()["detail"] == (
        f"{card.name}: готових 3, відправлено 0 — ще 3 можна відправити, 1 ні; "
        "спершу скани на етапі «Пакування»"
    )
    assert (await truck(3)).status_code == 200

    await db.execute(
        sa_text("UPDATE battery_units SET current_stage = 'packed' WHERE order_id = :o"),
        {"o": order.id},
    )
    last = await truck(2)
    assert last.status_code == 200, last.text
    closed = last.json()["data"]
    assert closed["status"] == "shipped"
    assert closed["shipped_stage"] == "packed"
    await db.refresh(order)
    assert order.shipped_stage == "packed"


# --------------------------------------------------------------------------
# A packed event moves no money and no tempo
# --------------------------------------------------------------------------


def _event(event_id: int, stage: str, worker_id: int, minutes: int) -> credit.PackEvent:
    return credit.PackEvent(
        event_id=event_id,
        unit_id=1,
        battery_id=1,
        stage=stage,
        pass_no=1,
        worker_id=worker_id,
        specialization_code=None,
        scanned_at=datetime(2026, 11, 16, 8, tzinfo=UTC) + timedelta(minutes=minutes),
    )


def test_credit_a_packed_event_earns_no_line():
    checked = [_event(1, "welded", 7, 0), _event(2, "tested_ok", 8, 5)]
    packed = [*checked, _event(3, "packed", 9, 9)]

    assert credit.pack_lines(packed) == credit.pack_lines(checked)
    assert 9 not in credit.net_by_task(credit.pack_lines(packed))
    assert "packed" not in credit.CREDIT_STAGES


def test_tempo_a_packed_event_has_no_family_and_times_nothing():
    def event(key: int, stage: str, minutes: int) -> tempo.TempoEvent:
        return tempo.TempoEvent(
            key=key,
            stage=stage,
            workplace_id=1,
            scanned_at=datetime(2026, 11, 16, 8, tzinfo=UTC) + timedelta(minutes=minutes),
            source="station",
        )

    welds = [event(i, "welded", 2 * i) for i in range(1, 6)]
    packs = [event(10 + i, "packed", 2 * i + 1) for i in range(1, 6)]

    assert tempo.family_of(packs[0]) is None
    assert tempo.person_tempo(packs) is None
    assert tempo.by_family(welds + packs) == tempo.by_family(welds)
    assert tempo.person_tempo(welds + packs) == tempo.person_tempo(welds)


async def test_norms_a_packer_has_no_task_no_percent_and_no_clock(db, make_worker):
    packer = await make_worker("worker")
    packing = await a_table(db, "packing")
    await production.bind_worker(db, packer, packing.code)
    for _ in range(3):
        unit = await a_unit(db, await a_card(db), "ready")
        await production.record_scan(db, unit.serial, packing.code)

    day = await norms_service.worker_norms(db, packer.id, today_kyiv(), now_kyiv())

    assert day["tasks"] == []
    assert day["clock"] is None
    assert norms_service.day_percent(day) == (None, 0)


async def test_productivity_a_packers_scans_are_never_counted(db, make_worker):
    packer = await make_worker("worker")
    packing = await a_table(db, "packing")
    await production.bind_worker(db, packer, packing.code)
    for _ in range(2):
        unit = await a_unit(db, await a_card(db), "ready")
        await production.record_scan(db, unit.serial, packing.code)

    today = today_kyiv()
    people = await productivity.people(db, today, today)

    assert packer.id not in {row["worker_id"] for row in people}
    card = await productivity.person(db, packer.id, today, today)
    assert card["stages"] == []
    assert card["days"] == []
