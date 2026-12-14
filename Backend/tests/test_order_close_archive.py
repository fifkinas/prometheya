"""A close by hand, the kinds of a cancel and the archive («ЗВ-9», P-211).

Pinned here: every refusal of the close and its sentence; the row after it
with the quantities as they were ordered, the journal line and the one word to
Telegram; nothing more is sent from a closed order; a continue and a void take
the mark off together with the archive's; the kinds of a cancel, with the
phrase stored where nobody typed a text; what may go to the archive and who is
told it is there already; the three closed lists with their search, period and
page, the same selector on the sheet, and the numbers on the tabs; the rights;
and the schema's own floor with a sentence for each constraint.
"""

import io
import os
import uuid
from datetime import datetime, timedelta

import openpyxl
import pytest
import pytest_asyncio
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError

import services.telegram_service as tg
from core.serials import mint_serial
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    ProductionOrder,
    ProductionOrderDraft,
)
from main import CONSTRAINT_MESSAGES

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ORDERS = "/api/v1/orders"
NOTHING_SENT = "Нічого не відправлено. Таке замовлення скасовують, а не закривають."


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
    """Every placement, truck and close is a write; the budget is emptied around each test."""
    _clear_order_budgets()
    yield
    _clear_order_budgets()


@pytest.fixture(autouse=True)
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
        full_name="Офіс Закриття",
        specialization="order_manager",
        tg_chat_id="4600001",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def lead(make_worker):
    return await make_worker("super_admin", full_name="Директор Закриття", tg_chat_id="4600003")


async def a_card(db, prefix: str = "3S4P", **fields) -> BatteryConfig:
    card = BatteryConfig(name=f"{prefix}-{uuid.uuid4().hex[:6]}", norm=1, **fields)
    db.add(card)
    await db.flush()
    return card


async def ready(db, order_id: int, card: BatteryConfig, count: int) -> None:
    for _ in range(count):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        db.add(
            BatteryUnit(
                serial=mint_serial(n), battery_id=card.id, current_stage="ready", order_id=order_id
            )
        )
    await db.flush()


async def place(client, headers, items, **fields) -> dict:
    body = {
        "customer": "ТОВ «Дніпро»",
        "items": [{"battery_id": card.id, "quantity": quantity} for card, quantity in items],
        **fields,
    }
    answer = await client.post(ORDERS, json=body, headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


async def part_sent(db, client, headers, quantity: int = 5, went: int = 2, **fields):
    """An order in work from which one truck went: (the order's page, its card)."""
    card = await a_card(db)
    order = await place(client, headers, [(card, quantity)], **fields)
    await ready(db, order["id"], card, went)
    truck = await client.post(
        f"{ORDERS}/{order['id']}/shipments",
        json={"lines": [{"item_id": order["items"][0]["item_id"], "quantity": went}]},
        headers=headers,
    )
    assert truck.status_code == 200, truck.text
    return truck.json()["data"], card


async def act(client, headers, order_id: int, name: str, **body):
    return await client.post(f"{ORDERS}/{order_id}/{name}", json=body, headers=headers)


async def closed(db, client, headers, reason: str = "Клієнт забрав решту сам", **fields):
    order, card = await part_sent(db, client, headers, **fields)
    answer = await act(client, headers, order["id"], "close", reason=reason)
    assert answer.status_code == 200, answer.text
    return answer.json()["data"], card


async def ids(client, headers, **query) -> list[int]:
    answer = await client.get(ORDERS, params=query, headers=headers)
    assert answer.status_code == 200, answer.text
    return [row["id"] for row in answer.json()["data"]]


async def journal(db, name: str) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description)
        .where(AdminActionLog.admin_name == name)
        .order_by(AdminActionLog.id)
    )
    return list(rows.scalars().all())


# ---------------------------------------------------------------------------
# The close by hand
# ---------------------------------------------------------------------------


async def test_a_close_keeps_the_quantities_and_says_what_did_not_go(
    db, client, auth_cookie, lead, partner, sent
):
    headers = auth_cookie(lead)
    first, second = await a_card(db), await a_card(db, "8S4P")
    order = await place(client, headers, [(first, 2500), (second, 2)])
    await ready(db, order["id"], first, 3)
    page = (await client.get(f"{ORDERS}/{order['id']}", headers=headers)).json()["data"]
    assert (page["acts"]["may_close"], page["acts"]["close_refusal"]) == (False, NOTHING_SENT)
    truck = await client.post(
        f"{ORDERS}/{order['id']}/shipments",
        json={"lines": [{"item_id": order["items"][0]["item_id"], "quantity": 3}]},
        headers=headers,
    )
    acts = truck.json()["data"]["acts"]
    assert (acts["may_close"], acts["close_refusal"]) == (True, None)
    assert (acts["may_archive"], acts["may_unarchive"]) == (False, False)
    sent.clear()

    answer = await act(client, headers, order["id"], "close", reason="  Решту <не> беруть. ")
    assert answer.status_code == 200, answer.text
    page = answer.json()["data"]
    assert page["status"] == "shipped"
    assert (page["closed_short"], page["close_reason"]) == (True, "Решту <не> беруть.")
    assert (page["shipped_by_name"], page["shipped_stage"]) == ("Директор Закриття", "ready")
    assert [i["quantity"] for i in page["items"]] == [2500, 2]
    assert [(u["article"], u["quantity"]) for u in page["unsent"]] == [
        (first.name, 2497),
        (second.name, 2),
    ]
    assert page["revisions"][0]["revision"] == 0
    assert page["acts"]["may_close"] is False
    assert page["acts"]["may_archive"] is True

    words = (
        f"Замовлення № {order['id']} закрито вручну: Директор Закриття. "
        f"Причина: Решту <не> беруть. Не відвантажено: {first.name} × 2 497, {second.name} × 2"
    )
    assert (await journal(db, "Директор Закриття"))[-1] == words
    assert len(sent) == 1
    chats, told = sent[0]
    assert "4600001" in chats and "4600003" not in chats
    assert "Решту &lt;не&gt; беруть" in told
    assert told.startswith(f"<b>Замовлення № {order['id']} закрито вручну</b>: ")
    assert await ids(client, headers, status="placed") == []
    assert await ids(client, headers, status="shipped") == [order["id"]]


async def test_every_refusal_of_a_close_has_its_sentence(db, client, auth_cookie, lead, sent):
    headers = auth_cookie(lead)
    card = await a_card(db)
    fresh = await place(client, headers, [(card, 3)])

    async def refusal(order_id: int, reason: str = "Причина") -> tuple[int, str]:
        answer = await act(client, headers, order_id, "close", reason=reason)
        return answer.status_code, answer.json()["detail"]

    assert await refusal(fresh["id"]) == (409, NOTHING_SENT)
    assert await refusal(fresh["id"], "   ") == (422, "Вкажіть причину закриття")
    assert await refusal(fresh["id"], "я" * 301) == (422, "Причина закриття: до 300 символів")
    done, _ = await closed(db, client, headers)
    assert await refusal(done["id"]) == (409, "Замовлення вже закрите")
    await act(client, headers, fresh["id"], "cancel", reason="Не треба")
    status, words = await refusal(fresh["id"])
    assert status == 409 and words.startswith("Замовлення скасовано")
    assert (await refusal(2_000_000_000))[0] == 404

    # A voided truck is no truck: the order goes back to «nothing was sent».
    order, _ = await part_sent(db, client, headers)
    shipment = order["shipments"][0]["id"]
    await act(client, headers, order["id"], f"shipments/{shipment}/void", reason="Помилка")
    assert await refusal(order["id"]) == (409, NOTHING_SENT)


async def test_a_close_is_the_plants_act(db, client, auth_cookie, lead, partner):
    order, _ = await part_sent(db, client, auth_cookie(lead))
    answer = await act(client, auth_cookie(partner), order["id"], "close", reason="Досить")
    assert answer.status_code == 403
    page = (await client.get(f"{ORDERS}/{order['id']}", headers=auth_cookie(partner))).json()
    acts = page["data"]["acts"]
    assert (acts["may_close"], acts["close_refusal"]) == (False, None)


async def test_a_closed_order_sends_nothing_until_it_is_continued(
    db, client, auth_cookie, lead, sent
):
    headers = auth_cookie(lead)
    order, card = await closed(db, client, headers)
    await ready(db, order["id"], card, 2)
    line = {"item_id": order["items"][0]["item_id"], "quantity": 1}
    refused = await act(client, headers, order["id"], "shipments", lines=[line])
    assert refused.status_code == 409
    assert refused.json()["detail"] == (
        "Замовлення закрито вручну. Щоб відправити ще, продовжіть його"
    )
    assert (await act(client, headers, order["id"], "archive")).status_code == 200

    # «ЗВ-7»: the rest is owed as it was, so the same quantities continue it.
    body = {"customer": "ТОВ «Дніпро»", "items": [{"battery_id": card.id, "quantity": 5}]}
    again = await client.put(f"{ORDERS}/{order['id']}", json=body, headers=headers)
    assert again.status_code == 200, again.text
    page = again.json()["data"]
    assert page["status"] == "placed"
    assert (page["closed_short"], page["close_reason"], page["unsent"]) == (False, None, [])
    assert (page["archived_at"], page["archived_by_name"]) == (None, None)
    assert (await act(client, headers, order["id"], "shipments", lines=[line])).status_code == 200


async def test_a_void_reopens_a_closed_order_and_takes_both_marks_off(
    db, client, auth_cookie, lead
):
    headers = auth_cookie(lead)
    order, _ = await closed(db, client, headers)
    await act(client, headers, order["id"], "archive")
    shipment = order["shipments"][0]["id"]
    answer = await act(client, headers, order["id"], f"shipments/{shipment}/void", reason="Не той")
    page = answer.json()["data"]
    assert (page["status"], page["closed_short"], page["archived_at"]) == ("placed", False, None)


async def test_an_order_every_truck_of_which_left_is_not_closed_short(
    db, client, auth_cookie, lead
):
    order, _ = await part_sent(db, client, auth_cookie(lead), quantity=2, went=2)
    assert order["status"] == "shipped"
    assert (order["closed_short"], order["close_reason"], order["unsent"]) == (False, None, [])


# ---------------------------------------------------------------------------
# The kinds of a cancel
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "kind", "reason"),
    [
        ({"kind": "mistake"}, "mistake", "Помилка при введенні"),
        ({"kind": "customer", "reason": "  "}, "customer", "Клієнт відмовився"),
        ({"kind": "replaced"}, "replaced", "Замінено іншим замовленням"),
        ({"kind": "replaced", "reason": "Дивіться № 40"}, "replaced", "Дивіться № 40"),
        ({"kind": "other", "reason": "Своя причина"}, "other", "Своя причина"),
        # An older tab sends the text alone.
        ({"reason": "Як і раніше"}, "other", "Як і раніше"),
    ],
)
async def test_a_cancel_keeps_its_kind_and_a_reason_always(
    db, client, auth_cookie, lead, body, kind, reason
):
    headers = auth_cookie(lead)
    order = await place(client, headers, [(await a_card(db), 3)])
    answer = await act(client, headers, order["id"], "cancel", **body)
    assert answer.status_code == 200, answer.text
    page = answer.json()["data"]
    assert (page["cancel_kind"], page["cancel_reason"]) == (kind, reason)
    assert (await journal(db, "Директор Закриття"))[-1].endswith(f": {reason}")


async def test_other_needs_its_text_and_an_unknown_kind_is_refused(db, client, auth_cookie, lead):
    headers = auth_cookie(lead)
    order = await place(client, headers, [(await a_card(db), 3)])
    for body, sentence in (
        ({"kind": "other"}, "Вкажіть причину скасування"),
        ({}, "Вкажіть причину скасування"),
        ({"kind": "weather", "reason": "Дощ"}, "Оберіть причину скасування зі списку"),
    ):
        answer = await act(client, headers, order["id"], "cancel", **body)
        assert (answer.status_code, answer.json()["detail"]) == (422, sentence)


# ---------------------------------------------------------------------------
# The archive, the lists and the numbers on the tabs
# ---------------------------------------------------------------------------


async def test_the_archive_takes_a_finished_order_once_and_gives_it_back(
    db, client, auth_cookie, lead, partner, sent
):
    headers = auth_cookie(lead)
    order, _ = await part_sent(db, client, headers)
    early = await act(client, headers, order["id"], "archive")
    assert early.status_code == 409
    assert early.json()["detail"] == "В архів кладуть закрите або скасоване замовлення"
    await act(client, headers, order["id"], "close", reason="Досить")
    out = await act(client, headers, order["id"], "unarchive")
    assert (out.status_code, out.json()["detail"]) == (
        409,
        "Замовлення не в архіві. Оновіть список",
    )
    sent.clear()

    # The archive is the office's as well: MANAGE_ORDERS.
    put = await act(client, auth_cookie(partner), order["id"], "archive")
    assert put.status_code == 200, put.text
    page = put.json()["data"]
    assert page["archived_by_name"] == "Офіс Закриття"
    assert (page["acts"]["may_archive"], page["acts"]["may_unarchive"]) == (False, True)
    when = datetime.fromisoformat(page["archived_at"]).strftime("%d.%m.%Y о %H:%M")
    again = await act(client, headers, order["id"], "archive")
    assert (again.status_code, again.json()["detail"]) == (
        409,
        f"Замовлення вже в архіві: Офіс Закриття, {when}",
    )
    assert await ids(client, headers, status="shipped") == []
    assert await ids(client, headers, status="archived") == [order["id"]]

    back = await act(client, headers, order["id"], "unarchive")
    assert (back.json()["data"]["archived_at"], back.json()["data"]["status"]) == (None, "shipped")
    assert back.json()["data"]["closed_short"] is True
    assert await ids(client, headers, status="shipped") == [order["id"]]
    assert (await journal(db, "Офіс Закриття"))[-1] == (
        f"Поклав в архів замовлення № {order['id']} (ТОВ «Дніпро»)"
    )
    assert (await journal(db, "Директор Закриття"))[-1] == (
        f"Повернув з архіву замовлення № {order['id']} (ТОВ «Дніпро»)"
    )
    assert sent == []


async def test_the_archive_lists_both_statuses_newest_archived_first_and_the_tabs_count(
    db, client, auth_cookie, lead, partner
):
    headers = auth_cookie(lead)
    card = await a_card(db)
    work = await place(client, headers, [(card, 1)])
    shipped, _ = await closed(db, client, headers)
    put_away, _ = await closed(db, client, headers)
    cancelled = await place(client, headers, [(card, 1)])
    dropped = await place(client, headers, [(card, 1)])
    for order in (cancelled, dropped):
        await act(client, headers, order["id"], "cancel", kind="mistake")
    await act(client, headers, dropped["id"], "archive")
    await act(client, headers, put_away["id"], "archive")
    db.add_all(
        ProductionOrderDraft(owner_id=owner.id, token=str(uuid.uuid4()), payload={})
        for owner in (lead, partner, partner)
    )
    await db.flush()

    assert await ids(client, headers, status="archived") == [put_away["id"], dropped["id"]]
    assert await ids(client, headers, status="shipped") == [shipped["id"]]
    assert await ids(client, headers, status="cancelled") == [cancelled["id"]]
    assert await ids(client, headers) == [work["id"]]
    counts = (await client.get(f"{ORDERS}/counts", headers=headers)).json()["data"]
    assert counts == {"placed": 1, "shipped": 1, "cancelled": 1, "archived": 2, "drafts": 1}
    theirs = (await client.get(f"{ORDERS}/counts", headers=auth_cookie(partner))).json()["data"]
    assert theirs["drafts"] == 2


async def test_a_closed_list_is_searched_by_every_word(db, client, auth_cookie, lead):
    headers = auth_cookie(lead)
    one, card = await closed(
        db, client, headers, "Решту забрали самі", customer="ТОВ «Південь»", external_number="Ч-77"
    )
    two, _ = await closed(db, client, headers, "Знижка 100%", customer="ФОП Гай")

    async def found(q: str, status: str = "shipped") -> list[int]:
        return sorted(await ids(client, headers, status=status, q=q))

    assert await found("південь") == [one["id"]]
    assert await found("ч-77") == [one["id"]]
    assert await found(card.name.lower()) == [one["id"]]
    assert await found(f"№ {one['id']} забрали ПІВДЕНЬ") == [one["id"]]
    assert await found("забрали гай") == []
    # A «%» typed is a percent sign and not «anything».
    assert await found("100%") == [two["id"]]
    assert await found("%") == [two["id"]]
    assert await found("  ") == [one["id"], two["id"]]
    await act(client, headers, one["id"], "archive")
    assert await found("південь") == []
    assert await found("південь", "archived") == [one["id"]]
    dropped = await place(client, headers, [(card, 1)])
    await act(client, headers, dropped["id"], "cancel", kind="customer")
    assert await found("відмовився", "cancelled") == [dropped["id"]]


async def test_a_closed_list_takes_a_period_and_a_page(db, client, auth_cookie, lead):
    headers = auth_cookie(lead)
    today = today_kyiv()
    orders = [(await closed(db, client, headers))[0]["id"] for _ in range(3)]
    for days, order_id in zip((4, 2, 0), orders, strict=True):
        await db.execute(
            update(ProductionOrder)
            .where(ProductionOrder.id == order_id)
            .values(shipped_at=now_kyiv() - timedelta(days=days))
        )
    old, middle, new = orders

    def day(days: int) -> str:
        return (today - timedelta(days=days)).isoformat()

    assert await ids(client, headers, status="shipped") == [new, middle, old]
    assert await ids(client, headers, status="shipped", date_from=day(2)) == [new, middle]
    assert await ids(client, headers, status="shipped", date_to=day(2)) == [middle, old]
    period = {"status": "shipped", "date_from": day(2), "date_to": day(2)}
    assert await ids(client, headers, **period) == [middle]
    assert await ids(client, headers, status="shipped", date_to="9999-12-31", limit=1) == [new]
    assert await ids(client, headers, status="shipped", limit=1, offset=1) == [middle]
    await act(client, headers, old, "archive")
    assert await ids(client, headers, status="archived", date_to=day(3)) == [old]
    assert await ids(client, headers, status="archived", date_from=day(3)) == []

    turned = await client.get(
        ORDERS,
        params={"status": "shipped", "date_from": day(0), "date_to": day(1)},
        headers=headers,
    )
    assert turned.status_code == 422
    assert turned.json()["detail"].startswith("Початок періоду пізніше за кінець")
    over = await client.get(ORDERS, params={"status": "shipped", "limit": 201}, headers=headers)
    assert over.status_code == 422


async def test_the_sheet_takes_the_lists_own_selector(db, client, auth_cookie, lead):
    headers = auth_cookie(lead)
    await closed(db, client, headers, customer="ТОВ «Південь»")
    two, _ = await closed(db, client, headers, customer="ФОП Гай")
    await act(client, headers, two["id"], "archive")

    async def customers(**query) -> list[str]:
        answer = await client.get(f"{ORDERS}/export.xlsx", params=query, headers=headers)
        assert answer.status_code == 200, answer.text
        sheet = openpyxl.load_workbook(io.BytesIO(answer.content)).active
        rows = list(sheet.iter_rows(values_only=True))
        head = next(i for i, row in enumerate(rows) if "Замовник" in row)
        column = rows[head].index("Замовник")
        return [row[column] for row in rows[head + 1 :] if row[column]]

    assert await customers(status="shipped") == ["ТОВ «Південь»"]
    assert await customers(status="archived") == ["ФОП Гай"]
    assert await customers(status="shipped", q="гай") == []


# ---------------------------------------------------------------------------
# The schema
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ("closed_short = true, close_reason = 'Досить'", "ck_production_orders_closed_short"),
        ("close_reason = 'Без позначки'", "ck_production_orders_closed_short"),
        (
            "status = 'shipped', shipped_at = now(), closed_short = true, close_reason = ' '",
            "ck_production_orders_closed_short",
        ),
        (
            "status = 'shipped', shipped_at = now(), closed_short = true",
            "ck_production_orders_closed_short",
        ),
        ("cancel_kind = 'mistake'", "ck_production_orders_cancel_kind"),
        (
            "status = 'cancelled', cancelled_at = now(), cancel_kind = 'weather'",
            "ck_production_orders_cancel_kind",
        ),
        ("archived_at = now()", "ck_production_orders_archived"),
        ("archived_by_id = 2000000000", "fk_production_orders_archived_by"),
    ],
)
async def test_the_schema_refuses_what_the_service_never_writes(
    db, client, auth_cookie, lead, values, constraint
):
    order = await place(client, auth_cookie(lead), [(await a_card(db), 1)])
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(
                text(f"UPDATE production_orders SET {values} WHERE id = :id"),  # noqa: S608
                {"id": order["id"]},
            )
    diag = getattr(caught.value.orig, "diag", None)
    assert getattr(diag, "constraint_name", None) == constraint
    assert CONSTRAINT_MESSAGES.get(constraint), constraint
