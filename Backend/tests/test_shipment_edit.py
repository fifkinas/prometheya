"""Correcting a truck that already left («ЗВ-11», P-211).

Pinned here: the counts as targets and the same body twice writing nothing,
the wrong row voided beside the right one with nothing deleted, the article
added and the article taken off, every refusal in its sentence, the sending's
own two caps with the truck's count given back, the order closing and
reopening by the result, the time and what it may not be, the waybill and the
note that need no reason, the history, the journal, the one word to everyone,
and the right.
"""

import os
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text

import services.telegram_service as tg
from core.serials import mint_serial
from core.timeutils import now_kyiv, to_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    ProductionOrder,
    ProductionOrderRevision,
    ProductionOrderShipment,
    ProductionOrderTruck,
)
from services import shipment_edit

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ORDERS = "/api/v1/orders"
SHIPMENTS = "/api/v1/shipments"
REASON = "порахували на рампі"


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
    """A correction is a write of the orders' own bucket; it is emptied around each test."""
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
async def lead(make_worker):
    return await make_worker("super_admin", full_name="Директор Рампи", tg_chat_id="4700001")


@pytest_asyncio.fixture
async def colleague(make_worker):
    """Somebody to be told: the actor's own chat is never written to."""
    return await make_worker("super_admin", full_name="Колега Рампи", tg_chat_id="4700002")


class Sent:
    """One order in work, some of it gone on truck № 1."""

    def __init__(self, db, client, headers) -> None:
        self.db, self.client, self.headers = db, client, headers
        self.cards: list[BatteryConfig] = []
        self.order: dict = {}
        self.truck_id = 0

    async def card(self, prefix: str) -> BatteryConfig:
        card = BatteryConfig(name=f"{prefix}-{uuid.uuid4().hex[:6]}", norm=1)
        self.db.add(card)
        await self.db.flush()
        return card

    async def ready(self, card: BatteryConfig, count: int) -> None:
        for _ in range(count):
            n = (
                await self.db.execute(text("SELECT nextval('battery_unit_serial_seq')"))
            ).scalar_one()
            self.db.add(
                BatteryUnit(
                    serial=mint_serial(n),
                    battery_id=card.id,
                    current_stage="ready",
                    order_id=self.order["id"],
                )
            )
        await self.db.flush()

    async def place(self, rows: list[tuple[int, int, int]], **truck) -> None:
        """`rows` are (ordered, ready, sent) an article; a 0 sent leaves it off the truck."""
        prefixes = ("3S4P", "6S3P", "4S2P")
        self.cards = [await self.card(prefixes[n]) for n in range(len(rows))]
        answer = await self.client.post(
            ORDERS,
            json={
                "customer": "ТОВ «Рампа»",
                "items": [
                    {"battery_id": card.id, "quantity": ordered}
                    for card, (ordered, _, _) in zip(self.cards, rows, strict=True)
                ],
            },
            headers=self.headers,
        )
        assert answer.status_code == 200, answer.text
        self.order = answer.json()["data"]
        for card, (_, ready, _) in zip(self.cards, rows, strict=True):
            await self.ready(card, ready)
        items = {item["battery_id"]: item["item_id"] for item in self.order["items"]}
        answer = await self.client.post(
            f"{ORDERS}/{self.order['id']}/shipments",
            json={
                "lines": [
                    {"item_id": items[card.id], "quantity": gone}
                    for card, (_, _, gone) in zip(self.cards, rows, strict=True)
                    if gone
                ],
                "note": None,
                **truck,
            },
            headers=self.headers,
        )
        assert answer.status_code == 200, answer.text
        self.order = answer.json()["data"]
        self.truck_id = answer.json()["truck"]["id"]

    async def correct(self, *counts: int | None, headers=None, **body):
        """PUT with a target count an article, None leaving it out of the body."""
        items = [
            {"battery_id": card.id, "count": count}
            for card, count in zip(self.cards, counts, strict=False)
            if count is not None
        ]
        return await self.client.put(
            f"{SHIPMENTS}/{self.truck_id}",
            json={"items": items, **body},
            headers=headers or self.headers,
        )

    async def rows(self) -> list[ProductionOrderShipment]:
        found = await self.db.execute(
            select(ProductionOrderShipment)
            .where(ProductionOrderShipment.order_id == self.order["id"])
            .order_by(ProductionOrderShipment.id)
            .execution_options(populate_existing=True)
        )
        return list(found.scalars().all())

    async def live(self) -> dict[int, int]:
        """item id → the live count on the truck."""
        return {row.item_id: row.quantity for row in await self.rows() if row.voided_at is None}

    async def stored(self) -> ProductionOrder:
        return (
            await self.db.execute(
                select(ProductionOrder)
                .where(ProductionOrder.id == self.order["id"])
                .execution_options(populate_existing=True)
            )
        ).scalar_one()

    async def placed_days_ago(self, days: int) -> None:
        order = await self.stored()
        order.placed_at = now_kyiv() - timedelta(days=days)
        await self.db.flush()


@pytest.fixture
def shipped(db, client, auth_cookie, lead) -> Sent:
    return Sent(db, client, auth_cookie(lead))


async def journal(db) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description)
        .where(AdminActionLog.admin_name == "Директор Рампи")
        .order_by(AdminActionLog.id)
    )
    return list(rows.scalars().all())


def refusal(answer, status: int) -> str:
    assert answer.status_code == status, answer.text
    return answer.json()["detail"]


async def test_a_lowered_count_voids_the_wrong_row_and_writes_the_right_one(
    db, shipped, lead, colleague, sent
):
    await shipped.place([(50, 50, 20)], waybill_number="ТТН-1")
    sent.clear()

    answer = await shipped.correct(18, reason=f"  {REASON} ")

    assert answer.status_code == 200, answer.text
    wrong, right = await shipped.rows()
    assert wrong.quantity == 20
    assert wrong.voided_by_name == "Директор Рампи"
    assert wrong.void_reason == f"Виправлення: {REASON}"
    assert right.quantity == 18
    assert right.voided_at is None
    assert right.truck_id == wrong.truck_id == shipped.truck_id
    assert right.shipped_at == wrong.shipped_at

    detail = answer.json()["data"]
    assert detail["shipped"] == 18
    (truck,) = detail["trucks"]
    assert truck["number"] == 1
    assert truck["waybill_number"] == "ТТН-1"
    assert truck["voided"] is False
    assert len(truck["rows"]) == 2

    article = shipped.cards[0].name
    last = detail["revisions"][0]
    assert last["note"] == REASON
    assert last["changed_by_name"] == "Директор Рампи"
    assert last["lines"] == [f"Відправка № 1, {article}: 20 → 18"]
    assert (await journal(db))[-1] == (
        f"Замовлення № {shipped.order['id']} (ТОВ «Рампа»), відправка № 1: виправлено. "
        f"{article}: 20 → 18. Причина: {REASON}"
    )
    ((chats, words),) = sent
    assert "4700002" in chats and "4700001" not in chats
    assert words == (
        f"<b>Відправку № 1 замовлення № {shipped.order['id']} виправлено</b>: Директор Рампи. "
        f"{article}: 20 → 18. Причина: {REASON}"
    )


async def test_a_raised_count_may_take_the_shelf_and_the_trucks_own_packs(db, shipped, sent):
    await shipped.place([(50, 30, 20)])

    assert (await shipped.correct(30, reason=REASON)).status_code == 200

    assert list((await shipped.live()).values()) == [30]


async def test_a_count_over_the_shelf_or_over_the_order_is_the_sendings_refusal(shipped, sent):
    await shipped.place([(50, 30, 20)])
    article = shipped.cards[0].name

    over_shelf = refusal(await shipped.correct(31, reason=REASON), 409)
    over_order = refusal(await shipped.correct(51, reason=REASON), 409)

    assert over_shelf.startswith(
        f"{article}: готових 30, відправлено 20 - ще 10 можна відправити, 1 ні"
    )
    assert over_order == (
        f"{article}: замовлено 50, відправлено 20, у цій відправці 20. Більше 50 поставити не можна"
    )
    assert list((await shipped.live()).values()) == [20]


async def test_a_lowered_count_passes_though_fewer_packs_are_ready_than_went(db, shipped, sent):
    await shipped.place([(50, 20, 20)])
    # Six of the packs turned out defective after the truck had gone.
    await db.execute(
        text(
            "UPDATE battery_units SET current_stage = 'defect' WHERE id IN "
            "(SELECT id FROM battery_units WHERE order_id = :order LIMIT 6)"
        ),
        {"order": shipped.order["id"]},
    )

    assert (await shipped.correct(19, reason=REASON)).status_code == 200

    assert list((await shipped.live()).values()) == [19]


async def test_an_article_is_added_to_the_truck_and_another_taken_off(db, shipped, sent):
    await shipped.place([(50, 20, 20), (50, 20, 0), (50, 20, 5)])

    answer = await shipped.correct(0, 7, None, reason=REASON)

    assert answer.status_code == 200, answer.text
    items = {item["battery_id"]: item["item_id"] for item in shipped.order["items"]}
    first, second, third = (items[card.id] for card in shipped.cards)
    # The third was not named, so it was not touched.
    assert await shipped.live() == {second: 7, third: 5}
    assert len(await shipped.rows()) == 3
    assert answer.json()["data"]["revisions"][0]["lines"] == [
        f"Відправка № 1, {shipped.cards[0].name}: 20 → 0",
        f"Відправка № 1, {shipped.cards[1].name}: 0 → 7",
    ]
    assert first not in await shipped.live()


async def test_the_same_body_twice_writes_and_tells_nothing_the_second_time(
    db, shipped, colleague, sent
):
    await shipped.place([(50, 50, 20)])
    await shipped.placed_days_ago(3)
    body = {
        "reason": REASON,
        "sent_at": (now_kyiv() - timedelta(days=1)).replace(second=0, microsecond=0).isoformat(),
        "waybill_number": "ТТН-9",
        "note": "друга рампа",
    }
    first = await shipped.correct(18, **body)
    assert first.status_code == 200, first.text
    rows = len(await shipped.rows())
    lines = len(await journal(db))
    sent.clear()

    second = await shipped.correct(18, **body)

    assert second.status_code == 200, second.text
    assert second.json()["data"] == first.json()["data"]
    assert len(await shipped.rows()) == rows == 2
    assert len(await journal(db)) == lines
    assert sent == []


async def test_a_count_or_a_time_needs_a_reason_and_the_paper_does_not(
    db, shipped, colleague, sent
):
    await shipped.place([(50, 50, 20)])
    await shipped.placed_days_ago(3)
    sent.clear()

    earlier = (now_kyiv() - timedelta(days=1)).isoformat()
    assert refusal(await shipped.correct(18), 422) == shipment_edit.REASON_REQUIRED
    assert refusal(await shipped.correct(18, reason="  "), 422) == shipment_edit.REASON_REQUIRED
    assert refusal(await shipped.correct(sent_at=earlier), 422) == shipment_edit.REASON_REQUIRED
    assert (
        refusal(await shipped.correct(18, reason="р" * 301), 422) == shipment_edit.REASON_TOO_LONG
    )

    answer = await shipped.correct(20, waybill_number=" ТТН-5 ", note="біля воріт")

    assert answer.status_code == 200, answer.text
    detail = answer.json()["data"]
    (truck,) = detail["trucks"]
    assert (truck["waybill_number"], truck["waybill_by_name"]) == ("ТТН-5", "Директор Рампи")
    assert truck["note"] == "біля воріт"
    # The paper is the journal's, as «Змінити номер» is: no revision, no message.
    assert [rev["revision"] for rev in detail["revisions"]] == [0]
    assert sent == []
    assert (await journal(db))[-1].endswith(
        "виправлено. ТТН: немає → «ТТН-5»; примітка: «біля воріт»"
    )

    cleared = (await shipped.correct(waybill_number=None, note="")).json()["data"]["trucks"][0]
    assert (cleared["waybill_number"], cleared["note"]) == (None, None)


async def test_a_key_left_out_of_the_body_stays_as_it_is(shipped, sent):
    await shipped.place([(50, 50, 20)], waybill_number="ТТН-1", note="під навісом")

    answer = await shipped.correct(18, reason=REASON)

    (truck,) = answer.json()["data"]["trucks"]
    assert truck["waybill_number"] == "ТТН-1"
    assert truck["note"] == "під навісом"


async def test_a_reason_as_long_as_allowed_still_fits_the_voided_row(db, shipped, sent):
    await shipped.place([(50, 50, 20)])
    reason = "р" * 300

    assert (await shipped.correct(18, reason=reason)).status_code == 200

    wrong, _ = await shipped.rows()
    assert len(wrong.void_reason) == 300
    assert wrong.void_reason.startswith("Виправлення: ррр")
    # The history keeps it whole.
    note = await db.scalar(
        select(ProductionOrderRevision.note).where(
            ProductionOrderRevision.order_id == shipped.order["id"],
            ProductionOrderRevision.revision == 1,
        )
    )
    assert note == reason


async def test_every_count_at_zero_is_a_void_and_is_sent_there(shipped, sent):
    await shipped.place([(50, 50, 20), (50, 50, 5)])

    assert refusal(await shipped.correct(0, 0, reason=REASON), 422) == shipment_edit.ALL_ZERO
    assert len(await shipped.rows()) == 2
    # One of the two at zero is an ordinary correction.
    assert (await shipped.correct(0, reason=REASON)).status_code == 200


async def test_a_battery_outside_the_order_is_refused_by_its_name(db, shipped, sent):
    await shipped.place([(50, 50, 20)])
    stranger = await shipped.card("9S9P")

    async def put(items):
        return await shipped.client.put(
            f"{SHIPMENTS}/{shipped.truck_id}",
            json={"items": items, "reason": REASON},
            headers=shipped.headers,
        )

    own = shipped.cards[0]
    assert refusal(await put([{"battery_id": stranger.id, "count": 1}]), 422) == (
        f"{stranger.name}: цього виробу немає в замовленні № {shipped.order['id']}"
    )
    twice = [{"battery_id": own.id, "count": 1}, {"battery_id": own.id, "count": 2}]
    assert refusal(await put(twice), 422) == shipment_edit.TWICE
    for count in (-1, 100_001):
        assert refusal(await put([{"battery_id": own.id, "count": count}]), 422) == (
            f"{own.name}: кількість у відправці від 0 до 100 000"
        )


async def test_the_time_is_corrected_on_the_truck_and_written_into_the_history(
    db, shipped, colleague, sent
):
    await shipped.place([(50, 50, 20)])
    await shipped.placed_days_ago(5)
    truck = await db.get(ProductionOrderTruck, shipped.truck_id)
    was = to_kyiv(truck.sent_at)
    becomes = (now_kyiv() - timedelta(days=2)).replace(second=0, microsecond=0)
    sent.clear()

    # A time without a zone is the plant's clock: what a form's field sends.
    answer = await shipped.correct(sent_at=becomes.replace(tzinfo=None).isoformat(), reason=REASON)

    assert answer.status_code == 200, answer.text
    detail = answer.json()["data"]
    assert detail["trucks"][0]["sent_at"] == becomes.isoformat()
    (row,) = await shipped.rows()
    assert row.shipped_at == becomes
    assert row.voided_at is None
    words = f"{was:%d.%m.%Y %H:%M} → {becomes:%d.%m.%Y %H:%M}"
    assert detail["revisions"][0]["lines"] == [f"Відправка № 1, час: {words}"]
    ((_, told),) = sent
    assert f"Час відправки: {words}. Причина: {REASON}" in told


async def test_a_time_ahead_or_before_the_order_is_refused_and_the_same_minute_is_no_change(
    db, shipped, sent
):
    await shipped.place([(50, 50, 20)])
    await shipped.placed_days_ago(1)

    ahead = (now_kyiv() + timedelta(minutes=5)).isoformat()
    before = (now_kyiv() - timedelta(days=2)).isoformat()
    assert refusal(await shipped.correct(sent_at=ahead, reason=REASON), 422) == (
        shipment_edit.IN_FUTURE
    )
    assert refusal(await shipped.correct(sent_at=before, reason=REASON), 422) == (
        shipment_edit.BEFORE_ORDER
    )
    # The form shows minutes and sends them back: not a change, so no reason either.
    truck = await db.get(ProductionOrderTruck, shipped.truck_id)
    shown = to_kyiv(truck.sent_at).replace(second=0, microsecond=0)
    answer = await shipped.correct(20, sent_at=shown.isoformat())
    assert answer.status_code == 200, answer.text
    assert [rev["revision"] for rev in answer.json()["data"]["revisions"]] == [0]


async def test_a_correction_reopens_a_closed_order_and_the_next_one_closes_it(
    db, shipped, colleague, sent
):
    await shipped.place([(20, 20, 20)])
    assert (await shipped.stored()).status == "shipped"
    sent.clear()

    lowered = await shipped.correct(18, reason=REASON)

    assert lowered.status_code == 200, lowered.text
    order = await shipped.stored()
    assert (order.status, order.shipped_at, order.shipped_stage) == ("placed", None, None)
    assert (await journal(db))[-1].endswith("; замовлення знову в роботі")
    assert sent[-1][1].endswith("\nЗамовлення знову в роботі")

    raised = await shipped.correct(20, reason="таки двадцять")

    assert raised.status_code == 200, raised.text
    order = await shipped.stored()
    assert (order.status, order.shipped_stage) == ("shipped", "ready")
    assert order.shipped_by_name == "Директор Рампи"
    assert sent[-1][1].endswith("\nУсе замовлене відправлено, замовлення закрито")
    # 20 → 18 → 20: three rows on one truck, two of them voided.
    assert [(row.quantity, row.voided_at is None) for row in await shipped.rows()] == [
        (20, False),
        (18, False),
        (20, True),
    ]


async def test_an_order_closed_by_hand_stays_closed_when_its_truck_is_corrected(db, shipped, sent):
    """«ЗВ-9» meets «ЗВ-11»: the rest was already given up, so a corrected count reopens nothing."""
    await shipped.place([(20, 20, 18)])
    closed = await shipped.client.post(
        f"{ORDERS}/{shipped.order['id']}/close",
        json={"reason": "решту не чекають"},
        headers=shipped.headers,
    )
    assert closed.status_code == 200, closed.text

    lowered = await shipped.correct(16, reason=REASON)

    assert lowered.status_code == 200, lowered.text
    order = await shipped.stored()
    assert (order.status, order.closed_short, order.close_reason) == (
        "shipped",
        True,
        "решту не чекають",
    )
    assert "знову в роботі" not in (await journal(db))[-1]
    assert lowered.json()["data"]["unsent"][0]["quantity"] == 4


async def test_the_paper_of_a_closed_order_never_moves_its_state(shipped, sent):
    await shipped.place([(20, 20, 20)])

    assert (await shipped.correct(20, waybill_number="ТТН-2")).status_code == 200

    assert (await shipped.stored()).status == "shipped"


async def test_a_cancelled_order_a_voided_truck_and_an_unknown_one_are_refused(db, shipped, sent):
    await shipped.place([(50, 50, 20)])
    (row,) = await shipped.rows()
    void = await shipped.client.post(
        f"{ORDERS}/{shipped.order['id']}/shipments/{row.id}/void",
        json={"reason": "не поїхала"},
        headers=shipped.headers,
    )
    assert void.status_code == 200, void.text
    assert refusal(await shipped.correct(5, reason=REASON), 409) == (
        "Відправку № 1 уже скасовано, змінити її не можна"
    )

    order = await shipped.stored()
    order.status = "cancelled"
    order.cancelled_at = now_kyiv()
    order.cancel_reason = "замовник передумав"
    await db.flush()
    assert refusal(await shipped.correct(5, reason=REASON), 409) == shipment_edit.ORDER_CANCELLED

    shipped.truck_id = 2_000_000_000
    assert refusal(await shipped.correct(5, reason=REASON), 404) == shipment_edit.TRUCK_NOT_FOUND


async def test_nothing_is_ever_deleted(db, shipped, sent):
    await shipped.place([(50, 50, 20), (50, 50, 5)])
    count = (
        select(func.count())
        .select_from(ProductionOrderShipment)
        .where(ProductionOrderShipment.truck_id == shipped.truck_id)
    )
    totals = [await db.scalar(count)]
    for counts in ((18, None), (0, 6), (19, 0)):
        answer = await shipped.correct(*counts, reason=REASON)
        assert answer.status_code == 200, answer.text
        totals.append(await db.scalar(count))

    assert totals == [2, 3, 4, 5]


async def test_the_right_is_the_sendings(shipped, auth_cookie, make_worker, sent):
    await shipped.place([(50, 50, 20)])
    worker = await make_worker("worker", full_name="Робітник Рампи")

    answer = await shipped.correct(18, reason=REASON, headers=auth_cookie(worker))

    assert answer.status_code == 403
    assert list((await shipped.live()).values()) == [20]
