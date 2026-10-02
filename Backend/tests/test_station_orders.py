"""The pick by order at the assembly table («У-4», 02.10.2026).

The owner: «на сборке выбор по ЗАКАЗУ: заказ → батарея → печать N наклеек».
Pinned here: the station reads the orders in work with what each still needs;
a run picked by order writes `order_id` on every unit, which is what the
order's bar is read from; a shipped or cancelled order, or an article the
order does not hold, is refused with the sentence; a run over what is left is
allowed (the spares go to the defect shelf); «лише за замовленням» refuses a
run without an order; and every scan answers with the card of the article
just scanned — the cell, the scheme and the media digests.
"""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text

import services.production_service as production
from core.errors import ConflictError, NotFoundError
from core.security import create_kiosk_token
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.models import (
    BatteryCell,
    BatteryConfig,
    BatteryUnit,
    ProductionOrder,
    ProductionOrderItem,
    Workplace,
)
from services import order_reads, unit_labels
from services.unit_labels import LabelRun
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
KIOSK_PASSWORD = "correct-horse-battery"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture
def printer(monkeypatch) -> list[list[str]]:
    calls: list[list[str]] = []

    async def queue(db, serials, battery, made_on, printer=None):
        calls.append(list(serials))
        return LabelRun("spec", "Принтер специфікацій", None, [], None)

    monkeypatch.setattr(unit_labels, "queue_unit_labels", queue)
    return calls


async def a_table(db) -> Workplace:
    table = Workplace(
        code=f"o_{uuid.uuid4().hex[:10]}", station_kind="assembly", label_uk="Збирання"
    )
    db.add(table)
    await db.flush()
    return table


async def a_card(db, *, series: int | None = None, parallel: int | None = None) -> BatteryConfig:
    """A free-named card, or with a scheme a whole constructor article on a cell of its own."""
    if series is None or parallel is None:
        card = BatteryConfig(name=f"PRO-ORD-{uuid.uuid4().hex[:8]}", norm=1)
    else:
        code = f"T{uuid.uuid4().hex[:6].upper()}"
        db.add(BatteryCell(code=code, form_factor="21700", is_active=True))
        await db.flush()
        card = BatteryConfig(
            name=f"PRO-{series}S{parallel}P-21700-{code}-01",
            norm=1,
            cells_series=series,
            cells_parallel=parallel,
            form_factor="21700",
            cell_code=code,
            revision=1,
        )
    db.add(card)
    await db.flush()
    return card


async def an_order(db, items: list[tuple[BatteryConfig, int]], **fields) -> ProductionOrder:
    order = ProductionOrder(customer="ТОВ «Дніпро»", placed_by_name="Партнер", **fields)
    db.add(order)
    await db.flush()
    for position, (card, quantity) in enumerate(items):
        db.add(
            ProductionOrderItem(
                order_id=order.id, battery_id=card.id, quantity=quantity, position=position
            )
        )
    await db.flush()
    return order


async def a_unit(db, card: BatteryConfig, order_id: int | None, stage: str) -> BatteryUnit:
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=card.id,
        current_stage=stage,
        rework_pass=1,
        created_at=now_kyiv(),
        order_id=order_id,
    )
    if stage == "discarded":
        unit.discarded_at = now_kyiv()
        unit.discarded_by_name = "Тест"
    db.add(unit)
    await db.flush()
    return unit


@pytest.fixture
async def pick_mode(db):
    """The settings row is the plant's one row: put it back whatever a test does."""
    before = (await production.ensure_settings(db)).assembly_pick_mode
    yield
    settings = await production.ensure_settings(db)
    settings.assembly_pick_mode = before
    await db.commit()


# ── The station's list ───────────────────────────────────────────────────────


async def test_the_station_reads_the_orders_in_work_with_what_each_still_needs(db):
    card = await a_card(db, series=3, parallel=4)
    order = await an_order(db, [(card, 10)])
    for stage in ("printed", "welded", "ready"):
        await a_unit(db, card, order.id, stage)
    await a_unit(db, card, order.id, "discarded")
    shipped = await an_order(db, [(card, 5)], status="shipped", shipped_at=now_kyiv())
    await db.commit()

    answer = await order_reads.station_orders(db)

    assert answer["mode"] in ("both", "order")
    ids = [row["id"] for row in answer["orders"]]
    assert order.id in ids and shipped.id not in ids
    row = next(r for r in answer["orders"] if r["id"] == order.id)
    item = row["items"][0]
    # A discarded label is not made; the three others are, whatever their stage.
    assert (item["quantity"], item["made"], item["remaining"]) == (10, 3, 7)
    assert item["battery"]["cell_code"] == card.cell_code
    assert (item["battery"]["cells_series"], item["battery"]["cells_parallel"]) == (3, 4)
    assert set(item["battery"]["media"]) == {"photo", "model3d", "model3d_thumb"}


async def test_remaining_never_drops_below_zero(db):
    card = await a_card(db)
    order = await an_order(db, [(card, 1)])
    await a_unit(db, card, order.id, "printed")
    await a_unit(db, card, order.id, "printed")
    await db.commit()

    answer = await order_reads.station_orders(db)

    row = next(r for r in answer["orders"] if r["id"] == order.id)
    assert row["items"][0]["remaining"] == 0


async def test_the_list_is_the_stations_behind_the_kiosk_gate(client, db, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    table = await a_table(db)
    await db.commit()
    kiosk = {"Cookie": f"kiosk_token={create_kiosk_token()}"}

    ok = await client.get(f"{API}/station/{table.code}/orders", headers=kiosk)
    locked = await client.get(f"{API}/station/{table.code}/orders")

    assert ok.status_code == 200, ok.text
    assert set(ok.json()["data"]) == {"mode", "orders"}
    assert locked.status_code == 401


# ── A run picked by order ────────────────────────────────────────────────────


async def test_a_run_picked_by_order_writes_the_order_on_every_unit(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    order = await an_order(db, [(card, 4)])
    await db.commit()

    result = await production.create_units(db, table.code, card.id, 3, order_id=order.id)

    assert result["order_id"] == order.id
    serials = [u["serial"] for u in result["units"]]
    stored = (
        (await db.execute(select(BatteryUnit.order_id).where(BatteryUnit.serial.in_(serials))))
        .scalars()
        .all()
    )
    assert stored == [order.id] * 3
    assert (await order_reads.live_units(db, order.id)) == {card.id: 3}


async def test_a_run_over_what_is_left_is_allowed(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    order = await an_order(db, [(card, 2)])
    await db.commit()

    result = await production.create_units(db, table.code, card.id, 5, order_id=order.id)

    assert len(result["units"]) == 5


@pytest.mark.parametrize("status", ["shipped", "cancelled"])
async def test_an_order_out_of_work_is_refused_with_its_number(db, printer, status):
    table = await a_table(db)
    card = await a_card(db)
    stamp = {"shipped_at": now_kyiv()} if status == "shipped" else {"cancelled_at": now_kyiv()}
    order = await an_order(db, [(card, 2)], status=status, **stamp)
    await db.commit()

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, card.id, 1, order_id=order.id)

    assert refused.value.detail == f"Замовлення № {order.id} вже відвантажено або скасовано"
    assert printer == []


async def test_an_article_the_order_does_not_hold_is_refused(db, printer):
    table = await a_table(db)
    ordered = await a_card(db)
    other = await a_card(db)
    order = await an_order(db, [(ordered, 2)])
    await db.commit()

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, other.id, 1, order_id=order.id)

    assert refused.value.detail == (
        f"У замовленні № {order.id} немає виробу «{other.name}» — "
        "виберіть позицію зі списку замовлення"
    )


async def test_a_missing_order_is_refused(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    await db.commit()

    with pytest.raises(NotFoundError):
        await production.create_units(db, table.code, card.id, 1, order_id=10_000_000)


async def test_orders_only_refuses_a_run_without_an_order(db, printer, make_worker, pick_mode):
    lead = await make_worker("shift_lead")
    table = await a_table(db)
    card = await a_card(db)
    order = await an_order(db, [(card, 2)])
    await db.commit()

    view = await production.set_pick_mode(db, "order", lead)
    assert view["assembly_pick_mode"] == "order"

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, card.id, 1)
    assert refused.value.detail == production.ORDERS_ONLY

    # By order it still prints.
    result = await production.create_units(db, table.code, card.id, 1, order_id=order.id)
    assert result["order_id"] == order.id


async def test_the_pick_mode_route_is_the_foremans_and_refuses_a_third_word(
    client, make_worker, auth_cookie, pick_mode
):
    lead = await make_worker("shift_lead")
    worker = await make_worker("worker")

    refused = await client.put(f"{API}/pick-mode", json={"mode": "all"}, headers=auth_cookie(lead))
    forbidden = await client.put(
        f"{API}/pick-mode", json={"mode": "order"}, headers=auth_cookie(worker)
    )
    ok = await client.put(f"{API}/pick-mode", json={"mode": "both"}, headers=auth_cookie(lead))

    assert refused.status_code == 422
    assert refused.json()["detail"] == production.PICK_MODE_UNKNOWN
    assert forbidden.status_code == 403
    assert ok.status_code == 200
    assert ok.json()["data"]["assembly_pick_mode"] == "both"


# ── The card after every scan ────────────────────────────────────────────────


async def test_every_scan_answers_with_the_card_of_the_article(db):
    table = await a_table(db)
    card = await a_card(db, series=6, parallel=3)
    unit = await a_unit(db, card, None, "printed")
    await db.commit()

    result = await production.record_scan(db, unit.serial, table.code)

    battery = result["battery"]
    assert battery["id"] == card.id
    assert battery["name"] == card.name
    assert battery["cell_code"] == card.cell_code
    assert (battery["cells_series"], battery["cells_parallel"]) == (6, 3)
    assert battery["media"] == {"photo": None, "model3d": None, "model3d_thumb": None}
