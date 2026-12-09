"""The board «В роботі» («ЗВ-2», owner's pictures of 12.11.2026; P-91 §2, P-131, P-183).

The board draws the list read of the orders in work -- the same `_order_view`
the order page reads -- so its stage numbers are the order page's numbers
under the same words. Pinned here: the article line is cumulative over the
order's own ticked stages and never rises left to right; a three-stage route
carries three stage keys; and the packs behind an article line
(`GET /orders/{id}/units`) -- 200 a page, the stage filter, the last scan
(never a reprint), the person for `VIEW_PRODUCTION` only and «приховано»
below the stealth gate, the refusals, and a page that costs the same few
queries whatever its size.
"""

import os
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import event, text

from core.route import FULL_ROUTE, Route
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.config import engine
from database.models import BatteryConfig, BatteryUnit, ProductionOrder, StageEvent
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
def an_order_budget():
    """The reads here spend `orders_read`; Redis is not rolled back with the test."""
    _clear_order_budgets()
    yield
    _clear_order_budgets()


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
        full_name="Партнер Дошки",
        specialization="order_manager",
        tg_chat_id="4800001",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def lead(make_worker):
    return await make_worker("super_admin", full_name="Директор Дошки", tg_chat_id="4800003")


async def a_card(db, prefix: str = "3S4P") -> BatteryConfig:
    card = BatteryConfig(name=f"{prefix}-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def units(
    db, order_id: int, card: BatteryConfig, stage: str, count: int
) -> list[BatteryUnit]:
    made = []
    for _ in range(count):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(
            serial=mint_serial(n), battery_id=card.id, current_stage=stage, order_id=order_id
        )
        db.add(unit)
        made.append(unit)
    await db.flush()
    return made


async def set_route(db, order_id: int, **ticks: bool) -> None:
    order = await db.get(ProductionOrder, order_id)
    assert order is not None
    route = Route(**{**FULL_ROUTE.flags(), **ticks})
    for column, value in route_values(route).items():
        setattr(order, column, value)
    await db.flush()


async def place(client, auth_cookie, who, items) -> dict:
    body = {"customer": "ТОВ «Дошка»", "items": items}
    answer = await client.post(ORDERS, json=body, headers=auth_cookie(who))
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


def item_of(order: dict, card: BatteryConfig) -> dict:
    return next(i for i in order["items"] if i["battery_id"] == card.id)


async def board(client, auth_cookie, who) -> list[dict]:
    answer = await client.get(ORDERS, params={"status": "placed"}, headers=auth_cookie(who))
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


async def packs(client, auth_cookie, who, order_id: int, item_id: int, **params):
    return await client.get(
        f"{ORDERS}/{order_id}/units",
        params={"item_id": item_id, **params},
        headers=auth_cookie(who),
    )


# ---------------------------------------------------------------------------
# The article line
# ---------------------------------------------------------------------------


async def test_the_article_line_is_cumulative_and_never_rises_left_to_right(
    db, client, auth_cookie, partner, lead
):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 20}])
    await units(db, order["id"], card, "assembled", 4)
    await units(db, order["id"], card, "welded", 3)
    await units(db, order["id"], card, "soldered", 2)
    await units(db, order["id"], card, "ready", 5)
    await units(db, order["id"], card, "packed", 1)

    row = next(o for o in await board(client, auth_cookie, lead) if o["id"] == order["id"])
    line = item_of(row, card)
    stages = row["route_stages"]
    assert stages == ["assembled", "welded", "soldered", "ready"]
    values = [line["bar"]["passed"][stage] for stage in stages]
    # A packed pack was checked, soldered, welded and assembled too.
    assert values == [15, 11, 8, 6]
    assert values == sorted(values, reverse=True)
    # The tail of the funnel: packed inside done, then sent, shelf, owed.
    assert line["bar"]["packed"] == 1
    assert (line["shipped"], line["on_shelf"], line["remaining"]) == (0, 6, 20)


async def test_a_three_stage_route_carries_three_stage_keys(db, client, auth_cookie, partner, lead):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 10}])
    await set_route(db, order["id"], welding=False)
    await units(db, order["id"], card, "assembled", 3)
    await units(db, order["id"], card, "soldered", 2)
    await units(db, order["id"], card, "ready", 1)

    row = next(o for o in await board(client, auth_cookie, partner) if o["id"] == order["id"])
    line = item_of(row, card)
    assert row["route_stages"] == ["assembled", "soldered", "ready"]
    assert list(line["bar"]["passed"]) == ["assembled", "soldered", "ready"]
    values = [line["bar"]["passed"][stage] for stage in row["route_stages"]]
    assert values == [6, 3, 1]


# ---------------------------------------------------------------------------
# The packs behind a line
# ---------------------------------------------------------------------------


async def test_packs_come_two_hundred_a_page_in_serial_order(
    db, client, auth_cookie, partner, lead
):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 500}])
    await units(db, order["id"], card, "assembled", 203)
    await units(db, order["id"], card, "ready", 2)
    item_id = item_of(order, card)["item_id"]

    first = await packs(client, auth_cookie, lead, order["id"], item_id)
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert (data["total"], data["pages"], data["page"], data["page_size"]) == (205, 2, 1, 200)
    assert len(data["units"]) == 200
    serials = [u["serial"] for u in data["units"]]
    assert serials == sorted(serials)

    second = (await packs(client, auth_cookie, lead, order["id"], item_id, page=2)).json()["data"]
    assert len(second["units"]) == 5
    assert second["units"][0]["serial"] > serials[-1]

    # A page past the end is the last page, not an empty one.
    beyond = (await packs(client, auth_cookie, lead, order["id"], item_id, page=9)).json()["data"]
    assert beyond["page"] == 2

    ready = (await packs(client, auth_cookie, lead, order["id"], item_id, stage="ready")).json()[
        "data"
    ]
    assert ready["total"] == 2
    assert {u["stage"] for u in ready["units"]} == {"ready"}


async def test_the_person_is_shown_to_the_plant_only_and_a_reprint_is_no_scan(
    db, client, auth_cookie, partner, lead, make_worker
):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 5}])
    (unit,) = await units(db, order["id"], card, "welded", 1)
    welder = await make_worker("worker", full_name="Зварник Дошки")
    at = now_kyiv() - timedelta(hours=2)
    db.add(
        StageEvent(
            unit_id=unit.id, stage="assembled", worker_id=None, scanned_at=at, source="station"
        )
    )
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="welded",
            worker_id=welder.id,
            scanned_at=at + timedelta(minutes=30),
            source="station",
        )
    )
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="reprint",
            worker_id=None,
            scanned_at=at + timedelta(hours=1),
            source="manual",
        )
    )
    await db.flush()
    item_id = item_of(order, card)["item_id"]

    plant = (await packs(client, auth_cookie, lead, order["id"], item_id)).json()["data"]
    (row,) = plant["units"]
    assert plant["shows_people"] is True
    assert row["stage"] == "welded"
    assert row["person"] == {"worker_id": welder.id, "full_name": "Зварник Дошки"}
    assert row["last_scan_at"].startswith((at + timedelta(minutes=30)).isoformat()[:16])

    outside = (await packs(client, auth_cookie, partner, order["id"], item_id)).json()["data"]
    (row,) = outside["units"]
    assert outside["shows_people"] is False
    assert "person" not in row
    assert row["last_scan_at"] is not None


async def test_a_hidden_person_reads_hidden_below_the_stealth_gate(
    db, client, auth_cookie, partner, lead, make_worker
):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 5}])
    (unit,) = await units(db, order["id"], card, "assembled", 1)
    hidden = await make_worker("worker", full_name="Прихований Збиральник", is_hidden=True)
    db.add(StageEvent(unit_id=unit.id, stage="assembled", worker_id=hidden.id, source="station"))
    await db.flush()
    reader = await make_worker(
        "hr", full_name="Кадри Дошки", granted_permissions=["manage_orders", "view_production"]
    )
    item_id = item_of(order, card)["item_id"]

    below = (await packs(client, auth_cookie, reader, order["id"], item_id)).json()["data"]
    assert below["units"][0]["person"] == {"worker_id": None, "full_name": "приховано"}
    above = (await packs(client, auth_cookie, lead, order["id"], item_id)).json()["data"]
    assert above["units"][0]["person"]["full_name"] == "Прихований Збиральник"


async def test_refusals_name_what_is_missing(db, client, auth_cookie, partner, lead, make_worker):
    card, other = await a_card(db), await a_card(db, "8S4P")
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 5}])
    elsewhere = await place(client, auth_cookie, partner, [{"battery_id": other.id, "quantity": 5}])

    foreign = await packs(
        client, auth_cookie, lead, order["id"], item_of(elsewhere, other)["item_id"]
    )
    assert foreign.status_code == 404
    assert "Цього виробу в замовленні немає" in foreign.text

    gone = await packs(client, auth_cookie, lead, 987_654, item_of(order, card)["item_id"])
    assert gone.status_code == 404

    bad_stage = await packs(
        client, auth_cookie, lead, order["id"], item_of(order, card)["item_id"], stage="shipped"
    )
    assert bad_stage.status_code == 422

    stranger = await make_worker("worker")
    refused = await packs(
        client, auth_cookie, stranger, order["id"], item_of(order, card)["item_id"]
    )
    assert refused.status_code == 403


async def test_a_page_costs_the_same_queries_whatever_its_size(
    db, client, auth_cookie, partner, lead, make_worker
):
    async def statements_for(count: int) -> int:
        card = await a_card(db)
        order = await place(
            client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 500}]
        )
        made = await units(db, order["id"], card, "welded", count)
        welder = await make_worker("worker")
        for unit in made:
            db.add(
                StageEvent(unit_id=unit.id, stage="welded", worker_id=welder.id, source="station")
            )
        await db.flush()
        seen: list[str] = []

        def record(conn, cursor, statement, parameters, context, executemany):
            seen.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", record)
        try:
            answer = await packs(
                client, auth_cookie, lead, order["id"], item_of(order, card)["item_id"]
            )
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", record)
        assert answer.status_code == 200, answer.text
        assert seen, "the listener saw nothing — it is not watching the test's connection"
        return len([s for s in seen if "battery_units" in s or "stage_events" in s])

    assert await statements_for(3) == await statements_for(60)
