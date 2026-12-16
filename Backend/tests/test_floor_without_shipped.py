"""«Зараз на ділянках» without what left the plant (P-221, owner 16.12.2026).

The owner: the card is what the plant has now, so a shipped pack must leave
it. A truck names no pack, so the floor presumes which: the furthest done
stage first, the oldest first inside a stage (`core.shipped_presumption`).
Pinned here against a real database: a shipped assembly-only order leaves
nothing, a part shipment takes the oldest, a void brings them back, a pack
without an order is never touched, a full-route order gives from «Готово»
first, and the list behind a rack cell agrees with the cell.
"""

import os
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

import services.telegram_service as tg
from core.route import FULL_ROUTE, Route
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.models import BatteryConfig, BatteryUnit, ProductionOrder
from services import production_reads
from services.order_route import route_values

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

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
def an_order_write_budget():
    """Each truck is an order write: the budget is emptied around every test."""
    _clear_order_budgets()
    yield
    _clear_order_budgets()


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """A truck fans out to Telegram; nothing here reads the words."""

    async def nothing(chat_ids, text, document=None):
        return None

    monkeypatch.setattr(tg, "notify_chats", nothing)


@pytest_asyncio.fixture
async def partner(db, make_worker):
    from core.role_registry import refresh_roles

    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return await make_worker(
        code,
        full_name="Партнер Ділянок",
        specialization="order_manager",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def lead(make_worker):
    return await make_worker("super_admin", full_name="Директор Ділянок")


async def a_card(db) -> BatteryConfig:
    card = BatteryConfig(name=f"FLOOR-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def packs(
    db, card: BatteryConfig, stage: str, count: int, order_id: int | None, days_old: int
) -> list[BatteryUnit]:
    """`count` packs standing at `stage` since `days_old` days ago (no event: the label's age)."""
    made: list[BatteryUnit] = []
    for _ in range(count):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(
            serial=mint_serial(n),
            battery_id=card.id,
            current_stage=stage,
            order_id=order_id,
            created_at=now_kyiv() - timedelta(days=days_old),
        )
        db.add(unit)
        made.append(unit)
    await db.flush()
    return made


async def place(client, auth_cookie, who, card: BatteryConfig, quantity: int) -> dict:
    body = {"customer": "ТОВ «Склад»", "items": [{"battery_id": card.id, "quantity": quantity}]}
    answer = await client.post(ORDERS, json=body, headers=auth_cookie(who))
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


async def set_route(db, order_id: int, **ticks: bool) -> None:
    order = await db.get(ProductionOrder, order_id)
    assert order is not None
    for column, value in route_values(Route(**{**FULL_ROUTE.flags(), **ticks})).items():
        setattr(order, column, value)
    await db.flush()


async def ship(client, auth_cookie, who, order: dict, quantity: int) -> dict:
    item = order["items"][0]["item_id"]
    body = {"lines": [{"item_id": item, "quantity": quantity}], "note": None}
    answer = await client.post(
        f"{ORDERS}/{order['id']}/shipments", json=body, headers=auth_cookie(who)
    )
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


async def board_row(db, card: BatteryConfig) -> dict | None:
    board = await production_reads.dashboard(db, now_kyiv().date())
    return next((row for row in board["wip"] if row["battery_id"] == card.id), None)


ASSEMBLY_ONLY = {"welding": False, "soldering": False, "testing": False}


async def test_a_shipped_assembly_only_order_leaves_nothing_on_the_floor(
    db, client, auth_cookie, partner, lead
):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, card, 4)
    await set_route(db, order["id"], **ASSEMBLY_ONLY)
    await packs(db, card, "assembled", 4, order["id"], days_old=3)
    row = await board_row(db, card)
    assert row is not None and row["assembled"] == 4

    await ship(client, auth_cookie, lead, order, 4)

    assert await board_row(db, card) is None
    assert (card.id, "assembled") not in await production_reads.rack_ages(db)
    rack = await production_reads.rack_units(db, "assembled", card.id)
    assert (rack["total"], rack["units"]) == (0, [])


async def test_a_part_shipment_takes_the_oldest_and_the_rack_list_agrees_with_the_cell(
    db, client, auth_cookie, partner, lead
):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, card, 10)
    await set_route(db, order["id"], **ASSEMBLY_ONLY)
    oldest = await packs(db, card, "assembled", 2, order["id"], days_old=10)
    middle = await packs(db, card, "assembled", 2, order["id"], days_old=5)
    young = await packs(db, card, "assembled", 2, order["id"], days_old=1)

    await ship(client, auth_cookie, lead, order, 3)

    row = await board_row(db, card)
    assert row is not None and row["assembled"] == 3
    rack = await production_reads.rack_units(db, "assembled", card.id)
    assert rack["total"] == row["assembled"]
    # The two of ten days and the elder of five days left first.
    kept = {u["serial"] for u in rack["units"]}
    assert kept & {u.serial for u in oldest} == set()
    assert len(kept & {u.serial for u in middle}) == 1
    assert kept >= {u.serial for u in young}
    # Nothing of ten days is left, so the rack is not past the owner's week.
    assert row["ages"]["assembled"]["over_week"] == 0


async def test_a_void_puts_the_packs_back(db, client, auth_cookie, partner, lead):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, card, 3)
    await set_route(db, order["id"], **ASSEMBLY_ONLY)
    await packs(db, card, "assembled", 3, order["id"], days_old=2)
    page = await ship(client, auth_cookie, lead, order, 2)
    row = await board_row(db, card)
    assert row is not None and row["assembled"] == 1

    shipment = page["shipments"][0]["id"]
    voided = await client.post(
        f"{ORDERS}/{order['id']}/shipments/{shipment}/void",
        json={"reason": "Машина не поїхала"},
        headers=auth_cookie(lead),
    )
    assert voided.status_code == 200, voided.text

    row = await board_row(db, card)
    assert row is not None and row["assembled"] == 3
    assert (await production_reads.rack_units(db, "assembled", card.id))["total"] == 3


async def test_a_pack_without_an_order_is_never_touched(db, client, auth_cookie, partner, lead):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, card, 2)
    await set_route(db, order["id"], **ASSEMBLY_ONLY)
    await packs(db, card, "assembled", 2, order["id"], days_old=1)
    # Older than the order's packs: by age alone they would go first.
    loose = await packs(db, card, "assembled", 3, None, days_old=20)

    await ship(client, auth_cookie, lead, order, 2)

    row = await board_row(db, card)
    assert row is not None and row["assembled"] == 3
    rack = await production_reads.rack_units(db, "assembled", card.id)
    assert {u["serial"] for u in rack["units"]} == {u.serial for u in loose}
    assert row["ages"]["assembled"]["over_week"] == 3


async def test_a_full_route_order_gives_from_ready_first(db, client, auth_cookie, partner, lead):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, card, 6)
    await packs(db, card, "ready", 3, order["id"], days_old=2)
    await packs(db, card, "soldered", 4, order["id"], days_old=4)

    await ship(client, auth_cookie, lead, order, 2)

    row = await board_row(db, card)
    assert row is not None
    assert (row["ready"], row["soldered"]) == (1, 4)
    assert (await production_reads.rack_units(db, "soldered", card.id))["total"] == 4
