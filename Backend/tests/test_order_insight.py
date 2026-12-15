"""The trend of the orders and the battery page («ЗВ-13», «ЗВ-14», P-211).

The clock is frozen in 2031, ahead of every other scan of the database, so the
plant's total is this file's own.

Pinned here: the like-for-like spans of the day, the week and the month with
the shorter month and the clock change; a pack counted once, at its order's
own last stage, spoiled ones never; the Monday that looks past an empty
Sunday; every block of the battery page with its numbers and with its cause;
what a reader without the plant's right is not given; and the rights.
"""

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text

from core.serials import mint_serial
from core.timeutils import KYIV_TZ, now_kyiv
from database.models import (
    BatteryConfig,
    BatterySpec,
    BatteryUnit,
    Material,
    ProductionOrder,
    ProductionOrderItem,
    ProductionOrderShipment,
    ProductionOrderTruck,
    StageEvent,
    Workplace,
)
from services import order_insight

TREND = "/api/v1/order-insight/trend"
BATTERY = "/api/v1/order-insight/battery"


def kyiv(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=KYIV_TZ)


# A Wednesday, the middle of a shift.
NOW = kyiv(2031, 6, 18, 14, 5)


# ── The spans ────────────────────────────────────────────────────────────────


def said(period: str, now: datetime) -> tuple[str, ...]:
    over = order_insight.spans(period, now)
    return tuple(
        f"{moment:%d.%m %H:%M}"
        for moment in (over.now.start, over.prev.start, over.prev.end, over.prev_whole.end)
    )


def test_each_period_is_set_against_the_same_span_of_the_one_before():
    assert said("day", NOW) == ("18.06 00:00", "17.06 00:00", "17.06 14:05", "18.06 00:00")
    assert said("week", NOW) == ("16.06 00:00", "09.06 00:00", "11.06 14:05", "16.06 00:00")
    assert said("month", NOW) == ("01.06 00:00", "01.05 00:00", "18.05 14:05", "01.06 00:00")
    # January looks into the December of the year before.
    assert order_insight.spans("month", kyiv(2031, 1, 10, 9)).prev.start == kyiv(2030, 12, 1)


def test_a_longer_month_is_set_against_the_whole_of_the_shorter_one():
    assert said("month", kyiv(2031, 2, 28, 9))[2] == "28.01 09:00"
    for day in (29, 30, 31):
        over = order_insight.spans("month", kyiv(2031, 3, day, 9))
        assert over.prev == over.prev_whole
        assert over.prev.end == kyiv(2031, 3, 1)


def test_the_same_clock_time_survives_a_clock_change():
    # Kyiv puts its clocks forward on Sunday 30.03.2031, so on Monday the same
    # clock time of Sunday is nearer than a whole day of seconds to midnight.
    over = order_insight.spans("day", kyiv(2031, 3, 31, 12))
    assert over.prev.end == kyiv(2031, 3, 30, 12)
    assert over.prev.end.timestamp() - over.prev.start.timestamp() == 11 * 3600


# ── The plant the rest is read from ──────────────────────────────────────────


class Floor:
    def __init__(self, db) -> None:
        self.db = db

    async def card(self, **fields) -> BatteryConfig:
        card = BatteryConfig(
            name=f"INS-{uuid.uuid4().hex[:8]}", norm=fields.pop("norm", 1), **fields
        )
        self.db.add(card)
        await self.db.flush()
        return card

    async def order(self, *cards: BatteryConfig, quantity: int = 10, **fields) -> ProductionOrder:
        order = ProductionOrder(
            order_number=f"ORD-{uuid.uuid4().hex[:10]}",
            customer="ТОВ «Тренд»",
            status=fields.pop("status", "placed"),
            **fields,
        )
        order.items = [
            ProductionOrderItem(battery_id=card.id, quantity=quantity, position=index)
            for index, card in enumerate(cards)
        ]
        self.db.add(order)
        await self.db.flush()
        return order

    async def pack(
        self,
        card: BatteryConfig,
        *scans: tuple[str, datetime],
        order: ProductionOrder | None = None,
        stage: str = "ready",
        by: int | None = None,
        at_table: int | None = None,
        reason: str | None = None,
    ) -> BatteryUnit:
        n = (await self.db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(
            serial=mint_serial(n),
            battery_id=card.id,
            current_stage=stage,
            order_id=order.id if order is not None else None,
            discarded_at=NOW if stage == "discarded" else None,
            discarded_by_name="Павло Старший" if stage == "discarded" else None,
        )
        self.db.add(unit)
        await self.db.flush()
        for scanned, at in scans:
            self.db.add(
                StageEvent(
                    unit_id=unit.id,
                    stage=scanned,
                    pass_no=1,
                    worker_id=by,
                    workplace_id=at_table,
                    scanned_at=at,
                    source="station",
                    defect_reason=reason if scanned == "tested_defect" else None,
                )
            )
        await self.db.flush()
        return unit


@pytest.fixture
def floor(db) -> Floor:
    return Floor(db)


@pytest.fixture
def clock(monkeypatch):
    def at(moment: datetime) -> None:
        monkeypatch.setattr(order_insight, "now_kyiv", lambda: moment)

    at(NOW)
    return at


@pytest_asyncio.fixture
async def lead(make_worker):
    return await make_worker("super_admin", full_name="Директор Тренду")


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
        full_name="Партнер Тренду",
        specialization="order_manager",
        tg_chat_id="4800001",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


def numbers(row: dict) -> tuple[int, int, int]:
    return row["now"], row["prev"], row["prev_whole"]


def of(answer: dict, order: ProductionOrder) -> dict:
    return next(row for row in answer["orders"] if row["order_id"] == order.id)


# ── «ЗВ-13» ──────────────────────────────────────────────────────────────────


@pytest.mark.db
@pytest.mark.asyncio
async def test_today_is_set_against_yesterday_by_the_same_minute(
    db, client, auth_cookie, lead, floor, clock
):
    one, two = await floor.card(), await floor.card()
    order = await floor.order(one, two)
    yesterday = NOW - timedelta(days=1)
    for at in (kyiv(2031, 6, 18, 0, 0), NOW - timedelta(minutes=1)):
        await floor.pack(one, ("tested_ok", at), order=order)
    await floor.pack(two, ("tested_ok", yesterday - timedelta(minutes=1)), order=order)
    # A minute later yesterday: the whole day has it, the same span does not.
    await floor.pack(one, ("tested_ok", yesterday + timedelta(minutes=1)), order=order)
    # The day before yesterday is nobody's.
    await floor.pack(one, ("tested_ok", NOW - timedelta(days=2)), order=order)

    answer = await client.get(TREND, headers=auth_cookie(lead))

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["period"] == "day"
    assert data["spans"]["prev"] == {
        "from": kyiv(2031, 6, 17).isoformat(),
        "to": yesterday.isoformat(),
    }
    row = of(data, order)
    assert numbers(row) == (2, 1, 2)
    assert [(item["article"], *numbers(item)) for item in row["items"]] == [
        (one.name, 2, 0, 1),
        (two.name, 0, 1, 1),
    ]
    assert numbers(data["plant"]) == (2, 1, 2)


@pytest.mark.db
@pytest.mark.asyncio
async def test_a_week_and_a_month_reach_back_by_the_calendar(db, floor, clock):
    card = await floor.card()
    order = await floor.order(card)
    for at in (
        kyiv(2031, 6, 16, 8),  # this Monday
        kyiv(2031, 6, 9, 8),  # last Monday
        kyiv(2031, 6, 13, 8),  # last Friday: past Wednesday 14:05
        kyiv(2031, 5, 18, 14, 4),  # a month ago, a minute inside
        kyiv(2031, 5, 25, 8),  # later in May
    ):
        await floor.pack(card, ("tested_ok", at), order=order)

    week = await order_insight.trend(db, "week")
    month = await order_insight.trend(db, "month")

    assert numbers(of(week, order)) == (1, 1, 2)
    assert numbers(of(month, order)) == (3, 1, 2)
    # A working week is always inside a week: nothing to look past.
    assert week["plant"]["last_worked"] is None
    assert month["plant"]["last_worked"] is None


@pytest.mark.db
@pytest.mark.asyncio
async def test_a_period_with_nothing_before_it_reads_zero(db, floor, clock):
    card = await floor.card()
    order = await floor.order(card)
    idle = await floor.order(await floor.card())
    await floor.pack(card, ("tested_ok", NOW - timedelta(hours=1)), order=order)

    data = await order_insight.trend(db, "day")

    assert numbers(of(data, order)) == (1, 0, 0)
    assert numbers(of(data, idle)) == (0, 0, 0)
    # Nothing in two weeks either: no day to set today against.
    assert data["plant"]["last_worked"] is None
    assert of(data, order)["last_worked"] is None


@pytest.mark.db
@pytest.mark.asyncio
async def test_a_monday_looks_past_the_empty_sunday(db, floor, clock):
    monday = kyiv(2031, 6, 16, 14, 5)
    clock(monday)
    one, two = await floor.card(), await floor.card()
    first, second = await floor.order(one), await floor.order(two)
    await floor.pack(one, ("tested_ok", monday - timedelta(hours=1)), order=first)
    # Saturday 14.06: the first order before 14:05 and after it.
    await floor.pack(one, ("tested_ok", kyiv(2031, 6, 14, 10)), order=first)
    await floor.pack(one, ("tested_ok", kyiv(2031, 6, 14, 16)), order=first)
    # The second order was worked on Friday only.
    await floor.pack(two, ("tested_ok", kyiv(2031, 6, 13, 10)), order=second)

    data = await order_insight.trend(db, "day")

    assert numbers(data["plant"]) == (1, 0, 0)
    saturday = {"date": "2031-06-14", "count": 1, "whole": 2}
    assert data["plant"]["last_worked"] == saturday
    assert of(data, first)["last_worked"] == saturday
    assert of(data, first)["items"][0]["last_worked"] == saturday
    # One date for every row: the second order made nothing that Saturday.
    assert of(data, second)["last_worked"] == {"date": "2031-06-14", "count": 0, "whole": 0}

    # The day after, yesterday was worked: the same day and the same numbers as `prev`.
    clock(monday + timedelta(days=1))
    plant = (await order_insight.trend(db, "day"))["plant"]
    assert plant["last_worked"] == {
        "date": "2031-06-16",
        "count": plant["prev"],
        "whole": plant["prev_whole"],
    }
    assert plant["prev"] == 1


@pytest.mark.db
@pytest.mark.asyncio
async def test_the_last_worked_day_is_looked_for_two_weeks_back_and_no_further(db, floor, clock):
    card = await floor.card()
    await floor.pack(card, ("tested_ok", NOW - timedelta(days=15)))
    assert (await order_insight.trend(db, "day"))["plant"]["last_worked"] is None

    await floor.pack(card, ("tested_ok", NOW - timedelta(days=14, minutes=1)))
    assert (await order_insight.trend(db, "day"))["plant"]["last_worked"] == {
        "date": "2031-06-04",
        "count": 1,
        "whole": 1,
    }


@pytest.mark.db
@pytest.mark.asyncio
async def test_a_pack_counts_once_and_at_its_orders_own_last_stage(db, floor, clock):
    card = await floor.card()
    yesterday = NOW - timedelta(days=1, hours=1)
    today = NOW - timedelta(hours=1)
    by_holder = await floor.order(
        card, scan_welding=False, scan_soldering=False, scan_testing=False
    )
    whole_line = await floor.order(card)
    # Assembly is the last tick: the weld of today adds nothing to yesterday's pack.
    await floor.pack(
        card, ("assembled", yesterday), ("welded", today), order=by_holder, stage="welded"
    )
    # The same scans on an order through «ВТК» are a pack still on its way.
    await floor.pack(
        card, ("assembled", yesterday), ("welded", today), order=whole_line, stage="welded"
    )
    # Tested yesterday, again today, packed after: one pack, yesterday's.
    await floor.pack(
        card,
        ("tested_ok", yesterday),
        ("tested_ok", today),
        ("packed", today + timedelta(minutes=5)),
        order=whole_line,
        stage="packed",
    )
    # Ready long before the window, scanned again inside it.
    await floor.pack(
        card, ("tested_ok", NOW - timedelta(days=40)), ("tested_ok", today), order=whole_line
    )
    # Ready this morning and spoiled since.
    for spoiled in ("defect", "scrapped", "discarded"):
        await floor.pack(card, ("tested_ok", today), order=whole_line, stage=spoiled)

    data = await order_insight.trend(db, "day")

    assert numbers(of(data, by_holder)) == (0, 1, 1)
    assert numbers(of(data, whole_line)) == (0, 1, 1)


@pytest.mark.db
@pytest.mark.asyncio
async def test_the_plant_counts_the_packs_of_closed_orders_and_of_none(db, floor, clock):
    card = await floor.card()
    placed = await floor.order(card)
    closed = await floor.order(card, status="shipped", shipped_at=NOW)
    today = NOW - timedelta(hours=1)
    for order in (placed, closed, None):
        await floor.pack(card, ("tested_ok", today), order=order)

    data = await order_insight.trend(db, "day")

    assert data["plant"]["now"] == 3
    assert numbers(of(data, placed)) == (1, 0, 0)
    assert closed.id not in [row["order_id"] for row in data["orders"]]


@pytest.mark.db
@pytest.mark.asyncio
async def test_both_reads_open_by_the_orders_right(
    client, auth_cookie, make_worker, partner, floor, clock
):
    card = await floor.card()
    worker = await make_worker("worker", full_name="Робітник Тренду")
    for url in (TREND, f"{BATTERY}/{card.id}"):
        assert (await client.get(url, headers=auth_cookie(worker))).status_code == 403
        assert (await client.get(url, headers=auth_cookie(partner))).status_code == 200
    unknown = await client.get(TREND, params={"period": "year"}, headers=auth_cookie(partner))
    assert unknown.status_code == 422


# ── «ЗВ-14» ──────────────────────────────────────────────────────────────────


@pytest.mark.db
@pytest.mark.asyncio
async def test_a_card_nothing_happened_to_says_why_in_every_block(
    client, auth_cookie, lead, floor, clock
):
    card = await floor.card(display_name="Запасна")

    answer = await client.get(f"{BATTERY}/{card.id}", headers=auth_cookie(lead))

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["card"]["article"] == card.name
    assert data["card"]["display_name"] == "Запасна"
    assert data["card"]["media"] == {"photo": None, "model3d": None, "model3d_thumb": None}
    empty = {name: block["why"] for name, block in data.items() if name not in ("at", "card")}
    assert empty == {
        "orders": "not_ordered",
        "tempo": "no_scans",
        "made": None,
        "scrap": "no_scrap",
        "stock": "no_bom",
        "people": "no_scans",
    }
    assert all(data[name]["data"] is None for name, why in empty.items() if why is not None)
    # Nothing made is a number, not a missing one.
    assert data["made"]["data"]["today"] == 0
    assert [day["count"] for day in data["made"]["data"]["days"]] == [0] * 7


@pytest.mark.db
@pytest.mark.asyncio
async def test_an_unknown_card_is_a_404(client, auth_cookie, lead):
    answer = await client.get(f"{BATTERY}/2000000000", headers=auth_cookie(lead))

    assert answer.status_code == 404
    assert answer.json()["detail"] == order_insight.BATTERY_NOT_FOUND


@pytest.mark.db
@pytest.mark.asyncio
async def test_the_orders_block_reads_the_order_pages_own_numbers(db, lead, floor, clock):
    card, other = await floor.card(), await floor.card()
    first = await floor.order(card, other, quantity=10, due_date=date(2031, 7, 1))
    second = await floor.order(card, quantity=4, scan_welding=False, scan_packing=True)
    await floor.order(card, status="shipped", shipped_at=NOW)
    await floor.order(other)
    at = NOW - timedelta(hours=1)
    for _ in range(3):
        await floor.pack(card, ("tested_ok", at), order=first)
    await floor.pack(card, ("welded", at), order=first, stage="welded")
    await floor.pack(card, ("packed", at), order=second, stage="packed")
    truck = ProductionOrderTruck(order_id=first.id, number=1, sent_at=NOW)
    db.add(truck)
    await db.flush()
    db.add(
        ProductionOrderShipment(
            order_id=first.id,
            truck_id=truck.id,
            item_id=first.items[0].id,
            quantity=2,
            shipped_at=NOW,
        )
    )
    await db.flush()

    block = (await order_insight.battery_page(db, card.id, lead))["orders"]

    assert block["why"] is None
    a, b = block["data"]["orders"]
    assert (a["order_id"], a["due_date"]) == (first.id, "2031-07-01")
    assert [(s["stage"], s["count"]) for s in a["stages"]] == [
        ("assembled", 4),
        ("welded", 4),
        ("soldered", 3),
        ("ready", 3),
    ]
    assert (a["ordered"], a["ready"], a["sent"], a["on_shelf"], a["left"]) == (10, 3, 2, 1, 7)
    assert (b["order_id"], b["ready"], b["left"]) == (second.id, 1, 3)
    assert [s["stage"] for s in b["stages"]] == ["assembled", "soldered", "ready", "packed"]
    assert block["data"]["totals"] == {
        "ordered": 14,
        "ready": 4,
        "sent": 2,
        "on_shelf": 2,
        "left": 10,
    }


@pytest.mark.db
@pytest.mark.asyncio
async def test_the_tempo_stands_beside_the_cards_norm_or_says_there_is_none(
    db, lead, partner, make_worker, floor, clock
):
    card = await floor.card(norm=1, norm_weld=120)
    hands = await make_worker("worker", full_name="Темп Зварника")
    table = Workplace(
        code=f"ins{uuid.uuid4().hex[:6]}", station_kind="welding", label_uk="Стіл тренду"
    )
    db.add(table)
    await db.flush()
    for n in range(4):
        await floor.pack(
            card,
            ("welded", NOW - timedelta(hours=2) + timedelta(minutes=4 * n)),
            stage="welded",
            by=hands.id,
            at_table=table.id,
        )
    await floor.pack(card, ("soldered", NOW - timedelta(hours=1)), stage="soldered", by=hands.id)

    block = (await order_insight.battery_page(db, card.id, lead))["tempo"]
    rows = {row["stage"]: row for row in block["data"]["stages"]}

    assert list(rows) == ["assembled", "welded", "soldered", "testing"]
    assert rows["welded"] == {
        "stage": "welded",
        "scans": 4,
        "per_hour": 15,
        "seconds": 240.0,
        "why": None,
        "norm": 120,
        "norm_why": None,
    }
    # One scan times nothing; the form's soldering 1 is a norm nobody set.
    assert (rows["soldered"]["per_hour"], rows["soldered"]["why"]) == (None, "few_scans")
    assert (rows["soldered"]["norm"], rows["soldered"]["norm_why"]) == (None, "no_norm")
    assert (rows["assembled"]["why"], rows["assembled"]["norm_why"]) == ("no_scans", "no_norm")

    # The partner reads the tempo; the norm is the plant's own.
    outside = (await order_insight.battery_page(db, card.id, partner))["tempo"]
    welded = next(row for row in outside["data"]["stages"] if row["stage"] == "welded")
    assert (welded["per_hour"], welded["norm"], welded["norm_why"]) == (15, None, "norm_hidden")


@pytest.mark.db
@pytest.mark.asyncio
async def test_what_was_made_today_yesterday_by_now_and_through_the_week(db, lead, floor, clock):
    card, other = await floor.card(), await floor.card()
    for at in (
        NOW - timedelta(hours=1),
        NOW - timedelta(days=1, hours=1),
        NOW - timedelta(days=1) + timedelta(hours=1),
        NOW - timedelta(days=6),
        NOW - timedelta(days=7),
    ):
        await floor.pack(card, ("tested_ok", at))
    await floor.pack(other, ("tested_ok", NOW - timedelta(hours=1)))

    made = (await order_insight.battery_page(db, card.id, lead))["made"]["data"]

    assert (made["today"], made["yesterday_same_time"]) == (1, 1)
    assert [(day["date"][-2:], day["count"]) for day in made["days"]] == [
        ("12", 1),
        ("13", 0),
        ("14", 0),
        ("15", 0),
        ("16", 0),
        ("17", 2),
        ("18", 1),
    ]


@pytest.mark.db
@pytest.mark.asyncio
async def test_the_scrap_of_thirty_days_by_its_causes(db, lead, floor, clock):
    card = await floor.card()
    at = NOW - timedelta(days=3)
    for reason in ("непровар", "непровар", "подряпина"):
        await floor.pack(card, ("tested_defect", at), stage="defect", reason=reason)
    for _ in range(7):
        await floor.pack(card, ("welded", at), stage="welded")
    await floor.pack(
        card, ("tested_defect", NOW - timedelta(days=30)), stage="defect", reason="давній"
    )

    scrap = (await order_insight.battery_page(db, card.id, lead))["scrap"]

    assert scrap["why"] is None
    data = scrap["data"]
    assert (data["days"], data["defects"], data["total"]) == (30, 3, 10)
    assert data["reasons"] == [
        {"reason": "непровар", "count": 2},
        {"reason": "подряпина", "count": 1},
    ]


@pytest.mark.db
@pytest.mark.asyncio
async def test_the_components_of_one_pack_against_the_shelf(
    db, client, auth_cookie, lead, floor, clock
):
    card = await floor.card()
    tape = Material(name=f"Стрічка {uuid.uuid4().hex[:6]}", unit="м", current_stock=Decimal("1.5"))
    db.add(tape)
    await db.flush()
    db.add(BatterySpec(battery_id=card.id, material_id=tape.id, quantity_per_unit=Decimal("0.25")))
    await db.flush()

    answer = await client.get(f"{BATTERY}/{card.id}", headers=auth_cookie(lead))

    stock = answer.json()["data"]["stock"]
    assert stock["why"] is None
    assert stock["data"]["status"] == "ok"
    (line,) = stock["data"]["lines"]
    # Plain numbers on the wire, never a Decimal's string (invariant 5).
    assert (line["name"], line["needed"], line["in_stock"]) == (tape.name, 0.25, 1.5)


@pytest.mark.db
@pytest.mark.asyncio
async def test_the_people_of_today_stand_in_the_plants_order_and_the_hidden_are_left_out(
    db, lead, partner, make_worker, floor, clock
):
    card = await floor.card()
    late = await make_worker("worker", full_name="Яценко Яна")
    early = await make_worker("worker", full_name="Андрієнко Анна")
    hidden = await make_worker("worker", full_name="Невидимий Ніхто", is_hidden=True)
    at = NOW - timedelta(hours=2)
    for who in (late, early, hidden):
        await floor.pack(card, ("welded", at), stage="welded", by=who.id)
    # The second scan of one pack at one stage is still one pack.
    await floor.pack(
        card,
        ("tested_defect", at),
        ("tested_ok", at + timedelta(minutes=5)),
        by=early.id,
    )
    await floor.pack(card, ("welded", at), stage="welded")  # nobody bound
    await floor.pack(card, ("welded", at - timedelta(days=1)), stage="welded", by=late.id)

    block = (await order_insight.battery_page(db, card.id, lead))["people"]

    assert [(row["full_name"], row["stages"]) for row in block["data"]] == [
        ("Андрієнко Анна", [{"stage": "welded", "packs": 1}, {"stage": "testing", "packs": 1}]),
        ("Яценко Яна", [{"stage": "welded", "packs": 1}]),
        (None, [{"stage": "welded", "packs": 1}]),
    ]
    outside = (await order_insight.battery_page(db, card.id, partner))["people"]
    assert outside == {"data": None, "why": "no_right"}
