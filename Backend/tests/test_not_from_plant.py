"""«Не з заводу» on «Пристрої» and the position in a header («СК-33», «В-75», «В-78»).

The session rows are written directly: what is under test is the read's filter,
its gates and its words, and the login paths that write these rows have their
own tests (`test_floor_proof`, `test_worker_devices`).
"""

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from core import geo_signal
from core.permissions import Permission
from core.role_registry import refresh_roles
from core.timeutils import now_kyiv
from database.models import Role, RolePermission, WorkerDevice, WorkerSession, Workplace
from main import app
from services import worker_devices

pytestmark = pytest.mark.db

URL = "/api/v1/admin/devices/not-from-plant"
PLANT = (48.4647, 35.0462)
# «≈ 3,2 км» north of the plant.
FAR = (48.4935, 35.0462)


@pytest.fixture
def plant(monkeypatch):
    monkeypatch.setenv("PLANT_LAT", str(PLANT[0]))
    monkeypatch.setenv("PLANT_LON", str(PLANT[1]))


async def _session(
    db: AsyncSession,
    worker,
    *,
    state: str | None = None,
    point: tuple[float, float] | None = None,
    accuracy: int | None = None,
    device: WorkerDevice | None = None,
    opened_ago: timedelta = timedelta(hours=1),
    proved_ago: timedelta | None = None,
    proved: bool = True,
    station_code: str | None = None,
    table: str | None = None,
) -> WorkerSession:
    now = now_kyiv()
    row = WorkerSession(
        worker_id=worker.id,
        jti=uuid.uuid4().hex,
        device_label="Chrome на Android",
        created_at=now - opened_ago,
        expires_at=now + timedelta(hours=12),
        proved_at=now - (opened_ago if proved_ago is None else proved_ago) if proved else None,
        proved_station_code=table,
        station_code=station_code,
        geo_state=state,
        geo_lat=point[0] if point else None,
        geo_lon=point[1] if point else None,
        geo_accuracy_m=accuracy,
        device_id=device.id if device else None,
    )
    db.add(row)
    await db.flush()
    return row


async def _device(
    db: AsyncSession, worker, by: str = "first", trusted_ago: timedelta = timedelta(hours=1)
) -> WorkerDevice:
    trusted = now_kyiv() - trusted_ago
    row = WorkerDevice(
        worker_id=worker.id,
        token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
        label="Chrome на Android",
        created_at=trusted,
        last_seen_at=trusted,
        trusted_at=trusted,
        trusted_by=by,
    )
    db.add(row)
    await db.flush()
    return row


async def _read(client, auth_cookie, reader) -> dict:
    resp = await client.get(URL, headers=auth_cookie(reader))
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _rows_of(client, auth_cookie, reader, worker) -> list[dict]:
    body = await _read(client, auth_cookie, reader)
    return [row for row in body["logins"] if row["worker_id"] == worker.id]


async def test_a_far_login_names_the_distance_and_a_near_one_is_not_listed(
    client, db, make_worker, auth_cookie, plant
):
    boss = await make_worker("super_admin")
    far = await make_worker("worker", specialization="welder")
    near = await make_worker("worker", specialization="welder")
    await _session(db, far, state="ok", point=FAR, accuracy=40, table="w1_0")
    await _session(db, near, state="ok", point=PLANT, accuracy=40, table="w1_0")
    await db.commit()

    body = await _read(client, auth_cookie, boss)

    assert body["plant_known"] is True
    assert body["days"] == 14
    assert [row for row in body["logins"] if row["worker_id"] == near.id] == []
    [row] = [row for row in body["logins"] if row["worker_id"] == far.id]
    assert row["place"] == "≈ 3,2 км"
    assert 3100 < row["far_m"] < 3300
    assert row["table"] == "w1_0"
    assert row["device"] == "Chrome на Android"
    assert row["worker_name"] == far.full_name


async def test_the_answer_never_carries_a_persons_coordinates(
    client, db, make_worker, auth_cookie, plant
):
    """The distance is what the chief reads; where somebody's home is, is not."""
    boss = await make_worker("super_admin")
    far = await make_worker("worker", specialization="welder")
    await _session(db, far, state="ok", point=FAR, accuracy=40)
    await db.commit()

    resp = await client.get(URL, headers=auth_cookie(boss))

    assert "48.49" not in resp.text
    [row] = [r for r in resp.json()["logins"] if r["worker_id"] == far.id]
    assert not {"lat", "lon", "geo_lat", "geo_lon", "accuracy_m"} & set(row)


async def test_a_point_inside_its_own_accuracy_of_the_plant_is_not_far(
    client, db, make_worker, auth_cookie, plant
):
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="welder")
    await _session(db, worker, state="ok", point=FAR, accuracy=5000)
    await db.commit()

    assert await _rows_of(client, auth_cookie, boss, worker) == []


@pytest.mark.parametrize(
    ("state", "word"),
    [
        ("denied", "відмовлено"),
        ("unavailable", "немає"),
        ("timeout", "немає"),
        (None, "немає"),
    ],
)
async def test_a_login_with_no_point_says_why(
    client, db, make_worker, auth_cookie, plant, state, word
):
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="welder")
    await _session(db, worker, state=state)
    await db.commit()

    [row] = await _rows_of(client, auth_cookie, boss, worker)
    assert row["place"] == word
    assert row["far_m"] is None


async def test_with_no_plant_point_a_point_is_not_called_far_and_the_screen_is_told(
    client, db, make_worker, auth_cookie, monkeypatch
):
    monkeypatch.delenv("PLANT_LAT", raising=False)
    monkeypatch.delenv("PLANT_LON", raising=False)
    boss = await make_worker("super_admin")
    pointed = await make_worker("worker", specialization="welder")
    refused = await make_worker("worker", specialization="welder")
    await _session(db, pointed, state="ok", point=FAR, accuracy=40)
    await _session(db, refused, state="denied")
    await db.commit()

    body = await _read(client, auth_cookie, boss)

    assert body["plant_known"] is False
    workers = {row["worker_id"] for row in body["logins"]}
    assert refused.id in workers
    assert pointed.id not in workers


async def test_the_kind_says_what_the_reading_came_with(
    client, db, make_worker, auth_cookie, plant
):
    boss = await make_worker("super_admin")
    first = await make_worker("worker", specialization="welder")
    new = await make_worker("worker", specialization="welder")
    known = await make_worker("worker", specialization="welder")
    seated = await make_worker("worker", specialization="welder")
    old_style = await make_worker("worker", specialization="welder")

    await _session(db, first, state="denied", device=await _device(db, first))
    await _session(db, new, state="denied", device=await _device(db, new, by="telegram"))
    # The second session on a phone trusted this week is an ordinary login.
    known_phone = await _device(db, known, trusted_ago=timedelta(days=3))
    await _session(
        db, known, state="ok", point=PLANT, device=known_phone, opened_ago=timedelta(days=3)
    )
    await _session(db, known, state="denied", device=known_phone)
    # A live cookie scanned a table's code an hour after it logged in.
    seat_phone = await _device(db, seated, trusted_ago=timedelta(hours=3))
    await _session(
        db,
        seated,
        state="denied",
        device=seat_phone,
        opened_ago=timedelta(hours=2),
        proved_ago=timedelta(hours=1),
        table="w1_0",
    )
    # A session from before the device table has no phone row to read.
    await _session(db, old_style, state="denied")
    await db.commit()

    kinds = {
        row["worker_id"]: row["kind"] for row in (await _read(client, auth_cookie, boss))["logins"]
    }
    assert kinds[first.id] == "first"
    assert kinds[new.id] == "new_device"
    assert kinds[known.id] == "login"
    assert kinds[seated.id] == "seat"
    assert kinds[old_style.id] == "login"


async def test_a_phone_trusted_before_the_window_is_never_new(
    client, db, make_worker, auth_cookie, plant
):
    """Its first session was pruned or fell out of the window: the rest are logins."""
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="welder")
    phone = await _device(db, worker, trusted_ago=timedelta(days=40))
    await _session(db, worker, state="denied", device=phone)
    await db.commit()

    [row] = await _rows_of(client, auth_cookie, boss, worker)
    assert row["kind"] == "login"


async def test_only_fourteen_days_of_proved_phone_logins_are_read(
    client, db, make_worker, auth_cookie, plant
):
    boss = await make_worker("super_admin")
    old = await make_worker("worker", specialization="welder")
    office = await make_worker("worker", specialization="welder")
    at_table = await make_worker("worker", specialization="welder")
    await _session(db, old, state="denied", opened_ago=timedelta(days=15))
    # A password login proves nothing about the plant and never asks a position.
    await _session(db, office, proved=False)
    # A PIN or a badge at a kiosk is at the table by definition.
    await _session(db, at_table, station_code="w1_0", table="w1_0")
    await db.commit()

    workers = {row["worker_id"] for row in (await _read(client, auth_cookie, boss))["logins"]}
    assert not {old.id, office.id, at_table.id} & workers


async def test_the_list_is_newest_first_and_bounded(
    client, db, make_worker, auth_cookie, plant, monkeypatch
):
    monkeypatch.setattr(worker_devices, "NOT_FROM_PLANT_SHOWN", 2)
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="welder")
    for hours in (3, 1, 2):
        await _session(db, worker, state="denied", opened_ago=timedelta(hours=hours))
    await db.commit()

    body = await _read(client, auth_cookie, boss)

    assert body["truncated"] is True
    assert len(body["logins"]) == 2
    assert body["logins"][0]["at"] > body["logins"][1]["at"]


async def _keeper(db: AsyncSession, make_worker, *, rank: int):
    code = f"post_sk33_{rank}"
    db.add(
        Role(
            code=code,
            label_uk="Посада СК-33",
            rank=rank,
            display_order=942,
            is_builtin=False,
            is_management=False,
            long_session=False,
            is_post_base=True,
        )
    )
    await db.flush()
    db.add(RolePermission(role_code=code, permission_code=Permission.MANAGE_DEVICES.value))
    await db.commit()
    await refresh_roles(db)
    return await make_worker(code)


async def test_an_archived_person_is_marked_and_a_table_reads_as_its_label(
    client, db, make_worker, auth_cookie, plant
):
    boss = await make_worker("super_admin")
    gone = await make_worker("worker", specialization="welder")
    kept = await make_worker("worker", specialization="welder")
    code = f"w_{uuid.uuid4().hex[:10]}"
    db.add(Workplace(code=code, station_kind="welding", label_uk="Зварка 2"))
    await _session(db, gone, state="denied", table=code)
    await _session(db, kept, state="denied", table="no_such_table")
    gone.archived_at = now_kyiv()
    await db.commit()

    [row] = await _rows_of(client, auth_cookie, boss, gone)
    assert row["archived"] is True
    assert row["table"] == "Зварка 2"
    [row] = await _rows_of(client, auth_cookie, boss, kept)
    assert row["archived"] is False
    # A table since removed still says which one it was.
    assert row["table"] == "no_such_table"


async def test_the_route_needs_the_right(client, make_worker, auth_cookie):
    bystander = await make_worker("worker", specialization="welder")
    assert (await client.get(URL, headers=auth_cookie(bystander))).status_code == 403
    assert (await client.get(URL)).status_code == 401


async def test_a_hidden_person_is_dropped_below_the_stealth_gate(
    client, db, make_worker, auth_cookie, plant
):
    """The sibling read's mask: `plant_phones` drops the row, it does not blank it."""
    hidden = await make_worker("worker", specialization="welder", is_hidden=True)
    visible = await make_worker("worker", specialization="welder")
    await _session(db, hidden, state="denied")
    await _session(db, visible, state="denied")
    await db.commit()
    keeper = await _keeper(db, make_worker, rank=4)
    boss = await make_worker("super_admin")

    below = await client.get(URL, headers=auth_cookie(keeper))

    workers = {row["worker_id"] for row in below.json()["logins"]}
    assert visible.id in workers
    assert hidden.id not in workers
    assert hidden.full_name not in below.text
    assert await _rows_of(client, auth_cookie, boss, hidden) != []


async def test_a_superior_is_dropped_by_the_rank_gate(client, db, make_worker, auth_cookie, plant):
    """The sibling read's ladder: nobody reads the logins of somebody above them."""
    keeper = await _keeper(db, make_worker, rank=4)
    above = await make_worker("super_admin")
    await _session(db, above, state="denied")
    await _session(db, keeper, state="denied")
    await db.commit()

    workers = {row["worker_id"] for row in (await _read(client, auth_cookie, keeper))["logins"]}
    assert above.id not in workers
    assert keeper.id in workers


# ---------------------------------------------------------------------------
# The position in a header
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "reading"),
    [
        ("48.4935,35.0462,40,ok", geo_signal.Geo("ok", 48.4935, 35.0462, 40)),
        ("48.4935,35.0462,,ok", geo_signal.Geo("ok", 48.4935, 35.0462, None)),
        (" 48.4935 , 35.0462 , 40 , ok ", geo_signal.Geo("ok", 48.4935, 35.0462, 40)),
        (",,,denied", geo_signal.Geo("denied")),
        (",,,timeout", geo_signal.Geo("timeout")),
        (",,,unavailable", geo_signal.Geo("unavailable")),
    ],
)
def test_the_header_reads_as_a_reading(raw, reading):
    assert geo_signal.from_header(raw) == reading


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        ",,,",
        ",,,ok",
        ",,,spoofed",
        "48.4,35.0",
        "48.4,35.0,40,ok,extra",
        "999,35.0,40,ok",
        "x,y,z,ok",
        "nan,nan,,ok",
        "48.4935,35.0462,40,ok" + " " * 80,
        json.dumps({"lat": 48.4}),
    ],
)
def test_a_header_that_cannot_be_read_is_no_reading(raw):
    assert geo_signal.from_header(raw) is None


def test_the_browser_may_send_the_header_across_origins():
    """Without this a dev stack's preflight refuses every check with a position."""
    cors = next(m for m in app.user_middleware if m.cls.__name__ == "CORSMiddleware")
    assert "X-Geo" in cors.kwargs["allow_headers"]
