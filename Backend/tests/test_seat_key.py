"""
A sitting has a key of its own, `seat_id` («Ж-15c», plan p237 8.14 decision 2, 24.12.2026).

Every answer that says who sits at a table carries the id of the open row of
`workplace_bindings` beside the person, and the six doors take the same key back
as «whom the page drew» (`expected_seat_id`). The server alone turns it into a
person, so the rules of the take-over («Р-18», 11.09.2026) and of a label run
(«О-9») are the ones they were: a page that still sends the person's id is
answered as before, and the same person who sat down again is not somebody else.

Masked for whoever reads, the sitter has no id beside the key (step B, 26.12.2026),
and the station's screen, the phone and the panel go on by the sitting alone.
"""

import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, text

import services.production_service as production
from core.errors import ConflictError
from core.redis_client import redis_client
from core.security import create_kiosk_token
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.models import BatteryConfig, BatteryUnit, Workplace, WorkplaceBinding
from services import station_pin, unit_labels, worker_badges
from services.unit_labels import LabelRun
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
BIND = f"{API}/bind"
UNITS = f"{API}/units"
STATION_LOGIN = "/api/v1/auth/station-login"
STATION_BADGE = "/api/v1/auth/station-badge"
CHECK = "/api/v1/auth/check"
# A sitting nobody ever had.
NO_SUCH_SEAT = 2_000_000_000


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest_asyncio.fixture(autouse=True)
async def a_clean_plan_cache():
    """The day plan's seat cache lives in Redis, which no rollback reaches."""
    async for key in redis_client.scan_iter("day_plan:*"):
        await redis_client.delete(key)
    yield
    async for key in redis_client.scan_iter("day_plan:*"):
        await redis_client.delete(key)


@pytest.fixture
def printer(monkeypatch) -> list[list[str]]:
    """The serials of every run that would have reached paper, in order."""
    runs: list[list[str]] = []

    async def queue(db, serials, battery, made_on, printer=None):
        runs.append(list(serials))
        return LabelRun("st_asm", "Принтер столу", None, [], None)

    monkeypatch.setattr(unit_labels, "queue_unit_labels", queue)
    return runs


async def make_table(db, kind: str = "welding") -> Workplace:
    table = Workplace(
        code=f"k_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(table)
    await db.flush()
    return table


async def make_battery(db) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-KEY-{uuid.uuid4().hex[:8]}", norm=1, is_active=True)
    db.add(battery)
    await db.flush()
    return battery


async def make_unit(db, stage: str = "assembled") -> BatteryUnit:
    battery = await make_battery(db)
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(serial=mint_serial(int(n)), battery_id=battery.id, current_stage=stage)
    db.add(unit)
    await db.flush()
    return unit


async def open_seat(db, table: Workplace) -> WorkplaceBinding:
    """The open row itself: what every `seat_id` below is compared with."""
    return (
        await db.execute(
            select(WorkplaceBinding)
            .where(
                WorkplaceBinding.workplace_id == table.id,
                WorkplaceBinding.released_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def sit(db, worker, table: Workplace) -> int:
    """Seat a person by the phone's own path and answer the sitting's id."""
    await production.bind_worker(db, worker, table.code, displace=True)
    return (await open_seat(db, table)).id


def station(table: Workplace | None = None) -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token(table=table.code if table else None)}"}


# --------------------------------------------------------------------------
# Every answer that says who sits here says which sitting it is
# --------------------------------------------------------------------------


async def test_the_bind_answers_carry_the_sitting(db, make_worker):
    holder = await make_worker("worker", specialization="welder")
    other = await make_worker("worker", specialization="welder")
    table = await make_table(db)

    bound = await production.bind_worker(db, holder, table.code)
    again = await production.bind_worker(db, holder, table.code)
    occupied = await production.bind_worker(db, other, table.code)

    seat = await open_seat(db, table)
    assert bound["binding"]["seat_id"] == seat.id
    assert again["binding"]["seat_id"] == seat.id
    assert occupied["result"] == "occupied"
    assert occupied["occupant"]["seat_id"] == seat.id


@pytest.mark.parametrize("hidden", [False, True])
async def test_the_station_the_phone_and_the_lists_carry_the_sitting(db, make_worker, hidden):
    """The masked branch too: a hidden sitter is told apart by the sitting alone."""
    holder = await make_worker("worker", specialization="welder")
    stranger = await make_worker("worker")
    table = await make_table(db)
    seat = await sit(db, holder, table)
    holder.is_hidden = hidden
    await db.flush()

    wall = (await production.station_view(db, table.code))["binding"]
    phone = (await production.phone_workplace(db, stranger, table.code))["occupant"]
    cabinet = await production.tables_for(db, stranger, None)
    held = next(row for row in cabinet["tables"] if row["id"] == table.id)["occupant"]
    listed = await production.list_workplaces(db, stranger)
    panel = next(row for row in listed if row["id"] == table.id)

    assert (wall["seat_id"], phone["seat_id"], held["seat_id"]) == (seat, seat, seat)
    assert panel["binding"]["seat_id"] == seat
    shown = None if hidden else holder.id
    assert {row["worker_id"] for row in (wall, phone, held, panel["binding"])} == {shown}


async def test_a_free_table_carries_no_sitting(db, make_worker):
    stranger = await make_worker("worker")
    table = await make_table(db)

    cabinet = await production.tables_for(db, stranger, None)

    assert (await production.station_view(db, table.code))["binding"] is None
    assert (await production.phone_workplace(db, stranger, table.code))["occupant"] is None
    assert next(row for row in cabinet["tables"] if row["id"] == table.id)["occupant"] is None


async def test_every_sitting_is_a_new_key(db, make_worker):
    """The same person who left and sat down again has another sitting."""
    worker = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    first = await sit(db, worker, table)
    await production.release_binding(db, worker)

    second = await sit(db, worker, table)

    assert second != first


@pytest.mark.parametrize("state", ["plain", "hidden", "archived"])
async def test_the_day_feed_names_the_sitting_it_is_of(client, db, make_worker, monkeypatch, state):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "ключ-тест")
    worker = await make_worker("worker")
    table = await make_table(db, "assembly")

    async def read() -> dict:
        answer = await client.get(f"{API}/station/{table.code}/day", headers=station(table))
        assert answer.status_code == 200, answer.text
        return answer.json()["data"]

    assert (await read())["seat_id"] is None
    seat = await sit(db, worker, table)
    worker.is_hidden = state == "hidden"
    worker.archived_at = now_kyiv() if state == "archived" else None
    await db.commit()

    day = await read()

    # The wall has no reader: whom it calls «приховано» has no id here either.
    assert (day["seat_id"], day["person_id"]) == (seat, worker.id if state == "plain" else None)
    assert [row["kind"] for row in day["rows"]] == ["seat_in"]


# --------------------------------------------------------------------------
# A scan belongs to the sitting it was made in
# --------------------------------------------------------------------------


async def test_a_scan_of_this_sitting_carries_it(db, make_worker):
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    seat = await sit(db, welder, table)

    result = await production.record_scan(db, (await make_unit(db)).serial, table.code)
    view = await production.station_view(db, table.code)

    assert result["credited"] == {
        "seat_id": seat,
        "worker_id": welder.id,
        "full_name": welder.full_name,
    }
    assert view["last_scan"]["seat_id"] == seat


async def test_a_scan_of_an_earlier_sitting_carries_none(db, make_worker):
    """The rule of `scanOfSitting` («Р-27r»), on the server: his, and since he sat down."""
    welder = await make_worker("worker", specialization="welder")
    next_one = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await sit(db, welder, table)
    await production.record_scan(db, (await make_unit(db)).serial, table.code)

    await production.release_binding(db, welder)
    assert (await production.station_view(db, table.code))["last_scan"]["seat_id"] is None

    # The same person sat down again: the pack is of the sitting before.
    await sit(db, welder, table)
    view = await production.station_view(db, table.code)
    assert view["last_scan"]["worker_id"] == welder.id
    assert view["last_scan"]["seat_id"] is None

    # Somebody else sits here now.
    await sit(db, next_one, table)
    assert (await production.station_view(db, table.code))["last_scan"]["seat_id"] is None


async def test_a_scan_nobody_is_credited_with_names_no_sitting(db):
    table = await make_table(db)

    result = await production.record_scan(db, (await make_unit(db)).serial, table.code)

    assert result["credited"] is None


def test_the_moment_of_sitting_down_belongs_to_the_sitting():
    at = now_kyiv()
    seat = WorkplaceBinding(id=7, workplace_id=1, worker_id=5, bound_at=at)

    assert production._sitting_of(seat, 5, at) == 7
    assert production._sitting_of(seat, 5, at - timedelta(seconds=1)) is None
    assert production._sitting_of(seat, 6, at) is None
    assert production._sitting_of(seat, None, at) is None
    assert production._sitting_of(None, 5, at) is None


# --------------------------------------------------------------------------
# A take-over names the sitting it displaces
# --------------------------------------------------------------------------


async def test_the_sitting_shown_is_displaced(db, make_worker):
    shown = await make_worker("worker")
    newcomer = await make_worker("worker")
    table = await make_table(db)
    seat = await sit(db, shown, table)

    taken = await production.bind_worker(
        db, newcomer, table.code, displace=True, expected_seat_id=seat
    )

    assert taken["result"] == "bound"
    assert (await open_seat(db, table)).worker_id == newcomer.id


async def test_a_sitting_of_somebody_else_displaces_nobody(db, make_worker):
    shown = await make_worker("worker")
    latecomer = await make_worker("worker")
    newcomer = await make_worker("worker")
    table = await make_table(db)
    seat = await sit(db, shown, table)
    now_there = await sit(db, latecomer, table)

    answer = await production.bind_worker(
        db, newcomer, table.code, displace=True, expected_seat_id=seat
    )

    assert answer["result"] == "occupied"
    assert answer["occupant"]["seat_id"] == now_there
    assert (await open_seat(db, table)).worker_id == latecomer.id


async def test_a_sitting_at_another_table_displaces_nobody(db, make_worker):
    """The holder's own earlier sitting, but at another table: the page is about that one."""
    holder = await make_worker("worker")
    newcomer = await make_worker("worker")
    elsewhere, table = await make_table(db), await make_table(db)
    there = await sit(db, holder, elsewhere)
    await sit(db, holder, table)

    answer = await production.bind_worker(
        db, newcomer, table.code, displace=True, expected_seat_id=there
    )

    assert answer["result"] == "occupied"
    assert (await open_seat(db, table)).worker_id == holder.id


async def test_a_sitting_that_never_was_displaces_nobody(db, make_worker):
    holder = await make_worker("worker")
    newcomer = await make_worker("worker")
    table = await make_table(db)
    await sit(db, holder, table)

    answer = await production.bind_worker(
        db, newcomer, table.code, displace=True, expected_seat_id=NO_SUCH_SEAT
    )

    assert answer["result"] == "occupied"
    assert (await open_seat(db, table)).worker_id == holder.id


async def test_the_same_person_who_sat_down_again_is_still_whom_the_page_showed(db, make_worker):
    holder = await make_worker("worker")
    newcomer = await make_worker("worker")
    table = await make_table(db)
    earlier = await sit(db, holder, table)
    await production.release_binding(db, holder)
    assert await sit(db, holder, table) != earlier

    answer = await production.bind_worker(
        db, newcomer, table.code, displace=True, expected_seat_id=earlier
    )

    assert answer["result"] == "bound"
    assert (await open_seat(db, table)).worker_id == newcomer.id


async def test_a_page_that_names_nobody_asserts_nothing(db, make_worker):
    holder = await make_worker("worker")
    newcomer = await make_worker("worker")
    table = await make_table(db)
    await sit(db, holder, table)

    answer = await production.bind_worker(
        db, newcomer, table.code, displace=True, expected_seat_id=None
    )

    assert answer["result"] == "bound"


async def test_a_table_freed_since_is_simply_taken(db, make_worker):
    """Nobody is displaced, so the page's word about the last sitting refuses nothing."""
    holder = await make_worker("worker")
    newcomer = await make_worker("worker")
    table = await make_table(db)
    seat = await sit(db, holder, table)
    await production.release_binding(db, holder)

    answer = await production.bind_worker(
        db, newcomer, table.code, displace=True, expected_seat_id=seat
    )

    assert answer["result"] == "bound"


# --------------------------------------------------------------------------
# A label run names the sitting the wall drew
# --------------------------------------------------------------------------


async def test_the_wall_mints_for_the_sitting_it_drew(db, make_worker, printer):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_table(db, "assembly")
    battery = await make_battery(db)
    seat = await sit(db, worker, table)

    made = await production.create_units(db, table.code, battery.id, 2, expected_seat_id=seat)

    serials = [unit["serial"] for unit in made["units"]]
    makers = await db.execute(
        select(BatteryUnit.created_by_id).where(BatteryUnit.serial.in_(serials))
    )
    assert set(makers.scalars()) == {worker.id}
    assert len(serials) == 2


async def test_a_run_for_a_sitting_that_ended_says_who_is_there_now(db, make_worker, printer):
    shown = await make_worker("worker", specialization="assembler")
    latecomer = await make_worker("worker", specialization="assembler")
    table = await make_table(db, "assembly")
    battery = await make_battery(db)
    seat = await sit(db, shown, table)
    await sit(db, latecomer, table)

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, battery.id, 1, expected_seat_id=seat)

    assert refused.value.detail == production.TABLE_CHANGED_HANDS.format(name=latecomer.full_name)
    assert printer == []


@pytest.mark.parametrize("sent", ["expected_seat_id", "expected_worker_id"])
async def test_a_hidden_newcomer_is_not_named_to_the_wall(db, make_worker, printer, sent):
    """Whatever key the page sent: the wall has no reader, and calls him «приховано»."""
    shown = await make_worker("worker", specialization="assembler")
    latecomer = await make_worker("worker", specialization="assembler")
    table = await make_table(db, "assembly")
    battery = await make_battery(db)
    seat = await sit(db, shown, table)
    await sit(db, latecomer, table)
    latecomer.is_hidden = True
    await db.flush()
    expected = {"expected_seat_id": seat, "expected_worker_id": shown.id}

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, battery.id, 1, **{sent: expected[sent]})

    assert refused.value.detail == (
        "За столом тепер інша людина. Оновіть сторінку і надрукуйте знову."
    )
    assert printer == []


@pytest.mark.parametrize("known", [True, False])
async def test_a_run_at_a_table_freed_since_is_refused(db, make_worker, printer, known):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_table(db, "assembly")
    battery = await make_battery(db)
    seat = await sit(db, worker, table) if known else NO_SUCH_SEAT
    await production.release_binding(db, worker)

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, battery.id, 1, expected_seat_id=seat)

    assert refused.value.detail == production.TABLE_FREED
    assert printer == []


async def test_a_run_for_somebody_who_sat_down_again_is_minted(db, make_worker, printer):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_table(db, "assembly")
    battery = await make_battery(db)
    earlier = await sit(db, worker, table)
    await production.release_binding(db, worker)
    await sit(db, worker, table)

    made = await production.create_units(db, table.code, battery.id, 1, expected_seat_id=earlier)

    assert len(made["units"]) == 1


# --------------------------------------------------------------------------
# The six doors take the key; the old fields are answered as before
# --------------------------------------------------------------------------


async def changed_hands(db, make_worker, table: Workplace) -> tuple[int, int]:
    """The table went from one person to another; answers (the ended sitting, the open one)."""
    first = await sit(db, await make_worker("worker", specialization="welder"), table)
    second = await sit(db, await make_worker("worker", specialization="welder"), table)
    return first, second


async def test_the_phone_door_takes_the_sitting(client, db, make_worker, device_cookie):
    newcomer = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    ended, open_one = await changed_hands(db, make_worker, table)
    phone = await device_cookie(newcomer)
    body = {"workplace_code": table.code, "displace": True}

    late = await client.post(BIND, json={**body, "expected_seat_id": ended}, headers=phone)
    right = await client.post(BIND, json={**body, "expected_seat_id": open_one}, headers=phone)

    assert late.json()["data"]["result"] == "occupied", late.text
    assert late.json()["data"]["occupant"]["seat_id"] == open_one
    assert right.json()["data"]["result"] == "bound", right.text


async def test_the_table_code_door_takes_the_sitting(
    client, db, make_worker, device_cookie, monkeypatch
):
    class Screen:
        async def send_json(self, data: dict) -> None:
            return None

    newcomer = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    ended, open_one = await changed_hands(db, make_worker, table)
    monkeypatch.setitem(manager.screen_to_ws, "station-key", Screen())
    code = f"tk-{uuid.uuid4().hex[:12]}"
    await manager.sessions.assign(code, "station-key", workplace_code=table.code)
    phone = await device_cookie(newcomer)
    shown = await client.get(CHECK, params={"session_id": code}, headers=phone)
    assert shown.json()["seat"]["occupant"]["seat_id"] == open_one, shown.text
    body = {"workplace_code": table.code, "session_id": code, "displace": True}

    late = await client.post(BIND, json={**body, "expected_seat_id": ended}, headers=phone)
    right = await client.post(BIND, json={**body, "expected_seat_id": open_one}, headers=phone)

    assert late.json()["data"]["result"] == "occupied", late.text
    assert right.json()["data"]["result"] == "bound", right.text


async def test_the_panel_door_takes_the_sitting(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    newcomer = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    ended, open_one = await changed_hands(db, make_worker, table)
    url = f"{API}/workplaces/{table.code}/seat"
    body = {"worker_id": newcomer.id, "displace": True}

    late = await client.post(
        url, json={**body, "expected_seat_id": ended}, headers=auth_cookie(lead)
    )
    right = await client.post(
        url, json={**body, "expected_seat_id": open_one}, headers=auth_cookie(lead)
    )

    assert late.json()["data"]["result"] == "occupied", late.text
    assert right.json()["data"]["result"] == "bound", right.text


async def test_the_station_login_door_takes_the_sitting(client, db, make_worker, monkeypatch):
    newcomer = await make_worker("worker", specialization="welder")

    async def the_newcomer(db, number, pin):
        return newcomer

    monkeypatch.setattr(station_pin, "authenticate", the_newcomer)
    table = await make_table(db)
    ended, open_one = await changed_hands(db, make_worker, table)
    body = {
        "payroll_number": newcomer.unique_code,
        "pin": "0000",
        "workplace_code": table.code,
        "displace": True,
    }

    late = await client.post(
        STATION_LOGIN, json={**body, "expected_seat_id": ended}, headers=station()
    )
    right = await client.post(
        STATION_LOGIN, json={**body, "expected_seat_id": open_one}, headers=station()
    )

    assert late.json()["data"]["result"] == "occupied", late.text
    assert right.json()["data"]["result"] == "bound", right.text


async def test_the_badge_door_takes_the_sitting(client, db, make_worker, monkeypatch):
    newcomer = await make_worker("worker", specialization="welder")

    async def the_newcomer(db, code, claimer):
        return worker_badges.BadgeHolder(newcomer, None)

    monkeypatch.setattr(worker_badges, "authenticate_badge", the_newcomer)
    table = await make_table(db)
    ended, open_one = await changed_hands(db, make_worker, table)
    body = {"code": "SVB-KEY", "workplace_code": table.code, "displace": True}

    late = await client.post(
        STATION_BADGE, json={**body, "expected_seat_id": ended}, headers=station()
    )
    right = await client.post(
        STATION_BADGE, json={**body, "expected_seat_id": open_one}, headers=station()
    )

    assert late.json()["data"]["result"] == "occupied", late.text
    assert right.json()["data"]["result"] == "bound", right.text


async def test_the_label_run_door_takes_the_sitting(client, db, make_worker, printer):
    table = await make_table(db, "assembly")
    battery = await make_battery(db)
    ended, open_one = await changed_hands(db, make_worker, table)
    body = {"workplace_code": table.code, "battery_id": battery.id, "quantity": 1}

    late = await client.post(UNITS, json={**body, "expected_seat_id": ended}, headers=station())
    right = await client.post(UNITS, json={**body, "expected_seat_id": open_one}, headers=station())

    assert late.status_code == 409, late.text
    assert late.json()["detail"].startswith("За столом тепер ")
    assert right.status_code == 200, right.text


async def test_a_page_from_before_the_key_is_answered_as_it_was(
    client, db, make_worker, device_cookie, printer
):
    """The old fields alone: the same person is displaced, another one is not."""
    shown = await make_worker("worker", specialization="assembler")
    latecomer = await make_worker("worker", specialization="assembler")
    newcomer = await make_worker("worker", specialization="assembler")
    table = await make_table(db, "assembly")
    battery = await make_battery(db)
    await sit(db, shown, table)
    await sit(db, latecomer, table)
    phone = await device_cookie(newcomer)
    run = {"workplace_code": table.code, "battery_id": battery.id, "quantity": 1}
    body = {"workplace_code": table.code, "displace": True}

    assert (
        await client.post(UNITS, json={**run, "expected_worker_id": shown.id}, headers=station())
    ).status_code == 409
    assert (
        await client.post(
            UNITS, json={**run, "expected_worker_id": latecomer.id}, headers=station()
        )
    ).status_code == 200
    late = await client.post(BIND, json={**body, "expected_occupant_id": shown.id}, headers=phone)
    right = await client.post(
        BIND, json={**body, "expected_occupant_id": latecomer.id}, headers=phone
    )

    assert late.json()["data"]["result"] == "occupied", late.text
    assert right.json()["data"]["result"] == "bound", right.text
