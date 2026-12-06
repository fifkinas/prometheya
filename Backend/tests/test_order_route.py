"""«Етапи зі сканером» on each order («ЗВ-5», plan P-183, owner 06.12.2026).

Two customers want two routes -- one wants every pack through «ВТК», another
takes them after «Збірка» -- so the ticks moved from the plant's one row onto
each order. Pinned here, through the routes and the pure queue: a new order
takes the four work stages unless the form says otherwise; the form's ticks
are stored, read back and refused empty at the block (`where: route`); a
change of ticks is one correction line «етапи: було → стало» in the revision,
the journal and Telegram, and a correction without ticks keeps them; the
draft's date follows the form's ticks; and in a queue of orders with
different routes nobody waits at a stage his own order does not tick.
"""

import os
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, text

import services.telegram_service as tg
from core import eta
from core.route import FULL_ROUTE, Route
from core.timeutils import now_kyiv
from database.models import AdminActionLog, BatteryConfig, ProductionOrder
from services import order_reads
from services.order_reads import change_line
from services.order_route import order_route, route_values
from services.order_service import ROUTE_EMPTY

pytestmark = [pytest.mark.db]

ORDERS = "/api/v1/orders"
MONDAY = date(2026, 10, 5)

FOUR = {"assembly": True, "welding": True, "soldering": True, "testing": True, "packing": False}
ASSEMBLY_AND_VTK = {
    "assembly": True,
    "welding": False,
    "soldering": False,
    "testing": True,
    "packing": False,
}
NOTHING = dict.fromkeys(FOUR, False)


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
    """`orders_write` is 60 an address in ten minutes and Redis is not rolled back."""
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

    bundle = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return await make_worker(
        bundle,
        full_name="Партнер Маршруту",
        specialization="order_manager",
        tg_chat_id="4470001",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def director(make_worker):
    return await make_worker("super_admin", full_name="Директор Маршруту", tg_chat_id="4470003")


async def a_card(db) -> BatteryConfig:
    card = BatteryConfig(name=f"ZV5-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def place(client, auth_cookie, who, items, **fields):
    body = {"customer": "ТОВ «Два маршрути»", "items": items, **fields}
    return await client.post(ORDERS, json=body, headers=auth_cookie(who))


def no_welding_tempo() -> eta.Window:
    """A hundred packs a day at every stage but welding, which nobody has timed."""
    stages = [s for s in eta.STAGES if s != "welded"]
    return eta.Window(
        article_seconds={},
        stage_seconds={s: [60.0] * 30 for s in stages},
        scans={(s, -1): 300 for s in stages},
        days_worked=dict.fromkeys(stages, 3),
    )


# ── Placing ──────────────────────────────────────────────────────────────────


async def test_a_new_order_takes_the_four_work_stages_unless_the_form_says(
    db, client, auth_cookie, partner, sent
):
    card = await a_card(db)
    items = [{"battery_id": card.id, "quantity": 5}]

    older_tab = await place(client, auth_cookie, partner, items)
    assert older_tab.status_code == 200, older_tab.text
    assert older_tab.json()["data"]["route"] == FOUR

    short = await place(client, auth_cookie, partner, items, route=ASSEMBLY_AND_VTK)
    assert short.status_code == 200, short.text
    data = short.json()["data"]
    assert data["route"] == ASSEMBLY_AND_VTK
    assert data["ready_stage"] == "ready"
    assert data["route_words"] == "Збірка · ВТК"
    assert data["unscanned_words"] == "Зварювання · Паяння"
    stored = await db.get(ProductionOrder, data["id"])
    assert stored is not None
    assert order_route(stored) == Route.from_flags(ASSEMBLY_AND_VTK)

    rows = (await client.get(ORDERS, headers=auth_cookie(partner))).json()["data"]
    assert next(row for row in rows if row["id"] == data["id"])["route"] == ASSEMBLY_AND_VTK


async def test_no_tick_is_refused_at_the_block_on_the_form_and_the_check(
    db, client, auth_cookie, partner, sent
):
    card = await a_card(db)
    items = [{"battery_id": card.id, "quantity": 5}]
    before = await db.scalar(select(ProductionOrder.id).order_by(ProductionOrder.id.desc()))

    refused = await place(client, auth_cookie, partner, items, route=NOTHING)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ROUTE_EMPTY == "Позначте хоча б один етап зі сканером"
    assert refused.json()["where"] == {"field": "route"}
    after = await db.scalar(select(ProductionOrder.id).order_by(ProductionOrder.id.desc()))
    assert after == before

    checked = await client.post(
        f"{ORDERS}/check", json={"items": items, "route": NOTHING}, headers=auth_cookie(partner)
    )
    assert checked.status_code == 422
    assert checked.json()["where"] == {"field": "route"}


# ── Correcting ───────────────────────────────────────────────────────────────


async def test_new_ticks_are_one_correction_line_in_the_revision_journal_and_telegram(
    db, client, auth_cookie, partner, director, sent
):
    card = await a_card(db)
    items = [{"battery_id": card.id, "quantity": 5}]
    placed = (await place(client, auth_cookie, partner, items)).json()["data"]
    sent.clear()

    answer = await client.put(
        f"{ORDERS}/{placed['id']}",
        json={"customer": placed["customer"], "items": items, "route": ASSEMBLY_AND_VTK},
        headers=auth_cookie(partner),
    )

    assert answer.status_code == 200, answer.text
    order = answer.json()["data"]
    line = "етапи: Збірка · Зварювання · Паяння · ВТК → Збірка · ВТК"
    assert order["revisions"][0]["lines"] == [line]
    assert order["route"] == ASSEMBLY_AND_VTK
    journal = (
        await db.execute(
            select(AdminActionLog.description).where(
                AdminActionLog.admin_name == "Партнер Маршруту",
                AdminActionLog.description.like("Змінив замовлення%"),
            )
        )
    ).scalar_one()
    assert journal.endswith(f"(виправлення 1): {line}")
    assert len(sent) == 1 and line in sent[0][1]


async def test_a_correction_without_ticks_keeps_them_and_changes_nothing(
    db, client, auth_cookie, partner, sent
):
    card = await a_card(db)
    items = [{"battery_id": card.id, "quantity": 5}]
    placed = (await place(client, auth_cookie, partner, items, route=ASSEMBLY_AND_VTK)).json()[
        "data"
    ]

    same = await client.put(
        f"{ORDERS}/{placed['id']}",
        json={"customer": placed["customer"], "items": items},
        headers=auth_cookie(partner),
    )
    assert same.status_code == 422
    assert same.json()["detail"].startswith("Нічого не змінено")

    resent = await client.put(
        f"{ORDERS}/{placed['id']}",
        json={"customer": placed["customer"], "items": items, "route": ASSEMBLY_AND_VTK},
        headers=auth_cookie(partner),
    )
    assert resent.status_code == 422

    longer = await client.put(
        f"{ORDERS}/{placed['id']}",
        json={"customer": placed["customer"], "items": [{"battery_id": card.id, "quantity": 6}]},
        headers=auth_cookie(partner),
    )
    assert longer.status_code == 200, longer.text
    assert longer.json()["data"]["route"] == ASSEMBLY_AND_VTK


def test_the_route_line_words_both_routes_and_survives_a_malformed_one():
    assert change_line({"field": "route", "old": ["assembly"], "new": ["assembly", "packing"]}) == (
        "етапи: Збірка → Збірка · Пакування"
    )
    assert change_line({"field": "route", "old": None, "new": ["testing"]}) == "етапи: — → ВТК"


# ── The date and the queue ──────────────────────────────────────────────────


async def test_the_drafts_date_follows_the_forms_ticks(
    db, client, auth_cookie, partner, sent, monkeypatch
):
    async def window(db, today):
        return no_welding_tempo()

    monkeypatch.setattr(order_reads, "eta_window", window)
    card = await a_card(db)
    items = [{"battery_id": card.id, "quantity": 100}]

    def ask(route):
        body = {"items": items, **({"route": route} if route is not None else {})}
        return client.post(f"{ORDERS}/check", json=body, headers=auth_cookie(partner))

    whole = (await ask(FOUR)).json()["data"]["eta"]
    assert whole["state"] == "unknown" and whole["unknown_stage"] == "welded"
    older_tab = (await ask(None)).json()["data"]["eta"]
    assert older_tab == whole

    short = (await ask(ASSEMBLY_AND_VTK)).json()["data"]["eta"]
    assert short["state"] == "estimate"
    assert [s["stage"] for s in short["stages"]] == ["assembled", "testing"]


def test_in_a_queue_of_two_routes_nobody_waits_where_his_order_does_not_tick():
    window = eta.Window(
        article_seconds={},
        stage_seconds={s: [60.0] * 30 for s in eta.STAGES},
        scans={(s, -1): 300 for s in eta.STAGES},
        days_worked=dict.fromkeys(eta.STAGES, 3),
    )
    assembly_only = Route(assembly=True, welding=False, soldering=False, testing=False)
    queue = [
        eta.QueuedOrder(1, [eta.Row(1, 300, {})], route=assembly_only),
        eta.QueuedOrder(2, [eta.Row(1, 100, {})]),
    ]

    answers = eta.estimate_queue(window, queue, MONDAY)

    first = answers[1]
    assert [s["stage"] for s in first["stages"]] == ["assembled"]
    second = {s["stage"]: s for s in answers[2]["stages"]}
    # № 1 stands before № 2 at «Збірка» only: three days of work there, none
    # at the stages № 1 does not tick.
    assert second["assembled"]["ahead_seconds"] == 300 * 60
    assert second["welded"]["ahead_seconds"] == 0
    assert second["testing"]["ahead_seconds"] == 0
    assert answers[2]["bottleneck"] == "assembled"
    # The same two orders on one route: № 2 waits at every stage.
    same = eta.estimate_queue(window, [eta.QueuedOrder(1, [eta.Row(1, 300, {})]), queue[1]], MONDAY)
    assert {s["stage"]: s["ahead_seconds"] for s in same[2]["stages"]}["welded"] == 300 * 60


def test_the_route_columns_map_both_ways():
    short = Route.from_flags(ASSEMBLY_AND_VTK)
    values = route_values(short)
    assert values == {
        "scan_assembly": True,
        "scan_welding": False,
        "scan_soldering": False,
        "scan_testing": True,
        "scan_packing": False,
    }
    order = ProductionOrder(**values)
    assert order_route(order) == short
    # A row not flushed yet carries no ticks: it reads as the four work stages.
    assert order_route(ProductionOrder()) == FULL_ROUTE
