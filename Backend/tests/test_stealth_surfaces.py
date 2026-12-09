"""
The occupant's name on the hall screens («И-6j», «В-29», 24.10.2026).

A hidden person, or an archived one the 23:50 close has not released yet, sits
at a table: the station screen, the phone's table view, the cabinet's table
list and the bind refusals name him to nobody but himself and a supervisor.
`worker_id` stays on every surface, because the phone recognises its own seat
by it («И-6h»), and no payroll number comes back anywhere. The single-table
read is counted per person: 240 per ten minutes, the 241st is refused.
"""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

import services.production_service as production
from core.errors import ConflictError
from core.redis_client import redis_client
from core.stealth import HIDDEN_NAME, is_masked_for, mask_person, sees_hidden
from core.timeutils import now_kyiv
from database.models import CanvasDocument, Workplace
from services.ws_manager import manager

pytestmark = pytest.mark.db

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


def assert_masked(person: dict, holder) -> None:
    assert person["worker_id"] == holder.id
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
        "worker_id": hidden.id,
        "full_name": HIDDEN_NAME,
        "post_label": None,
        "photo_version": None,
    }
    named = mask_person(lead, hidden, photo_version=3)
    assert named["full_name"] == hidden.full_name
    assert named["post_label"] and named["photo_version"] == 3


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
    holder, table = await seated(db, make_worker, state)

    view = await production.station_view(db, table.code)

    assert_masked(view["binding"], holder)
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

    assert_masked((await production.phone_workplace(db, stranger, table.code))["occupant"], holder)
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
    assert_masked(stranger_view.json()["data"]["occupant"], holder)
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
    assert masked["worker_id"] == holder.id
    assert masked["full_name"] == HIDDEN_NAME
    assert held_entry(await production.tables_for(db, lead, None), table)["full_name"] == (
        holder.full_name
    )
    assert held_entry(await production.tables_for(db, holder, None), table)["full_name"] == (
        holder.full_name
    )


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
    assert_masked(shown["occupant"], holder)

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
        "Пересадити може керівник зміни — з панелі або з плану на день"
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
    assert refused.json()["detail"] == f"Забагато запитів до столів — зачекайте {wait} с"
    assert int(refused.headers["Retry-After"]) > 0
