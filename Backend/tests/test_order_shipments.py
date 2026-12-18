"""Shipments per article («ЗВ-1», owner 07.11.2026; marks of 12.11.2026 on P-91 §1).

The owner: the shift lead opens the order and marks what went out and what did
not, and the screen shows packed, lying ready, sent, and what is still left.
Pinned here: partial trucks across two articles, the cap by the shelf under
two routes, every refusal sentence, the order closing itself on the last
truck (with the stage it was counted by), the void that reopens a closed order
and leaves an open one alone, the correction that cannot go below what was
sent and closes a short order, the old whole-order act for an old tab, the
rights, the word to Telegram per truck, the list and the sheet, the schema's
own floor, and two trucks racing for one shelf.
"""

import asyncio
import io
import os
import uuid
from datetime import timedelta

import openpyxl
import pytest
import pytest_asyncio
from fastapi import BackgroundTasks
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

import services.telegram_service as tg
from core.errors import ConflictError
from core.route import FULL_ROUTE, Route
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    ProductionOrder,
    ProductionOrderItem,
    ProductionOrderShipment,
    ProductionOrderTruck,
    Worker,
)
from main import CONSTRAINT_MESSAGES
from services import order_service
from services.order_route import route_values
from services.order_service import refusal_over_shelf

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
    """Each truck is a write, and `orders_write` allows 60 an address in ten minutes.

    Redis is not rolled back, and this file alone writes more than that, so the
    budget is emptied around every test here -- on both sides, or the next
    file's writes would inherit what this one spent. Synchronous, as the
    session-wide `a_fresh_rate_limit_budget` is, for the same reason.
    """
    _clear_order_budgets()
    yield
    _clear_order_budgets()


@pytest.fixture
def sent(monkeypatch):
    """Every Telegram fan-out the routes schedule, as (chat ids, text)."""
    captured: list[tuple[set[str], str]] = []

    async def capture(chat_ids, text, document=None):
        captured.append((set(chat_ids), text))

    monkeypatch.setattr(tg, "notify_chats", capture)
    return captured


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
        full_name="Партнер Відправок",
        specialization="order_manager",
        tg_chat_id="4500001",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def lead(make_worker):
    return await make_worker("super_admin", full_name="Директор Відправок", tg_chat_id="4500003")


async def a_card(db, prefix: str = "3S4P") -> BatteryConfig:
    card = BatteryConfig(name=f"{prefix}-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def units(db, order_id: int, card: BatteryConfig, stage: str, count: int) -> None:
    for _ in range(count):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        db.add(
            BatteryUnit(
                serial=mint_serial(n), battery_id=card.id, current_stage=stage, order_id=order_id
            )
        )
    await db.flush()


async def set_route(db, order_id: int, **ticks: bool) -> None:
    """The order's own ticks («ЗВ-5»): the four work stages changed by `ticks`."""
    order = await db.get(ProductionOrder, order_id)
    assert order is not None
    route = Route(**{**FULL_ROUTE.flags(), **ticks})
    for column, value in route_values(route).items():
        setattr(order, column, value)
    await db.flush()


async def place(client, auth_cookie, who, items, **fields) -> dict:
    body = {"customer": "ТОВ «Дніпро-Енерго»", "items": items, **fields}
    answer = await client.post(ORDERS, json=body, headers=auth_cookie(who))
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


def item_of(order: dict, card: BatteryConfig) -> dict:
    return next(i for i in order["items"] if i["battery_id"] == card.id)


async def ship(client, auth_cookie, who, order_id: int, lines, note=None):
    body = {"lines": [{"item_id": i, "quantity": q} for i, q in lines], "note": note}
    return await client.post(f"{ORDERS}/{order_id}/shipments", json=body, headers=auth_cookie(who))


async def void(client, auth_cookie, who, order_id: int, shipment_id: int, reason: str):
    return await client.post(
        f"{ORDERS}/{order_id}/shipments/{shipment_id}/void",
        json={"reason": reason},
        headers=auth_cookie(who),
    )


async def journal(db, name: str) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description)
        .where(AdminActionLog.admin_name == name)
        .order_by(AdminActionLog.id)
    )
    return list(rows.scalars().all())


# ---------------------------------------------------------------------------
# Trucks
# ---------------------------------------------------------------------------


async def test_two_trucks_across_two_articles_count_sent_shelf_and_left(
    db, client, auth_cookie, partner, lead, sent
):
    first, second = await a_card(db, "3S4P"), await a_card(db, "8S4P")
    order = await place(
        client,
        auth_cookie,
        partner,
        [{"battery_id": first.id, "quantity": 5}, {"battery_id": second.id, "quantity": 3}],
        external_number="Ч-356р",
    )
    await units(db, order["id"], first, "ready", 4)
    await units(db, order["id"], first, "soldered", 1)
    await units(db, order["id"], second, "ready", 2)
    a, b = item_of(order, first)["item_id"], item_of(order, second)["item_id"]

    page = (await client.get(f"{ORDERS}/{order['id']}", headers=auth_cookie(lead))).json()["data"]
    assert page["acts"]["may_send"] is True
    assert page["acts"]["send_refusal"] is None
    assert (item_of(page, first)["on_shelf"], item_of(page, first)["sendable"]) == (4, 4)
    sent.clear()

    truck = await ship(client, auth_cookie, lead, order["id"], [(a, 3), (b, 1)], note="Нова пошта")
    assert truck.status_code == 200, truck.text
    page = truck.json()["data"]
    assert page["status"] == "placed"
    row_a, row_b = item_of(page, first), item_of(page, second)
    assert (row_a["shipped"], row_a["on_shelf"], row_a["remaining"]) == (3, 1, 2)
    assert (row_b["shipped"], row_b["on_shelf"], row_b["remaining"]) == (1, 1, 2)
    assert (page["shipped"], page["on_shelf"], page["remaining"]) == (4, 2, 4)
    assert page["bar"]["shipped"] == 4
    assert [(s["article"], s["quantity"], s["note"]) for s in page["shipments"]] == [
        (second.name, 1, "Нова пошта"),
        (first.name, 3, "Нова пошта"),
    ]
    assert all(s["shipped_by_name"] == "Директор Відправок" for s in page["shipments"])

    # One message per truck, naming each article with what went and what is left.
    assert len(sent) == 1
    chats, words = sent[0]
    assert "4500001" in chats and "4500003" not in chats
    assert f"Ч-356р: {first.name} - відправлено 3, залишилось 2" in words
    assert f"Ч-356р: {second.name} - відправлено 1, залишилось 2" in words
    assert "Нова пошта" in words

    lines = await journal(db, "Директор Відправок")
    assert lines[-1] == (
        f"Замовлення № {order['id']} (ТОВ «Дніпро-Енерго»), відправка № 1: відправлено "
        f"3 × {first.name} (залишилось 2), 1 × {second.name} (залишилось 2); "
        "примітка: Нова пошта"
    )

    second_truck = await ship(client, auth_cookie, lead, order["id"], [(a, 1)])
    assert second_truck.status_code == 200, second_truck.text
    assert item_of(second_truck.json()["data"], first)["shipped"] == 4
    assert len(sent) == 2

    # The list row and the sheet carry «Відправлено» and «Залишилось».
    listed = (await client.get(ORDERS, headers=auth_cookie(partner))).json()["data"]
    row = next(o for o in listed if o["id"] == order["id"])
    assert (row["shipped"], row["remaining"]) == (5, 3)
    book = await client.get(f"{ORDERS}/export.xlsx", headers=auth_cookie(partner))
    sheet = openpyxl.load_workbook(io.BytesIO(book.content))["Замовлення"]
    headers = [c.value for c in sheet[1]]
    shipped_col, left_col = headers.index("Відправлено"), headers.index("Залишилось")
    article_col = headers.index("Виріб")
    by_article = {
        line[article_col].value: (line[shipped_col].value, line[left_col].value)
        for line in sheet.iter_rows(min_row=2)
    }
    assert by_article[first.name] == (4, 1)
    assert by_article[second.name] == (1, 2)


async def test_the_shelf_caps_a_truck_under_the_full_route_and_under_assembly_alone(
    db, client, auth_cookie, partner, lead
):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 5}])
    await units(db, order["id"], card, "ready", 2)
    await units(db, order["id"], card, "assembled", 2)
    item = item_of(order, card)["item_id"]

    over = await ship(client, auth_cookie, lead, order["id"], [(item, 3)])
    assert over.status_code == 409
    assert over.json()["detail"] == (
        f"{card.name}: готових 2, відправлено 0 — ще 2 можна відправити, 1 ні; спершу скани ВТК"
    )

    # Assembly alone: every assembled pack is on the shelf.
    await set_route(db, order["id"], welding=False, soldering=False, testing=False)
    fine = await ship(client, auth_cookie, lead, order["id"], [(item, 4)])
    assert fine.status_code == 200, fine.text
    assert item_of(fine.json()["data"], card)["on_shelf"] == 0
    empty = await ship(client, auth_cookie, lead, order["id"], [(item, 1)])
    assert empty.status_code == 409
    assert empty.json()["detail"] == (
        f"{card.name}: готових 4, відправлено 4 - на полиці нічого, 1 відправити не можна; "
        "спершу скани на етапі «Збірка»"
    )
    page = (await client.get(f"{ORDERS}/{order['id']}", headers=auth_cookie(lead))).json()["data"]
    assert page["acts"]["may_send"] is False
    assert page["acts"]["send_refusal"] == (
        "На полиці немає готових виробів для відправки - спершу скани на етапі «Збірка»"
    )

    # The route grows back to four: fewer packs are done than were sent, and
    # the shelf reads 0, never negative (P-106a).
    await set_route(db, order["id"], welding=True, soldering=True, testing=True)
    page = (await client.get(f"{ORDERS}/{order['id']}", headers=auth_cookie(lead))).json()["data"]
    assert item_of(page, card)["on_shelf"] == 0
    assert item_of(page, card)["remaining"] == 1


async def test_the_shelf_sentence_groups_thousands_as_the_owner_wrote_it():
    assert refusal_over_shelf("3S4P", 2000, 1500, 1200, "ready") == (
        "3S4P: готових 2 000, відправлено 1 500 — ще 500 можна відправити, 700 ні; спершу скани ВТК"
    )


async def test_every_refusal_is_one_sentence(db, client, auth_cookie, partner, lead):
    card, stranger = await a_card(db), await a_card(db, "8S4P")
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 2}])
    other = await place(client, auth_cookie, partner, [{"battery_id": stranger.id, "quantity": 1}])
    await units(db, order["id"], card, "ready", 3)
    item = item_of(order, card)["item_id"]
    foreign = item_of(other, stranger)["item_id"]

    cases = [
        ([], None, 422, "Вкажіть, скільки відправляєте, хоча б для одного виробу"),
        (
            [(foreign, 1)],
            None,
            422,
            f"Цього виробу немає в замовленні № {order['id']} - оновіть сторінку",
        ),
        ([(item, 0)], None, 422, f"{card.name}: кількість у відправці - від 1 до 100 000"),
        (
            [(item, 1), (item, 1)],
            None,
            422,
            "Цей виріб уже є у відправці - змініть кількість у його рядку",
        ),
        (
            [(item, 3)],
            None,
            409,
            f"{card.name}: замовлено 2, відправлено 0 - більше 2 відправити не можна",
        ),
        ([(item, 1)], "x" * 301, 422, "Примітка до відправки - до 300 символів"),
    ]
    for lines, note, status, sentence in cases:
        answer = await ship(client, auth_cookie, lead, order["id"], lines, note=note)
        assert answer.status_code == status, (lines, answer.text)
        assert answer.json()["detail"] == sentence

    cancelled = await client.post(
        f"{ORDERS}/{other['id']}/cancel", json={"reason": "Передумали"}, headers=auth_cookie(lead)
    )
    assert cancelled.status_code == 200
    refused = await ship(client, auth_cookie, lead, other["id"], [(foreign, 1)])
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Замовлення скасовано - відправити його не можна"
    count = await db.scalar(
        select(ProductionOrderShipment.id).where(ProductionOrderShipment.order_id == order["id"])
    )
    assert count is None


async def test_the_last_truck_closes_the_order_with_its_stage(
    db, client, auth_cookie, partner, lead, sent
):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 3}])
    await units(db, order["id"], card, "assembled", 3)
    await set_route(db, order["id"], welding=False, soldering=False, testing=False)
    item = item_of(order, card)["item_id"]
    assert (await ship(client, auth_cookie, lead, order["id"], [(item, 1)])).status_code == 200

    last = await ship(client, auth_cookie, lead, order["id"], [(item, 2)])
    assert last.status_code == 200, last.text
    page = last.json()["data"]
    assert page["status"] == "shipped"
    assert page["shipped_by_name"] == "Директор Відправок"
    assert page["shipped_stage"] == "assembled"
    assert page["remaining"] == 0
    assert (await journal(db, "Директор Відправок"))[-1].endswith(
        "; усе відправлено - замовлення закрито, готовність за етапом «Збірка»"
    )
    assert "Усе замовлене відправлено - замовлення закрито" in sent[-1][1]

    closed = await ship(client, auth_cookie, lead, order["id"], [(item, 1)])
    assert closed.status_code == 409
    assert closed.json()["detail"] == (
        "Замовлення вже відправлено повністю - відправляти більше нічого"
    )


# ---------------------------------------------------------------------------
# The void
# ---------------------------------------------------------------------------


async def test_a_void_reopens_a_closed_order_and_cannot_be_repeated(
    db, client, auth_cookie, partner, lead, sent
):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 2}])
    await units(db, order["id"], card, "ready", 2)
    item = item_of(order, card)["item_id"]
    page = (await ship(client, auth_cookie, lead, order["id"], [(item, 2)])).json()["data"]
    assert page["status"] == "shipped"
    assert page["acts"]["may_void"] is True
    row = page["shipments"][0]
    sent.clear()

    no_reason = await void(client, auth_cookie, lead, order["id"], row["id"], "  ")
    assert no_reason.status_code == 422
    assert no_reason.json()["detail"] == "Вкажіть причину скасування відправки"
    partner_try = await void(client, auth_cookie, partner, order["id"], row["id"], "Помилка")
    assert partner_try.status_code == 403

    voided = await void(client, auth_cookie, lead, order["id"], row["id"], "Машина не поїхала")
    assert voided.status_code == 200, voided.text
    page = voided.json()["data"]
    assert page["status"] == "placed"
    assert page["shipped_at"] is None and page["shipped_stage"] is None
    assert (page["shipped"], page["remaining"], page["on_shelf"]) == (0, 2, 2)
    assert page["shipments"][0]["void_reason"] == "Машина не поїхала"
    assert page["shipments"][0]["voided_by_name"] == "Директор Відправок"
    assert (await journal(db, "Директор Відправок"))[-1].endswith(
        ": Машина не поїхала; замовлення знову в роботі"
    )

    # The group that saw the truck is told, once, under the shipment's own kind.
    assert len(sent) == 1
    chats, words = sent[0]
    assert "4500001" in chats and "4500003" not in chats
    assert f"<b>Скасовано відправку за замовленням № {order['id']}</b>" in words
    assert "Скасував(ла): Директор Відправок" in words
    assert f"№ {order['id']}: {card.name} - скасовано 2 від " in words
    assert ", залишилось 2\nПричина: Машина не поїхала\n" in words
    assert words.endswith("\nЗамовлення знову в роботі")

    again = await void(client, auth_cookie, lead, order["id"], row["id"], "Ще раз")
    assert again.status_code == 409
    assert again.json()["detail"].startswith("Цю відправку вже скасовано - Директор Відправок, ")

    missing = await void(client, auth_cookie, lead, order["id"], row["id"] + 10_000, "Немає")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Відправку не знайдено - оновіть сторінку замовлення"
    # The second void, the missing row and the empty reason before them told nobody.
    assert len(sent) == 1


async def test_a_void_on_an_open_order_leaves_it_open(db, client, auth_cookie, partner, lead, sent):
    card = await a_card(db)
    order = await place(
        client,
        auth_cookie,
        partner,
        [{"battery_id": card.id, "quantity": 4}],
        external_number="Ч-<12>",
    )
    await units(db, order["id"], card, "ready", 4)
    item = item_of(order, card)["item_id"]
    page = (await ship(client, auth_cookie, lead, order["id"], [(item, 1)])).json()["data"]
    page = (await ship(client, auth_cookie, lead, order["id"], [(item, 2)])).json()["data"]
    newest = page["shipments"][0]
    sent.clear()

    voided = await void(client, auth_cookie, lead, order["id"], newest["id"], "Не той рахунок")
    assert voided.status_code == 200, voided.text
    page = voided.json()["data"]
    assert page["status"] == "placed"
    assert page["shipped"] == 1
    line = (await journal(db, "Директор Відправок"))[-1]
    assert line.endswith(": Не той рахунок")
    assert "знову в роботі" not in line

    # Their number heads the line, escaped; what is left counts the one live truck.
    assert len(sent) == 1
    words = sent[0][1]
    assert f"Ч-&lt;12&gt;: {card.name} - скасовано 2 від " in words
    assert words.endswith(", залишилось 3\nПричина: Не той рахунок")
    assert "знову в роботі" not in words


# ---------------------------------------------------------------------------
# The correction and the old act
# ---------------------------------------------------------------------------


async def test_a_correction_stays_above_what_was_sent_and_closes_a_short_order(
    db, client, auth_cookie, partner, lead, sent
):
    card, other = await a_card(db), await a_card(db, "8S4P")
    order = await place(
        client,
        auth_cookie,
        partner,
        [{"battery_id": card.id, "quantity": 5}, {"battery_id": other.id, "quantity": 2}],
    )
    await units(db, order["id"], card, "ready", 3)
    await units(db, order["id"], other, "ready", 2)
    item = item_of(order, card)["item_id"]
    other_item = item_of(order, other)["item_id"]
    await ship(client, auth_cookie, lead, order["id"], [(item, 3), (other_item, 2)])

    def body(quantity: int | None, keep_other: bool = True) -> dict:
        items = [] if quantity is None else [{"battery_id": card.id, "quantity": quantity}]
        if keep_other:
            items.append({"battery_id": other.id, "quantity": 2})
        return {"customer": "ТОВ «Дніпро-Енерго»", "items": items}

    below = await client.put(f"{ORDERS}/{order['id']}", json=body(2), headers=auth_cookie(partner))
    assert below.status_code == 409
    assert below.json()["detail"] == f"{card.name}: не нижче відправленого: 3"
    removed = await client.put(
        f"{ORDERS}/{order['id']}", json=body(None), headers=auth_cookie(partner)
    )
    assert removed.status_code == 409
    assert removed.json()["detail"] == (
        f"Для {card.name} вже є відправки - прибрати виріб із замовлення не можна"
    )

    # Dnipro takes the short order: 5 becomes the 3 that went, and the
    # correction itself closes it.
    sent.clear()
    closed = await client.put(f"{ORDERS}/{order['id']}", json=body(3), headers=auth_cookie(partner))
    assert closed.status_code == 200, closed.text
    page = closed.json()["data"]
    assert page["status"] == "shipped"
    assert page["shipped_by_name"] == "Партнер Відправок"
    assert page["shipped_stage"] == "ready"
    assert page["remaining"] == 0
    assert (await journal(db, "Партнер Відправок"))[-1].endswith(
        "; усе замовлене відправлено - замовлення закрито"
    )
    assert any("усе замовлене відправлено - замовлення закрито" in words for _, words in sent)


async def test_the_old_whole_order_act_ships_the_rest_and_keeps_its_words(
    db, client, auth_cookie, partner, lead
):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 3}])
    await units(db, order["id"], card, "ready", 2)
    item = item_of(order, card)["item_id"]
    await ship(client, auth_cookie, lead, order["id"], [(item, 1)])

    short = await client.post(f"{ORDERS}/{order['id']}/ship", headers=auth_cookie(lead))
    assert short.status_code == 409
    assert short.json()["detail"] == (
        f"{card.name}: готово 2 з 3 — відвантажити можна після ВТК решти"
    )
    await units(db, order["id"], card, "ready", 1)
    whole = await client.post(f"{ORDERS}/{order['id']}/ship", headers=auth_cookie(lead))
    assert whole.status_code == 200, whole.text
    page = whole.json()["data"]
    assert page["status"] == "shipped"
    assert sorted(s["quantity"] for s in page["shipments"]) == [1, 2]
    assert (page["shipped"], page["remaining"]) == (3, 0)
    assert (await journal(db, "Директор Відправок"))[-1].endswith(": 3 шт")


async def test_the_partner_reads_the_block_and_may_not_send(db, client, auth_cookie, partner, lead):
    card = await a_card(db)
    order = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 2}])
    await units(db, order["id"], card, "ready", 2)
    item = item_of(order, card)["item_id"]

    refused = await ship(client, auth_cookie, partner, order["id"], [(item, 1)])
    assert refused.status_code == 403
    await ship(client, auth_cookie, lead, order["id"], [(item, 1)])

    page = (await client.get(f"{ORDERS}/{order['id']}", headers=auth_cookie(partner))).json()[
        "data"
    ]
    assert [s["quantity"] for s in page["shipments"]] == [1]
    assert page["acts"]["may_send"] is False
    assert page["acts"]["may_void"] is False


# ---------------------------------------------------------------------------
# The schema's floor
# ---------------------------------------------------------------------------


async def _refusal(db, sql: str, params: dict) -> str | None:
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(text(sql), params)
    diag = getattr(caught.value.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


async def test_the_schema_holds_the_article_to_its_order_and_a_void_to_its_reason(db):
    card = await a_card(db)
    mine = ProductionOrder(customer="ТОВ «А»", status="placed", placed_by_name="Т")
    theirs = ProductionOrder(customer="ТОВ «Б»", status="placed", placed_by_name="Т")
    db.add_all([mine, theirs])
    await db.flush()
    item = ProductionOrderItem(order_id=theirs.id, battery_id=card.id, quantity=5, position=0)
    my_truck = ProductionOrderTruck(order_id=mine.id, number=1, sent_at=now_kyiv())
    their_truck = ProductionOrderTruck(order_id=theirs.id, number=1, sent_at=now_kyiv())
    db.add_all([item, my_truck, their_truck])
    await db.flush()
    insert = (
        "INSERT INTO production_order_shipments (order_id, item_id, truck_id, quantity, "
        "shipped_at, voided_at, void_reason) VALUES (:o, :i, :t, :q, now(), :v, :r)"
    )
    mine_row = {"o": mine.id, "i": item.id, "t": my_truck.id}
    theirs_row = {"o": theirs.id, "i": item.id, "t": their_truck.id}
    cases = [
        ({**mine_row, "q": 1, "v": None, "r": None}, "fk_production_order_shipments_item"),
        # «ЗВ-6»: a row cannot ride another order's truck.
        (
            {**theirs_row, "t": my_truck.id, "q": 1, "v": None, "r": None},
            "fk_production_order_shipments_truck",
        ),
        ({**theirs_row, "q": 0, "v": None, "r": None}, "ck_production_order_shipments_quantity"),
        ({**theirs_row, "q": 1, "v": now_kyiv(), "r": " "}, "ck_production_order_shipments_void"),
        ({**theirs_row, "q": 1, "v": None, "r": "причина"}, "ck_production_order_shipments_void"),
    ]
    for params, constraint in cases:
        assert await _refusal(db, insert, params) == constraint
        assert constraint in CONSTRAINT_MESSAGES


# ---------------------------------------------------------------------------
# Two trucks for one shelf
# ---------------------------------------------------------------------------

BLOCKED = 0.3


async def test_two_trucks_racing_for_one_shelf_cannot_both_leave():
    """The second truck waits for the order's lock and then reads the shelf the first emptied.

    Without the lock both would read two packs on the shelf and both would
    send two -- four packs out of two. Forced, not hoped for: the first
    session holds the lock, the racer is asserted blocked, then the first commits.
    """
    tag = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as setup:
        actor = Worker(
            full_name=f"Відправник {tag}",
            unique_code=f"Z{tag}",
            system_role="super_admin",
            tg_chat_id="4500099",
        )
        card = BatteryConfig(name=f"RACE-{tag}", norm=1)
        order = ProductionOrder(customer="ТОВ «Гонка»", status="placed", placed_by_name="Т")
        setup.add_all([actor, card, order])
        await setup.flush()
        item = ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=4, position=0)
        setup.add(item)
        for _ in range(2):
            n = (
                await setup.execute(text("SELECT nextval('battery_unit_serial_seq')"))
            ).scalar_one()
            setup.add(
                BatteryUnit(
                    serial=mint_serial(n),
                    battery_id=card.id,
                    current_stage="ready",
                    order_id=order.id,
                )
            )
        await setup.commit()
        ids = (actor.id, card.id, order.id, item.id)
        await setup.refresh(actor)
    actor_id, card_id, order_id, item_id = ids

    first, racer = AsyncSessionLocal(), AsyncSessionLocal()
    try:
        await order_service._locked_order(first, order_id)
        truck = ProductionOrderTruck(order_id=order_id, number=1, sent_at=now_kyiv())
        first.add(truck)
        await first.flush()
        first.add(
            ProductionOrderShipment(
                order_id=order_id,
                truck_id=truck.id,
                item_id=item_id,
                quantity=2,
                shipped_at=now_kyiv(),
                shipped_by_name="Перший",
            )
        )
        await first.flush()
        task = asyncio.create_task(
            order_service.send_shipment(
                racer,
                order_id,
                actor,
                lines=[(item_id, 2)],
                note=None,
                background_tasks=BackgroundTasks(),
            )
        )
        await asyncio.sleep(BLOCKED)
        assert not task.done(), "the second truck did not wait for the order's lock"
        await first.commit()
        with pytest.raises(ConflictError) as caught:
            await task
        assert "на полиці нічого" in str(caught.value.detail)
    finally:
        await first.close()
        await racer.close()
        async with AsyncSessionLocal() as cleaner:
            await cleaner.execute(
                delete(ProductionOrderShipment).where(ProductionOrderShipment.order_id == order_id)
            )
            await cleaner.execute(
                delete(ProductionOrderTruck).where(ProductionOrderTruck.order_id == order_id)
            )
            await cleaner.execute(delete(BatteryUnit).where(BatteryUnit.order_id == order_id))
            await cleaner.execute(delete(ProductionOrder).where(ProductionOrder.id == order_id))
            await cleaner.execute(delete(BatteryConfig).where(BatteryConfig.id == card_id))
            await cleaner.execute(
                delete(AdminActionLog).where(AdminActionLog.admin_name == f"Відправник {tag}")
            )
            await cleaner.execute(delete(Worker).where(Worker.id == actor_id))
            await cleaner.commit()
