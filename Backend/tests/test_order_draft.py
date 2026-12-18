"""The order before the press («У-9b», P-167, 25.11.2026).

The owner made the add-order form and the mechanics of adding the first
priority (25.11.2026). Today's form learns the date the plant can make an
order by only AFTER placing it, and a lost answer over the internet turns the
second press into a second order and a second Telegram to everybody. What is pinned here, on the server's side:

- the draft's date and queue on `POST /orders/check` equal what the same order
  gets once it is placed -- the screen before the press and after it cannot
  disagree;
- the draft's place among the orders: by term, equal terms, no term; an order
  being corrected is moved, never doubled, and the shelf answer does not count
  it against itself;
- `late` names exactly the orders the draft pushes past their own term;
- `clean_due` (amendment A): set the term to it and ask again, and the draft is
  in time, nobody is late, and nothing more is offered;
- one press, one order (`client_token`); the customers the form suggests;
  `where` on every refusal about one field or one line.
"""

import os
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from stock_helpers import shelve

import services.telegram_service as tg
from core import eta
from core.serials import mint_serial
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatterySpec,
    BatteryUnit,
    Material,
    ProductionOrder,
)
from services import order_reads

# The pure cases need no database; the mark is the file's, as the routes' cases do.
pytestmark = [pytest.mark.db]

ORDERS = "/api/v1/orders"

# Monday 5 October 2026: the pure cases count working days from a known week.
MONDAY = date(2026, 10, 5)


def a_hundred_a_day() -> eta.Window:
    """Every stage times every article at a minute a pack, a hundred packs a working day.

    The intervals are the stages' own (no article reaches twenty), so a card
    made inside a test is timed like any other; the scans are of a card that is
    nobody's, so the output does not depend on which cards a test makes."""
    return eta.Window(
        article_seconds={},
        stage_seconds={s: [60.0] * 30 for s in eta.STAGES},
        scans={(s, -1): 300 for s in eta.STAGES},
        days_worked=dict.fromkeys(eta.STAGES, 3),
    )


def queued(order_id: int, packs: int, due: date | None, seq: int) -> eta.QueuedOrder:
    return eta.QueuedOrder(order_id, [eta.Row(1, packs, {})], due_date=due, seq=seq)


def draft(packs: int, due: date | None, seq: int = 99) -> eta.QueuedOrder:
    return queued(eta.DRAFT_ID, packs, due, seq)


def walk(queue: list[eta.QueuedOrder]) -> dict[int, dict]:
    return eta.estimate_queue(a_hundred_a_day(), queue, MONDAY)


# ── The place, the late ones, the clean term (pure) ──────────────────────────


def test_the_draft_stands_after_every_order_whose_term_is_not_later_than_its_own():
    d10, d12 = MONDAY + timedelta(days=10), MONDAY + timedelta(days=12)
    queue = [
        queued(1, 10, d10, 0),
        queued(2, 10, d12, 1),
        queued(3, 10, d12, 2),
        queued(4, 10, None, 3),
    ]

    assert eta.draft_place(queue, draft(10, d12)) == 3  # equal terms: it is the newest
    assert eta.draft_place(queue, draft(10, d10 + timedelta(days=1))) == 1
    assert eta.draft_place(queue, draft(10, d10 - timedelta(days=1))) == 0
    assert eta.draft_place(queue, draft(10, None)) == 4  # no term: after every order
    # An order being corrected keeps its own placement among equal terms: № 2
    # moved to the same term stands before № 3, which was placed after it.
    moved = queued(2, 50, d12, 1)
    assert [q.order_id for q in eta.with_draft(queue, moved)] == [1, 2, 3, 4]
    assert len(eta.with_draft(queue, moved)) == len(queue)  # moved, not doubled


def test_late_names_exactly_the_orders_pushed_past_their_term_not_the_already_late():
    tue, fri = MONDAY + timedelta(days=1), MONDAY + timedelta(days=4)
    # A: half a day, due Monday -- in time. X: three more days, due Tuesday --
    # late before any draft (Thursday). B: a day more, due Friday -- in time.
    queue = [queued(1, 50, MONDAY, 0), queued(2, 300, tue, 1), queued(3, 100, fri, 2)]
    before = walk(queue)
    assert before[1]["at"] == MONDAY.isoformat()
    assert before[2]["at"] == (MONDAY + timedelta(days=3)).isoformat()
    assert before[3]["at"] == fri.isoformat()

    for term in (MONDAY, tue):
        new = draft(100, term)
        after = walk(eta.with_draft(queue, new))
        # B slips to Saturday, past Friday: only B is named; X was late anyway.
        assert eta.pushed_late(queue, before, after) == [
            {"id": 3, "at": (MONDAY + timedelta(days=5)).isoformat(), "due_date": fri.isoformat()}
        ]


def test_the_clean_term_puts_the_draft_in_time_and_pushes_nobody():
    # Amendment A's property on a queue of three and a term that is too early.
    queue = [
        queued(1, 50, MONDAY, 0),
        queued(2, 100, MONDAY + timedelta(days=2), 1),
        queued(3, 100, MONDAY + timedelta(days=4), 2),
    ]
    early = draft(200, MONDAY)
    after = walk(eta.with_draft(queue, early))
    assert after[eta.DRAFT_ID]["at"] > MONDAY.isoformat()  # not in time
    assert eta.pushed_late(queue, walk(queue), after)  # and № 2 slips past its term

    clean = eta.earliest_clean_due(a_hundred_a_day(), queue, early, MONDAY)
    assert clean == MONDAY + timedelta(days=3)

    again = draft(200, clean)
    answer = walk(eta.with_draft(queue, again))
    assert answer[eta.DRAFT_ID]["at"] <= clean.isoformat()
    assert eta.pushed_late(queue, walk(queue), answer) == []
    # Nothing earlier is clean: the day before either is late or pushes № 2.
    sooner = draft(200, clean - timedelta(days=1))
    sooner_answer = walk(eta.with_draft(queue, sooner))
    assert sooner_answer[eta.DRAFT_ID]["at"] > sooner.due_date.isoformat() or eta.pushed_late(
        queue, walk(queue), sooner_answer
    )


def test_the_place_after_every_dated_order_always_answers():
    # Every order already late and heavy: no earlier place is clean, the last one is.
    queue = [queued(1, 1000, MONDAY, 0), queued(2, 1000, MONDAY + timedelta(days=1), 1)]
    clean = eta.earliest_clean_due(a_hundred_a_day(), queue, draft(10, MONDAY), MONDAY)
    assert clean is not None
    assert eta.draft_place(queue, draft(10, clean)) == 2


def test_an_untimed_stage_offers_no_term():
    window = eta.Window(
        stage_seconds={"assembled": [60.0] * 30}, scans={("assembled", -1): 300}, days_worked={}
    )
    assert eta.earliest_clean_due(window, [], draft(10, MONDAY), MONDAY) is None


# ── Through the route ────────────────────────────────────────────────────────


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
    """`orders_write` allows 60 an address in ten minutes, and Redis is not rolled back.

    This file places and refuses well over that (every refusal counts), so the
    budget is emptied around every test here, on both sides, as
    `test_order_shipments.py` does -- or the next order file's writes collect
    a 429 that belongs to nobody."""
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


@pytest.fixture
def tempo(monkeypatch):
    """The scan log's week replaced by a hundred packs a day at every stage."""

    async def window(db, today):
        return a_hundred_a_day()

    monkeypatch.setattr(order_reads, "eta_window", window)


@pytest_asyncio.fixture
async def bundle(db) -> str:
    from core.role_registry import refresh_roles

    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return code


async def a_partner(make_worker, bundle, chat: str, name: str):
    return await make_worker(
        bundle,
        full_name=name,
        specialization="order_manager",
        tg_chat_id=chat,
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def partner(make_worker, bundle):
    return await a_partner(make_worker, bundle, "4460001", "Партнер Тестовий")


@pytest_asyncio.fixture
async def other_partner(make_worker, bundle):
    return await a_partner(make_worker, bundle, "4460002", "Партнерка Друга")


@pytest_asyncio.fixture
async def director(make_worker):
    return await make_worker("super_admin", full_name="Директор Тестовий", tg_chat_id="4460003")


async def a_card(db, bom: list[tuple[Material, str]] = ()) -> BatteryConfig:
    card = BatteryConfig(name=f"U9B-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    for material, per_unit in bom:
        db.add(
            BatterySpec(
                battery_id=card.id, material_id=material.id, quantity_per_unit=Decimal(per_unit)
            )
        )
    await db.flush()
    return card


async def place(client, auth_cookie, who, items, **fields):
    body = {"customer": "Замовник А", "items": items, **fields}
    return await client.post(ORDERS, json=body, headers=auth_cookie(who))


async def check(client, auth_cookie, who, items, **fields):
    return await client.post(
        f"{ORDERS}/check", json={"items": items, **fields}, headers=auth_cookie(who)
    )


def in_days(n: int) -> str:
    return (today_kyiv() + timedelta(days=n)).isoformat()


async def listed_eta(client, auth_cookie, who, order_id: int) -> dict:
    rows = (await client.get(ORDERS, headers=auth_cookie(who))).json()["data"]
    return next(row["eta"] for row in rows if row["id"] == order_id)


async def test_the_draft_date_is_the_date_the_order_gets_once_placed(
    db, client, auth_cookie, partner, tempo, sent
):
    card = await a_card(db)
    for due in (in_days(3), in_days(3), None):
        ahead = await place(
            client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 120}], due_date=due
        )
        assert ahead.status_code == 200, ahead.text
    items = [{"battery_id": card.id, "quantity": 250}]

    before = await check(client, auth_cookie, partner, items, due_date=in_days(3))
    assert before.status_code == 200, before.text
    drafted = before.json()["data"]
    placed = await place(client, auth_cookie, partner, items, due_date=in_days(3))
    after = await listed_eta(client, auth_cookie, partner, placed.json()["data"]["id"])

    assert drafted["eta"]["state"] == "estimate"
    assert drafted["eta"]["at"] == after["at"]
    assert drafted["eta"]["days"] == after["days"]
    assert drafted["queue"]["ahead"] == after["ahead"]
    # The stock answer keeps its keys beside the two new ones.
    assert {"status", "lines", "missing", "short_words", "sentence"} <= drafted.keys()


async def test_the_clean_term_asked_again_is_in_time_with_nobody_late(
    db, client, auth_cookie, partner, tempo, sent
):
    card = await a_card(db)
    for due, packs in ((in_days(1), 50), (in_days(4), 100), (in_days(9), 100)):
        await place(
            client, auth_cookie, partner, [{"battery_id": card.id, "quantity": packs}], due_date=due
        )
    items = [{"battery_id": card.id, "quantity": 600}]

    early = (await check(client, auth_cookie, partner, items, due_date=in_days(0))).json()["data"]
    assert early["eta"]["at"] > in_days(0)
    clean = early["eta"]["clean_due"]

    again = (await check(client, auth_cookie, partner, items, due_date=clean)).json()["data"]
    assert "clean_due" not in again["eta"]
    assert again["eta"]["at"] <= clean
    assert again["queue"]["late"] == []
    # No term, no offer: the draft simply stands last.
    undated = (await check(client, auth_cookie, partner, items)).json()["data"]
    assert "clean_due" not in undated["eta"]


async def test_late_on_the_route_names_the_order_the_draft_pushes(
    db, client, auth_cookie, partner, tempo, sent
):
    card = await a_card(db)
    first = await place(
        client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 10}], due_date=in_days(6)
    )
    first_id = first.json()["data"]["id"]
    at = (await listed_eta(client, auth_cookie, partner, first_id))["at"]
    # A draft big enough to take a fortnight, due before № first: it stands first and
    # pushes it past its term, and the answer says by how much.
    answer = (
        await check(
            client,
            auth_cookie,
            partner,
            [{"battery_id": card.id, "quantity": 1500}],
            due_date=in_days(5),
        )
    ).json()["data"]
    late = {row["id"]: row for row in answer["queue"]["late"]}
    assert first_id in late
    assert late[first_id]["due_date"] == in_days(6)
    assert late[first_id]["at"] > at
    assert first_id not in answer["queue"]["ahead"]


async def test_a_corrected_order_is_moved_not_doubled_and_not_counted_against_itself(
    db, client, auth_cookie, partner, tempo, sent
):
    reel = Material(name=f"Стрічка-{uuid.uuid4().hex[:4]}", unit="шт", current_stock=Decimal(100))
    db.add(reel)
    await db.flush()
    await shelve(db, reel)
    card = await a_card(db, [(reel, "1")])
    placed = await place(
        client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 60}], due_date=in_days(4)
    )
    order_id = placed.json()["data"]["id"]

    items = [{"battery_id": card.id, "quantity": 80}]
    as_new = (await check(client, auth_cookie, partner, items)).json()["data"]
    as_edit = (await check(client, auth_cookie, partner, items, order_id=order_id)).json()["data"]
    # As a new order the 60 already reserved leave 40 of the 100: short. As
    # the correction of that order its own 60 are not counted twice: enough.
    assert as_new["status"] == "short"
    assert as_edit["status"] == "ok"
    assert order_id not in as_edit["queue"]["ahead"]
    assert order_id not in [row["id"] for row in as_edit["queue"]["late"]]

    # The same rows and term as stored: the moved order answers its own date.
    same = (
        await check(
            client,
            auth_cookie,
            partner,
            [{"battery_id": card.id, "quantity": 60}],
            due_date=in_days(4),
            order_id=order_id,
        )
    ).json()["data"]
    stored = await listed_eta(client, auth_cookie, partner, order_id)
    assert same["eta"]["at"] == stored["at"]
    assert same["queue"]["ahead"] == stored["ahead"]


# ── One press, one order ─────────────────────────────────────────────────────


async def journal_lines(db, order_id: int) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(AdminActionLog)
            .where(AdminActionLog.description.like(f"Розмістив замовлення № {order_id} %"))
        )
    )


async def test_the_same_token_and_placer_return_the_first_order_once(
    db, client, auth_cookie, partner, director, sent
):
    card = await a_card(db)
    token = str(uuid.uuid4())
    items = [{"battery_id": card.id, "quantity": 300}]

    first = await place(client, auth_cookie, partner, items, client_token=token)
    second = await place(client, auth_cookie, partner, items, client_token=token)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["data"]["id"] == first.json()["data"]["id"]
    assert second.json()["data"]["items"] == first.json()["data"]["items"]
    order_id = first.json()["data"]["id"]
    assert await journal_lines(db, order_id) == 1
    assert len([t for _, t in sent if "Нове замовлення" in t and f"№ {order_id}" in t]) == 1
    held = await db.scalar(
        select(func.count())
        .select_from(ProductionOrder)
        .where(ProductionOrder.client_token == token)
    )
    assert held == 1


async def test_a_token_another_placer_holds_is_refused(
    db, client, auth_cookie, partner, other_partner, sent
):
    card = await a_card(db)
    token = str(uuid.uuid4())
    items = [{"battery_id": card.id, "quantity": 5}]
    await place(client, auth_cookie, partner, items, client_token=token)

    answer = await place(client, auth_cookie, other_partner, items, client_token=token)

    assert answer.status_code == 409
    assert answer.json()["detail"] == "Це замовлення вже розміщено - оновіть список"


async def test_without_a_token_two_presses_are_two_orders_as_before(
    db, client, auth_cookie, partner, sent
):
    card = await a_card(db)
    items = [{"battery_id": card.id, "quantity": 5}]
    first = await place(client, auth_cookie, partner, items)
    second = await place(client, auth_cookie, partner, items)
    assert first.status_code == second.status_code == 200
    assert first.json()["data"]["id"] != second.json()["data"]["id"]


async def test_the_token_column_and_its_key_are_in_the_schema(db):
    # The migration b4e8a2d6c915 (up, down, up rehearsed in the build): the
    # column the placement inserts against and the key it conflicts on.
    column = (
        await db.execute(
            text(
                "SELECT data_type, character_maximum_length, is_nullable "
                "FROM information_schema.columns "
                "WHERE table_name = 'production_orders' AND column_name = 'client_token'"
            )
        )
    ).one()
    assert tuple(column) == ("character varying", 36, "YES")
    kind = await db.scalar(
        text(
            "SELECT contype FROM pg_constraint WHERE conname = 'uq_production_orders_client_token'"
        )
    )
    assert kind == "u"


# ── The customers the form suggests ──────────────────────────────────────────


async def test_the_customers_are_newest_first_at_most_twenty_without_the_cancelled(
    db, client, auth_cookie, partner
):
    start = now_kyiv() + timedelta(days=30)  # newer than anything else in the database
    tag = uuid.uuid4().hex[:4]
    for i in range(22):
        db.add(
            ProductionOrder(
                customer=f"Замовник {tag}-{i:02d}",
                status="placed",
                placed_at=start + timedelta(minutes=i),
            )
        )
    # The same customer twice counts once, by the newer order.
    db.add(
        ProductionOrder(
            customer=f"Замовник {tag}-00", status="placed", placed_at=start + timedelta(hours=2)
        )
    )
    db.add(
        ProductionOrder(
            customer=f"Скасований {tag}",
            status="cancelled",
            placed_at=start + timedelta(hours=3),
            cancelled_at=start + timedelta(hours=3),
        )
    )
    await db.flush()

    answer = await client.get(f"{ORDERS}/customers", headers=auth_cookie(partner))

    assert answer.status_code == 200, answer.text
    names = answer.json()["data"]
    assert len(names) == 20
    assert names[0] == f"Замовник {tag}-00"
    assert names[1:4] == [f"Замовник {tag}-{i:02d}" for i in (21, 20, 19)]
    assert len(set(names)) == len(names)
    assert f"Скасований {tag}" not in names


async def test_the_customers_need_the_orders_right(client, auth_cookie, make_worker):
    worker = await make_worker("worker")
    answer = await client.get(f"{ORDERS}/customers", headers=auth_cookie(worker))
    assert answer.status_code == 403


# ── A refusal stands at its field ────────────────────────────────────────────


async def test_every_refusal_about_a_field_or_a_line_says_where(
    db, client, auth_cookie, partner, sent
):
    card = await a_card(db)
    one = [{"battery_id": card.id, "quantity": 5}]
    cases = [
        (
            {"customer": "", "items": one},
            "Вкажіть замовника - від кого це замовлення",
            {"field": "customer"},
        ),
        (
            {"customer": "А" * 121, "items": one},
            "Замовник - до 120 символів",
            {"field": "customer"},
        ),
        (
            {"external_number": "7" * 41, "items": one},
            "Номер замовника - до 40 символів",
            {"field": "external_number"},
        ),
        ({"note": "п" * 1001, "items": one}, "Примітка - до 1000 символів", {"field": "note"}),
        (
            {"due_date": in_days(-1), "items": one},
            "Термін не може бути в минулому",
            {"field": "due_date"},
        ),
        ({"items": []}, "Додайте хоча б один виріб", {"field": "items"}),
        ({"items": one * 51}, "У замовленні до 50 позицій", {"field": "items"}),
        (
            {"items": one * 2},
            "Цей виріб уже є в замовленні - змініть кількість у його рядку",
            {"field": "items", "battery_id": card.id},
        ),
        (
            {"items": [{"battery_id": card.id, "quantity": 0}]},
            "Кількість у позиції - від 1 до 100 000",
            {"field": "items", "battery_id": card.id},
        ),
        (
            {"items": [*one, {"battery_id": 987654321, "quantity": 1}]},
            "Виріб не знайдено - оновіть сторінку і оберіть його ще раз",
            {"field": "items", "battery_id": 987654321},
        ),
    ]
    for body, sentence, place_of in cases:
        answer = await client.post(
            ORDERS, json={"customer": "Замовник А", **body}, headers=auth_cookie(partner)
        )
        assert answer.status_code in (404, 422), (body, answer.text)
        assert answer.json()["detail"] == sentence
        assert answer.json()["where"] == place_of, sentence

    # The check refuses the same lines in the same place.
    refused = await check(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 0}])
    assert refused.json()["where"] == {"field": "items", "battery_id": card.id}
    # A refusal about the whole order names no field.
    nothing = await client.put(
        f"{ORDERS}/{(await place(client, auth_cookie, partner, one)).json()['data']['id']}",
        json={"customer": "Замовник А", "items": one},
        headers=auth_cookie(partner),
    )
    assert nothing.status_code == 422
    assert "where" not in nothing.json()


async def test_a_correction_below_what_is_made_says_which_line(
    db, client, auth_cookie, partner, sent
):
    card = await a_card(db)
    placed = await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 10}])
    order_id = placed.json()["data"]["id"]
    for _ in range(4):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        db.add(
            BatteryUnit(
                serial=mint_serial(n),
                battery_id=card.id,
                current_stage="assembled",
                order_id=order_id,
            )
        )
    await db.flush()

    for items in (
        [{"battery_id": card.id, "quantity": 3}],
        [{"battery_id": (await a_card(db)).id, "quantity": 3}],
    ):
        answer = await client.put(
            f"{ORDERS}/{order_id}",
            json={"customer": "Замовник А", "items": items},
            headers=auth_cookie(partner),
        )
        assert answer.status_code == 409, answer.text
        assert answer.json()["where"] == {"field": "items", "battery_id": card.id}
