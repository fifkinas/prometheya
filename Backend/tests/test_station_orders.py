"""The pick by order at the assembly table («У-4», 02.10.2026).

The owner: «на сборке выбор по ЗАКАЗУ: заказ → батарея → печать N наклеек».
Pinned here: the station reads the orders in work with what each still needs;
a run picked by order writes `order_id` on every unit, which is what the
order's bar is read from; a shipped or cancelled order, or an article the
order does not hold, is refused with the sentence; since «У-8» (16.11.2026) a
run over what the order still needs is refused with the number and whom to
ask, two tables cannot both print the last labels, and a written-off pack
opens the order for its replacement; «лише за замовленням» refuses a run
without an order; and every scan answers with the card of the article just
scanned — the cell, the scheme and the media digests.
"""

import asyncio
import uuid

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import delete, select
from sqlalchemy import text as sa_text

import services.production_service as production
from core.errors import ConflictError, NotFoundError
from core.security import create_kiosk_token
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    AdminActionLog,
    BatteryCell,
    BatteryConfig,
    BatteryUnit,
    LabelRun,
    ProductionOrder,
    ProductionOrderItem,
    Worker,
    Workplace,
)
from services import order_made, order_reads, order_service, unit_labels
from services.unit_labels import LabelRun as PrintedRun
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
KIOSK_PASSWORD = "correct-horse-battery"
# Long enough for a blocked statement to have reached the lock (test_concurrency).
BLOCKED = 0.3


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
        return PrintedRun("spec", "Принтер специфікацій", None, [], None)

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
    assert set(ok.json()["data"]) == {"mode", "label_run_default_quantity", "orders"}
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
    assert (await order_made.live_units(db, order.id)) == {card.id: 3}


async def test_a_run_over_what_the_order_needs_is_refused_with_the_number(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    order = await an_order(db, [(card, 5)])
    await a_unit(db, card, order.id, "printed")
    await a_unit(db, card, order.id, "welded")
    await db.commit()

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, card.id, 4, order_id=order.id)

    assert refused.value.code == "run_over_order"
    assert refused.value.detail == (
        f"Замовленню № {order.id} потрібно ще 3 шт. «{card.name}» - більше за ним не друкуємо. "
        "Надрукуйте 3 або зверніться до керівника зміни чи старшого."
    )
    assert printer == []
    # Exactly what is left still prints.
    result = await production.create_units(db, table.code, card.id, 3, order_id=order.id)
    assert len(result["units"]) == 3


async def test_a_fully_printed_order_refuses_a_run_and_names_whom_to_ask(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    order = await an_order(db, [(card, 2)])
    await a_unit(db, card, order.id, "printed")
    await a_unit(db, card, order.id, "ready")
    await db.commit()

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, card.id, 1, order_id=order.id)

    assert refused.value.code == "order_item_full"
    assert refused.value.detail == (
        f"Замовлення № {order.id} закрито для друку: «{card.name}» надруковано повністю - "
        "2 з 2. Потрібно більше - зверніться до керівника зміни або старшого."
    )
    assert printer == []


async def test_the_refusal_reaches_the_station_as_409_with_its_code(client, db, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    table = await a_table(db)
    card = await a_card(db)
    order = await an_order(db, [(card, 1)])
    await a_unit(db, card, order.id, "printed")
    await db.commit()
    kiosk = {"Cookie": f"kiosk_token={create_kiosk_token()}"}

    answer = await client.post(
        f"{API}/units",
        json={
            "workplace_code": table.code,
            "battery_id": card.id,
            "quantity": 1,
            "order_id": order.id,
        },
        headers=kiosk,
    )

    assert answer.status_code == 409, answer.text
    assert answer.json()["code"] == "order_item_full"


async def test_a_written_off_pack_opens_the_order_for_its_replacement(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    order = await an_order(db, [(card, 2)])
    await db.commit()
    first = await production.create_units(db, table.code, card.id, 2, order_id=order.id)
    assert first["order_left"] == 0

    # One label goes to «Брак»: it leaves «made», and its replacement prints.
    spoiled = (
        await db.execute(
            select(BatteryUnit).where(BatteryUnit.serial == first["units"][0]["serial"])
        )
    ).scalar_one()
    spoiled.current_stage = "defect"
    await db.commit()

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, card.id, 2, order_id=order.id)
    assert refused.value.code == "run_over_order"
    again = await production.create_units(db, table.code, card.id, 1, order_id=order.id)
    assert len(again["units"]) == 1
    assert again["order_left"] == 0


async def test_the_mint_answers_with_what_the_order_still_needs(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    other = await a_card(db)
    order = await an_order(db, [(card, 10), (other, 4)])
    await a_unit(db, other, order.id, "printed")
    await db.commit()

    result = await production.create_units(db, table.code, card.id, 3, order_id=order.id)
    rest = await production.create_units(db, table.code, card.id, 7, order_id=order.id)

    # Per article: the other article's label does not count against this one.
    assert result["order_left"] == 7
    assert rest["order_left"] == 0


async def test_a_run_by_article_is_not_capped(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    order = await an_order(db, [(card, 1)])
    await a_unit(db, card, order.id, "printed")
    await db.commit()

    result = await production.create_units(db, table.code, card.id, 5)

    assert len(result["units"]) == 5
    assert result["order_id"] is None
    assert result["order_left"] is None


async def test_two_tables_cannot_print_the_same_last_labels(monkeypatch):
    """Two sessions that really commit (docs/testing.md, the concurrency exception).

    Since «ДР-1» (P-166 D2) the run is minted and committed BEFORE it prints:
    the item's row lock lasts the mint, not the labels. So the first table's
    run is held inside its print, and the second -- asked while the first is
    still printing -- is refused at once with the number, without waiting
    for the first table's whole run (before «ДР-1» it waited on the lock).
    """
    gate = asyncio.Event()
    entered = asyncio.Event()
    calls: list[list[str]] = []

    async def slow_printer(db, serials, battery, made_on, printer=None):
        calls.append(list(serials))
        if len(calls) == 1:
            entered.set()
            await gate.wait()
        return PrintedRun("spec", "Принтер специфікацій", None, [], None)

    monkeypatch.setattr(unit_labels, "queue_unit_labels", slow_printer)

    async with AsyncSessionLocal() as setup:
        table = Workplace(
            code=f"o_{uuid.uuid4().hex[:10]}", station_kind="assembly", label_uk="Збирання"
        )
        card = BatteryConfig(name=f"PRO-ORD-{uuid.uuid4().hex[:8]}", norm=1)
        setup.add_all([table, card])
        await setup.flush()
        order = ProductionOrder(customer="ТОВ «Дніпро»", placed_by_name="Партнер")
        setup.add(order)
        await setup.flush()
        setup.add(
            ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=3, position=0)
        )
        await setup.commit()
        table_id, table_code, card_id, order_id = table.id, table.code, card.id, order.id

    first_db = AsyncSessionLocal()
    second_db = AsyncSessionLocal()
    try:
        first = asyncio.create_task(
            production.create_units(first_db, table_code, card_id, 3, order_id=order_id)
        )
        await asyncio.wait_for(entered.wait(), timeout=10)
        # The first run is printing; the second does not wait for it.
        with pytest.raises(ConflictError) as refused:
            await asyncio.wait_for(
                production.create_units(second_db, table_code, card_id, 1, order_id=order_id),
                timeout=BLOCKED * 5,
            )
        assert refused.value.code == "order_item_full"
        assert not first.done(), "the first run is still printing"
        await second_db.rollback()

        gate.set()
        assert (await asyncio.wait_for(first, timeout=10))["order_left"] == 0
        assert len(calls) == 1
    finally:
        gate.set()
        await first_db.close()
        await second_db.close()
        async with AsyncSessionLocal() as cleaner:
            await cleaner.execute(delete(BatteryUnit).where(BatteryUnit.order_id == order_id))
            await cleaner.execute(delete(LabelRun).where(LabelRun.workplace_id == table_id))
            await cleaner.execute(
                delete(ProductionOrderItem).where(ProductionOrderItem.order_id == order_id)
            )
            await cleaner.execute(delete(ProductionOrder).where(ProductionOrder.id == order_id))
            await cleaner.execute(delete(BatteryConfig).where(BatteryConfig.id == card_id))
            await cleaner.execute(delete(Workplace).where(Workplace.id == table_id))
            await cleaner.commit()


async def test_a_mint_and_an_office_correction_of_the_same_article_do_not_deadlock(monkeypatch):
    """The mint takes order then item, as a correction does (the review of «У-8»).

    The correction holds the order row and is paused before it touches the
    item; the mint is started and asserted to be waiting. With the item lock
    taken first the mint would hold the item and wait for the order, the
    correction would hold the order and wait for the item -- "deadlock
    detected" and a 500 on one side. Here both finish, and the mint obeys the
    quantity the correction wrote.
    """
    gate = asyncio.Event()
    entered = asyncio.Event()
    counted = order_service.live_units

    async def paused_count(db, order_id):
        entered.set()
        await gate.wait()
        return await counted(db, order_id)

    async def quick_printer(db, serials, battery, made_on, printer=None):
        return PrintedRun("spec", "Принтер специфікацій", None, [], None)

    monkeypatch.setattr(order_service, "live_units", paused_count)
    monkeypatch.setattr(unit_labels, "queue_unit_labels", quick_printer)

    tag = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as setup:
        actor = Worker(
            full_name=f"Коректор {tag}",
            unique_code=f"K{tag}",
            system_role="super_admin",
            tg_chat_id="4500098",
        )
        table = Workplace(
            code=f"o_{uuid.uuid4().hex[:10]}", station_kind="assembly", label_uk="Збирання"
        )
        card = BatteryConfig(name=f"PRO-ORD-{tag}", norm=1)
        setup.add_all([actor, table, card])
        await setup.flush()
        order = ProductionOrder(customer="ТОВ «Дніпро»", placed_by_name="Партнер")
        setup.add(order)
        await setup.flush()
        setup.add(
            ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=3, position=0)
        )
        await setup.commit()
        await setup.refresh(actor)
        table_id, table_code, card_id, order_id = table.id, table.code, card.id, order.id
        actor_id = actor.id

    office_db = AsyncSessionLocal()
    table_db = AsyncSessionLocal()
    try:
        correction = asyncio.create_task(
            order_service.update_order(
                office_db,
                order_id,
                actor,
                customer="ТОВ «Дніпро»",
                external_number=None,
                due_date=None,
                note=None,
                items=[(card_id, 2)],
                change_note=None,
                background_tasks=BackgroundTasks(),
            )
        )
        await asyncio.wait_for(entered.wait(), timeout=10)
        mint = asyncio.create_task(
            production.create_units(table_db, table_code, card_id, 2, order_id=order_id)
        )
        await asyncio.sleep(BLOCKED)
        assert not mint.done(), "the mint must wait for the order row the correction holds"

        gate.set()
        await asyncio.wait_for(correction, timeout=10)
        assert (await asyncio.wait_for(mint, timeout=10))["order_left"] == 0

        async with AsyncSessionLocal() as reader:
            assert await order_made.made_of(reader, order_id, card_id) == 2
            quantity = await reader.scalar(
                select(ProductionOrderItem.quantity).where(ProductionOrderItem.order_id == order_id)
            )
        assert quantity == 2
    finally:
        gate.set()
        await office_db.close()
        await table_db.close()
        async with AsyncSessionLocal() as cleaner:
            await cleaner.execute(delete(BatteryUnit).where(BatteryUnit.order_id == order_id))
            await cleaner.execute(delete(LabelRun).where(LabelRun.workplace_id == table_id))
            await cleaner.execute(
                delete(ProductionOrderItem).where(ProductionOrderItem.order_id == order_id)
            )
            await cleaner.execute(delete(ProductionOrder).where(ProductionOrder.id == order_id))
            await cleaner.execute(delete(BatteryConfig).where(BatteryConfig.id == card_id))
            await cleaner.execute(delete(Workplace).where(Workplace.id == table_id))
            await cleaner.execute(
                delete(AdminActionLog).where(AdminActionLog.admin_name == f"Коректор {tag}")
            )
            await cleaner.execute(delete(Worker).where(Worker.id == actor_id))
            await cleaner.commit()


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
