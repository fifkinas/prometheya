"""
A foreman seats people without phones, frees tables, and hears about idle ones («Р-18», 20.09.2026).

Until this item the only way onto a table was one's own scan, so a person with
no phone was never bound and every scan at his bench was credited to nobody
(«нікому не зараховано»). The foreman now seats him from the panel -- through the phone's
own `bind_worker`, so the access gate of «О-4» and the «occupied» answer are
the same code -- and the binding remembers who did it.

The idle notice is the owner's «может проще»: a person holds a table and has
scanned nothing there for longer than the threshold in «Столи». Told once per
crossing, to whoever runs the floor or the person's trade, never to the person.
"""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, text

import services.idle_watch as idle_watch
import services.production_service as production
from core.errors import ConflictError, NotFoundError, ValidationError
from core.serials import mint_serial
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    ProductionSettings,
    StageEvent,
    Workplace,
)
from database.models import WorkplaceBinding as Binding
from services.ws_manager import manager

pytestmark = pytest.mark.db

BASE = "/api/v1/production"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def wall_clock(monkeypatch):
    """The «Р-18» tests read the silence as plain minutes, at any hour, on any day.

    The breaks, the shift's start and the plant's week are «АВ-2»'s, pinned at
    fixed moments in `tests/test_idle_clock.py`; here they would make a test's
    outcome depend on the hour and the weekday CI happens to run it.
    """
    monkeypatch.setattr(
        production,
        "idle_minutes",
        lambda since, moment, clock: int((moment - since).total_seconds() // 60),
    )
    monkeypatch.setattr(idle_watch, "in_watch_hours", lambda now: True)


@pytest.fixture
def sent(monkeypatch):
    """Every Telegram message the watch would send, by chat."""
    messages: list[tuple[set[str], str]] = []

    async def record(chat_ids, text):
        messages.append((set(chat_ids), text))

    monkeypatch.setattr(idle_watch, "notify_chats", record)
    return messages


def to(messages, chat: str) -> list[str]:
    return [body for chats, body in messages if chat in chats]


async def make_workplace(db, kind="welding", *, allowed=None) -> Workplace:
    workplace = Workplace(
        code=f"r18_{uuid.uuid4().hex[:9]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
        allowed_posts=allowed,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def sit(db, worker, workplace, *, hours_ago: float) -> Binding:
    binding = Binding(
        workplace_id=workplace.id,
        worker_id=worker.id,
        bound_at=now_kyiv() - timedelta(hours=hours_ago),
    )
    db.add(binding)
    await db.flush()
    return binding


async def scan(db, worker, workplace, stage: str, *, minutes_ago: int) -> None:
    card = BatteryConfig(name=f"PRO-R18-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(card)
    await db.flush()
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage="welded")
    db.add(unit)
    await db.flush()
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage=stage,
            worker_id=worker.id,
            specialization_code=worker.specialization,
            workplace_id=workplace.id,
            scanned_at=now_kyiv() - timedelta(minutes=minutes_ago),
            source="station",
        )
    )
    await db.flush()


async def journal_lines(db, actor) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description).where(AdminActionLog.admin_name == actor.full_name)
    )
    return [line for (line,) in rows.all()]


async def mine(db, *workers) -> dict[int, production.IdleSeat]:
    """This test's idle seats only -- the local database may hold others."""
    _, seats = await production.idle_seats(db)
    ids = {w.id for w in workers}
    return {s.worker.id: s for s in seats if s.worker.id in ids}


# --------------------------------------------------------------------------
# Seating
# --------------------------------------------------------------------------


async def test_a_foreman_seats_a_person_and_the_binding_names_him(db, make_worker):
    foreman = await make_worker("sub_admin")
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)

    result = await production.seat_worker(db, foreman, table.code, welder.id)

    assert result["result"] == "bound"
    binding = (await db.execute(select(Binding).where(Binding.worker_id == welder.id))).scalar_one()
    assert binding.bound_by_id == foreman.id
    assert binding.released_at is None
    lines = await journal_lines(db, foreman)
    assert any(welder.full_name in line and table.label_uk in line for line in lines)


async def test_a_foreman_seating_himself_is_his_own_scan(db, make_worker):
    """`bound_by_id` says «somebody else put him here» -- a lie about his own act."""
    foreman = await make_worker("sub_admin", specialization="welder")
    table = await make_workplace(db)

    await production.seat_worker(db, foreman, table.code, foreman.id)

    binding = (
        await db.execute(select(Binding).where(Binding.worker_id == foreman.id))
    ).scalar_one()
    assert binding.bound_by_id is None
    assert await journal_lines(db, foreman) == []


@pytest.mark.parametrize(
    "state",
    [
        {"is_hidden": True},
        {"archived_at": now_kyiv()},
        {"starts_on": today_kyiv() + timedelta(days=3)},
    ],
)
async def test_nobody_off_the_floor_can_be_seated_and_the_refusal_names_nobody(
    db, make_worker, state
):
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker", specialization="welder", **state)
    table = await make_workplace(db)

    with pytest.raises(NotFoundError) as refused:
        await production.seat_worker(db, foreman, table.code, person.id)

    assert str(refused.value.detail) == production.SEAT_NOBODY
    assert person.full_name not in str(refused.value.detail)


async def test_the_access_gate_applies_to_a_seated_person_as_to_a_scan(db, make_worker):
    foreman = await make_worker("sub_admin")
    solderer = await make_worker("worker", specialization="solderer")
    table = await make_workplace(db, allowed=["welder"])

    with pytest.raises(ConflictError) as refused:
        await production.seat_worker(db, foreman, table.code, solderer.id)

    assert "Зварник" in str(refused.value.detail)


async def test_an_occupied_table_is_answered_first_and_displaced_only_when_asked(db, make_worker):
    foreman = await make_worker("sub_admin")
    sitting = await make_worker("worker", specialization="welder")
    newcomer = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)
    await sit(db, sitting, table, hours_ago=1)

    first = await production.seat_worker(db, foreman, table.code, newcomer.id)
    assert first["result"] == "occupied"
    assert first["occupant"]["worker_id"] == sitting.id

    second = await production.seat_worker(
        db, foreman, table.code, newcomer.id, displace=True, expected_occupant_id=sitting.id
    )
    assert second["result"] == "bound"
    lines = await journal_lines(db, foreman)
    assert any(f"звільнивши місце «{sitting.full_name}»" in line for line in lines)


async def test_the_dialog_offers_exactly_who_the_route_accepts(db, make_worker):
    hidden = await make_worker("worker", specialization="welder", is_hidden=True)
    sitting = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)
    await sit(db, sitting, table, hours_ago=1)

    offered = {row["worker_id"]: row for row in await production.seatable_people(db)}

    assert hidden.id not in offered
    assert offered[sitting.id]["workplace_code"] == table.code


# --------------------------------------------------------------------------
# Freeing a table
# --------------------------------------------------------------------------


async def test_a_foreman_frees_a_table_as_the_person_himself_would(db, make_worker):
    foreman = await make_worker("sub_admin")
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)
    binding = await sit(db, welder, table, hours_ago=1)

    answer = await production.release_table(db, foreman, table.code)

    assert answer["released"] is True
    await db.refresh(binding)
    assert binding.released_at is not None
    assert binding.release_reason == "left"
    lines = await journal_lines(db, foreman)
    assert any(table.label_uk in line and welder.full_name in line for line in lines)


async def test_a_free_table_is_refused_by_name(db, make_worker):
    foreman = await make_worker("sub_admin")
    table = await make_workplace(db)

    with pytest.raises(ConflictError) as refused:
        await production.release_table(db, foreman, table.code)

    assert table.label_uk in str(refused.value.detail)


# --------------------------------------------------------------------------
# The routes
# --------------------------------------------------------------------------


async def test_the_seat_route_is_for_whoever_runs_production(client, db, make_worker, auth_cookie):
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)
    bystander = await make_worker("worker")
    foreman = await make_worker("sub_admin", tg_chat_id="7180001")

    refused = await client.post(
        f"{BASE}/workplaces/{table.code}/seat",
        json={"worker_id": welder.id},
        headers=auth_cookie(bystander),
    )
    assert refused.status_code == 403

    seated = await client.post(
        f"{BASE}/workplaces/{table.code}/seat",
        json={"worker_id": welder.id},
        headers=auth_cookie(foreman),
    )
    assert seated.status_code == 200, seated.text
    assert seated.json()["data"]["result"] == "bound"

    freed = await client.post(
        f"{BASE}/workplaces/{table.code}/release", headers=auth_cookie(foreman)
    )
    assert freed.status_code == 200, freed.text


async def test_the_threshold_route_refuses_a_range_in_ukrainian(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin", tg_chat_id="7180002")

    answer = await client.put(
        f"{BASE}/idle-threshold", json={"minutes": 14}, headers=auth_cookie(foreman)
    )

    assert answer.status_code == 422
    assert "від 15 хвилин до 8 годин" in answer.text


# --------------------------------------------------------------------------
# The threshold
# --------------------------------------------------------------------------


async def test_the_threshold_is_stored_journaled_and_shown(db, make_worker):
    foreman = await make_worker("sub_admin")
    before = (await production.settings_view(db))["idle_after_minutes"]

    view = await production.set_idle_threshold(db, 90 if before != 90 else 95, foreman)

    assert view["idle_after_minutes"] in (90, 95)
    lines = await journal_lines(db, foreman)
    assert any(line.startswith("Поріг простою:") for line in lines)


async def test_the_same_threshold_twice_writes_nothing(db, make_worker):
    foreman = await make_worker("sub_admin")
    current = (await production.settings_view(db))["idle_after_minutes"]

    await production.set_idle_threshold(db, current, foreman)

    assert await journal_lines(db, foreman) == []


@pytest.mark.parametrize("minutes", [14, 481])
async def test_a_threshold_outside_the_range_is_refused(db, make_worker, minutes):
    foreman = await make_worker("sub_admin")

    with pytest.raises(ValidationError) as refused:
        await production.set_idle_threshold(db, minutes, foreman)

    assert str(refused.value.detail) == production.IDLE_OUT_OF_RANGE


# --------------------------------------------------------------------------
# Who is idle
# --------------------------------------------------------------------------


@pytest.fixture
async def two_hours(db):
    settings = await production.ensure_settings(db)
    settings.idle_after_minutes = 120
    await db.flush()
    return settings


async def test_a_person_who_sat_down_and_never_scanned_is_idle(db, make_worker, two_hours):
    welder = await make_worker("worker", specialization="welder")
    await sit(db, welder, await make_workplace(db), hours_ago=3)

    seats = await mine(db, welder)

    assert welder.id in seats
    assert 179 <= seats[welder.id].minutes <= 181


async def test_a_recent_scan_resets_the_clock_and_a_reprint_does_not(db, make_worker, two_hours):
    working = await make_worker("worker", specialization="welder")
    reprinting = await make_worker("worker", specialization="welder")
    table_a, table_b = await make_workplace(db), await make_workplace(db)
    await sit(db, working, table_a, hours_ago=4)
    await sit(db, reprinting, table_b, hours_ago=4)
    await scan(db, working, table_a, "welded", minutes_ago=30)
    await scan(db, reprinting, table_b, "reprint", minutes_ago=30)

    seats = await mine(db, working, reprinting)

    assert working.id not in seats
    assert reprinting.id in seats


async def test_a_table_that_records_nothing_is_never_asked_about(db, make_worker, two_hours):
    """A kind-less bench and a packer: nobody could have scanned there."""
    packer = await make_worker("worker", specialization="packer")
    await sit(db, packer, await make_workplace(db, kind=None), hours_ago=5)

    assert packer.id not in await mine(db, packer)


async def test_the_board_carries_idle_minutes_today_and_none_on_a_past_day(
    db, make_worker, two_hours
):
    welder = await make_worker("worker", specialization="welder")
    await sit(db, welder, await make_workplace(db), hours_ago=3)
    today = {
        "date": today_kyiv().isoformat(),
        "people": [{"worker_id": welder.id}],
    }
    past = {"date": "2026-09-03", "people": [{"worker_id": welder.id}]}

    marked = await production.mark_idle(db, today)
    old = await production.mark_idle(db, past)

    assert marked["people"][0]["idle_minutes"] >= 120
    assert marked["idle"]["after_minutes"] == 120
    assert marked["idle"]["count"] >= 1
    assert old["people"][0]["idle_minutes"] is None
    assert old["idle"] is None


# --------------------------------------------------------------------------
# The notice
# --------------------------------------------------------------------------


async def test_the_notice_goes_out_once_per_crossing(db, make_worker, two_hours, sent):
    foreman = await make_worker("sub_admin", tg_chat_id="7180010")
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)
    await sit(db, welder, table, hours_ago=3)

    await idle_watch.notify_idle_workers(db)
    await idle_watch.notify_idle_workers(db)

    told = [body for body in to(sent, "7180010") if welder.full_name in body]
    assert len(told) == 1
    assert table.label_uk in told[0]
    assert "3 год без сканувань (перерви не рахую). Від посадки о " in told[0]
    assert foreman.full_name not in told[0]


async def test_a_new_silence_after_a_scan_is_a_new_notice(db, make_worker, two_hours, sent):
    await make_worker("sub_admin", tg_chat_id="7180011")
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)
    await sit(db, welder, table, hours_ago=6)
    await idle_watch.notify_idle_workers(db)

    await scan(db, welder, table, "welded", minutes_ago=150)
    await idle_watch.notify_idle_workers(db)

    told = [body for body in to(sent, "7180011") if welder.full_name in body]
    assert len(told) == 2


async def test_a_senior_hears_about_his_trade_only(db, make_worker, two_hours, sent):
    await make_worker("senior", specialization="senior_welder", tg_chat_id="7180020")
    welder = await make_worker("worker", specialization="welder")
    solderer = await make_worker("worker", specialization="solderer")
    await sit(db, welder, await make_workplace(db), hours_ago=3)
    await sit(db, solderer, await make_workplace(db, kind="soldering"), hours_ago=3)

    await idle_watch.notify_idle_workers(db)

    bodies = "\n".join(to(sent, "7180020"))
    assert welder.full_name in bodies
    assert solderer.full_name not in bodies


async def test_the_idle_person_is_never_told_about_himself(db, make_worker, two_hours, sent):
    senior = await make_worker("senior", specialization="senior_welder", tg_chat_id="7180030")
    await sit(db, senior, await make_workplace(db), hours_ago=3)

    await idle_watch.notify_idle_workers(db)

    assert not [body for body in to(sent, "7180030") if senior.full_name in body]


async def test_no_redis_means_no_notice_rather_than_one_every_quarter_hour(
    db, make_worker, two_hours, sent, monkeypatch
):
    await make_worker("sub_admin", tg_chat_id="7180040")
    welder = await make_worker("worker", specialization="welder")
    await sit(db, welder, await make_workplace(db), hours_ago=3)

    async def broken(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(idle_watch.redis_client, "set", broken)

    assert await idle_watch.notify_idle_workers(db) == 0
    assert to(sent, "7180040") == []


@pytest.mark.parametrize(("minutes", "said"), [(45, "45 хв"), (120, "2 год"), (200, "3 год 20 хв")])
def test_the_duration_is_said_the_way_a_foreman_says_it(minutes, said):
    assert idle_watch.idle_text(minutes) == said


async def test_settings_row_default_is_two_hours(db):
    """The column's server default, which every plant row took at the migration."""
    row = (await db.execute(select(ProductionSettings))).scalar_one()
    assert 15 <= row.idle_after_minutes <= 480
