"""The components of an order and the shelf («У-6», 02.10.2026).

The owner's «разместил → очікуйте → зелёный или красный»: what is pinned here
is the arithmetic (a bill of material over two articles, in pieces and in
metres), the three answers and their sentences, another order in work holding
its share of the shelf, the scan write-offs that shrink what an order still
needs, the placement that refuses a short answer until the partner says
«попри нестачу», the warehouse hearing a shortage once, and «Довезено» -- an
arrival booked for the order that turns it green and says so once.
"""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from stock_helpers import default_warehouse_id, shelve

import services.telegram_service as tg
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    BatterySpec,
    Material,
    MaterialTransaction,
    ProductionOrder,
)
from services.order_stock import quantity_words, transition

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ORDERS = "/api/v1/orders"
TRANSACTION = "/api/v1/director/transaction"
ARRIVAL_ORDERS = "/api/v1/director/arrival-orders"


@pytest.fixture
def sent(monkeypatch):
    captured: list[tuple[set[str], str]] = []

    async def capture(chat_ids, text, document=None):
        captured.append((set(chat_ids), text))

    monkeypatch.setattr(tg, "notify_chats", capture)
    return captured


@pytest_asyncio.fixture
async def partner(db, make_worker):
    from core.role_registry import refresh_roles

    bundle = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return await make_worker(
        bundle,
        full_name="Партнер Із Дніпра",
        specialization="order_manager",
        tg_chat_id="4500001",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def director(make_worker):
    return await make_worker("super_admin", full_name="Директор Заводу", tg_chat_id="4500003")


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
                battery_name=card.name,
                battery_id=card.id,
                material_id=material.id,
                quantity_per_unit=Decimal(per_unit),
            )
        )
    await db.flush()
    return card


async def check(client, auth_cookie, who, items):
    return await client.post(f"{ORDERS}/check", json={"items": items}, headers=auth_cookie(who))


async def place(client, auth_cookie, who, items, **fields):
    body = {"customer": "ТОВ «Дніпро-Енерго»", "items": items, **fields}
    return await client.post(ORDERS, json=body, headers=auth_cookie(who))


async def test_quantities_read_as_a_person_writes_them():
    assert quantity_words(Decimal("500.0000")) == "500"
    assert quantity_words(Decimal("44.4000")) == "44,4"
    assert quantity_words(Decimal("0.0000")) == "0"


async def test_a_change_of_answer_sends_once_and_only_on_the_edge():
    assert transition(None, "short") == "order_stock_short"
    assert transition("ok", "short") == "order_stock_short"
    assert transition("short", "short") is None
    assert transition("short", "ok") == "order_stock_ok"
    assert transition("unknown", "ok") is None
    assert transition("short", "unknown") is None


async def test_totals_over_two_articles_in_pieces_and_metres(db, client, auth_cookie, partner):
    balancer = await a_material(db, "Балансир", "шт", "1000")
    strip = await a_material(db, "Стрічка", "м", "200")
    first = await a_card(db, [(balancer, "2"), (strip, "0.3")])
    second = await a_card(db, [(strip, "0.5")])

    answer = await check(
        client,
        auth_cookie,
        partner,
        [{"battery_id": first.id, "quantity": 300}, {"battery_id": second.id, "quantity": 100}],
    )

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["status"] == "ok"
    assert data["sentence"] == "Складу вистачає"
    needed = {line["name"]: line["needed"] for line in data["lines"]}
    assert needed == {balancer.name: 600, strip.name: 140}
    assert all(line["short"] == 0 for line in data["lines"])


async def test_a_card_without_components_answers_unknown_and_names_it(
    db, client, auth_cookie, partner
):
    bare = await a_card(db, [])

    data = (
        await check(client, auth_cookie, partner, [{"battery_id": bare.id, "quantity": 5}])
    ).json()["data"]

    assert data["status"] == "unknown"
    assert data["missing"] == [bare.name]
    assert data["sentence"] == (
        f"Для {bare.name} не заповнено комплектуючі "
        "(Батареї → картка → Комплектуючі) — перевірку не виконано"
    )


async def test_a_short_shelf_refuses_the_placement_until_the_partner_says_so(
    db, client, auth_cookie, partner, make_worker, sent
):
    storekeeper = await make_worker("sub_admin", tg_chat_id="4500002")
    balancer = await a_material(db, "Балансир", "шт", "100")
    strip = await a_material(db, "Стрічка", "м", "10")
    card = await a_card(db, [(balancer, "2"), (strip, "0.25")])
    items = [{"battery_id": card.id, "quantity": 300}]

    data = (await check(client, auth_cookie, partner, items)).json()["data"]
    assert data["status"] == "short"
    assert data["short_words"] == f"{balancer.name} 500 шт, {strip.name} 65 м"
    assert data["lines"][0]["short"] == 500

    refused = await place(client, auth_cookie, partner, items)
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Складу не вистачає — підтвердіть розміщення попри нестачу"
    assert (await db.execute(select(ProductionOrder))).scalars().all() == []

    placed = await place(client, auth_cookie, partner, items, acknowledge_short=True)
    assert placed.status_code == 200, placed.text
    order = placed.json()["data"]
    assert order["stock_status"] == "short"
    assert order["stock"]["status"] == "short"

    shortage = [(chats, body) for chats, body in sent if "не вистачає" in body]
    assert len(shortage) == 1
    chats, body = shortage[0]
    assert storekeeper.tg_chat_id in chats
    assert partner.tg_chat_id not in chats
    assert f"{balancer.name} 500 шт" in body


async def test_another_order_in_work_holds_its_share_of_the_shelf(db, client, auth_cookie, partner):
    balancer = await a_material(db, "Балансир", "шт", "1000")
    card = await a_card(db, [(balancer, "2")])
    first = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 300}])
    assert first.json()["data"]["stock"]["status"] == "ok"

    data = (
        await check(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 300}])
    ).json()["data"]

    line = data["lines"][0]
    assert line["reserved"] == 600
    assert line["short"] == 200
    # The first order is not counted against itself on its own page.
    page = (
        await client.get(f"{ORDERS}/{first.json()['data']['id']}", headers=auth_cookie(partner))
    ).json()["data"]
    assert page["stock"]["lines"][0]["reserved"] == 0
    assert page["stock"]["status"] == "ok"


async def test_what_the_scans_wrote_off_for_an_order_is_no_longer_held(
    db, client, auth_cookie, partner
):
    balancer = await a_material(db, "Балансир", "шт", "1000")
    card = await a_card(db, [(balancer, "2")])
    first = (
        await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 300}])
    ).json()["data"]
    # «У-7»: a hundred packs assembled, their balancers taken off the shelf.
    db.add(
        MaterialTransaction(
            material_id=balancer.id,
            warehouse_id=await default_warehouse_id(db),
            amount=Decimal("-200"),
            tx_type="AUTO_SPEND",
            order_id=first["id"],
            actor_name="Сканування на збиранні",
        )
    )
    balancer.current_stock = Decimal("800")
    await shelve(db, balancer, Decimal("800"))
    await db.commit()

    data = (
        await check(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 200}])
    ).json()["data"]

    line = data["lines"][0]
    assert line["reserved"] == 400
    assert line["short"] == 0


async def test_an_arrival_for_the_order_turns_it_green_and_says_so_once(
    db, client, auth_cookie, partner, director, sent
):
    balancer = await a_material(db, "Балансир", "шт", "100")
    card = await a_card(db, [(balancer, "2")])
    order = (
        await place(
            client,
            auth_cookie,
            partner,
            [{"battery_id": card.id, "quantity": 300}],
            acknowledge_short=True,
        )
    ).json()["data"]
    sent.clear()

    listed = (await client.get(ARRIVAL_ORDERS, headers=auth_cookie(director))).json()["data"]
    assert [o["id"] for o in listed] == [order["id"]]
    assert listed[0]["short"] == {str(balancer.id): 500}

    booked = await client.post(
        TRANSACTION,
        json={
            "material_id": balancer.id,
            "amount": 500,
            "tx_type": "IN",
            "comment": "Привезли з Дніпра",
            "order_id": order["id"],
        },
        headers=auth_cookie(director),
    )
    assert booked.status_code == 200, booked.text

    page = (await client.get(f"{ORDERS}/{order['id']}", headers=auth_cookie(partner))).json()[
        "data"
    ]
    assert page["stock_status"] == "ok"
    assert page["stock"]["status"] == "ok"
    assert [(a["material"], a["amount"]) for a in page["arrivals"]] == [(balancer.name, 500)]
    green = [(chats, body) for chats, body in sent if "тепер вистачає" in body]
    assert len(green) == 1
    assert partner.tg_chat_id in green[0][0]
    assert director.tg_chat_id not in green[0][0]

    await client.post(
        TRANSACTION,
        json={"material_id": balancer.id, "amount": 10, "tx_type": "IN"},
        headers=auth_cookie(director),
    )
    assert len([body for _, body in sent if "тепер вистачає" in body]) == 1


async def test_an_arrival_may_name_only_an_order_in_work_and_only_as_a_receipt(
    db, client, auth_cookie, partner, director
):
    balancer = await a_material(db, "Балансир", "шт", "100")
    card = await a_card(db, [(balancer, "1")])
    order = (
        await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 10}])
    ).json()["data"]

    issue = await client.post(
        TRANSACTION,
        json={"material_id": balancer.id, "amount": 5, "tx_type": "OUT", "order_id": order["id"]},
        headers=auth_cookie(director),
    )
    assert issue.status_code == 422
    assert issue.json()["detail"] == "До замовлення можна лише оприбуткувати"

    await client.post(
        f"{ORDERS}/{order['id']}/cancel", json={"reason": "дубль"}, headers=auth_cookie(partner)
    )
    closed = await client.post(
        TRANSACTION,
        json={"material_id": balancer.id, "amount": 5, "tx_type": "IN", "order_id": order["id"]},
        headers=auth_cookie(director),
    )
    assert closed.status_code == 422
    assert "вже відвантажено або скасовано" in closed.json()["detail"]
    stock = (
        await db.execute(select(Material.current_stock).where(Material.id == balancer.id))
    ).scalar_one()
    assert stock == Decimal("100")


async def test_a_correction_upward_makes_it_short_and_the_warehouse_hears_it(
    db, client, auth_cookie, partner, make_worker, sent
):
    storekeeper = await make_worker("sub_admin", tg_chat_id="4500004")
    balancer = await a_material(db, "Балансир", "шт", "100")
    card = await a_card(db, [(balancer, "1")])
    order = (
        await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 50}])
    ).json()["data"]
    assert order["stock_status"] == "ok"
    sent.clear()

    changed = await client.put(
        f"{ORDERS}/{order['id']}",
        json={"customer": order["customer"], "items": [{"battery_id": card.id, "quantity": 150}]},
        headers=auth_cookie(partner),
    )

    assert changed.status_code == 200, changed.text
    assert changed.json()["data"]["stock_status"] == "short"
    shortage = [chats for chats, body in sent if "не вистачає" in body]
    assert len(shortage) == 1
    assert storekeeper.tg_chat_id in shortage[0]


async def test_the_shortage_note_is_written_dated_and_cleared(db, client, auth_cookie, partner):
    balancer = await a_material(db, "Балансир", "шт", "0")
    card = await a_card(db, [(balancer, "1")])
    order = (
        await place(
            client,
            auth_cookie,
            partner,
            [{"battery_id": card.id, "quantity": 10}],
            acknowledge_short=True,
        )
    ).json()["data"]
    url = f"{ORDERS}/{order['id']}/shortage"
    eta = (today_kyiv() + timedelta(days=3)).isoformat()

    past = await client.put(
        url,
        json={"note": "машина", "eta": (today_kyiv() - timedelta(days=1)).isoformat()},
        headers=auth_cookie(partner),
    )
    assert past.status_code == 422
    assert past.json()["detail"] == "Дата довезення не може бути в минулому"

    written = await client.put(
        url, json={"note": " машина з Дніпра ", "eta": eta}, headers=auth_cookie(partner)
    )
    assert written.status_code == 200, written.text
    assert written.json()["data"]["shortage_note"] == "машина з Дніпра"
    assert written.json()["data"]["shortage_eta"] == eta

    cleared = (
        await client.put(url, json={"note": "", "eta": None}, headers=auth_cookie(partner))
    ).json()["data"]
    assert cleared["shortage_note"] is None
    assert cleared["shortage_eta"] is None


async def test_the_list_carries_each_orders_live_answer(db, client, auth_cookie, partner):
    balancer = await a_material(db, "Балансир", "шт", "100")
    card = await a_card(db, [(balancer, "1")])
    await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 50}])

    rows = (await client.get(ORDERS, headers=auth_cookie(partner))).json()["data"]

    assert rows[0]["stock"]["status"] == "ok"
    assert rows[0]["stock"]["sentence"] == "Складу вистачає"
