"""«Відвантаження»: the register of every truck («ЗВ-10», P-211).

Pinned here: the order and the keyset pages, the ninety days of an unfiltered
read and the word that says so, every column the one search box reads, the
date words, the waybill filter, the totals counted over the whole filter
rather than the page, the voided truck listed and not counted, and the right.
"""

import uuid
from datetime import date, datetime, timedelta

import pytest

from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    ProductionOrder,
    ProductionOrderFile,
    ProductionOrderItem,
    ProductionOrderShipment,
    ProductionOrderTruck,
)
from services import shipment_register

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

SHIPMENTS = "/api/v1/shipments"


def kyiv(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=KYIV_TZ)


class Plant:
    """Orders and trucks written straight into the tables, under one unmistakable customer."""

    def __init__(self, db) -> None:
        self.db = db
        self.tag = f"клієнт{uuid.uuid4().hex[:8]}"

    async def card(self, prefix: str = "3S4P") -> BatteryConfig:
        card = BatteryConfig(name=f"{prefix}-{uuid.uuid4().hex[:6]}", norm=1)
        self.db.add(card)
        await self.db.flush()
        return card

    async def order(self, *cards: BatteryConfig, **fields) -> ProductionOrder:
        order = ProductionOrder(
            order_number=f"ORD-{uuid.uuid4().hex[:10]}",
            customer=fields.pop("customer", self.tag),
            status="placed",
            **fields,
        )
        order.items = [
            ProductionOrderItem(battery_id=card.id, quantity=10_000, position=index)
            for index, card in enumerate(cards)
        ]
        self.db.add(order)
        await self.db.flush()
        return order

    async def truck(
        self,
        order: ProductionOrder,
        at: datetime,
        *counts: int,
        number: int = 1,
        waybill: str | None = None,
        by: str = "Олена Комірна",
        note: str | None = None,
        void: str | None = None,
    ) -> ProductionOrderTruck:
        truck = ProductionOrderTruck(
            order_id=order.id, number=number, sent_at=at, waybill_number=waybill
        )
        self.db.add(truck)
        await self.db.flush()
        for item, count in zip(order.items, counts, strict=False):
            self.db.add(
                ProductionOrderShipment(
                    order_id=order.id,
                    truck_id=truck.id,
                    item_id=item.id,
                    quantity=count,
                    shipped_at=at,
                    shipped_by_name=by,
                    note=note,
                    voided_at=at if void else None,
                    voided_by_name="Павло Старший" if void else None,
                    void_reason=void,
                )
            )
        await self.db.flush()
        return truck

    async def scan(self, truck: ProductionOrderTruck) -> None:
        self.db.add(
            ProductionOrderFile(
                order_id=truck.order_id,
                truck_id=truck.id,
                kind="waybill",
                filename="ttn.pdf",
                content_type="application/pdf",
                size_bytes=4,
                sha256=uuid.uuid4().hex * 2,
                data=b"%PDF",
            )
        )
        await self.db.flush()


@pytest.fixture
def plant(db) -> Plant:
    return Plant(db)


@pytest.fixture
def lead(make_worker):
    async def make():
        return await make_worker("super_admin", full_name="Директор Реєстру")

    return make


async def found(db, plant: Plant, q: str = "", **params) -> list[int]:
    """The truck ids the search answers, narrowed to this test's own customer."""
    answer = await shipment_register.register(db, q=f"{plant.tag} {q}", **params)
    return [row["id"] for row in answer["trucks"]]


async def test_the_newest_truck_stands_first_with_everything_its_row_shows(
    db, client, auth_cookie, plant, lead
):
    one, two = await plant.card("3S4P"), await plant.card("6S3P")
    order = await plant.order(one, two, external_number="ДН-77")
    older = await plant.truck(order, now_kyiv() - timedelta(days=2), 500, 20, note="до обіду")
    newer = await plant.truck(
        order, now_kyiv() - timedelta(days=1), 480, number=2, waybill="ТТН-4821"
    )
    await plant.scan(newer)

    answer = await client.get(SHIPMENTS, params={"q": plant.tag}, headers=auth_cookie(await lead()))

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert [row["id"] for row in data["trucks"]] == [newer.id, older.id]
    first, second = data["trucks"]
    assert first["number"] == 2
    assert first["waybill_number"] == "ТТН-4821"
    assert first["scans"] == 1
    assert first["sent_by_name"] == "Олена Комірна"
    assert first["total"] == 480
    assert first["voided"] is False
    assert first["order"] == {
        "id": order.id,
        "order_number": order.order_number,
        "customer": plant.tag,
        "external_number": "ДН-77",
        "status": "placed",
    }
    assert second["waybill_number"] is None
    assert second["scans"] == 0
    assert second["note"] == "до обіду"
    assert second["total"] == 520
    assert [(row["article"], row["quantity"]) for row in second["rows"]] == [
        (one.name, 500),
        (two.name, 20),
    ]
    assert data["summary"] == {"trucks": 2, "pieces": 1000, "without_waybill": 1}


async def test_pages_follow_one_another_without_a_gap_or_a_repeat(db, plant):
    card = await plant.card()
    order = await plant.order(card)
    same_moment = now_kyiv() - timedelta(hours=3)
    # Four of the five share a moment, so the id is what keeps the pages apart.
    trucks = [await plant.truck(order, same_moment, 10, number=n) for n in range(1, 5)]
    trucks.append(await plant.truck(order, same_moment + timedelta(hours=1), 10, number=5))

    seen: list[int] = []
    cursor = None
    sizes = []
    for _ in range(4):
        page = await shipment_register.register(db, q=plant.tag, limit=2, cursor=cursor)
        # The totals are the filter's, never the page's.
        assert page["summary"] == {"trucks": 5, "pieces": 50, "without_waybill": 5}
        sizes.append(len(page["trucks"]))
        seen += [row["id"] for row in page["trucks"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert sizes == [2, 2, 1]
    assert seen == [trucks[4].id, *(t.id for t in reversed(trucks[:4]))]


async def test_with_nothing_asked_the_read_covers_ninety_days_and_says_so(db, plant):
    order = await plant.order(await plant.card())
    recent = await plant.truck(order, now_kyiv() - timedelta(days=80), 1)
    old = await plant.truck(order, now_kyiv() - timedelta(days=100), 1, number=2)

    plain = await shipment_register.register(db, limit=200)
    assert plain["period_default"] is True
    assert plain["date_from"] == (today_kyiv() - timedelta(days=89)).isoformat()
    ids = [row["id"] for row in plain["trucks"]]
    assert old.id not in ids
    # The waybill filter alone is not a period: the ninety days still hold.
    assert (await shipment_register.register(db, waybill="without"))["period_default"] is True

    searched = await shipment_register.register(db, q=plant.tag)
    assert searched["period_default"] is False
    assert [row["id"] for row in searched["trucks"]] == [recent.id, old.id]


async def test_every_text_on_a_truck_is_searched_and_every_word_must_match(db, plant):
    one, two = await plant.card("3S4P"), await plant.card("6S3P")
    order = await plant.order(one, id=900_000_001, external_number="ДН-77/А")
    other = await plant.order(two)
    at = now_kyiv() - timedelta(days=1)
    truck = await plant.truck(
        order, at, 5, waybill="20450812345678", by="Олена Комірна", note="Верхній склад"
    )
    second = await plant.truck(other, at - timedelta(minutes=1), 5, by="Ігор Вантажний")

    for word in (
        "0812345",  # a piece of the waybill
        "20450812345678",  # all of it: longer than any order's id
        str(order.id),  # the id
        f"№{order.id}",  # as it is written by hand
        order.order_number,
        "дн-77",  # the customer's number, whatever the case
        one.name[:9],  # the article
        "комірна",  # who sent it
        "верхній",  # the note
        f"комірна {one.name}",  # both words
    ):
        assert await found(db, plant, word) == [truck.id], word

    assert await found(db, plant) == [truck.id, second.id]
    assert await found(db, plant, "вантажний") == [second.id]
    # The id is the whole number: a piece of it is nobody's order.
    assert await found(db, plant, "90000000") == []
    # Each word is on some truck, no truck has both.
    assert await found(db, plant, "комірна вантажний") == []


async def test_the_characters_of_a_pattern_are_searched_as_themselves(db, plant):
    order = await plant.order(await plant.card())
    marked = await plant.truck(order, now_kyiv(), 1, waybill="50%_A")
    await plant.truck(order, now_kyiv(), 1, number=2, waybill="50XYA")

    assert await found(db, plant, "50%_a") == [marked.id]
    assert await found(db, plant, "%") == [marked.id]


async def test_a_word_shaped_like_a_date_is_a_day_or_a_month_of_the_sending(db, plant):
    order = await plant.order(await plant.card())
    # 00:30 in Kyiv is still the evening before in UTC: the day is Kyiv's.
    december = await plant.truck(order, kyiv(2026, 12, 14, 0, 30), 1)
    late = await plant.truck(order, kyiv(2026, 12, 14, 23, 59), 1, number=2)
    thirteenth = await plant.truck(order, kyiv(2026, 12, 13, 23, 59), 1, number=3)
    last_year = await plant.truck(order, kyiv(2025, 12, 14, 12), 1, number=4)
    november = await plant.truck(order, kyiv(2026, 11, 30, 12), 1, number=5)

    assert await found(db, plant, "14.12.2026") == [late.id, december.id]
    assert await found(db, plant, "14.12") == [late.id, december.id, last_year.id]
    assert await found(db, plant, "12.2026") == [late.id, december.id, thirteenth.id]
    assert await found(db, plant, "11.2026") == [november.id]


async def test_a_date_shape_that_is_no_day_is_text(db, plant):
    order = await plant.order(await plant.card())
    odd = await plant.truck(order, now_kyiv(), 1, waybill="45.13")

    assert await found(db, plant, "45.13") == [odd.id]
    assert await found(db, plant, "31.02.2026") == []


async def test_the_period_is_whole_kyiv_days_both_ends_included(db, plant):
    order = await plant.order(await plant.card())
    first = await plant.truck(order, kyiv(2026, 12, 1, 0, 0), 1)
    last = await plant.truck(order, kyiv(2026, 12, 3, 23, 59, 59), 1, number=2)
    await plant.truck(order, kyiv(2026, 11, 30, 23, 59, 59), 1, number=3)
    await plant.truck(order, kyiv(2026, 12, 4, 0, 0), 1, number=4)

    assert await found(db, plant, date_from=date(2026, 12, 1), date_to=date(2026, 12, 3)) == [
        last.id,
        first.id,
    ]


async def test_the_waybill_filter_reads_a_number_or_a_scan_and_never_a_voided_debt(db, plant):
    order = await plant.order(await plant.card())
    at = now_kyiv()
    numbered = await plant.truck(order, at, 1, waybill="1")
    scanned = await plant.truck(order, at - timedelta(minutes=1), 1, number=2)
    await plant.scan(scanned)
    bare = await plant.truck(order, at - timedelta(minutes=2), 1, number=3)
    voided = await plant.truck(
        order, at - timedelta(minutes=3), 1, number=4, void="не той замовник"
    )

    assert await found(db, plant, waybill="with") == [numbered.id, scanned.id]
    assert await found(db, plant, waybill="without") == [bare.id]
    assert await found(db, plant) == [numbered.id, scanned.id, bare.id, voided.id]


async def test_a_voided_truck_is_listed_with_its_reason_and_adds_nothing(db, plant):
    order = await plant.order(await plant.card())
    await plant.truck(order, now_kyiv(), 700, void="машина не поїхала")

    answer = await shipment_register.register(db, q=plant.tag)

    (row,) = answer["trucks"]
    assert row["voided"] is True
    assert row["total"] == 0
    assert row["rows"] == []
    (line,) = row["voided_rows"]
    assert line["quantity"] == 700
    assert line["voided_by_name"] == "Павло Старший"
    assert line["void_reason"] == "машина не поїхала"
    assert line["voided_at"] is not None
    assert answer["summary"] == {"trucks": 0, "pieces": 0, "without_waybill": 0}


async def test_a_request_the_list_cannot_answer_is_refused_in_words(client, auth_cookie, lead):
    headers = auth_cookie(await lead())

    async def refused(**params) -> str:
        answer = await client.get(SHIPMENTS, params=params, headers=headers)
        assert answer.status_code == 422, answer.text
        return answer.json()["detail"]

    assert await refused(q="а " * 11) == shipment_register.TOO_MANY_WORDS
    assert (
        await refused(date_from="2026-12-05", date_to="2026-12-01")
        == shipment_register.PERIOD_REVERSED
    )
    assert await refused(cursor="не курсор") == shipment_register.BAD_CURSOR
    for params in ({"limit": 201}, {"date_to": "9999-12-31"}, {"waybill": "maybe"}):
        answer = await client.get(SHIPMENTS, params=params, headers=headers)
        assert answer.status_code == 422, params


async def test_the_register_opens_by_the_orders_right(client, auth_cookie, make_worker):
    worker = await make_worker("worker", full_name="Робітник Цеху")

    answer = await client.get(SHIPMENTS, headers=auth_cookie(worker))

    assert answer.status_code == 403
