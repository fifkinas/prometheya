"""A closed order goes on under the same number («ЗВ-7», P-183 C1–C4).

Pinned here: a shipped order is continued by a correction that leaves some
article owed more than was sent -- back in work under its number, the
`shipped_*` fields cleared, the revision opening with the status marker and
read as «Замовлення продовжено: …», the journal line ending with
«замовлення знову в роботі», one Telegram notice that opens with
«Замовлення продовжено»; a continue that owes nothing more is refused; a stored term already past is refused and a
cleared one accepted; the next truck closes the order again and stamps its
stage; a cancelled order is not continued; MANAGE_ORDERS is the right.
"""

import os
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, text

import services.telegram_service as tg
from core.serials import mint_serial
from core.timeutils import now_kyiv, today_kyiv
from database.models import AdminActionLog, BatteryConfig, BatteryUnit

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ORDERS = "/api/v1/orders"
OWES_NOTHING = "Щоб продовжити замовлення, збільште кількість або додайте виріб"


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
    """Every placement, truck and correction is a write; the budget is emptied around each test."""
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
        full_name="Офіс Продовження",
        specialization="order_manager",
        tg_chat_id="4700001",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def lead(make_worker):
    return await make_worker("super_admin", full_name="Директор Продовження", tg_chat_id="4700003")


async def ready_units(db, order_id: int, card: BatteryConfig, count: int) -> None:
    for _ in range(count):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        db.add(
            BatteryUnit(
                serial=mint_serial(n), battery_id=card.id, current_stage="ready", order_id=order_id
            )
        )
    await db.flush()


async def a_shipped_order(db, client, auth_cookie, partner, lead, quantity: int = 5, **fields):
    """An order of `quantity` packs, every one ready and sent on one truck."""
    card = BatteryConfig(name=f"3S4P-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    placed = await client.post(
        ORDERS,
        json={
            "customer": "ТОВ «Дніпро-Енерго»",
            "items": [{"battery_id": card.id, "quantity": quantity}],
            **fields,
        },
        headers=auth_cookie(partner),
    )
    assert placed.status_code == 200, placed.text
    order = placed.json()["data"]
    await ready_units(db, order["id"], card, quantity)
    item = order["items"][0]["item_id"]
    shipped = await client.post(
        f"{ORDERS}/{order['id']}/shipments",
        json={"lines": [{"item_id": item, "quantity": quantity}], "note": None},
        headers=auth_cookie(lead),
    )
    assert shipped.status_code == 200, shipped.text
    page = shipped.json()["data"]
    assert page["status"] == "shipped"
    return page, card, item


def correction(card: BatteryConfig, quantity: int, **fields) -> dict:
    return {
        "customer": "ТОВ «Дніпро-Енерго»",
        "items": [{"battery_id": card.id, "quantity": quantity}],
        **fields,
    }


async def test_a_raised_quantity_continues_the_order_under_its_number(
    db, client, auth_cookie, partner, lead, sent
):
    order, card, _ = await a_shipped_order(db, client, auth_cookie, partner, lead)
    assert order["acts"]["may_continue"] is True
    assert order["acts"]["may_edit"] is False
    sent.clear()

    answer = await client.put(
        f"{ORDERS}/{order['id']}", json=correction(card, 8), headers=auth_cookie(partner)
    )
    assert answer.status_code == 200, answer.text
    page = answer.json()["data"]
    assert page["id"] == order["id"]
    assert page["status"] == "placed"
    assert (page["shipped_at"], page["shipped_by_name"]) == (None, None)
    assert page["acts"]["may_continue"] is False
    assert page["acts"]["may_edit"] is True
    assert (page["shipped"], page["remaining"]) == (5, 3)
    latest = page["revisions"][0]
    assert latest["revision"] == 1
    assert latest["changes"][0] == {"field": "status", "old": "shipped", "new": "placed"}
    assert latest["lines"] == [f"Замовлення продовжено: {card.name}: 5 → 8 шт"]

    lines = (
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.admin_name == "Офіс Продовження")
                .order_by(AdminActionLog.id)
            )
        )
        .scalars()
        .all()
    )
    assert lines[-1] == (
        f"Змінив замовлення № {order['id']} (виправлення 1): "
        f"{card.name}: 5 → 8 шт; замовлення знову в роботі"
    )
    told = [body for _, body in sent if "Замовлення продовжено" in body]
    assert len(told) == 1
    assert told[0].startswith(
        f"<b>Замовлення продовжено: № {order['id']}</b> (ТОВ «Дніпро-Енерго»)"
    )
    assert f"{card.name}: 5 → 8 шт" in told[0]
    assert "замовлення продовжено\n" not in told[0]


async def test_a_continue_that_owes_nothing_more_is_refused(db, client, auth_cookie, partner, lead):
    order, card, _ = await a_shipped_order(db, client, auth_cookie, partner, lead)
    for body in (
        correction(card, 5, note="Лише примітка"),
        correction(card, 5),
    ):
        refused = await client.put(
            f"{ORDERS}/{order['id']}", json=body, headers=auth_cookie(partner)
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == OWES_NOTHING
        assert refused.json()["where"] == {"field": "items"}
    page = (await client.get(f"{ORDERS}/{order['id']}", headers=auth_cookie(partner))).json()
    assert page["data"]["status"] == "shipped"
    assert [r["revision"] for r in page["data"]["revisions"]] == [0]

    # The floors hold on a continue as on any correction: never below what was sent.
    lower = await client.put(
        f"{ORDERS}/{order['id']}", json=correction(card, 4), headers=auth_cookie(partner)
    )
    assert lower.status_code == 409
    assert lower.json()["detail"] == f"{card.name}: не нижче відправленого: 5"


async def test_a_past_term_is_refused_and_a_cleared_one_accepted(
    db, client, auth_cookie, partner, lead
):
    due = today_kyiv() + timedelta(days=10)
    order, card, _ = await a_shipped_order(
        db, client, auth_cookie, partner, lead, due_date=due.isoformat()
    )
    past = today_kyiv() - timedelta(days=3)
    await db.execute(
        text("UPDATE production_orders SET due_date = :d WHERE id = :o"),
        {"d": past, "o": order["id"]},
    )
    kept = await client.put(
        f"{ORDERS}/{order['id']}",
        json=correction(card, 8, due_date=past.isoformat()),
        headers=auth_cookie(partner),
    )
    assert kept.status_code == 422, kept.text
    assert kept.json()["detail"] == (
        f"Термін {past.strftime('%d.%m.%Y')} уже минув - вкажіть новий або приберіть його"
    )
    assert kept.json()["where"] == {"field": "due_date"}

    cleared = await client.put(
        f"{ORDERS}/{order['id']}",
        json=correction(card, 8, due_date=None),
        headers=auth_cookie(partner),
    )
    assert cleared.status_code == 200, cleared.text
    page = cleared.json()["data"]
    assert page["due_date"] is None
    assert page["revisions"][0]["lines"] == [
        f"Замовлення продовжено: термін: {past.strftime('%d.%m.%Y')} → —; {card.name}: 5 → 8 шт"
    ]


async def test_the_truck_after_a_continue_closes_the_order_again_and_stamps_its_stage(
    db, client, auth_cookie, partner, lead
):
    order, card, item = await a_shipped_order(db, client, auth_cookie, partner, lead, quantity=2)
    added = await client.put(
        f"{ORDERS}/{order['id']}", json=correction(card, 3), headers=auth_cookie(partner)
    )
    assert added.status_code == 200, added.text
    assert added.json()["data"]["shipped_stage"] is None
    await ready_units(db, order["id"], card, 1)

    truck = await client.post(
        f"{ORDERS}/{order['id']}/shipments",
        json={"lines": [{"item_id": item, "quantity": 1}], "note": None},
        headers=auth_cookie(lead),
    )
    assert truck.status_code == 200, truck.text
    assert truck.json()["truck"]["number"] == 2
    page = truck.json()["data"]
    assert page["status"] == "shipped"
    assert page["shipped_stage"] == "ready"
    assert page["shipped_by_name"] == "Директор Продовження"
    assert page["acts"]["may_continue"] is True


async def test_a_cancelled_order_is_not_continued_and_the_right_is_manage_orders(
    db, client, auth_cookie, partner, lead, make_worker
):
    order, card, _ = await a_shipped_order(db, client, auth_cookie, partner, lead)
    stranger = await make_worker("hr", full_name="Кадри Без Замовлень")
    refused = await client.put(
        f"{ORDERS}/{order['id']}", json=correction(card, 8), headers=auth_cookie(stranger)
    )
    assert refused.status_code == 403

    card_b = BatteryConfig(name=f"3S4P-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card_b)
    await db.flush()
    placed = await client.post(
        ORDERS,
        json={
            "customer": "ТОВ «Дніпро-Енерго»",
            "items": [{"battery_id": card_b.id, "quantity": 2}],
        },
        headers=auth_cookie(partner),
    )
    cancelled = placed.json()["data"]
    cancel = await client.post(
        f"{ORDERS}/{cancelled['id']}/cancel",
        json={"reason": "Замовник відмовився"},
        headers=auth_cookie(lead),
    )
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["data"]["acts"]["may_continue"] is False
    again = await client.put(
        f"{ORDERS}/{cancelled['id']}", json=correction(card_b, 5), headers=auth_cookie(partner)
    )
    assert again.status_code == 409
    assert again.json()["detail"] == "Замовлення скасовано - зміни неможливі, оформіть нове"


async def test_the_continue_form_dates_the_order_by_its_own_scans(
    db, client, auth_cookie, partner, lead
):
    """«Завод відповідає» on a continue reads the shipped order's own scans and ticks."""
    order, card, _ = await a_shipped_order(db, client, auth_cookie, partner, lead)
    check = await client.post(
        f"{ORDERS}/check",
        json={"items": [{"battery_id": card.id, "quantity": 5}], "order_id": order["id"]},
        headers=auth_cookie(partner),
    )
    assert check.status_code == 200, check.text
    eta = check.json()["data"]["eta"]
    # Every pack of the five is already through: nothing is left to make.
    assert eta["state"] == "done", eta
