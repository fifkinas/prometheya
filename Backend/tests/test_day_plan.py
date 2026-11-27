"""
The day plan («И-6d», 16.10.2026): a table card on the personnel board names
who may sit at the table today, and every door that seats obeys it.

What is pinned here: the rule comes from the day's own document, else from
«Типовий план», else there is none; a named person and a post rule refuse with
their sentences on all three doors (the phone's `/bind`, the badge, the PIN);
the foreman's seat from the panel passes; one's own re-scan stays idempotent; a
reserved table somebody holds refuses everybody else with the repair and never
answers `occupied` (no «Пересісти сюди» -- the owner's word of 11.10.2026,
badges deferred), while an open table keeps the self-displace; the day turns at
00:00 Kyiv; the station and the phone read the plan block; the cabinet's list
refuses what the bind refuses; a save drops the seat cache and signals only
the tables whose rule changed, and only for the document the floor runs on
today; the table cards' validation; `?day`, `/days`, `/tables` and their door.
"""

import json
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

import services.production_service as production
from core import badges
from core.errors import ConflictError
from core.redis_client import redis_client
from core.schemas import post_label
from core.security import create_kiosk_token, hash_secret
from core.timeutils import now_kyiv, today_kyiv
from database.models import CanvasDocument, WorkerBadge, Workplace
from database.models import WorkplaceBinding as Binding
from services import canvas_service, day_plan
from services.ws_manager import manager

pytestmark = pytest.mark.db

BOARD = "/api/v1/personnel/board"
BIND = "/api/v1/production/bind"
STATION_BADGE = "/api/v1/auth/station-badge"
STATION_LOGIN = "/api/v1/auth/station-login"
KIOSK_PASSWORD = "план-тест"
BADGE = "5550193847261038475610293"
PIN = "604913"


@pytest.fixture
def signals(monkeypatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def record(topic: str, reason: str) -> None:
        sent.append((topic, reason))

    monkeypatch.setattr(manager, "notify_topic", record)
    return sent


@pytest.fixture(autouse=True)
def quiet(signals):
    return signals


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest_asyncio.fixture(autouse=True)
async def a_clean_cache_and_budgets():
    """The seat cache and the door buckets live in Redis, which no rollback reaches."""
    for prefix in ("day_plan:*", "canvas_journal:*", "rl:station_*", "rl:production_bind*"):
        async for key in redis_client.scan_iter(prefix):
            await redis_client.delete(key)
    yield
    async for key in redis_client.scan_iter("day_plan:*"):
        await redis_client.delete(key)


async def make_table(db, *, active: bool = True, allowed=None) -> Workplace:
    workplace = Workplace(
        code=f"d_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=active,
        allowed_posts=allowed,
    )
    db.add(workplace)
    await db.flush()
    return workplace


def card(
    workplace: Workplace,
    *,
    people=(),
    posts=(),
    note=None,
    item_id: str | None = None,
    x: int = 0,
    y: int = 0,
) -> dict:
    return {
        "id": item_id or f"wp-{workplace.id}",
        "kind": "workplace",
        "x": x,
        "y": y,
        "w": 200,
        "h": 200,
        "z": 1,
        "payload": {
            "workplace_id": workplace.id,
            "people": [p.id for p in people],
            "posts": list(posts),
            "note": note,
        },
    }


async def write_plan(db, key: str, items: list[dict]) -> None:
    """A document as a save leaves it, without the route (the route is tested below)."""
    row = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == key))
    ).scalar_one_or_none()
    if row is None:
        db.add(CanvasDocument(doc_key=key, items=items, version=1, updated_at=now_kyiv()))
    else:
        row.items = items
        row.version += 1
    await db.flush()
    await day_plan.drop_cache()


def today_key() -> str:
    return day_plan.day_key(today_kyiv())


async def open_binding(db, table: Workplace) -> Binding | None:
    return (
        await db.execute(
            select(Binding).where(Binding.workplace_id == table.id, Binding.released_at.is_(None))
        )
    ).scalar_one_or_none()


def station() -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


# --------------------------------------------------------------------------
# Where the rule comes from
# --------------------------------------------------------------------------


async def test_no_plan_at_all_leaves_every_table_open(db, make_worker):
    worker = await make_worker("worker", specialization="welder")
    table = await make_table(db)

    assert await day_plan.rule_for(db, table.id, today_kyiv()) is None
    assert (await production.bind_worker(db, worker, table.code))["result"] == "bound"


async def test_the_default_plan_rules_a_day_without_its_own(db, make_worker):
    named = await make_worker("worker", full_name="Іваненко Іван", specialization="welder")
    stranger = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, stranger, table.code)

    assert refused.value.detail == (
        f"Стіл «{table.label_uk}» сьогодні закріплено за Іваненко Іван — "
        "зверніться до керівника зміни"
    )
    assert refused.value.code == "table_reserved"
    assert await open_binding(db, table) is None
    assert (await production.bind_worker(db, named, table.code))["result"] == "bound"


async def test_the_day_s_own_plan_wins_over_the_default(db, make_worker):
    first = await make_worker("worker", specialization="welder")
    second = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[first])])
    await write_plan(db, today_key(), [card(table, people=[second])])

    with pytest.raises(ConflictError):
        await production.bind_worker(db, first, table.code)
    assert (await production.bind_worker(db, second, table.code))["result"] == "bound"


async def test_a_day_plan_without_the_table_s_card_leaves_it_open(db, make_worker):
    named = await make_worker("worker", specialization="welder")
    anybody = await make_worker("worker", specialization="solderer")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])
    await write_plan(db, today_key(), [])

    assert (await production.bind_worker(db, anybody, table.code))["result"] == "bound"


async def test_two_named_people_are_joined_in_the_sentence(db, make_worker):
    one = await make_worker("worker", full_name="Бойко Олег")
    two = await make_worker("worker", full_name="Мельник Ганна")
    three = await make_worker("worker", full_name="Савчук Петро")
    other = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[one, two, three])])

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, other, table.code)

    assert "закріплено за Бойко Олег, Мельник Ганна і Савчук Петро —" in refused.value.detail


async def test_a_post_rule_refuses_another_post_with_the_labels(db, make_worker):
    solderer = await make_worker("worker", specialization="solderer")
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, posts=["welder", "senior_welder"])])

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, solderer, table.code)

    assert refused.value.detail == (
        f"Стіл «{table.label_uk}» сьогодні лише для: Зварник, Старший зварник — "
        "зверніться до керівника зміни"
    )
    assert (await production.bind_worker(db, welder, table.code))["result"] == "bound"


async def test_o4_s_standing_rule_still_applies_first(db, make_worker):
    """The floor's permanent rule; the plan only narrows it."""
    solderer = await make_worker("worker", specialization="solderer")
    table = await make_table(db, allowed=["welder"])
    await write_plan(db, "personnel", [card(table, people=[solderer])])

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, solderer, table.code)

    assert "Бригадир може відкрити стіл" in refused.value.detail


async def test_the_day_turns_at_midnight_kyiv(db, make_worker, monkeypatch):
    today_person = await make_worker("worker")
    tomorrow_person = await make_worker("worker")
    table = await make_table(db)
    tomorrow = today_kyiv() + timedelta(days=1)
    await write_plan(db, today_key(), [card(table, people=[today_person])])
    await write_plan(db, day_plan.day_key(tomorrow), [card(table, people=[tomorrow_person])])

    monkeypatch.setattr(production, "today_kyiv", lambda: tomorrow)

    with pytest.raises(ConflictError):
        await production.bind_worker(db, today_person, table.code)
    assert (await production.bind_worker(db, tomorrow_person, table.code))["result"] == "bound"


# --------------------------------------------------------------------------
# Who passes, and the occupied reserved table
# --------------------------------------------------------------------------


async def test_the_foreman_s_seat_passes_the_plan(db, make_worker):
    lead = await make_worker("sub_admin")
    named = await make_worker("worker")
    stranger = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])

    result = await production.seat_worker(db, lead, table.code, stranger.id)

    assert result["result"] == "bound"
    assert (await open_binding(db, table)).bound_by_id == lead.id


async def test_the_foreman_displaces_at_a_reserved_table(db, make_worker):
    lead = await make_worker("sub_admin")
    named = await make_worker("worker")
    other = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named, other])])
    await production.bind_worker(db, named, table.code)

    result = await production.seat_worker(
        db, lead, table.code, other.id, displace=True, expected_occupant_id=named.id
    )

    assert result["result"] == "bound"
    assert (await open_binding(db, table)).worker_id == other.id


async def test_the_occupant_s_own_rescan_stays_idempotent(db, make_worker):
    named = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])
    await production.bind_worker(db, named, table.code)

    again = await production.bind_worker(db, named, table.code)

    assert again["result"] == "bound"


async def test_a_reserved_table_somebody_holds_refuses_and_offers_no_displace(db, make_worker):
    first = await make_worker("worker", full_name="Бойко Олег")
    second = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[first, second])])
    await production.bind_worker(db, first, table.code)
    since = (await open_binding(db, table)).bound_at

    for displace in (False, True):
        with pytest.raises(ConflictError) as refused:
            await production.bind_worker(
                db, second, table.code, displace, first.id if displace else None
            )
        assert refused.value.code == "table_reserved_occupied"
        assert refused.value.detail == (
            f"За столом «{table.label_uk}» зараз працює Бойко Олег "
            f"(з {since.astimezone(now_kyiv().tzinfo).strftime('%H:%M')}). "
            "Пересадити може керівник зміни — з панелі або з плану на день"
        )
    assert (await open_binding(db, table)).worker_id == first.id


async def test_a_post_reserved_table_somebody_holds_refuses_the_same_post(db, make_worker):
    first = await make_worker("worker", specialization="welder")
    second = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, posts=["welder"])])
    await production.bind_worker(db, first, table.code)

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, second, table.code)

    assert refused.value.code == "table_reserved_occupied"


async def test_an_open_table_keeps_the_self_displace(db, make_worker):
    first = await make_worker("worker")
    second = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, note="Новий паяльник")])
    await production.bind_worker(db, first, table.code)

    asked = await production.bind_worker(db, second, table.code)
    taken = await production.bind_worker(db, second, table.code, True, first.id)

    assert asked["result"] == "occupied"
    assert taken["result"] == "bound"


# --------------------------------------------------------------------------
# The three doors
# --------------------------------------------------------------------------


async def test_the_phone_s_bind_is_refused_by_the_plan(client, db, make_worker, device_cookie):
    named = await make_worker("worker")
    stranger = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])

    resp = await client.post(
        BIND, json={"workplace_code": table.code}, headers=await device_cookie(stranger)
    )

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"].startswith(f"Стіл «{table.label_uk}» сьогодні закріплено за")
    assert resp.json()["code"] == "table_reserved"


async def test_the_badge_is_refused_by_the_plan(client, db, make_worker):
    named = await make_worker("worker")
    stranger = await make_worker("worker")
    db.add(
        WorkerBadge(
            worker_id=stranger.id, token_hash=badges.badge_hash(BADGE), issued_at=now_kyiv()
        )
    )
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])

    resp = await client.post(
        STATION_BADGE, json={"code": BADGE, "workplace_code": table.code}, headers=station()
    )

    assert resp.status_code == 409, resp.text
    assert "сьогодні закріплено за" in resp.json()["detail"]
    assert await open_binding(db, table) is None


async def test_the_pin_at_a_reserved_occupied_table_is_refused(client, db, make_worker):
    first = await make_worker("worker", specialization="welder")
    second = await make_worker("worker", specialization="welder")
    second.station_pin_hash = hash_secret(PIN)
    second.station_pin_set_at = now_kyiv()
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, posts=["welder"])])
    await production.bind_worker(db, first, table.code)

    resp = await client.post(
        STATION_LOGIN,
        json={
            "payroll_number": second.unique_code,
            "pin": PIN,
            "workplace_code": table.code,
            "displace": True,
            "expected_occupant_id": first.id,
        },
        headers=station(),
    )

    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "table_reserved_occupied"
    assert (await open_binding(db, table)).worker_id == first.id


# --------------------------------------------------------------------------
# What the station, the phone and the cabinet's list read
# --------------------------------------------------------------------------


async def test_the_station_reads_the_plan_block(db, make_worker):
    named = await make_worker("worker", full_name="Іваненко Іван")
    table = await make_table(db)
    frame = {
        "id": "f-1",
        "kind": "frame",
        "x": -40,
        "y": -40,
        "w": 400,
        "h": 400,
        "z": 0,
        "payload": {"label": "Пайка"},
    }
    await write_plan(db, "personnel", [frame, card(table, people=[named], note="До обіду")])

    view = await production.station_view(db, table.code)

    assert view["plan"] == {
        "people": [
            {
                "worker_id": named.id,
                "full_name": "Іваненко Іван",
                # «Р-27n»: the person's own post, for the free table's screen.
                "post_label": post_label(named.specialization),
                "photo_version": None,
            }
        ],
        "posts": [],
        "note": "До обіду",
        "frame_label": "Пайка",
        "reserved": True,
        # The document was written without a saver: nobody is named.
        "seated_by": None,
    }


async def test_an_open_table_without_a_note_has_no_plan_block(db, make_worker):
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table)])

    view = await production.station_view(db, table.code)

    assert view["plan"] is None


async def test_the_phone_reads_the_plan_block(db, make_worker):
    worker = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, posts=["welder"])])

    read = await production.phone_workplace(db, worker, table.code)

    assert read["plan"]["posts"] == ["Зварник"]
    assert read["plan"]["reserved"] is True


async def test_the_cabinet_s_list_refuses_what_the_bind_refuses(db, make_worker):
    named = await make_worker("worker")
    stranger = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])

    rows = (await production.tables_for(db, stranger, None))["tables"]
    row = next(r for r in rows if r["id"] == table.id)
    own = next(
        r for r in (await production.tables_for(db, named, None))["tables"] if r["id"] == table.id
    )

    assert row["may_take"] is False
    assert row["refusal"] == production.TABLE_RESERVED_LIST
    assert own["may_take"] is True


# --------------------------------------------------------------------------
# The save: the cache and the signal
# --------------------------------------------------------------------------


async def test_a_save_reaches_the_table_at_once_through_the_cache(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    first = await make_worker("worker")
    second = await make_worker("worker")
    table = await make_table(db)
    put = await client.put(
        BOARD,
        json={"version": 0, "items": [card(table, people=[first])]},
        headers=auth_cookie(lead),
    )
    assert put.status_code == 200, put.text
    with pytest.raises(ConflictError):
        await production.bind_worker(db, second, table.code)
    cached = [key async for key in redis_client.scan_iter(f"day_plan:{today_kyiv().isoformat()}:*")]
    assert any(key.endswith(f":{table.id}") for key in cached)

    again = await client.put(
        BOARD,
        json={"version": 1, "items": [card(table, people=[second])]},
        headers=auth_cookie(lead),
    )

    assert again.status_code == 200, again.text
    assert (await production.bind_worker(db, second, table.code))["result"] == "bound"


async def test_without_redis_the_rule_is_read_from_the_document(db, make_worker, monkeypatch):
    named = await make_worker("worker")
    stranger = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])

    async def down(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(day_plan, "redis_get_str", down)
    monkeypatch.setattr(day_plan.redis_client, "mget", down)
    monkeypatch.setattr(day_plan.redis_client, "set", down)

    with pytest.raises(ConflictError):
        await production.bind_worker(db, stranger, table.code)


async def test_the_signal_names_only_the_tables_whose_rule_changed(
    client, db, make_worker, auth_cookie, signals
):
    lead = await make_worker("shift_lead")
    person = await make_worker("worker")
    kept = await make_table(db)
    changed = await make_table(db)
    items = [card(kept, people=[person]), card(changed, item_id="wp-b", x=400)]
    await client.put(BOARD, json={"version": 0, "items": items}, headers=auth_cookie(lead))
    signals.clear()

    moved = [
        {**card(kept, people=[person]), "x": 80},
        card(changed, item_id="wp-b", x=400, posts=["welder"]),
    ]
    resp = await client.put(BOARD, json={"version": 1, "items": moved}, headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    assert signals == [(f"station:{changed.code}", "plan")]


async def test_a_future_day_s_save_signals_no_table(client, db, make_worker, auth_cookie, signals):
    lead = await make_worker("shift_lead")
    person = await make_worker("worker")
    table = await make_table(db)
    tomorrow = (today_kyiv() + timedelta(days=1)).isoformat()

    resp = await client.put(
        f"{BOARD}?day={tomorrow}",
        json={"version": 0, "items": [card(table, people=[person])]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    assert not [s for s in signals if s[1] == "plan"]


async def test_the_default_s_save_signals_nothing_once_today_has_its_own(
    client, db, make_worker, auth_cookie, signals
):
    lead = await make_worker("shift_lead")
    person = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, today_key(), [])

    resp = await client.put(
        BOARD,
        json={"version": 0, "items": [card(table, people=[person])]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    assert not [s for s in signals if s[1] == "plan"]


async def test_today_s_first_save_signals_against_the_default_it_replaces(
    client, db, make_worker, auth_cookie, signals
):
    lead = await make_worker("shift_lead")
    person = await make_worker("worker")
    same = await make_table(db)
    other = await make_table(db)
    await write_plan(db, "personnel", [card(same, people=[person]), card(other, item_id="wp-o")])
    signals.clear()

    resp = await client.put(
        f"{BOARD}?day={today_kyiv().isoformat()}",
        json={"version": 0, "items": [card(same, people=[person])]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    assert signals == [(f"station:{other.code}", "plan")]


# --------------------------------------------------------------------------
# The table cards' validation
# --------------------------------------------------------------------------


async def save(client, lead, auth_cookie, items, day: date | None = None):
    url = BOARD if day is None else f"{BOARD}?day={day.isoformat()}"
    return await client.put(url, json={"version": 0, "items": items}, headers=auth_cookie(lead))


async def test_a_card_for_an_unknown_table_is_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    ghost = Workplace(id=10**8, code="ghost", label_uk="Привид")

    resp = await save(client, lead, auth_cookie, [card(ghost)])

    assert resp.status_code == 422
    assert resp.json()["detail"] == canvas_service.NO_SUCH_TABLE.format(workplace_id=10**8)


async def test_a_card_for_a_switched_off_table_is_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    table = await make_table(db, active=False)

    resp = await save(client, lead, auth_cookie, [card(table)])

    assert resp.status_code == 422
    assert resp.json()["detail"] == canvas_service.BOARD_TABLE_OFF.format(label=table.label_uk)


async def test_a_card_kept_from_the_last_version_survives_its_table_switched_off(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    table = await make_table(db)
    assert (await save(client, lead, auth_cookie, [card(table)])).status_code == 200
    table.is_active = False
    await db.flush()

    resp = await client.put(
        BOARD, json={"version": 1, "items": [card(table, x=40)]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text


async def test_two_cards_for_one_table_are_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    table = await make_table(db)

    resp = await save(client, lead, auth_cookie, [card(table), card(table, item_id="wp-2")])

    assert resp.status_code == 422
    assert resp.json()["detail"] == canvas_service.BOARD_TABLE_TWICE.format(label=table.label_uk)


async def test_four_people_on_one_table_are_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    people = [await make_worker("worker") for _ in range(4)]
    table = await make_table(db)

    resp = await save(client, lead, auth_cookie, [card(table, people=people)])

    assert resp.status_code == 422
    assert "щонайбільше 3 людини" in resp.json()["detail"]


async def test_one_person_on_two_tables_is_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    person = await make_worker("worker", full_name="Бойко Олег")
    one = await make_table(db)
    two = await make_table(db)

    resp = await save(
        client, lead, auth_cookie, [card(one, people=[person]), card(two, people=[person])]
    )

    assert resp.status_code == 422
    assert resp.json()["detail"].startswith("Бойко Олег закріплено і за столом")


async def test_an_unknown_person_or_post_is_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    table = await make_table(db)
    bad = card(table)
    bad["payload"]["people"] = [10**8]

    person = await save(client, lead, auth_cookie, [bad])
    post = await save(client, lead, auth_cookie, [card(table, posts=["no_such_post"])])

    assert person.status_code == 422
    assert person.json()["detail"] == canvas_service.OFF_THE_FLOOR_ON_CARD.format(
        label=table.label_uk
    )
    assert post.status_code == 422
    assert post.json()["detail"] == canvas_service.BOARD_UNKNOWN_POST.format(code="no_such_post")


async def test_the_card_keeps_only_its_own_fields(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    table = await make_table(db)
    loose = card(table, posts=["welder", "welder"], note="  До   обіду ")
    loose["payload"]["label_uk"] = "чужий напис"

    resp = await save(client, lead, auth_cookie, [loose])

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["items"][0]["payload"] == {
        "workplace_id": table.id,
        "people": [],
        "posts": ["welder"],
        "note": "До обіду",
    }


# --------------------------------------------------------------------------
# ?day, the days, the tables and the door
# --------------------------------------------------------------------------


@pytest.mark.parametrize("day", ["16.10.2026", "2026-10-1", "2026-02-30", "завтра"])
async def test_a_malformed_day_is_refused_with_the_format(client, make_worker, auth_cookie, day):
    lead = await make_worker("shift_lead")

    resp = await client.get(f"{BOARD}?day={day}", headers=auth_cookie(lead))

    assert resp.status_code == 422
    assert resp.json()["detail"] == day_plan.BAD_DAY


@pytest.mark.parametrize("path", ["/api/v1/personnel/days", "/api/v1/personnel/tables"])
@pytest.mark.parametrize("role", ["sub_admin", "worker"])
async def test_the_days_and_the_tables_stay_behind_rank_5(
    client, make_worker, auth_cookie, path, role
):
    person = await make_worker(role)

    resp = await client.get(path, headers=auth_cookie(person))

    assert resp.status_code == 403


async def test_the_days_list_the_plans_of_their_own(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    tomorrow = today_kyiv() + timedelta(days=1)
    long_ago = today_kyiv() - timedelta(days=30)
    await write_plan(db, day_plan.day_key(tomorrow), [])
    await write_plan(db, day_plan.day_key(long_ago), [])

    resp = await client.get("/api/v1/personnel/days", headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    days = resp.json()["data"]["days"]
    assert tomorrow.isoformat() in days
    assert long_ago.isoformat() not in days


async def test_the_tables_read_where_the_hall_puts_them(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    placed = await make_table(db)
    loose = await make_table(db, active=False)
    hall = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()
    hall.items = [
        {
            "id": "wp-x",
            "kind": "workplace",
            "x": 120,
            "y": 40,
            "w": 40,
            "h": 40,
            "z": 2,
            "payload": {"workplace_id": placed.id},
        }
    ]
    await db.flush()

    resp = await client.get("/api/v1/personnel/tables", headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    rows = {row["id"]: row for row in data["tables"]}
    assert rows[placed.id]["hall"] == {"x": 120, "y": 40, "w": 40, "h": 40}
    assert rows[placed.id]["code"] == placed.code
    assert rows[loose.id]["hall"] is None and rows[loose.id]["is_active"] is False
    assert {"code": "welder", "label_uk": "Зварник"} in data["posts"]


# --------------------------------------------------------------------------
# «Я-4»: the zone's default posts, from the hall's scheme
# --------------------------------------------------------------------------


def zone(label: str, posts=(), *, x: int = 0, y: int = 0, w: int = 800, h: int = 400) -> dict:
    return {
        "id": "zone-1",
        "kind": "zone",
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "z": 0,
        "payload": {"label": label, "letter": None, "posts": list(posts)},
    }


def on_scheme(workplace: Workplace, x: int = 40, y: int = 40) -> dict:
    return {
        "id": f"h-{workplace.id}",
        "kind": "workplace",
        "x": x,
        "y": y,
        "w": 40,
        "h": 40,
        "z": 1,
        "payload": {"workplace_id": workplace.id},
    }


async def test_a_zone_s_posts_refuse_another_post_in_the_zone_s_name(db, make_worker):
    solderer = await make_worker("worker", specialization="solderer")
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await write_plan(db, "hall", [zone("Пайка", ["solderer"]), on_scheme(table)])

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, welder, table.code)

    assert refused.value.code == "table_zone_posts"
    assert refused.value.detail == (
        "Зона «Пайка» сьогодні лише для: Паяльник — зверніться до керівника зміни"
    )
    assert (await production.bind_worker(db, solderer, table.code))["result"] == "bound"


async def test_the_table_s_own_card_wins_over_its_zone(db, make_worker):
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await write_plan(db, "hall", [zone("Пайка", ["solderer"]), on_scheme(table)])
    await write_plan(db, "personnel", [card(table, posts=["welder"])])

    assert (await production.bind_worker(db, welder, table.code))["result"] == "bound"


async def test_o4_still_applies_before_the_zone(db, make_worker):
    solderer = await make_worker("worker", specialization="solderer")
    table = await make_table(db, allowed=["welder"])
    await write_plan(db, "hall", [zone("Пайка", ["solderer"]), on_scheme(table)])

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, solderer, table.code)

    assert "Бригадир може відкрити стіл" in refused.value.detail


async def test_a_zone_rule_reserves_nobody_and_keeps_the_displace(db, make_worker):
    """The zone says which trade, not who: a solderer still takes a solderer's place."""
    first = await make_worker("worker", specialization="solderer")
    second = await make_worker("worker", specialization="solderer")
    table = await make_table(db)
    await write_plan(db, "hall", [zone("Пайка", ["solderer"]), on_scheme(table)])
    await production.bind_worker(db, first, table.code)

    answer = await production.bind_worker(db, second, table.code)

    assert answer["result"] == "occupied"


async def test_a_hall_save_drops_the_seat_cache(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await write_plan(db, "hall", [zone("Пайка"), on_scheme(table)])
    assert await day_plan.rule_for(db, table.id, today_kyiv()) is None  # cached: open
    hall = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()

    resp = await client.put(
        "/api/v1/production/hall",
        json={"version": hall.version, "items": [zone("Пайка", ["solderer"]), on_scheme(table)]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    rule = await day_plan.rule_for(db, table.id, today_kyiv())
    assert rule is not None and rule.posts == ["solderer"] and rule.from_zone
    with pytest.raises(ConflictError):
        await production.bind_worker(db, welder, table.code)


async def test_the_frame_label_is_the_zone_s_then_the_board_frame_s(db, make_worker):
    in_zone = await make_table(db)
    no_zone = await make_table(db)
    frame = {
        "id": "f-1",
        "kind": "frame",
        "x": 0,
        "y": 0,
        "w": 4000,
        "h": 4000,
        "z": 0,
        "payload": {"label": "Рамка"},
    }
    scheme = [zone("Пайка"), on_scheme(in_zone), on_scheme(no_zone, x=2000, y=2000)]
    items = [
        frame,
        card(in_zone, note="a"),
        card(no_zone, note="b", item_id="wp-b", x=2000, y=2000),
    ]

    rules = day_plan.rules_of(items, scheme)

    assert rules[in_zone.id].frame_label == "Пайка"
    assert rules[no_zone.id].frame_label == "Рамка"
    assert canvas_service.zone_of(scheme, on_scheme(in_zone))["payload"]["label"] == "Пайка"
    assert canvas_service.zone_of(scheme, on_scheme(no_zone, x=2000, y=2000)) is None


async def test_the_station_reads_the_zone_s_posts_in_the_plan_block(db, make_worker):
    table = await make_table(db)
    await write_plan(db, "hall", [zone("Пайка", ["solderer"]), on_scheme(table)])

    block = await day_plan.plan_block(db, table.id, today_kyiv())

    assert block is not None
    assert block["posts"] == ["Паяльник"]
    assert block["frame_label"] == "Пайка"
    assert block["people"] == []


# --------------------------------------------------------------------------
# «Я» review: the doors at a zone table, «Будь-хто» over a zone, switched off
# --------------------------------------------------------------------------


async def test_the_foreman_s_seat_passes_a_zone_s_posts(db, make_worker):
    lead = await make_worker("sub_admin")
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await write_plan(db, "hall", [zone("Пайка", ["solderer"]), on_scheme(table)])

    result = await production.seat_worker(db, lead, table.code, welder.id)

    assert result["result"] == "bound"


async def test_the_occupant_s_own_rescan_at_a_zone_table_stays_idempotent(db, make_worker):
    solderer = await make_worker("worker", specialization="solderer")
    table = await make_table(db)
    await write_plan(db, "hall", [zone("Пайка", ["solderer"]), on_scheme(table)])
    await production.bind_worker(db, solderer, table.code)

    again = await production.bind_worker(db, solderer, table.code)

    assert again["result"] == "bound"


async def test_a_trainee_in_a_zone_is_read_through_his_trade(db, make_worker):
    from core.spec_registry import refresh_specs
    from database.models import Specialization

    db.add(
        Specialization(
            code="trainee_zone_s",
            label_uk="Учень паяльника",
            is_trainee=True,
            trainee_next_posts=["solderer"],
        )
    )
    db.add(
        Specialization(
            code="trainee_zone_w",
            label_uk="Учень зварника",
            is_trainee=True,
            trainee_next_posts=["welder"],
        )
    )
    await db.flush()
    await refresh_specs(db)
    heading_here = await make_worker("worker", specialization="trainee_zone_s")
    heading_away = await make_worker("worker", specialization="trainee_zone_w")
    table = await make_table(db)
    other = await make_table(db)
    await write_plan(
        db,
        "hall",
        [zone("Пайка", ["solderer"]), on_scheme(table), on_scheme(other, x=120)],
    )

    assert (await production.bind_worker(db, heading_here, table.code))["result"] == "bound"
    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, heading_away, other.code)
    assert refused.value.code == "table_zone_posts"


async def test_anyone_said_on_the_card_opens_a_table_over_its_zone(db, make_worker):
    """Review, low b: «Будь-хто» on the card, stored as `open_to_all`, beats the zone."""
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await write_plan(db, "hall", [zone("Пайка", ["solderer"]), on_scheme(table)])
    open_card = card(table)
    open_card["payload"]["open_to_all"] = True
    await write_plan(db, "personnel", [open_card])

    rule = day_plan.rules_of([open_card], [zone("Пайка", ["solderer"]), on_scheme(table)])[table.id]
    assert (rule.posts, rule.people, rule.from_zone) == ([], [], False)
    assert (await production.bind_worker(db, welder, table.code))["result"] == "bound"


async def test_anyone_is_stored_only_on_a_card_that_names_nobody(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    open_table = await make_table(db)
    named_table = await make_table(db)
    open_card = card(open_table)
    open_card["payload"]["open_to_all"] = True
    named = card(named_table, posts=["welder"], item_id="wp-n", x=400)
    named["payload"]["open_to_all"] = True

    resp = await save(client, lead, auth_cookie, [open_card, named])

    assert resp.status_code == 200, resp.text
    first, second = resp.json()["data"]["items"]
    assert first["payload"]["open_to_all"] is True
    assert "open_to_all" not in second["payload"]


async def test_a_person_on_a_switched_off_table_of_the_scheme_saves(
    client, db, make_worker, auth_cookie
):
    """Review D1: a bench whose PC is on its way is planned ahead."""
    lead = await make_worker("shift_lead")
    sitter = await make_worker("worker")
    table = await make_table(db, active=False)
    await write_plan(db, "hall", [on_scheme(table)])

    resp = await save(client, lead, auth_cookie, [card(table, people=[sitter])])

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["items"][0]["payload"]["people"] == [sitter.id]


async def test_a_scheme_save_signals_the_tables_whose_zone_rule_moved(
    client, db, make_worker, auth_cookie, signals
):
    lead = await make_worker("shift_lead")
    table = await make_table(db)
    untouched = await make_table(db)
    outside = [on_scheme(untouched, x=2000, y=2000)]
    await write_plan(db, "hall", [zone("Пайка"), on_scheme(table), *outside])
    hall = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()
    signals.clear()

    resp = await client.put(
        "/api/v1/production/hall",
        json={
            "version": hall.version,
            "items": [zone("Пайка", ["solderer"]), on_scheme(table), *outside],
        },
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    assert (f"station:{table.code}", "plan") in signals
    assert (f"station:{untouched.code}", "plan") not in signals


async def test_the_refill_drops_the_seat_cache(client, db, make_worker, auth_cookie, monkeypatch):
    lead = await make_worker("shift_lead")
    await write_plan(db, "hall", [zone("Пайка")])
    hall = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()
    dropped: list[bool] = []
    real_drop = day_plan.drop_cache

    async def drop() -> None:
        dropped.append(True)
        await real_drop()

    monkeypatch.setattr(day_plan, "drop_cache", drop)

    resp = await client.post(
        "/api/v1/production/hall/seed",
        json={"replace": True, "version": hall.version},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    assert dropped


# --------------------------------------------------------------------------
# The «И-6» review's fixes (18.10.2026)
# --------------------------------------------------------------------------


async def test_a_named_arrival_takes_his_table_from_an_unnamed_occupant(db, make_worker):
    named = await make_worker("worker")
    stranger = await make_worker("worker")
    table = await make_table(db)
    await production.bind_worker(db, stranger, table.code)
    await write_plan(db, "personnel", [card(table, people=[named])])

    asked = await production.bind_worker(db, named, table.code)
    taken = await production.bind_worker(db, named, table.code, True, stranger.id)

    assert asked["result"] == "occupied"
    assert asked["occupant"]["worker_id"] == stranger.id
    assert taken["result"] == "bound"
    assert (await open_binding(db, table)).worker_id == named.id


async def test_an_unnamed_scanner_still_meets_the_plan_at_an_occupied_table(db, make_worker):
    named = await make_worker("worker")
    first = await make_worker("worker")
    second = await make_worker("worker")
    table = await make_table(db)
    await production.bind_worker(db, first, table.code)
    await write_plan(db, "personnel", [card(table, people=[named])])

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, second, table.code)

    assert refused.value.code == "table_reserved"


@pytest.mark.parametrize("gone", ["archived", "hidden"])
async def test_a_planned_person_off_the_floor_reserves_nothing_and_is_not_named(
    db, make_worker, gone
):
    fields = {"archived_at": now_kyiv()} if gone == "archived" else {"is_hidden": True}
    left = await make_worker("worker", full_name="Пішов Давно", **fields)
    stranger = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[left])])

    rule = await day_plan.rule_for(db, table.id, today_kyiv())
    view = await production.station_view(db, table.code)
    phone = await production.phone_workplace(db, stranger, table.code)
    rows = (await production.tables_for(db, stranger, None))["tables"]

    assert rule is not None and not rule.reserved
    assert view["plan"] is None
    assert phone["plan"] is None
    assert next(r for r in rows if r["id"] == table.id)["may_take"] is True
    assert (await production.bind_worker(db, stranger, table.code))["result"] == "bound"


async def test_a_card_left_naming_only_a_leaver_falls_to_its_zone(db, make_worker):
    left = await make_worker("worker", archived_at=now_kyiv())
    table = await make_table(db)
    await write_plan(db, "hall", [zone("Пайка", posts=["solderer"]), on_scheme(table)])
    await write_plan(db, "personnel", [card(table, people=[left])])

    rule = await day_plan.rule_for(db, table.id, today_kyiv())

    assert rule is not None and rule.from_zone and rule.posts == ["solderer"]


async def test_a_card_naming_a_hidden_person_is_refused_without_the_name(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    hidden = await make_worker("worker", full_name="Схований Іван", is_hidden=True)
    table = await make_table(db)

    resp = await save(client, lead, auth_cookie, [card(table, people=[hidden])])

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail == canvas_service.OFF_THE_FLOOR_ON_CARD.format(label=table.label_uk)
    assert "Схований" not in detail and str(hidden.id) not in detail


async def test_no_payroll_number_reaches_the_station_or_the_phone(db, make_worker):
    named = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])

    view = await production.station_view(db, table.code)
    phone = await production.phone_workplace(db, named, table.code)

    for block in (view["plan"], phone["plan"]):
        assert block["people"][0]["worker_id"] == named.id
        assert "unique_code" not in block["people"][0]


async def test_the_cabinet_s_list_names_nobody_the_plan_reserves_for(db, make_worker):
    named = await make_worker("worker", full_name="Названий Петро")
    stranger = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])

    rows = (await production.tables_for(db, stranger, None))["tables"]
    row = next(r for r in rows if r["id"] == table.id)

    assert row["refusal"] == "Стіл закріплено за іншою людиною"
    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, stranger, table.code)
    assert "Названий Петро" in refused.value.detail


async def test_a_save_moves_the_version_so_a_stale_entry_is_never_read(db, make_worker):
    first = await make_worker("worker")
    second = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[first])])
    assert (await day_plan.rule_for(db, table.id, today_kyiv())).people == [first.id]

    # The race of the review: a read that began before the save writes the old
    # rule after it. Under the version the save has left behind, nobody reads it.
    stale_key = await day_plan._cache_key(today_kyiv(), table.id)
    await write_plan(db, "personnel", [card(table, people=[second])])
    await redis_client.set(stale_key, json.dumps({"people": [first.id]}), ex=30)

    assert (await day_plan.rule_for(db, table.id, today_kyiv())).people == [second.id]


async def test_a_day_s_own_save_moves_that_day_s_version_only(db):
    today = today_kyiv()
    before_today = await day_plan._cache_key(today, 1)
    before_tomorrow = await day_plan._cache_key(today + timedelta(days=1), 1)

    await day_plan.drop_cache(day_plan.day_key(today))

    assert await day_plan._cache_key(today, 1) != before_today
    assert await day_plan._cache_key(today + timedelta(days=1), 1) == before_tomorrow
    assert 0 < await redis_client.ttl(f"day_plan:ver:{today.isoformat()}") <= 3 * 86_400


async def test_a_cached_rule_of_an_old_shape_is_dropped_and_the_board_read(db, make_worker):
    named = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[named])])
    key = await day_plan._cache_key(today_kyiv(), table.id)
    await redis_client.set(key, '{"people": [1], "retired_field": true}', ex=30)

    rule = await day_plan.rule_for(db, table.id, today_kyiv())

    assert rule is not None and rule.people == [named.id]
    assert await redis_client.get(key) != '{"people": [1], "retired_field": true}'
