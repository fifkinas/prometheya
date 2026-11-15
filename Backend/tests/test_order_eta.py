"""The bar and the date beside an order («У-3», «У-3a», 02.10.2026).

The owner: «сколько варится, паяется конкретная батарея, и всё время обновляться».
Pinned here: the bar weighs each stage a quarter and leaves the
spoiled packs out; the date uses each article's own median, falls back to the
stage's under twenty intervals, counts the orders ahead in the queue, skips
Sundays, says «unknown» for a stage nobody has timed, and with one article and
one order is the remaining packs ÷ packs a day. Then the same through the
order page, the export, and «Хто робив» -- which the partner does not see.
"""

import io
import uuid
from datetime import date, timedelta

import openpyxl
import pytest
import pytest_asyncio
from sqlalchemy import text

from core import eta
from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv, today_kyiv
from database.models import BatteryConfig, BatteryUnit, ProductionOrder, StageEvent

ORDERS = "/api/v1/orders"


def window(article: dict, stage: dict, scans: dict, days: dict) -> eta.Window:
    return eta.Window(article_seconds=article, stage_seconds=stage, scans=scans, days_worked=days)


def row(battery_id: int, quantity: int, **counts: int) -> eta.Row:
    return eta.Row(battery_id=battery_id, quantity=quantity, counts=counts)


def every_stage(seconds: float, battery_id: int = 1, n: int = 30, scans: int = 300, days: int = 3):
    """A window where every stage times `battery_id` at `seconds` a pack."""
    return window(
        {(s, battery_id): [seconds] * n for s in eta.STAGES},
        {s: [seconds] * n for s in eta.STAGES},
        {(s, battery_id): scans for s in eta.STAGES},
        dict.fromkeys(eta.STAGES, days),
    )


# ── The bar ──────────────────────────────────────────────────────────────────


def test_the_bar_weighs_each_stage_a_quarter():
    # The plan's own case: 1 500 ordered, 400 welded reads 13,3 %, not 0.
    assert eta.weighted_percent([(1500, {"welded": 400})]) == 13.3
    assert (
        eta.weighted_percent([(4, {"assembled": 1, "welded": 1, "soldered": 1, "ready": 1})])
        == 62.5
    )


def test_spoiled_packs_count_nowhere_and_spares_do_not_pass_a_hundred():
    assert eta.weighted_percent([(10, {"defect": 3, "scrapped": 2, "discarded": 5})]) == 0.0
    assert eta.weighted_percent([(10, {"ready": 12})]) == 100.0


def test_passed_is_cumulative_a_ready_pack_was_welded_too():
    assert eta.passed({"ready": 2, "welded": 3, "defect": 1}) == {
        "assembled": 5,
        "welded": 5,
        "soldered": 2,
        "testing": 2,
        "packed": 0,
    }
    # «ЗВ-3»: a packed pack is past every stage, «ВТК» included.
    assert eta.passed({"packed": 3})["testing"] == 3


# ── The date ─────────────────────────────────────────────────────────────────


def test_one_article_and_one_order_is_remaining_over_packs_a_day():
    # 300 scans over 3 days = 100 a day at every stage; 250 packs left → 2,5 days.
    answer = eta.estimate_queue(
        every_stage(60.0), [eta.QueuedOrder(1, [row(1, 250)])], date(2026, 10, 5)
    )[1]
    assert answer["state"] == "estimate"
    assert answer["days"] == 2.5
    assert answer["hours"] == 20.0
    assert {s["packs_a_day"] for s in answer["stages"]} == {100.0}


def test_two_articles_are_timed_by_their_own_medians():
    w = window(
        {("welded", 1): [60.0] * 20, ("welded", 2): [600.0] * 20},
        {"welded": [60.0] * 20 + [600.0] * 20},
        {("welded", 1): 100, ("welded", 2): 10},
        {"welded": 1},
    )
    # out = 100×60 + 10×600 = 12 000 s a day; work = 50×60 + 10×600 = 9 000 s.
    rows = [row(1, 50, soldered=0), row(2, 10)]
    work, left, unknown = eta.order_work(w, rows)
    assert work["welded"] == 9000.0
    assert left["welded"] == 60
    assert eta.stage_output(w, "welded") == 12000.0
    # The other stages have no interval at all: the first one the order needs is named.
    assert unknown == "assembled"


def test_under_twenty_intervals_the_stage_median_stands_in_and_says_so():
    w = window({("welded", 1): [30.0] * 5}, {"welded": [30.0] * 5 + [90.0] * 20}, {}, {})
    t = eta.standard_time(w, "welded", 1)
    assert t == eta.StandardTime(90.0, measured=False)
    assert eta.standard_time(w, "soldered", 1) is None


def test_the_second_order_waits_for_the_first():
    queue = [
        eta.QueuedOrder(1, [row(1, 100)]),
        eta.QueuedOrder(2, [row(1, 100)]),
    ]
    answers = eta.estimate_queue(every_stage(60.0), queue, date(2026, 10, 5))
    assert answers[1]["days"] == 1.0
    assert answers[2]["days"] == 2.0
    assert answers[2]["ahead"] == [1]
    assert answers[1]["ahead"] == []


def test_a_stage_nobody_has_timed_gives_no_date_and_names_the_stage():
    w = every_stage(60.0)
    del w.days_worked["soldered"]
    answer = eta.estimate_queue(w, [eta.QueuedOrder(1, [row(1, 10)])], date(2026, 10, 5))[1]
    assert answer["state"] == "unknown"
    assert answer["unknown_stage"] == "soldered"


def test_an_order_past_vtk_is_done_and_holds_nobody_up():
    queue = [
        eta.QueuedOrder(1, [row(1, 5, ready=5)]),
        eta.QueuedOrder(2, [row(1, 100)]),
    ]
    answers = eta.estimate_queue(every_stage(60.0), queue, date(2026, 10, 5))
    assert answers[1]["state"] == "done"
    assert answers[2]["ahead"] == []
    assert answers[2]["days"] == 1.0


def test_the_bottleneck_is_the_slowest_stage():
    w = every_stage(60.0)
    w.article_seconds[("soldered", 1)] = [240.0] * 30
    w.stage_seconds["soldered"] = [240.0] * 30
    # Soldering's output rises with its time too, so slow it by fewer days worked.
    w.days_worked["soldered"] = 12
    answer = eta.estimate_queue(w, [eta.QueuedOrder(1, [row(1, 100)])], date(2026, 10, 5))[1]
    assert answer["bottleneck"] == "soldered"


def test_sundays_are_not_working_days():
    saturday = date(2026, 10, 3)
    assert saturday.weekday() == 5
    assert eta.working_day_after(saturday, 0.3) == saturday
    assert eta.working_day_after(saturday, 1.5) == date(2026, 10, 5)
    assert eta.working_day_after(date(2026, 10, 4), 0.5) == date(2026, 10, 5)
    days = eta.window_days(date(2026, 10, 5))
    assert len(days) == eta.ETA_WINDOW_DAYS
    assert date(2026, 10, 4) not in days


def test_the_window_survives_the_cache_round_trip():
    w = every_stage(60.0)
    assert eta.Window.from_json(w.to_json()) == w


# ── Through the order page ───────────────────────────────────────────────────


@pytest_asyncio.fixture
async def partner(db, make_worker):
    from core.role_registry import refresh_roles

    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return await make_worker(code, specialization="order_manager", tg_chat_id="4410001")


async def a_card(db) -> BatteryConfig:
    card = BatteryConfig(name=f"ETA-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def a_unit(db, card, order_id=None, stage="printed") -> BatteryUnit:
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(n), battery_id=card.id, current_stage=stage, order_id=order_id
    )
    db.add(unit)
    await db.flush()
    return unit


UNIT_STAGE_AFTER = {
    "assembled": "assembled",
    "welded": "welded",
    "soldered": "soldered",
    "tested_ok": "ready",
}


async def scan_run(db, card, person, stage: str, packs: int, minutes: int, order_id=None):
    """`packs` scans at `stage` by `person`, `minutes` apart, ending at today's noon."""
    noon = start_of_day_kyiv(today_kyiv()) + timedelta(hours=12)
    for i in range(packs):
        unit = await a_unit(db, card, order_id, UNIT_STAGE_AFTER[stage])
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage=stage,
                pass_no=1,
                worker_id=person.id,
                scanned_at=noon - timedelta(minutes=minutes * (packs - i)),
                source="station",
            )
        )
    await db.flush()


async def an_order(db, card, quantity: int, **fields) -> ProductionOrder:
    order = ProductionOrder(customer="ТОВ «Дніпро-Енерго»", status="placed", **fields)
    db.add(order)
    await db.flush()
    order.order_number = f"ORD-{order.id:05d}"
    from database.models import ProductionOrderItem

    db.add(
        ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=quantity, position=0)
    )
    await db.flush()
    return order


@pytest.mark.asyncio
@pytest.mark.db
async def test_the_page_says_unknown_until_the_stages_are_scanned_then_a_date(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="4410002")
    card = await a_card(db)
    order = await an_order(db, card, 40)
    for _ in range(4):
        await a_unit(db, card, order.id, "welded")

    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["percent"] == 5.0  # 4 × 0,5 of 40
    assert page["passed"]["welded"] == 4
    assert page["eta"]["state"] == "unknown"

    # One person a stage: a run is one family at one table, so one person
    # scanning four stages in the same minutes would time nothing.
    for stage in ("assembled", "welded", "soldered", "tested_ok"):
        await scan_run(db, card, await make_worker("worker"), stage, packs=6, minutes=3)
    page = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert page["eta"]["state"] == "estimate"
    assert page["eta"]["at"] >= today_kyiv().isoformat()
    # Packing unticked («ЗВ-3»): the date walks the four work stages.
    assert {s["stage"] for s in page["eta"]["stages"]} == set(eta.WORK_STAGES)


@pytest.mark.asyncio
@pytest.mark.db
async def test_who_made_it_is_the_plants_to_read_not_the_partners(
    db, client, auth_cookie, make_worker, partner
):
    director = await make_worker("super_admin", tg_chat_id="4410003")
    card = await a_card(db)
    order = await an_order(db, card, 10)
    welder = await make_worker("worker", full_name="Зварник Замовлення")
    await scan_run(db, card, welder, "welded", packs=3, minutes=2, order_id=order.id)

    plant = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(director))).json()["data"]
    assert [p["full_name"] for p in plant["people"]] == ["Зварник Замовлення"]
    assert plant["people"][0]["stages"][0]["packs"] == 3
    assert plant["people"][0]["stages"][0]["norm_days"] is None

    theirs = (await client.get(f"{ORDERS}/{order.id}", headers=auth_cookie(partner))).json()["data"]
    assert theirs["people"] is None
    assert theirs["passed"]["welded"] == 3


@pytest.mark.asyncio
@pytest.mark.db
async def test_the_export_keeps_a_formula_a_string(db, client, auth_cookie, make_worker):
    director = await make_worker("super_admin", tg_chat_id="4410004")
    card = await a_card(db)
    await an_order(db, card, 7, external_number='=HYPERLINK("http://x","y")')

    answer = await client.get(f"{ORDERS}/export.xlsx", headers=auth_cookie(director))
    assert answer.status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(answer.content))
    assert book.sheetnames == ["Замовлення"]
    sheet = book["Замовлення"]
    cells = [c for c in sheet[2] if c.value == '=HYPERLINK("http://x","y")']
    assert cells and cells[0].data_type == "s"
