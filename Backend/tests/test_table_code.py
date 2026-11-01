"""
The table's one code («СК-23», P-10, D1) and the floor proof it carries («СК-24», D2).

A station draws one rotating code bound to its table. A phone that scans it is
signed in AND seated there in one call -- from 4G, off the plant's network --
because the code is minted only to a kiosk on the LAN and is spent or taken at
a screen that is on its socket now. The second gate, «present today» (D3), and
the recorded position (D4) sit in `tests/test_floor_proof.py`.

The station's socket is a stand-in that records frames: the manager looks the
screen up by its tablet id at the moment of the claim, exactly as it does for
a real socket.
"""

import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

import services.production_service as production
from api.routers import websocket as ws_router
from core.security import FLOOR_PROOF_REFUSAL, create_kiosk_token
from database.models import WorkerSession, Workplace, WorkplaceBinding
from services import table_login
from services.ws_manager import QR_CLAIM_TTL, TABLE_QR_REFRESH_MS, TABLE_QR_TTL, manager

pytestmark = pytest.mark.db

LOGIN = "/api/v1/auth/login"
CHECK = "/api/v1/auth/check"
BIND = "/api/v1/production/bind"
WAN = {"X-Forwarded-For": "203.0.113.7"}
SCREEN = "station-sk23"


class Screen:
    """A station socket that keeps every frame it is sent."""

    def __init__(self) -> None:
        self.frames: list[dict] = []

    async def send_json(self, data: dict) -> None:
        self.frames.append(data)

    def kinds(self) -> list[str]:
        return [frame["type"] for frame in self.frames]


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture
def screen(monkeypatch) -> Screen:
    live = Screen()
    monkeypatch.setitem(manager.tablet_to_ws, SCREEN, live)
    return live


def _phone() -> str:
    return f"+38067{uuid.uuid4().int % 10_000_000:07d}"


async def make_table(db) -> Workplace:
    table = Workplace(
        code=f"t_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(table)
    await db.flush()
    return table


async def table_code(table: Workplace) -> str:
    session_id = f"tq-{uuid.uuid4().hex[:12]}"
    await manager.sessions.assign(session_id, SCREEN, workplace_code=table.code)
    return session_id


async def open_bindings(db, table: Workplace) -> list[WorkplaceBinding]:
    return list(
        (
            await db.execute(
                select(WorkplaceBinding)
                .where(
                    WorkplaceBinding.workplace_id == table.id,
                    WorkplaceBinding.released_at.is_(None),
                )
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def device_row(db, worker_id: int) -> WorkerSession:
    return (
        (
            await db.execute(
                select(WorkerSession)
                .where(WorkerSession.worker_id == worker_id)
                .order_by(WorkerSession.id.desc())
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .first()
    )


# ---------------------------------------------------------------------------
# One scan from 4G: signed in AND seated
# ---------------------------------------------------------------------------


async def test_a_phone_off_the_lan_signs_in_and_takes_the_table_in_one_call(
    client, db, make_worker, screen
):
    phone = _phone()
    welder = await make_worker("worker", specialization="welder", phone=phone)
    table = await make_table(db)
    code = await table_code(table)

    resp = await client.post(LOGIN, json={"session_id": code, "contact_info": phone}, headers=WAN)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["seated"] is True
    assert body["seat"]["result"] == "bound"
    assert body["seat"]["workplace"]["code"] == table.code
    assert body["seat"]["presence"] == "feed_down"
    assert "worker_code" in resp.cookies
    [binding] = await open_bindings(db, table)
    assert binding.worker_id == welder.id
    # The device is proved at that table from this moment.
    row = await device_row(db, welder.id)
    assert row.proved_at is not None
    assert row.proved_station_code == table.code
    # The screen redrew on the claim and was told who sat down; the code is spent.
    assert screen.kinds() == ["qr_claimed", "auth_success"]
    assert screen.frames[1]["seated"] is True
    assert screen.frames[1]["workplace_code"] == table.code
    assert await manager.sessions.get(code) is None


async def test_a_live_cookie_is_seated_by_the_scan_itself(
    client, db, make_worker, device_cookie, screen
):
    welder = await make_worker("worker", specialization="welder")
    phone = await device_cookie(welder)
    table = await make_table(db)
    code = await table_code(table)

    resp = await client.get(CHECK, params={"session_id": code}, headers={**phone, **WAN})

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "success"
    assert resp.json()["seated"] is True
    assert resp.json()["seat"]["result"] == "bound"
    [binding] = await open_bindings(db, table)
    assert binding.worker_id == welder.id
    assert "auth_success" in screen.kinds()


async def test_a_code_older_than_its_minute_is_refused(
    client, db, make_worker, screen, monkeypatch
):
    phone = _phone()
    await make_worker("worker", specialization="welder", phone=phone)
    table = await make_table(db)
    code = await table_code(table)
    later = time.time() + TABLE_QR_TTL + 1
    monkeypatch.setattr(manager.sessions, "_wall_clock", lambda: later)

    resp = await client.post(LOGIN, json={"session_id": code, "contact_info": phone}, headers=WAN)

    assert resp.status_code == 401, resp.text
    assert await open_bindings(db, table) == []


async def test_a_spent_code_is_refused_for_the_second_phone(client, db, make_worker, screen):
    first, second = _phone(), _phone()
    await make_worker("worker", specialization="welder", phone=first)
    await make_worker("worker", specialization="welder", phone=second)
    table = await make_table(db)
    code = await table_code(table)

    taken = await client.post(LOGIN, json={"session_id": code, "contact_info": first}, headers=WAN)
    assert taken.json()["seated"] is True

    again = await client.post(LOGIN, json={"session_id": code, "contact_info": second}, headers=WAN)
    assert again.status_code == 401, again.text
    assert "worker_code" not in again.cookies


async def test_a_code_another_phone_holds_is_used_and_signs_nobody_in(
    client, db, make_worker, device_cookie, screen
):
    holder = await make_worker("worker", specialization="welder")
    newcomer = await make_worker("worker", specialization="welder")
    stranger_phone = _phone()
    stranger = await make_worker("worker", specialization="welder", phone=stranger_phone)
    table = await make_table(db)
    await production.bind_worker(db, holder, table.code)
    code = await table_code(table)

    # The newcomer's phone takes the code and is shown the occupant.
    held = await client.get(
        CHECK, params={"session_id": code}, headers=await device_cookie(newcomer)
    )
    assert held.json()["seat"]["result"] == "occupied"

    # A photo of the same code, sent to somebody else.
    resp = await client.post(
        LOGIN, json={"session_id": code, "contact_info": stranger_phone}, headers=WAN
    )

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == table_login.CODE_USED
    assert "worker_code" not in resp.cookies
    assert await device_row(db, stranger.id) is None


async def test_the_station_redraws_on_the_first_claim_only(client, db, screen):
    table = await make_table(db)
    code = await table_code(table)

    await client.get(CHECK, params={"session_id": code}, headers=WAN)
    await client.get(CHECK, params={"session_id": code}, headers=WAN)

    assert screen.kinds() == ["qr_claimed"]
    assert screen.frames[0]["session_id"] == code


async def test_an_occupied_table_is_taken_by_displace_within_the_claim_window(
    client, db, make_worker, device_cookie, screen
):
    holder = await make_worker("worker", specialization="welder")
    newcomer = await make_worker("worker", specialization="welder")
    other = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    await production.bind_worker(db, holder, table.code)
    code = await table_code(table)
    phone = await device_cookie(newcomer)

    shown = await client.get(CHECK, params={"session_id": code}, headers={**phone, **WAN})
    seat = shown.json()["seat"]
    assert seat["result"] == "occupied"
    assert seat["occupant"]["worker_id"] == holder.id
    assert shown.json()["seated"] is False
    assert QR_CLAIM_TTL > TABLE_QR_TTL

    # Nobody else's device may re-send the same code.
    stolen = await client.post(
        BIND,
        json={"workplace_code": table.code, "session_id": code, "displace": True},
        headers={**await device_cookie(other), **WAN},
    )
    assert stolen.status_code == 409
    assert stolen.json()["detail"] == table_login.CODE_USED

    moved = await client.post(
        BIND,
        json={
            "workplace_code": table.code,
            "session_id": code,
            "displace": True,
            "expected_occupant_id": holder.id,
        },
        headers={**phone, **WAN},
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["data"]["result"] == "bound"
    [binding] = await open_bindings(db, table)
    assert binding.worker_id == newcomer.id


async def test_a_code_from_another_table_seats_nobody_here(
    client, db, make_worker, device_cookie, screen
):
    welder = await make_worker("worker", specialization="welder")
    here, there = await make_table(db), await make_table(db)
    code = await table_code(there)

    resp = await client.post(
        BIND,
        json={"workplace_code": here.code, "session_id": code},
        headers={**await device_cookie(welder), **WAN},
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == table_login.WRONG_TABLE
    assert await open_bindings(db, here) == []


async def test_a_dead_screen_proves_nothing(client, db, make_worker, monkeypatch):
    phone = _phone()
    await make_worker("worker", specialization="welder", phone=phone)
    table = await make_table(db)
    code = await table_code(table)
    monkeypatch.delitem(manager.tablet_to_ws, SCREEN, raising=False)

    resp = await client.post(LOGIN, json={"session_id": code, "contact_info": phone}, headers=WAN)

    assert resp.status_code == 409
    assert resp.json()["detail"] == table_login.SCREEN_GONE
    assert await open_bindings(db, table) == []


async def test_a_bind_without_a_code_needs_a_device_proved_today(
    client, db, make_worker, unproved_cookie
):
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)

    resp = await client.post(
        BIND, json={"workplace_code": table.code}, headers=await unproved_cookie(welder)
    )

    assert resp.status_code == 403
    assert resp.json()["detail"] == FLOOR_PROOF_REFUSAL


# ---------------------------------------------------------------------------
# The station's side of the code: `get_table_qr`
# ---------------------------------------------------------------------------


class _Socket(Screen):
    pass


@pytest.fixture
def kiosk_password(monkeypatch):
    monkeypatch.setenv("KIOSK_PASSWORD", "correct-horse-battery")


async def test_the_station_draws_a_code_for_its_own_table(kiosk_password):
    socket = _Socket()
    cookie = create_kiosk_token(tid="dev-sk23", table="w1_0")

    await ws_router._handle_get_table_qr(socket, {}, cookie)

    [frame] = socket.frames
    assert frame["type"] == "new_table_qr"
    assert frame["workplace_code"] == "w1_0"
    assert frame["ttl"] == TABLE_QR_TTL == 60
    assert frame["refresh_ms"] == TABLE_QR_REFRESH_MS == 30_000
    assert TABLE_QR_REFRESH_MS < TABLE_QR_TTL * 1000
    stored = await manager.sessions.get(frame["session_id"])
    assert stored is not None and stored.workplace_code == "w1_0"


async def test_the_station_never_draws_another_tables_code(kiosk_password):
    socket = _Socket()
    cookie = create_kiosk_token(tid="dev-sk23", table="w1_0")

    await ws_router._handle_get_table_qr(socket, {"workplace_code": "a1_0"}, cookie)

    assert socket.kinds() == ["table_qr_error"]
    assert socket.frames[0]["message"] == ws_router.TABLE_QR_OTHER_TABLE


async def test_a_station_that_knows_no_table_draws_nothing(kiosk_password):
    socket = _Socket()
    cookie = create_kiosk_token(tid="dev-sk23")

    await ws_router._handle_get_table_qr(socket, {}, cookie)

    assert socket.kinds() == ["table_qr_error"]
    assert socket.frames[0]["message"] == ws_router.TABLE_QR_NO_TABLE


async def test_a_claimed_table_code_leaves_the_screens_cap(db):
    """The redraw every 30 s must not evict a code a phone is busy with."""
    table = await make_table(db)
    held = await table_code(table)
    assert await manager.sessions.claim(held) is not None
    for _ in range(8):
        await table_code(table)

    assert await manager.sessions.get(held) is not None


async def test_the_claim_window_outlives_the_codes_minute(db, monkeypatch):
    table = await make_table(db)
    code = await table_code(table)
    assert await manager.sessions.claim(code) is not None
    later = time.time() + TABLE_QR_TTL + 30
    monkeypatch.setattr(manager.sessions, "_wall_clock", lambda: later)

    session, state = await manager.take_session(code, "sid-one")

    assert state == "ok" and session is not None
    assert timedelta(seconds=QR_CLAIM_TTL) > timedelta(seconds=TABLE_QR_TTL)
