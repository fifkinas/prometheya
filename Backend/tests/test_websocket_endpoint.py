"""
The /ws endpoint: the table's code, dashboard subscription, and what is gone.

The ConnectionManager's bookkeeping is proven by test_ws_manager.py; these
tests pin the endpoint's decisions on top of it — which frames get answered,
who may subscribe to dashboard updates, and, since «СК-9b» (11.11.2026), that
the wall kiosk's two actions are gone: no socket action draws a code bound to
no table, and no socket action prints.

The endpoint takes a plain WebSocket parameter, so a scripted stand-in driven
in the test's own event loop replaces starlette's TestClient: the TestClient
runs the app in a portal thread with its own loop, which cannot share the
test's rolled-back database transaction.
"""

import inspect
import json
import logging
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import WebSocketDisconnect
from sqlalchemy.future import select

import services.ws_manager as ws_manager_module
from api.routers import websocket as websocket_module
from api.routers.websocket import websocket_endpoint
from core.security import create_access_token, create_kiosk_token, kiosk_device_id
from database.models import PrintLog, Worker, Workplace
from services.ws_manager import (
    WS_MAX_MESSAGE_BYTES,
    WS_MAX_MESSAGES_PER_MINUTE,
    manager,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

# The five keys of the `auth_success` frame since «СК-9b», and not one more.
AUTH_SUCCESS_KEYS = {"type", "worker_id", "worker_full_name", "seated", "workplace_code"}

# The table a station cookie in this file is bound to, where no test needs a
# real row behind it.
TABLE = "w1_0"


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


class _ScriptedSocket:
    """
    Plays one screen's side of the conversation.

    Each string in the script is delivered as an incoming frame; a callable is
    executed instead — that is the only way to observe the manager's state
    WHILE the connection is open, before the endpoint's finally sweeps it.
    When the script runs out, the screen "unplugs".
    """

    def __init__(self, script, cookies=None, client_host="192.168.0.50"):
        self._script = list(script)
        self.sent: list[dict] = []
        self.cookies = cookies or {}
        # The LAN gate reads the peer address and headers exactly like the
        # HTTP routes; a kiosk sits on the factory LAN by default.
        self.client = SimpleNamespace(host=client_host, port=4242)
        self.headers: dict[str, str] = {}
        self.closed_with: int | None = None

    async def accept(self):
        pass

    async def close(self, code: int = 1000):
        self.closed_with = code

    async def receive_text(self) -> str:
        while self._script:
            item = self._script.pop(0)
            if callable(item):
                result = item()
                # QR sessions live in Redis now, so looking one up mid-connection
                # is an await. A plain callable still works.
                if inspect.isawaitable(result):
                    await result
                continue
            return item
        raise WebSocketDisconnect(code=1000)

    async def send_json(self, data: dict):
        self.sent.append(data)


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """
    Same medicine as test_ws_manager.py, and needed here for the same reason:
    issuing a QR writes to Redis, the module-level client pools its connections,
    and every test gets its own event loop. A connection left in the pool when
    this test's loop dies is one the NEXT file's identical fixture cannot close
    — it fails with «Event loop is closed» while setting up, and the failure
    lands on a stranger's test rather than on the one that leaked.
    """
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


@pytest.fixture(autouse=True)
def clean_manager():
    """
    The manager is a module-level singleton; no test may inherit its state.

    QR sessions are not swept: they live in Redis under their own TTL, keyed by
    ids no other test uses, and a test run must never flush a shared Redis.
    """
    yield
    manager.active_connections.clear()
    manager.dashboard_subscribers.clear()
    manager.screen_to_ws.clear()
    manager.ws_to_screen.clear()
    manager.topic_subscribers.clear()
    manager.topics_by_socket.clear()
    # The connection accounting behind the per-address cap. Every scripted
    # socket in this file arrives from one address, so a count left behind by a
    # test that never reached the endpoint's `finally` would spend the next
    # test's budget.
    manager.connections_per_ip.clear()
    manager.ws_to_ip.clear()


@pytest.fixture
def wired(db, monkeypatch):
    """Point the endpoint at the test's transaction; record printer jobs."""
    import services.printer_service as printer_service

    queued: list[dict] = []

    class _RecordingQueue:
        async def put(self, item):
            queued.append(item)

    monkeypatch.setattr(websocket_module, "AsyncSessionLocal", lambda: _Handle(db))
    # Anything that queued a label would reach the module's queue, so the
    # recording stand-in is how a test proves nothing did.
    monkeypatch.setattr(printer_service, "print_queue", _RecordingQueue())
    return queued


@pytest.fixture
def drawn(monkeypatch) -> list[tuple[str, str, str | None]]:
    """Every code the store is asked to keep while the test runs."""
    calls: list[tuple[str, str, str | None]] = []
    keep = manager.sessions.assign

    async def recording(session_id, screen_id, workplace_code=None):
        calls.append((session_id, screen_id, workplace_code))
        return await keep(session_id, screen_id, workplace_code)

    monkeypatch.setattr(manager.sessions, "assign", recording)
    return calls


def _cookie_for(worker: Worker) -> dict:
    token = create_access_token({"sub": worker.unique_code}, expires_delta=timedelta(minutes=5))
    return {"worker_code": token}


def _station(table: str = TABLE) -> dict:
    """The kiosk cookie of a station bound to `table` («СК-28»)."""
    return {"kiosk_token": create_kiosk_token(table=table)}


async def test_a_table_code_is_long_random_and_owned_by_this_screen(wired):
    checked = {}

    async def inspect_session():
        # The phone must be able to find THIS screen by the code it shows.
        session = await manager.get_valid_session(ws.sent[-1]["session_id"])
        checked.update(
            live=session is not None,
            owner=session is not None and session.screen_id == manager.ws_to_screen[ws],
            table=session is not None and session.workplace_code == TABLE,
        )

    ws = _ScriptedSocket(['{"action": "get_table_qr"}', inspect_session], cookies=_station())

    await websocket_endpoint(ws)

    [reply] = ws.sent
    assert reply["type"] == "new_table_qr"
    # token_urlsafe(12), not a truncated UUID: the session id is the only thing
    # standing between a stranger and a login at this table.
    assert len(reply["session_id"]) >= 16
    assert checked == {"live": True, "owner": True, "table": True}
    # And the code deliberately outlives the socket: the endpoint's `finally`
    # used to take every code on the wall down with it, which is what made a
    # Wi-Fi blink or a deploy look like «QR-код недійсний» to the shop floor.
    assert await manager.get_valid_session(reply["session_id"]) is not None


async def test_garbage_frames_do_not_kill_the_connection(wired):
    ws = _ScriptedSocket(
        ["{this is not json", '{"action": "pong"}', '{"action": "get_table_qr"}'],
        cookies=_station(),
    )

    await websocket_endpoint(ws)

    # A malformed frame and a pong are both swallowed silently; the station
    # must still get its code afterwards, or nobody signs in at that table.
    assert [m["type"] for m in ws.sent] == ["new_table_qr"]


async def test_dashboard_subscription_refused_without_management_rights(wired, make_worker):
    worker = await make_worker(role="worker")
    checked = {}
    ws = _ScriptedSocket(
        [
            '{"action": "subscribe_dashboard"}',
            lambda: checked.update(subscribed=ws in manager.dashboard_subscribers),
        ],
        cookies=_cookie_for(worker),
    )

    await websocket_endpoint(ws)

    [reply] = ws.sent
    assert reply["type"] == "subscribe_error"
    assert "Потрібен вхід керівника" in reply["message"]
    assert checked == {"subscribed": False}, (
        "even the 'something changed' signal is not for a worker's eyes"
    )


async def test_director_cookie_unlocks_the_dashboard_signal(wired, make_worker):
    director = await make_worker(role="super_admin")
    checked = {}
    ws = _ScriptedSocket(
        [
            '{"action": "subscribe_dashboard"}',
            lambda: checked.update(subscribed=ws in manager.dashboard_subscribers),
        ],
        cookies=_cookie_for(director),
    )

    await websocket_endpoint(ws)

    [reply] = ws.sent
    assert reply == {"type": "subscribed", "topic": "dashboard"}
    assert checked == {"subscribed": True}
    # ...and the subscription must not outlive the socket.
    assert ws not in manager.dashboard_subscribers


async def test_an_anonymous_socket_from_outside_is_rejected(wired):
    # No cookie, WAN address: the handshake is refused before accept() —
    # an internet stranger gets no QR sessions at all.
    ws = _ScriptedSocket(['{"action": "get_table_qr"}'], client_host="203.0.113.7")

    await websocket_endpoint(ws)

    assert ws.closed_with == 1008
    assert ws.sent == []


async def test_an_offsite_director_may_watch_but_gets_no_code(wired, make_worker, drawn):
    director = await make_worker(role="super_admin")
    ws = _ScriptedSocket(
        ['{"action": "get_table_qr"}', '{"action": "subscribe_dashboard"}'],
        # Even a station's own cookie beside the director's: the LAN gate is
        # what refuses, not a missing kiosk.
        cookies={**_cookie_for(director), **_station()},
        client_host="203.0.113.7",
    )

    await websocket_endpoint(ws)

    # The dashboard signal works from home; the code request is silently
    # ignored — issuing one remotely would restart the very login flow the
    # LAN gate exists to prevent.
    assert [m["type"] for m in ws.sent] == ["subscribed"]
    assert drawn == []


# ---------------------------------------------------------------------------
# The kiosk password
#
# The LAN gate above answers "is this device inside the plant". It cannot
# answer "is this device one of OURS" — and inside the plant that is the
# question that matters: any phone on the factory wifi could open a station
# page and show a genuine QR code to whoever walked past. These pin the
# second gate.
# ---------------------------------------------------------------------------

KIOSK_PASSWORD = "correct-horse-battery"


async def test_a_phone_on_the_factory_wifi_gets_no_code(wired, monkeypatch, drawn):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    ws = _ScriptedSocket(['{"action": "get_table_qr"}'])

    await websocket_endpoint(ws)

    # The handshake stands — that is how the station learns to ask for the
    # password — but no QR session is created for it to phish anyone with:
    # a `new_table_qr` frame is the only way one is ever handed out.
    assert [m["type"] for m in ws.sent] == ["kiosk_locked"]
    assert drawn == []


async def test_the_kiosk_cookie_brings_the_code_back(wired, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    ws = _ScriptedSocket(['{"action": "get_table_qr"}'], cookies=_station())

    await websocket_endpoint(ws)

    assert [m["type"] for m in ws.sent] == ["new_table_qr"]


async def test_a_screen_keeps_its_name_across_reconnects(wired, monkeypatch):
    """
    The kiosk cookie carries the device's own id (`tid`), and the server mints
    it. That is what makes a QR code survive a dropped socket: send_auth_success
    addresses the screen, not the connection it happened to be on.

    It is never accepted from the client for the same reason — an id a device
    could name for itself would let any phone on the LAN claim a station's
    name and take delivery of the unlock meant for it.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    station = {"kiosk_token": create_kiosk_token()}
    neighbour = {"kiosk_token": create_kiosk_token()}
    names: list[str] = []

    for cookies in (station, station, neighbour):
        ws = _ScriptedSocket([], cookies=cookies)
        ws._script = [lambda sock=ws: names.append(manager.ws_to_screen[sock])]
        await websocket_endpoint(ws)

    assert names[0] == names[1], "one screen, reconnecting, is still one screen"
    assert names[2] != names[0], "the screen next to it is a different one"


async def test_a_worker_token_moved_into_the_kiosk_cookie_is_not_a_kiosk(
    wired, monkeypatch, make_worker
):
    """A properly signed token is not automatically a kiosk grant."""
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    worker = await make_worker()
    ws = _ScriptedSocket(
        ['{"action": "get_table_qr"}'],
        cookies={"kiosk_token": _cookie_for(worker)["worker_code"]},
    )

    await websocket_endpoint(ws)

    # Same signature, same secret, wrong `typ` — the claim decides, not the
    # name of the cookie the string was found in.
    assert [m["type"] for m in ws.sent] == ["kiosk_locked"]


async def test_a_rotated_password_takes_the_code_back_from_an_open_socket(wired, monkeypatch):
    """
    Kiosk cookies last a year, and this question used to be asked once per
    socket. A screen unlocked at 08:00 went on issuing QR codes at 18:00 on a
    password that had been changed at noon, because nothing on the connection
    ever asked again. The cookie itself cannot change — it is parsed from the
    handshake — so asking again is exactly and only how a revocation on our
    side reaches a connection that is already open.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    cookies = _station()

    def rotate_the_password():
        monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "нове-слово-цеху")

    ws = _ScriptedSocket(
        ['{"action": "get_table_qr"}', rotate_the_password, '{"action": "get_table_qr"}'],
        cookies=cookies,
    )

    await websocket_endpoint(ws)

    assert [m["type"] for m in ws.sent] == ["new_table_qr", "kiosk_locked"]


async def test_a_stale_kiosk_cookie_no_longer_claims_a_screens_name(wired, monkeypatch):
    """
    `kiosk_device_id` checks the signature and the `typ` claim — not
    `kiosk_ver`. So a cookie minted against a password that has since been
    changed still named a real device, and the endpoint handed that name to
    `manager.connect` regardless: the stale device could do nothing else on the
    socket, but it displaced the live screen in `screen_to_ws` and took
    delivery of the unlock meant for it.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    stale = create_kiosk_token()
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "нове-слово-цеху")

    names: list[str] = []
    ws = _ScriptedSocket([], cookies={"kiosk_token": stale})
    ws._script = [lambda: names.append(manager.ws_to_screen[ws])]

    await websocket_endpoint(ws)

    assert names[0] != kiosk_device_id(stale), "a revoked cookie may not name a screen"
    assert names[0].startswith("anon-")


async def test_an_oversized_frame_closes_the_socket(wired):
    # The application's own twin of uvicorn's --ws-max-size, so the cap holds
    # however the process was started. The largest legitimate frame is a few
    # dozen bytes.
    padding = "x" * (WS_MAX_MESSAGE_BYTES + 10)
    ws = _ScriptedSocket([json.dumps({"action": "pong", "pad": padding})])

    await websocket_endpoint(ws)

    assert ws.closed_with == 1009
    assert ws.sent == []


async def test_a_flood_of_frames_closes_the_socket(wired):
    # Malformed frames are counted too: they are the cheapest thing to send,
    # and the loop used to skip past them without charging anything.
    ws = _ScriptedSocket(["not json at all"] * (WS_MAX_MESSAGES_PER_MINUTE + 1))

    await websocket_endpoint(ws)

    assert ws.closed_with == 1008


async def test_one_address_may_not_hold_every_socket(wired, monkeypatch):
    """
    A global cap alone protects the process and not the plant: one machine on
    the LAN could spend the whole budget and leave the station screens unable
    to connect. The refusal happens before `accept()`, and it is 1013 rather
    than the LAN gate's 1008 — this one is temporary, and coming back later is
    exactly what a station does by itself.
    """
    monkeypatch.setattr(ws_manager_module, "WS_MAX_CONNECTIONS_PER_IP", 1)
    refused: list[_ScriptedSocket] = []

    def open_a_second_one():
        second = _ScriptedSocket([])
        refused.append(second)
        return websocket_endpoint(second)

    held = _ScriptedSocket([open_a_second_one])

    await websocket_endpoint(held)

    assert refused[0].closed_with == 1013
    assert refused[0].sent == []


async def test_an_unconfigured_password_opens_only_a_developers_stack(wired):
    """
    With no password in force the gate is locked everywhere but a developer's
    stack that opted in (`KIOSK_OPEN_WITHOUT_PASSWORD=1`, which conftest sets
    for every test and production refuses). On that stack a station draws its
    code without a password.
    """
    ws = _ScriptedSocket(['{"action": "get_table_qr"}'], cookies=_station())

    await websocket_endpoint(ws)

    assert [m["type"] for m in ws.sent] == ["new_table_qr"]


# ---------------------------------------------------------------------------
# What «СК-9b» took away (11.11.2026)
#
# The wall kiosk drew a code bound to no table (`get_qr`) and printed over the
# socket (`print`) under a grant its unlock issued. Both actions are gone with
# the kiosk, and they fall where any unknown action falls: no answer at all.
# ---------------------------------------------------------------------------


async def test_no_socket_action_draws_a_code_without_a_table(wired, monkeypatch, drawn):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    # The strongest socket there is: on the LAN, under a valid kiosk cookie
    # bound to a table — the one that may draw the table's code.
    ws = _ScriptedSocket(['{"action": "get_qr"}'], cookies=_station())

    await websocket_endpoint(ws)

    assert ws.sent == [], "no frame comes back for the retired action"
    assert drawn == [], "and the store holds no new code"


async def test_the_socket_prints_nothing(wired, db, monkeypatch, make_worker):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    worker = await make_worker(full_name="Друкар Тестовий")
    frame = json.dumps(
        {
            "action": "print",
            "worker_id": worker.unique_code,
            "role": "solderer",
            "amount": 3,
            "start_from": 7,
            "print_token": "whatever-a-kiosk-once-held",
        }
    )
    ws = _ScriptedSocket([frame], cookies=_station())

    await websocket_endpoint(ws)

    assert ws.sent == []
    assert wired == [], "nothing may reach the physical printer"
    res = await db.execute(select(PrintLog).where(PrintLog.worker_id == worker.id))
    assert res.scalars().all() == [], "the socket writes no print_logs row"


# ---------------------------------------------------------------------------
# A station draws the table's code and a phone signs in with it
#
# The station page holds a /ws under its kiosk cookie, subscribed to its
# `station:<code>`, and asks for the code on that very socket («СК-9a»,
# «СК-23»). The phone that scans it is signed in AND seated, and the station
# hears exactly who sat down.
# ---------------------------------------------------------------------------


def _phone() -> str:
    return f"+38050{uuid.uuid4().int % 10_000_000:07d}"


async def _make_table(db) -> Workplace:
    table = Workplace(
        code=f"t_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(table)
    await db.flush()
    return table


async def _station_login(client, db, make_worker, monkeypatch, **worker_fields):
    """A station socket draws its table's code; a phone signs in with it mid-connection.

    Returns the frames the station received, the login's answer and the table.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)

    # The seat's own topic push is not what these tests are about.
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)
    table = await _make_table(db)
    phone = _phone()
    await make_worker("worker", specialization="welder", phone=phone, **worker_fields)
    answers = []

    async def phone_signs_in():
        [code] = [m["session_id"] for m in ws.sent if m["type"] == "new_table_qr"]
        answers.append(
            await client.post(
                "/api/v1/auth/login", json={"session_id": code, "contact_info": phone}
            )
        )

    ws = _ScriptedSocket(
        [
            json.dumps({"action": "subscribe", "topic": f"station:{table.code}"}),
            '{"action": "get_table_qr"}',
            phone_signs_in,
        ],
        cookies=_station(table.code),
    )
    await websocket_endpoint(ws)
    return ws.sent, answers[0], table


async def test_a_station_socket_draws_a_code_a_phone_can_sign_in_with(
    wired, client, db, make_worker, monkeypatch
):
    sent, answer, table = await _station_login(
        client, db, make_worker, monkeypatch, full_name="Зварник Станційний"
    )

    assert answer.status_code == 200, answer.text
    assert answer.json()["seated"] is True
    assert [m["type"] for m in sent] == ["subscribed", "new_table_qr", "qr_claimed", "auth_success"]
    frame = sent[-1]
    assert set(frame) == AUTH_SUCCESS_KEYS, "five keys: no day's prints, no print grant"
    assert frame["worker_full_name"] == "Зварник Станційний"
    assert frame["seated"] is True
    assert frame["workplace_code"] == table.code


async def test_a_hidden_worker_is_signed_in_without_a_name_on_the_hall_screen(
    wired, client, db, make_worker, monkeypatch
):
    sent, answer, _ = await _station_login(
        client, db, make_worker, monkeypatch, full_name="Прихований Тестовий", is_hidden=True
    )

    assert answer.status_code == 200, answer.text
    assert sent[-1]["type"] == "auth_success"
    assert set(sent[-1]) == AUTH_SUCCESS_KEYS
    assert sent[-1]["worker_full_name"] == ""
    # «Ж-15c»: the payroll number names him as well as his name does.
    assert sent[-1]["worker_id"] == ""


async def test_the_log_names_the_station_that_showed_the_code(
    wired, client, db, make_worker, monkeypatch, caplog
):
    with caplog.at_level(logging.INFO, logger="prometheya"):
        _, _, table = await _station_login(client, db, make_worker, monkeypatch)

    [line] = [r.getMessage() for r in caplog.records if "QR login" in r.getMessage()]
    assert line.endswith(f"on station:{table.code}")


async def test_a_plain_code_is_spent_and_logged_as_a_screen(
    wired, client, make_worker, monkeypatch, caplog
):
    """
    A code bound to no table can no longer be drawn over the socket, but one
    drawn before «СК-9b» may still be spent after it, and the login tests draw
    the kind through `manager.assign_session`. Such a login still reaches its
    screen, with the same five keys, and the log calls the screen `screen`.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    phone = _phone()
    await make_worker("worker", phone=phone)
    codes: list[str] = []

    async def draw_a_plain_code():
        session = await manager.assign_session(f"qr-{uuid.uuid4().hex}", ws)
        codes.append(session.session_id)

    async def phone_signs_in():
        await client.post(
            "/api/v1/auth/login", json={"session_id": codes[0], "contact_info": phone}
        )

    ws = _ScriptedSocket(
        [draw_a_plain_code, phone_signs_in],
        cookies={"kiosk_token": create_kiosk_token()},
    )
    with caplog.at_level(logging.INFO, logger="prometheya"):
        await websocket_endpoint(ws)

    assert [m["type"] for m in ws.sent] == ["auth_success"]
    assert set(ws.sent[0]) == AUTH_SUCCESS_KEYS
    assert ws.sent[0]["seated"] is False
    [line] = [r.getMessage() for r in caplog.records if "QR login" in r.getMessage()]
    assert line.endswith("on screen")
