"""
Taking a table from the cabinet («П-10», 26.09.2026): the list under the three doors.

While nobody holds a table for this person, the cabinet's «Стіл» tab offers the
camera, the code field and the hall plan, and every one of them ends in the
same `/production/bind`. `GET /auth/profile/tables` is what the list and the
plan are drawn from: who sits where, and whether the «О-4» gate would admit this
person, in the gate's own words -- so the phone never offers a table the bind
refuses, nor greys out one it would take.
"""

import uuid

import pytest
from sqlalchemy import delete, event, select

import services.production_service as production
from core.schemas import post_label
from core.security import FLOOR_PROOF_REFUSAL
from database.models import CanvasDocument, Specialization, Workplace
from services.ws_manager import manager

pytestmark = pytest.mark.db

TABLES = "/api/v1/auth/profile/tables"
WAN = {"X-Forwarded-For": "203.0.113.7"}


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


async def make_table(
    db,
    *,
    kind: str | None = "welding",
    active: bool = True,
    allowed: list[str] | None = None,
    order: int = 0,
) -> Workplace:
    workplace = Workplace(
        code=f"t_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=active,
        allowed_posts=allowed,
        display_order=order,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def post(db, code: str, label: str, *, group: str | None = None, **extra) -> None:
    """A row in «Довідник посад», replacing any seeded one for the code."""
    await db.execute(delete(Specialization).where(Specialization.code == code))
    db.add(Specialization(code=code, label_uk=label, group_code=group, **extra))
    await db.flush()


async def draw_hall(db, items: list[dict]) -> None:
    document = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()
    document.items = items
    await db.flush()


def table_item(workplace: Workplace) -> dict:
    return {
        "id": f"wp-{workplace.code}",
        "kind": "workplace",
        "x": 40,
        "y": 40,
        "w": 40,
        "h": 40,
        "z": 2,
        "payload": {"workplace_id": workplace.id},
    }


def row_of(data: dict, workplace: Workplace) -> dict:
    return next(row for row in data["tables"] if row["id"] == workplace.id)


async def read(client, worker, device_cookie) -> dict:
    resp = await client.get(TABLES, headers=await device_cookie(worker))
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


# --------------------------------------------------------------------------
# The gate
# --------------------------------------------------------------------------


async def test_the_list_needs_a_cookie(client):
    resp = await client.get(TABLES)

    assert resp.status_code == 401


async def test_the_list_asks_a_fresh_table_code(client, make_worker, unproved_cookie):
    worker = await make_worker("worker")

    resp = await client.get(TABLES, headers={**await unproved_cookie(worker), **WAN})

    assert resp.status_code == 403
    assert resp.json()["detail"] == FLOOR_PROOF_REFUSAL


# --------------------------------------------------------------------------
# Who sits where
# --------------------------------------------------------------------------


async def test_a_free_table_and_an_occupied_one(client, db, make_worker, device_cookie):
    holder = await make_worker("worker")
    me = await make_worker("worker")
    free = await make_table(db)
    taken = await make_table(db)
    await production.bind_worker(db, holder, taken.code)

    data = await read(client, me, device_cookie)

    assert row_of(data, free)["occupant"] is None
    assert row_of(data, free)["may_take"] is True
    assert row_of(data, free)["refusal"] is None
    occupant = row_of(data, taken)["occupant"]
    assert occupant["worker_id"] == holder.id
    assert occupant["full_name"] == holder.full_name
    assert occupant["bound_at"]
    # Only what the row draws: no payroll number of somebody else's.
    assert set(occupant) == {"seat_id", "worker_id", "full_name", "bound_at"}
    # Occupied is not refused: the bind names the occupant and asks.
    assert row_of(data, taken)["may_take"] is True


async def test_the_rows_carry_what_the_list_draws(client, db, make_worker, device_cookie):
    me = await make_worker("worker")
    table = await make_table(db, kind="soldering")

    row = row_of(await read(client, me, device_cookie), table)

    assert row["code"] == table.code
    assert row["label_uk"] == table.label_uk
    assert row["station_kind"] == "soldering"
    assert row["is_active"] is True
    assert row["allowed_posts_labels"] == []
    assert row["on_plan"] is False


# --------------------------------------------------------------------------
# The «О-4» gate, read the way the bind reads it
# --------------------------------------------------------------------------


async def test_a_narrowed_table_is_refused_with_the_bind_s_own_sentence(
    client, db, make_worker, device_cookie
):
    await post(db, "tt_welder", "Зварник ТТ", group="welder")
    await post(db, "tt_solderer", "Паяльщик ТТ", group="solderer")
    welder = await make_worker("worker", specialization="tt_welder")
    table = await make_table(db, kind="soldering", allowed=["tt_solderer"])

    row = row_of(await read(client, welder, device_cookie), table)

    assert row["may_take"] is False
    assert row["allowed_posts_labels"] == [post_label("tt_solderer")]
    resp = await client.post(
        "/api/v1/production/bind",
        json={"workplace_code": table.code},
        headers=await device_cookie(welder),
    )
    assert resp.status_code == 409
    assert row["refusal"] == resp.json()["detail"]


async def test_the_allowed_post_may_take_the_narrowed_table(client, db, make_worker, device_cookie):
    await post(db, "tt_solderer", "Паяльщик ТТ", group="solderer")
    solderer = await make_worker("worker", specialization="tt_solderer")
    table = await make_table(db, kind="soldering", allowed=["tt_solderer"])

    row = row_of(await read(client, solderer, device_cookie), table)

    assert row["may_take"] is True
    assert row["refusal"] is None


async def test_a_trainee_heading_for_the_trade_may_take_it(client, db, make_worker, device_cookie):
    await post(db, "tt_solderer", "Паяльщик ТТ", group="solderer")
    await post(db, "tt_trainee", "Стажер ТТ", is_trainee=True, trainee_next_posts=["tt_solderer"])
    trainee = await make_worker("worker", specialization="tt_trainee")
    table = await make_table(db, kind="soldering", allowed=["tt_solderer"])

    row = row_of(await read(client, trainee, device_cookie), table)

    assert row["may_take"] is True


async def test_a_switched_off_table_is_sent_refused(client, db, make_worker, device_cookie):
    me = await make_worker("worker")
    table = await make_table(db, active=False)

    row = row_of(await read(client, me, device_cookie), table)

    # Sent, so the plan can draw it grey; refused, so the list leaves it out.
    assert row["is_active"] is False
    assert row["may_take"] is False
    assert row["refusal"] == production.INACTIVE_WORKPLACE.format(label=table.label_uk)


async def test_the_post_facts_are_read_once_for_the_whole_list(
    client, db, make_worker, device_cookie
):
    await post(db, "tt_solderer", "Паяльщик ТТ", group="solderer")
    await post(db, "tt_welder", "Зварник ТТ", group="welder")
    welder = await make_worker("worker", specialization="tt_welder")
    for _ in range(5):
        await make_table(db, kind="soldering", allowed=["tt_solderer"])

    statements: list[str] = []

    def count(conn, cursor, statement, *args):
        if "FROM specializations" in statement:
            statements.append(statement)

    engine = db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.bind
    event.listen(engine, "before_cursor_execute", count)
    try:
        await production.tables_for(db, welder, None)
    finally:
        event.remove(engine, "before_cursor_execute", count)

    # One read of the post, one of its group for the zone -- not one per table.
    assert len(statements) == 2


# --------------------------------------------------------------------------
# The plan and the zone opened first
# --------------------------------------------------------------------------


async def test_no_plan_on_an_empty_hall(client, db, make_worker, device_cookie):
    await draw_hall(db, [])
    me = await make_worker("worker")

    data = await read(client, me, device_cookie)

    assert data["plan"] is None


async def test_the_plan_comes_with_the_list(client, db, make_worker, device_cookie):
    me = await make_worker("worker")
    placed = await make_table(db)
    loose = await make_table(db)
    zone = {
        "id": "zone-w",
        "kind": "zone",
        "x": 0,
        "y": 0,
        "w": 400,
        "h": 200,
        "z": 0,
        "payload": {"label": "Зварка", "letter": "w"},
    }
    await draw_hall(db, [zone, table_item(placed)])

    data = await read(client, me, device_cookie)

    assert data["plan"]["items"] == [zone, table_item(placed)]
    assert isinstance(data["plan"]["version"], int)
    # Who saved it last is the panel's business.
    assert set(data["plan"]) == {"version", "items"}
    assert row_of(data, placed)["on_plan"] is True
    assert row_of(data, loose)["on_plan"] is False


@pytest.mark.parametrize(
    ("group", "letter"),
    [("welder", "w"), ("solderer", "s"), ("feeder", None), (None, None)],
)
async def test_the_zone_opened_first_follows_the_post_s_group(
    client, db, make_worker, device_cookie, group, letter
):
    await post(db, "tt_post", "Посада ТТ", group=group)
    me = await make_worker("worker", specialization="tt_post")

    data = await read(client, me, device_cookie)

    assert data["home_letter"] == letter


async def test_a_trainee_s_zone_is_the_trade_he_is_heading_for(
    client, db, make_worker, device_cookie
):
    await post(db, "tt_welder", "Зварник ТТ", group="welder")
    await post(db, "tt_welder2", "Старший зварник ТТ", group="welder")
    await post(db, "tt_solderer", "Паяльщик ТТ", group="solderer")
    await post(
        db, "tt_one", "Стажер ТТ", is_trainee=True, trainee_next_posts=["tt_welder", "tt_welder2"]
    )
    await post(
        db,
        "tt_two",
        "Стажер ТТ 2",
        is_trainee=True,
        trainee_next_posts=["tt_welder", "tt_solderer"],
    )
    one = await make_worker("worker", specialization="tt_one")
    two = await make_worker("worker", specialization="tt_two")

    assert (await read(client, one, device_cookie))["home_letter"] == "w"
    # Heading for two trades: neither zone is his yet.
    assert (await read(client, two, device_cookie))["home_letter"] is None


def test_the_list_is_counted_per_person():
    """Behind the hairpin every phone is one address; the bucket must be the person's."""
    from fastapi.routing import APIRoute

    from api.routers.auth import cookie_worker_subject
    from api.routers.auth import router as auth_router
    from core.ratelimit import RateLimit

    # The router's own list: an included router is one entry in `app.routes`.
    route = next(r for r in auth_router.routes if isinstance(r, APIRoute) and r.path == TABLES)
    limits = [dep.call for dep in route.dependant.dependencies if isinstance(dep.call, RateLimit)]

    assert [(limit.bucket, limit.key_by) for limit in limits] == [
        ("my_tables", cookie_worker_subject)
    ]


def test_the_held_table_is_counted_per_person_too():
    """Every open cabinet polls «Стіл» every 30 s; twelve of them would fill one address."""
    from fastapi.routing import APIRoute

    from api.routers.auth import cookie_worker_subject
    from api.routers.auth import router as auth_router
    from core.ratelimit import RateLimit

    route = next(
        r
        for r in auth_router.routes
        if isinstance(r, APIRoute) and r.path == "/api/v1/auth/profile/table"
    )
    limits = [dep.call for dep in route.dependant.dependencies if isinstance(dep.call, RateLimit)]

    assert [(limit.bucket, limit.key_by) for limit in limits] == [
        ("my_table", cookie_worker_subject)
    ]
