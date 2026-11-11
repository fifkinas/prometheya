"""
The floor proof without the plant's network («СК-24», P-11, D2), «present today»
(D3) and the recorded position («СК-25», D4).

Worker phones are off the LAN by design since P-10/P-11. A worker's cookie
reads its own cabinet from anywhere for its 12 h; the routes that ACT on the
floor ask that this device took a fresh table code at a live screen today
(`core.security.require_floor_proof`); a seat by phone also asks «present
today» -- the door, the hand mark, or a feed that is down. The position the
phone reports is stored and shown, never a gate. The kiosk side stays LAN-only.
"""

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from starlette.requests import Request

import services.production_service as production
from api.routers.production import bind_subject
from core import geo_signal
from core.role_registry import refresh_roles
from core.security import FLOOR_PROOF_REFUSAL, cookie_session_subject, create_session_token
from core.sessions import STATION_DAY_STARTS_HOUR, open_session, proved_today, station_day_start
from core.timeutils import now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import (
    Attendance,
    DoorEvent,
    Role,
    Shift,
    WorkerJournalEntry,
    WorkerSession,
    Workplace,
)
from services import presence
from services.presence import NOT_PRESENT_REFUSAL, present_today
from services.production_service import SHIFT_STARTS_HOUR
from services.ws_manager import manager

pytestmark = pytest.mark.db

WAN = {"X-Forwarded-For": "203.0.113.7"}
SCREEN = "station-floor"
CHECK = "/api/v1/auth/check"
BIND = "/api/v1/production/bind"
PLANT = (48.4647, 35.0462)


class Screen:
    def __init__(self) -> None:
        self.frames: list[dict] = []

    async def send_json(self, data: dict) -> None:
        self.frames.append(data)


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture
def screen(monkeypatch) -> Screen:
    live = Screen()
    monkeypatch.setitem(manager.screen_to_ws, SCREEN, live)
    return live


@pytest.fixture
def hik_keys(monkeypatch):
    monkeypatch.setenv("HIK_APP_KEY", "app")
    monkeypatch.setenv("HIK_SECRET_KEY", "secret")


@pytest.fixture
def no_hik_keys(monkeypatch):
    monkeypatch.delenv("HIK_APP_KEY", raising=False)
    monkeypatch.delenv("HIK_SECRET_KEY", raising=False)


async def make_table(db) -> Workplace:
    table = Workplace(
        code=f"f_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(table)
    await db.flush()
    return table


async def table_code(table: Workplace) -> str:
    session_id = f"fq-{uuid.uuid4().hex[:12]}"
    await manager.sessions.assign(session_id, SCREEN, workplace_code=table.code)
    return session_id


async def door(db, worker, direction: str, minutes_ago: int) -> None:
    db.add(
        DoorEvent(
            source="manual",
            external_id=f"sk24-{uuid.uuid4().hex[:12]}",
            occurred_at=now_kyiv() - timedelta(minutes=minutes_ago),
            worker_id=worker.id if worker is not None else None,
            direction=direction,
        )
    )
    await db.flush()


async def hand_mark(db, worker) -> None:
    shift = Shift(date=today_kyiv())
    db.add(shift)
    await db.flush()
    db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9))
    await db.flush()


async def row_of(db, worker_id: int) -> WorkerSession:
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
# «Present today» -- the three branches
# ---------------------------------------------------------------------------


async def test_a_door_entry_counts_as_present(db, make_worker, hik_keys):
    welder = await make_worker("worker")
    await door(db, welder, "in", minutes_ago=30)

    assert await present_today(db, welder) == presence.Presence(True, presence.BY_DOOR)


async def test_in_then_out_is_not_present_while_the_feed_is_alive(db, make_worker, hik_keys):
    welder = await make_worker("worker")
    await door(db, welder, "in", minutes_ago=90)
    await door(db, welder, "out", minutes_ago=20)

    assert await present_today(db, welder) == presence.Presence(False, None)


async def test_the_hand_mark_counts_as_present(db, make_worker, hik_keys):
    welder = await make_worker("worker")
    await door(db, None, "in", minutes_ago=5)  # the feed is alive
    await hand_mark(db, welder)

    assert await present_today(db, welder) == presence.Presence(True, presence.BY_MARK)


async def test_unset_keys_leave_the_gate_open_and_say_so(db, make_worker, no_hik_keys):
    welder = await make_worker("worker")

    assert await present_today(db, welder) == presence.Presence(True, presence.BY_FEED_DOWN)


async def test_a_silent_feed_leaves_the_gate_open(db, make_worker, hik_keys):
    welder = await make_worker("worker")
    # Nobody has passed the door in the two hours before this moment.
    far_ahead = now_kyiv() + timedelta(days=400)

    found = await present_today(db, welder, at=far_ahead)

    assert found == presence.Presence(True, presence.BY_FEED_DOWN)


async def test_a_seat_by_phone_is_refused_for_somebody_not_at_the_plant(
    client, db, make_worker, device_cookie, screen, hik_keys
):
    welder = await make_worker("worker", specialization="welder")
    await door(db, None, "in", minutes_ago=5)  # somebody else; the feed is alive
    table = await make_table(db)
    code = await table_code(table)

    resp = await client.get(
        CHECK, params={"session_id": code}, headers={**await device_cookie(welder), **WAN}
    )

    assert resp.status_code == 200, resp.text
    seat = resp.json()["seat"]
    assert seat["result"] == "refused"
    assert seat["detail"] == NOT_PRESENT_REFUSAL
    assert resp.json()["seated"] is False
    # The station learns nothing of a refused phone.
    assert [f["type"] for f in screen.frames] == ["qr_claimed"]


# ---------------------------------------------------------------------------
# The proof on the acting routes, and the stolen cookie
# ---------------------------------------------------------------------------


async def test_a_stolen_cookie_off_the_lan_reads_its_own_data_and_cannot_act(
    client, db, make_worker, unproved_cookie
):
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    stolen = {**await unproved_cookie(welder), **WAN}

    assert (await client.get("/api/v1/auth/profile", headers=stolen)).status_code == 200
    assert (await client.get("/api/v1/auth/sessions", headers=stolen)).status_code == 200

    bind = await client.post(BIND, json={"workplace_code": table.code}, headers=stolen)
    assert bind.status_code == 403
    assert bind.json()["detail"] == FLOOR_PROOF_REFUSAL
    release = await client.post("/api/v1/production/release", headers=stolen)
    assert release.status_code == 403
    printed = await client.post(
        "/api/v1/print/mobile",
        json={"worker_code": welder.unique_code, "quantity": 1},
        headers=stolen,
    )
    assert printed.status_code == 403
    assert printed.json()["detail"] == FLOOR_PROOF_REFUSAL


async def test_a_device_proved_today_acts_from_anywhere_until_the_station_day_turns(
    client, db, make_worker, device_cookie
):
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    phone = await device_cookie(welder)

    bound = await client.post(BIND, json={"workplace_code": table.code}, headers={**phone, **WAN})
    assert bound.status_code == 200, bound.text
    assert bound.json()["data"]["result"] == "bound"
    assert bound.json()["data"]["presence"] == "feed_down"

    # Yesterday's proof: the station day started at 06:00 and it is from before.
    await db.execute(
        update(WorkerSession)
        .where(WorkerSession.worker_id == welder.id)
        .values(proved_at=station_day_start() - timedelta(minutes=1))
    )
    await db.flush()
    again = await client.post("/api/v1/production/release", headers={**phone, **WAN})
    assert again.status_code == 403
    assert again.json()["detail"] == FLOOR_PROOF_REFUSAL


async def test_the_self_mark_needs_the_proof_and_passes_with_it(
    client, db, make_worker, unproved_cookie, device_cookie
):
    # A bundle that may mark itself and signs in by a code, not a password.
    code = f"floor_{uuid.uuid4().hex[:6]}"
    db.add(Role(code=code, label_uk="Пост з табелем", rank=1, display_order=99, long_session=False))
    await db.flush()
    await refresh_roles(db)
    lead = await make_worker(code, can_mark_self=True)
    body = {"is_present": True, "hours": 9, "minutes": 0}

    refused = await client.put(
        "/api/v1/auth/profile/attendance", json=body, headers={**await unproved_cookie(lead), **WAN}
    )
    assert refused.status_code == 403
    assert refused.json()["detail"] == FLOOR_PROOF_REFUSAL

    marked = await client.put(
        "/api/v1/auth/profile/attendance", json=body, headers={**await device_cookie(lead), **WAN}
    )
    assert marked.status_code == 200, marked.text


async def test_management_is_not_asked_for_the_proof(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    resp = await client.get("/api/v1/auth/check", headers={**auth_cookie(director), **WAN})
    assert resp.status_code == 200
    assert resp.json()["status"] == "success"


async def test_the_kiosk_side_stays_on_the_lan(client):
    for method, path, body in (
        ("post", "/api/v1/auth/station-login", {"payroll_number": "1", "pin": "1234"}),
        ("post", "/api/v1/auth/station-badge", {"badge": "x"}),
        ("post", "/api/v1/auth/kiosk-unlock", {"password": "x"}),
        ("get", "/api/v1/production/station/w1_0", None),
    ):
        call = getattr(client, method)
        resp = await (call(path, json=body, headers=WAN) if body else call(path, headers=WAN))
        assert resp.status_code == 403, (path, resp.status_code, resp.text)


# ---------------------------------------------------------------------------
# Rate keys per code and per device
# ---------------------------------------------------------------------------


def _request(body: dict | None, cookie: str | None = None) -> Request:
    raw = json.dumps(body).encode() if body is not None else b""
    headers = [(b"content-type", b"application/json")]
    if cookie:
        headers.append((b"cookie", f"worker_code={cookie}".encode()))

    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": headers,
        "client": ("203.0.113.7", 1),
        "query_string": b"",
    }
    return Request(scope, receive)


async def test_the_bind_counts_per_code_then_per_device(db, make_worker):
    welder = await make_worker("worker")
    jti = await open_session(db, welder, None, timedelta(hours=12))
    token = create_session_token(welder, timedelta(hours=12), session_id=jti)

    assert await bind_subject(_request({"session_id": "abc"}, token)) == "qr:abc"
    assert await bind_subject(_request({"workplace_code": "w1_0"}, token)) == f"sid:{jti}"
    assert cookie_session_subject(_request(None, token)) == f"sid:{jti}"
    assert cookie_session_subject(_request(None)) == "203.0.113.7"


# ---------------------------------------------------------------------------
# The position: recorded, shown, never a gate
# ---------------------------------------------------------------------------


async def test_the_position_is_recorded_with_the_claim_and_shown_as_far(
    client, db, make_worker, device_cookie, screen, monkeypatch
):
    monkeypatch.setenv("PLANT_LAT", str(PLANT[0]))
    monkeypatch.setenv("PLANT_LON", str(PLANT[1]))
    welder = await make_worker("worker", specialization="welder")
    phone = {**await device_cookie(welder), **WAN}
    table = await make_table(db)
    code = await table_code(table)

    resp = await client.get(
        CHECK,
        params={
            "session_id": code,
            "geo_lat": "48.4935",
            "geo_lon": "35.0462",
            "geo_accuracy_m": "40",
        },
        headers=phone,
    )

    assert resp.json()["seated"] is True
    row = await row_of(db, welder.id)
    assert (row.geo_state, row.geo_accuracy_m) == ("ok", 40)
    listed = await client.get("/api/v1/auth/sessions", headers=phone)
    [mine] = [s for s in listed.json()["sessions"] if s["is_current"]]
    assert mine["place_line"] == "вхід не з заводу (≈ 3,2 км)"
    assert mine["proved_station_code"] == table.code
    journal = (
        (
            await db.execute(
                select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == welder.id)
            )
        )
        .scalars()
        .all()
    )
    assert any("вхід не з заводу" in line.details for line in journal)


async def test_the_position_rides_a_header_and_the_url_stays_clean(
    client, db, make_worker, device_cookie, screen, monkeypatch
):
    """«СК-33»: nginx and uvicorn log the path with its query, never a header."""
    monkeypatch.setenv("PLANT_LAT", str(PLANT[0]))
    monkeypatch.setenv("PLANT_LON", str(PLANT[1]))
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    code = await table_code(table)

    resp = await client.get(
        CHECK,
        params={"session_id": code},
        headers={
            **await device_cookie(welder),
            **WAN,
            "X-Geo": "48.4935,35.0462,40,ok",
        },
    )

    assert resp.json()["seated"] is True
    row = await row_of(db, welder.id)
    assert (row.geo_state, row.geo_accuracy_m) == ("ok", 40)
    assert (row.geo_lat, row.geo_lon) == (48.4935, 35.0462)


async def test_the_header_is_read_before_the_query_of_a_tab_from_the_last_deploy(
    client, db, make_worker, device_cookie, screen
):
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    code = await table_code(table)

    await client.get(
        CHECK,
        params={"session_id": code, "geo_state": "timeout"},
        headers={**await device_cookie(welder), **WAN, "X-Geo": ",,,denied"},
    )

    assert (await row_of(db, welder.id)).geo_state == "denied"


async def test_a_header_past_the_limit_is_no_reading_and_no_refusal(
    client, db, make_worker, device_cookie, screen
):
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    code = await table_code(table)

    resp = await client.get(
        CHECK,
        params={"session_id": code},
        headers={**await device_cookie(welder), **WAN, "X-Geo": "1" * 500},
    )

    assert resp.status_code == 200
    assert resp.json()["seated"] is True
    assert (await row_of(db, welder.id)).geo_state is None


async def test_a_refused_position_is_recorded_and_blocks_nothing(
    client, db, make_worker, device_cookie, screen
):
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    code = await table_code(table)

    resp = await client.get(
        CHECK,
        params={"session_id": code, "geo_state": "denied"},
        headers={**await device_cookie(welder), **WAN},
    )

    assert resp.json()["seated"] is True
    assert (await row_of(db, welder.id)).geo_state == "denied"


async def test_garbage_for_a_position_is_no_reading_and_no_refusal(
    client, db, make_worker, device_cookie, screen
):
    welder = await make_worker("worker", specialization="welder")
    table = await make_table(db)
    code = await table_code(table)

    resp = await client.get(
        CHECK,
        params={"session_id": code, "geo_lat": "999", "geo_lon": "x", "geo_state": "spoofed"},
        headers={**await device_cookie(welder), **WAN},
    )

    assert resp.status_code == 200
    assert resp.json()["seated"] is True
    assert (await row_of(db, welder.id)).geo_state is None


def test_the_place_line_says_only_what_matters(monkeypatch):
    monkeypatch.delenv("PLANT_LAT", raising=False)
    monkeypatch.delenv("PLANT_LON", raising=False)
    assert geo_signal.place_line("ok", 50.45, 30.52, 20) is None  # no plant, nothing said
    assert geo_signal.place_line("denied", None, None, None) == "геопозиція: відмовлено"
    monkeypatch.setenv("PLANT_LAT", str(PLANT[0]))
    monkeypatch.setenv("PLANT_LON", str(PLANT[1]))
    assert geo_signal.place_line("ok", PLANT[0], PLANT[1], 30) is None
    # 250 m away with 100 m accuracy is inside 300 m + accuracy.
    assert geo_signal.place_line("ok", PLANT[0] + 0.00225, PLANT[1], 100) is None
    assert (
        geo_signal.place_line("ok", PLANT[0] + 0.0045, PLANT[1], 10) == "вхід не з заводу (≈ 500 м)"
    )
    assert geo_signal.place_line("timeout", None, None, None) is None
    assert geo_signal.parse({"lat": 91, "lon": 0}) is None
    assert geo_signal.parse({"state": "denied"}) == geo_signal.Geo(state="denied")


# ---------------------------------------------------------------------------
# The station day
# ---------------------------------------------------------------------------


def test_the_station_day_is_the_shift_day():
    assert STATION_DAY_STARTS_HOUR == SHIFT_STARTS_HOUR


def test_a_proof_from_before_six_belongs_to_yesterday():
    today = start_of_day_kyiv(today_kyiv())
    six = today + timedelta(hours=STATION_DAY_STARTS_HOUR)
    assert not proved_today(six - timedelta(minutes=1), at=six + timedelta(minutes=1))
    assert proved_today(six + timedelta(minutes=1), at=six + timedelta(hours=10))
    # Before six in the morning the station day is still yesterday's.
    assert proved_today(six - timedelta(hours=3), at=six - timedelta(minutes=5))
    assert proved_today(None) is False


async def test_a_pin_at_the_kiosk_is_born_proved(db, make_worker):
    from services.station_pin import open_station_session

    welder = await make_worker("worker")
    jti = await open_station_session(db, welder, None, "w1_0")  # type: ignore[arg-type]
    await db.flush()
    row = (await db.execute(select(WorkerSession).where(WorkerSession.jti == jti))).scalar_one()
    assert row.proved_station_code == "w1_0"
    assert row.proved_at is not None
    assert production.SHIFT_STARTS_HOUR == STATION_DAY_STARTS_HOUR
