"""
The occupant's name on the hall screens («И-6j», «В-29», 24.10.2026).

A hidden person, or an archived one the 23:50 close has not released yet, sits
at a table: the station screen, the phone's table view, the cabinet's table
list, the bind refusals and, since «Ж-15c» (24.12.2026), the panel's table list
and seat answers, a scan's answer and the table's last scan name him to nobody
but himself and a supervisor.
Masked, he has no `worker_id` either (step B, 26.12.2026): the sitting is told
apart by `seat_id`, and the phone recognises its own seat by the id because
nobody is masked for himself («И-6h»). No payroll number comes back anywhere.
The single-table read is counted per person: 240 per ten minutes, the 241st is
refused.
"""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select, text

import services.production_service as production
from core.errors import ConflictError
from core.redis_client import redis_client
from core.security import create_kiosk_token
from core.serials import mint_serial
from core.stealth import HIDDEN_NAME, is_masked_for, mask_person, sees_hidden
from core.timeutils import now_kyiv
from database.models import BatteryConfig, BatteryUnit, CanvasDocument, Workplace
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
PHONE = "/api/v1/production/workplace/{code}"
STATES = ("hidden", "archived")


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


async def make_table(db) -> Workplace:
    workplace = Workplace(
        code=f"s_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(workplace)
    await db.flush()
    return workplace


def conceal(worker, state: str) -> None:
    if state == "hidden":
        worker.is_hidden = True
    else:
        worker.archived_at = now_kyiv()


async def seated(db, make_worker, state: str, **kwargs):
    """A table, and a person bound to it before the card was hidden or archived."""
    holder = await make_worker("worker", specialization="welder", **kwargs)
    table = await make_table(db)
    await production.bind_worker(db, holder, table.code)
    conceal(holder, state)
    await db.flush()
    return holder, table


def assert_masked(person: dict) -> None:
    assert person["worker_id"] is None
    # Null is not «the table is free»: the sitting has a key of its own.
    assert person["seat_id"] is not None
    assert person["full_name"] == HIDDEN_NAME
    assert person.get("post_label") is None
    assert person.get("photo_version") is None
    assert "unique_code" not in person


def assert_named(person: dict, holder) -> None:
    assert person["worker_id"] == holder.id
    assert person["full_name"] == holder.full_name
    assert "unique_code" not in person


# --------------------------------------------------------------------------
# core/stealth
# --------------------------------------------------------------------------


async def test_the_stealth_module_masks_for_strangers_only(make_worker):
    stranger = await make_worker("worker")
    lead = await make_worker("shift_lead")
    hidden = await make_worker("worker", specialization="welder", is_hidden=True)
    plain = await make_worker("worker", specialization="welder")

    assert sees_hidden(lead) and not sees_hidden(stranger) and not sees_hidden(None)
    assert is_masked_for(stranger, hidden) and is_masked_for(None, hidden)
    assert not is_masked_for(lead, hidden)
    assert not is_masked_for(hidden, hidden)
    assert not is_masked_for(stranger, plain) and not is_masked_for(None, plain)

    assert mask_person(stranger, hidden, photo_version=3) == {
        "worker_id": None,
        "full_name": HIDDEN_NAME,
        "post_label": None,
        "photo_version": None,
    }
    named = mask_person(lead, hidden, photo_version=3)
    assert (named["worker_id"], named["full_name"]) == (hidden.id, hidden.full_name)
    assert named["post_label"] and named["photo_version"] == 3
    assert mask_person(hidden, hidden)["worker_id"] == hidden.id


def test_the_old_names_are_the_stealth_module_s():
    """No second copy: the warehouse and the accesses read the same gate."""
    import core.stealth as stealth
    from services import shared_accesses, warehouse_service

    assert warehouse_service.sees_hidden is stealth.sees_hidden
    assert shared_accesses.sees_hidden is stealth.sees_hidden
    assert warehouse_service.HIDDEN_NAME == shared_accesses.HIDDEN_NAME == stealth.HIDDEN_NAME


# --------------------------------------------------------------------------
# (b) the station screen — no viewer
# --------------------------------------------------------------------------


@pytest.mark.parametrize("state", STATES)
async def test_the_station_screen_masks_a_concealed_occupant(db, make_worker, state):
    _, table = await seated(db, make_worker, state)

    view = await production.station_view(db, table.code)

    assert_masked(view["binding"])
    assert view["binding"]["bound_at"]


async def test_the_station_screen_still_names_an_ordinary_occupant(db, make_worker):
    holder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await production.bind_worker(db, holder, table.code)

    view = await production.station_view(db, table.code)

    assert_named(view["binding"], holder)
    assert view["binding"]["post_label"]


# --------------------------------------------------------------------------
# (d) the phone's table view
# --------------------------------------------------------------------------


@pytest.mark.parametrize("state", STATES)
async def test_the_phone_view_masks_for_a_stranger_only(db, make_worker, state):
    holder, table = await seated(db, make_worker, state)
    stranger = await make_worker("worker")
    lead = await make_worker("shift_lead")

    assert_masked((await production.phone_workplace(db, stranger, table.code))["occupant"])
    assert_named((await production.phone_workplace(db, lead, table.code))["occupant"], holder)
    assert_named((await production.phone_workplace(db, holder, table.code))["occupant"], holder)


async def test_the_phone_route_masks_a_hidden_occupant(client, db, make_worker, device_cookie):
    holder, table = await seated(db, make_worker, "hidden")
    stranger = await make_worker("worker")

    stranger_view = await client.get(
        PHONE.format(code=table.code), headers=await device_cookie(stranger)
    )
    own_view = await client.get(PHONE.format(code=table.code), headers=await device_cookie(holder))

    assert stranger_view.status_code == 200, stranger_view.text
    assert_masked(stranger_view.json()["data"]["occupant"])
    assert own_view.status_code == 200, own_view.text
    assert_named(own_view.json()["data"]["occupant"], holder)


# --------------------------------------------------------------------------
# (c) the cabinet's table list
# --------------------------------------------------------------------------


def held_entry(listing: dict, table: Workplace) -> dict:
    return next(row for row in listing["tables"] if row["id"] == table.id)["occupant"]


@pytest.mark.parametrize("state", STATES)
async def test_the_table_list_masks_for_a_stranger_only(db, make_worker, state):
    holder, table = await seated(db, make_worker, state)
    stranger = await make_worker("worker")
    lead = await make_worker("shift_lead")

    masked = held_entry(await production.tables_for(db, stranger, None), table)
    assert_masked(masked)
    assert_named(held_entry(await production.tables_for(db, lead, None), table), holder)
    # «Це мій стіл» on the phone compares this id with its own.
    assert_named(held_entry(await production.tables_for(db, holder, None), table), holder)


# --------------------------------------------------------------------------
# (a) the bind's refusals
# --------------------------------------------------------------------------


@pytest.mark.parametrize("state", STATES)
async def test_the_occupied_answer_masks_for_a_stranger_only(db, make_worker, state):
    holder, table = await seated(db, make_worker, state)
    stranger = await make_worker("worker", specialization="welder")
    lead = await make_worker("shift_lead", specialization="welder")

    shown = await production.bind_worker(db, stranger, table.code)
    assert shown["result"] == "occupied"
    assert_masked(shown["occupant"])

    told = await production.bind_worker(db, lead, table.code)
    assert told["result"] == "occupied"
    assert_named(told["occupant"], holder)


async def write_posts_plan(db, table: Workplace) -> None:
    items = [
        {
            "id": f"wp-{table.id}",
            "kind": "workplace",
            "x": 0,
            "y": 0,
            "w": 200,
            "h": 200,
            "z": 1,
            "payload": {"workplace_id": table.id, "people": [], "posts": ["welder"]},
        }
    ]
    row = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "personnel"))
    ).scalar_one_or_none()
    if row is None:
        db.add(CanvasDocument(doc_key="personnel", items=items, version=1, updated_at=now_kyiv()))
    else:
        row.items = items
        row.version += 1
    await db.flush()
    # The holder's own bind cached «no rule» for this table; a save through the
    # route would move the version, this write does not.
    async for key in redis_client.scan_iter("day_plan:*"):
        await redis_client.delete(key)


@pytest.mark.parametrize("state", STATES)
async def test_the_reserved_refusal_names_nobody_concealed(db, make_worker, state):
    holder, table = await seated(db, make_worker, state, full_name=f"Тест {uuid.uuid4().hex[:6]}")
    await write_posts_plan(db, table)
    stranger = await make_worker("worker", specialization="welder")
    lead = await make_worker("shift_lead", specialization="welder")

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, stranger, table.code)
    assert refused.value.code == "table_reserved_occupied"
    assert refused.value.detail == (
        f"Стіл «{table.label_uk}» зайнятий. "
        "Пересадити може керівник зміни - з панелі або з плану на день"
    )
    assert holder.full_name not in refused.value.detail

    with pytest.raises(ConflictError) as told:
        await production.bind_worker(db, lead, table.code)
    assert told.value.code == "table_reserved_occupied"
    assert holder.full_name in told.value.detail


# --------------------------------------------------------------------------
# The single-table read is counted per person
# --------------------------------------------------------------------------


def test_the_table_read_is_counted_per_person():
    from fastapi.routing import APIRoute

    from api.routers.production import router, workplace_view_subject
    from core.ratelimit import RateLimit

    route = next(
        r
        for r in router.routes
        if isinstance(r, APIRoute) and r.path == "/api/v1/production/workplace/{code}"
    )
    limits = [dep.call for dep in route.dependant.dependencies if isinstance(dep.call, RateLimit)]

    assert [(lim.bucket, lim.limit, lim.window, lim.key_by) for lim in limits] == [
        ("workplace_view", 240, 600, workplace_view_subject)
    ]


async def test_the_241st_read_in_the_window_is_refused(client, db, make_worker, device_cookie):
    reader = await make_worker("worker")
    table = await make_table(db)
    key = f"rl:workplace_view:worker:{reader.unique_code}"
    # 239 reads already spent in this window: the next is the 240th.
    await redis_client.set(key, 239, ex=600)
    try:
        last_allowed = await client.get(
            PHONE.format(code=table.code), headers=await device_cookie(reader)
        )
        refused = await client.get(
            PHONE.format(code=table.code), headers=await device_cookie(reader)
        )
    finally:
        await redis_client.delete(key)

    assert last_allowed.status_code == 200, last_allowed.text
    assert refused.status_code == 429, refused.text
    wait = refused.headers["Retry-After"]
    assert refused.json()["detail"] == f"Забагато запитів до столів - зачекайте {wait} с"
    assert int(refused.headers["Retry-After"]) > 0


# --------------------------------------------------------------------------
# (e) the panel: the table list and the seat answers («Ж-15c», 24.12.2026)
# --------------------------------------------------------------------------


def binding_of(listing: list[dict], table: Workplace) -> dict:
    return next(row for row in listing if row["id"] == table.id)["binding"]


@pytest.mark.parametrize("state", STATES)
async def test_the_panel_s_table_list_masks_below_the_gate(db, make_worker, state):
    holder, table = await seated(db, make_worker, state)
    admin = await make_worker("sub_admin")
    lead = await make_worker("shift_lead")

    assert_masked(binding_of(await production.list_workplaces(db, admin), table))
    assert_named(binding_of(await production.list_workplaces(db, lead), table), holder)
    assert_named(binding_of(await production.list_workplaces(db, holder), table), holder)


async def test_the_panel_s_list_still_names_an_ordinary_sitter(db, make_worker):
    holder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await production.bind_worker(db, holder, table.code)
    admin = await make_worker("sub_admin")

    shown = binding_of(await production.list_workplaces(db, admin), table)

    assert_named(shown, holder)
    assert shown["post_label"] is not None


async def test_the_table_list_route_masks_for_whoever_asks(client, db, make_worker, auth_cookie):
    """The route hands its own reader over: rank 4 reads the word, rank 5 the name."""
    holder, table = await seated(db, make_worker, "hidden")
    admin = await make_worker(
        "sub_admin", granted_permissions=["access_control_panel", "view_production"]
    )
    lead = await make_worker("shift_lead")

    masked = await client.get(f"{API}/workplaces", headers=auth_cookie(admin))
    named = await client.get(f"{API}/workplaces", headers=auth_cookie(lead))

    assert masked.status_code == 200, masked.text
    assert_masked(binding_of(masked.json()["data"], table))
    assert named.status_code == 200, named.text
    assert_named(binding_of(named.json()["data"], table), holder)


@pytest.mark.parametrize("state", STATES)
async def test_the_occupied_answer_masks_for_whoever_seats(db, make_worker, state):
    """The reader is the actor at the panel, not the person he is seating.

    The person seated here is a supervisor, so an answer masked for him instead
    of for the rank 4 actor would name the holder.
    """
    holder, table = await seated(db, make_worker, state)
    newcomer = await make_worker("shift_lead", specialization="welder")
    admin = await make_worker("sub_admin")
    lead = await make_worker("shift_lead")

    masked = await production.bind_worker(db, newcomer, table.code, seated_by=admin)
    named = await production.bind_worker(db, newcomer, table.code, seated_by=lead)

    assert masked["result"] == named["result"] == "occupied"
    assert_masked(masked["occupant"])
    assert_named(named["occupant"], holder)


async def test_the_panel_s_seat_masks_whom_it_would_displace(db, make_worker):
    holder, table = await seated(db, make_worker, "hidden")
    newcomer = await make_worker("worker", specialization="welder")
    admin = await make_worker("sub_admin")
    lead = await make_worker("shift_lead")

    masked = await production.seat_worker(db, admin, table.code, newcomer.id)
    named = await production.seat_worker(db, lead, table.code, newcomer.id)

    assert masked["result"] == named["result"] == "occupied"
    assert_masked(masked["occupant"])
    assert_named(named["occupant"], holder)

    # Whom the actor picked himself is named to him.
    done = await production.seat_worker(
        db,
        admin,
        table.code,
        newcomer.id,
        displace=True,
        expected_seat_id=masked["occupant"]["seat_id"],
    )
    assert done["result"] == "bound"
    assert_named(done["binding"], newcomer)


async def test_a_release_from_the_panel_names_nobody(db, make_worker):
    holder, table = await seated(db, make_worker, "hidden")
    admin = await make_worker("sub_admin")

    answer = await production.release_table(db, admin, table.code)

    assert answer["released"] is True
    assert set(answer) == {"released", "workplace"}
    assert holder.full_name not in str(answer)


# --------------------------------------------------------------------------
# (f) a scan at the table («Ж-15c», 24.12.2026)
# --------------------------------------------------------------------------


async def make_unit(db, stage: str = "assembled") -> BatteryUnit:
    battery = BatteryConfig(name=f"PRO-STL-{uuid.uuid4().hex[:8]}", norm=1, is_active=True)
    db.add(battery)
    await db.flush()
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(serial=mint_serial(int(n)), battery_id=battery.id, current_stage=stage)
    db.add(unit)
    await db.flush()
    return unit


def assert_scan_masked(result: dict, holder) -> None:
    assert (result["event"]["worker_id"], result["event"]["worker_name"]) == (None, HIDDEN_NAME)
    credited = result["credited"]
    assert (credited["worker_id"], credited["full_name"]) == (None, HIDDEN_NAME)
    assert holder.full_name not in str(result)


@pytest.mark.parametrize("state", STATES)
async def test_a_scan_at_the_table_does_not_name_a_concealed_holder(db, make_worker, state):
    holder, table = await seated(db, make_worker, state)

    result = await production.record_scan(db, (await make_unit(db)).serial, table.code)

    assert result["message"] == "Зараховано: приховано."
    assert_scan_masked(result, holder)
    # The credit itself is his: only the words are masked.
    assert result["credited"]["seat_id"] is not None


async def test_a_replayed_scan_is_masked_as_the_first_answer_was(client, db, make_worker):
    holder, table = await seated(db, make_worker, "hidden")
    serial = (await make_unit(db)).serial
    body = {"serial": serial, "workplace_code": table.code, "client_id": str(uuid.uuid4())}
    kiosk = {"Cookie": f"kiosk_token={create_kiosk_token(table=table.code)}"}

    first = await client.post(f"{API}/scan", json=body, headers=kiosk)
    again = await client.post(f"{API}/scan", json=body, headers=kiosk)

    assert first.status_code == 200, first.text
    assert again.status_code == 200, again.text
    assert again.json()["data"]["replayed"] is True
    assert_scan_masked(first.json()["data"], holder)
    assert_scan_masked(again.json()["data"], holder)


async def test_a_defect_found_is_masked_at_the_table_and_named_in_his_own_cabinet(db, make_worker):
    holder, table = await seated(db, make_worker, "hidden")

    at_the_table = await production.record_floor_defect(
        db, (await make_unit(db)).serial, table.code
    )
    in_his_cabinet = await production.my_table_defect(db, holder, (await make_unit(db)).serial)

    assert_scan_masked(at_the_table, holder)
    for said, name in (("event", "worker_name"), ("credited", "full_name")):
        own = in_his_cabinet[said]
        assert (own["worker_id"], own[name]) == (holder.id, holder.full_name)


async def test_a_verdict_at_the_bench_does_not_name_a_hidden_tester(db, make_worker):
    holder = await make_worker("worker")
    table = await make_table(db)
    table.station_kind = "testing"
    await db.flush()
    await production.bind_worker(db, holder, table.code)
    conceal(holder, "hidden")
    await db.flush()

    result = await production.record_test_result(
        db, (await make_unit(db, "soldered")).serial, table.code, verdict="ok"
    )

    assert_scan_masked(result, holder)


@pytest.mark.parametrize("state", STATES)
async def test_the_table_s_last_scan_is_masked_and_still_his_sitting_s(db, make_worker, state):
    holder, table = await seated(db, make_worker, state)
    await production.record_scan(db, (await make_unit(db)).serial, table.code)

    view = await production.station_view(db, table.code)

    last = view["last_scan"]
    assert (last["worker_id"], last["worker_name"]) == (None, HIDDEN_NAME)
    assert last["seat_id"] == view["binding"]["seat_id"]
    assert holder.full_name not in str(view)


async def test_an_ordinary_holder_is_named_by_his_scan(db, make_worker):
    holder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await production.bind_worker(db, holder, table.code)

    result = await production.record_scan(db, (await make_unit(db)).serial, table.code)

    assert result["message"] == f"Зараховано: {holder.full_name}."
    assert (await production.station_view(db, table.code))["last_scan"]["worker_name"] == (
        holder.full_name
    )
