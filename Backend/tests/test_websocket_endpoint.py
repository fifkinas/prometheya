"""
The tablet's /ws endpoint: QR issuing, dashboard subscription, guarded printing.

The ConnectionManager's bookkeeping is proven by test_ws_manager.py; these
tests pin the endpoint's decisions on top of it — which frames get answered,
who may subscribe to dashboard updates, and that a label never prints without
the grant issued by a real QR scan.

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
from database.models import PrintLog, Worker
from services.ws_manager import (
    WS_MAX_MESSAGE_BYTES,
    WS_MAX_MESSAGES_PER_MINUTE,
    manager,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


class _ScriptedSocket:
    """
    Plays one tablet's side of the conversation.

    Each string in the script is delivered as an incoming frame; a callable is
    executed instead — that is the only way to observe the manager's state
    WHILE the connection is open, before the endpoint's finally sweeps it.
    When the script runs out, the tablet "unplugs".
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
    manager.tablet_to_ws.clear()
    manager.ws_to_tablet.clear()
    manager.print_grants.clear()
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
    # The endpoint imports print_queue late, at the moment of the print action,
    # so patching the source module is enough.
    monkeypatch.setattr(printer_service, "print_queue", _RecordingQueue())
    return queued


def _cookie_for(worker: Worker) -> dict:
    token = create_access_token({"sub": worker.unique_code}, expires_delta=timedelta(minutes=5))
    return {"worker_code": token}


async def test_get_qr_registers_a_long_random_session(wired):
    checked = {}

    async def inspect_session():
        # The phone must be able to find THIS tablet by the code it shows.
        session = await manager.get_valid_session(ws.sent[-1]["session_id"])
        checked.update(
            live=session is not None,
            owner=session is not None and session.tablet_id == manager.ws_to_tablet[ws],
        )

    ws = _ScriptedSocket(['{"action": "get_qr"}', inspect_session])

    await websocket_endpoint(ws)

    [reply] = ws.sent
    assert reply["type"] == "new_qr"
    # token_urlsafe(12), not a truncated UUID: the session id is the only thing
    # standing between a stranger and an unlocked tablet.
    assert len(reply["session_id"]) >= 16
    assert checked == {"live": True, "owner": True}
    # And the code deliberately outlives the socket: the endpoint's `finally`
    # used to take every code on the wall down with it, which is what made a
    # Wi-Fi blink or a deploy look like «QR-код недійсний» to the shop floor.
    assert await manager.get_valid_session(reply["session_id"]) is not None


async def test_garbage_frames_do_not_kill_the_connection(wired):
    ws = _ScriptedSocket(["{this is not json", '{"action": "pong"}', '{"action": "get_qr"}'])

    await websocket_endpoint(ws)

    # A malformed frame and a pong are both swallowed silently; the kiosk
    # must still get its QR afterwards, or the wall tablet goes dark.
    assert [m["type"] for m in ws.sent] == ["new_qr"]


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


async def test_print_with_a_forged_token_is_refused(wired, db, make_worker):
    worker = await make_worker()
    frame = json.dumps(
        {
            "action": "print",
            "worker_id": worker.unique_code,
            "role": "solderer",
            "amount": 2,
            "print_token": "forged-token",
        }
    )
    ws = _ScriptedSocket([frame])

    await websocket_endpoint(ws)

    # Before the grant existed, anyone on the plant network could queue a
    # thousand labels under someone else's payroll number from an open /ws.
    [reply] = ws.sent
    assert reply["type"] == "print_error"
    assert "Відскануйте QR-код ще раз" in reply["message"]
    assert wired == [], "nothing may reach the physical printer"
    res = await db.execute(select(PrintLog).where(PrintLog.worker_id == worker.id))
    assert res.scalars().all() == [], "a refused print must leave no log row"


async def test_print_with_a_broken_payload_reports_a_data_error(wired, make_worker):
    worker = await make_worker()
    frame = json.dumps(
        {"action": "print", "worker_id": worker.unique_code, "role": "solderer", "amount": 0}
    )
    ws = _ScriptedSocket([frame])

    await websocket_endpoint(ws)

    [reply] = ws.sent
    assert reply["type"] == "print_error"
    assert "Помилка даних" in reply["message"]
    assert wired == []


async def test_an_anonymous_socket_from_outside_is_rejected(wired):
    # No cookie, WAN address: the handshake is refused before accept() —
    # an internet stranger gets no QR sessions and no print queue.
    ws = _ScriptedSocket(['{"action": "get_qr"}'], client_host="203.0.113.7")

    await websocket_endpoint(ws)

    assert ws.closed_with == 1008
    assert ws.sent == []


async def test_an_offsite_director_may_watch_but_gets_no_qr(wired, make_worker):
    director = await make_worker(role="super_admin")
    ws = _ScriptedSocket(
        ['{"action": "get_qr"}', '{"action": "subscribe_dashboard"}'],
        cookies=_cookie_for(director),
        client_host="203.0.113.7",
    )

    await websocket_endpoint(ws)

    # The dashboard signal works from home; the QR request is silently
    # ignored — issuing one remotely would restart the very login flow the
    # LAN gate exists to prevent.
    assert [m["type"] for m in ws.sent] == ["subscribed"]


# ---------------------------------------------------------------------------
# The kiosk password
#
# The LAN gate above answers "is this device inside the plant". It cannot
# answer "is this device one of OURS" — and inside the plant that is the
# question that matters: any phone on the factory wifi could open /tablet,
# show a genuine QR code, and print under the payroll number of whoever
# scanned it. These pin the second gate.
# ---------------------------------------------------------------------------

KIOSK_PASSWORD = "correct-horse-battery"


async def test_a_phone_on_the_factory_wifi_gets_no_qr(wired, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    ws = _ScriptedSocket(['{"action": "get_qr"}'])

    await websocket_endpoint(ws)

    # The handshake stands — that is how the tablet learns to ask for the
    # password — but no QR session is created for it to phish anyone with:
    # a `new_qr` frame is the only way one is ever handed out.
    assert [m["type"] for m in ws.sent] == ["kiosk_locked"]


async def test_the_kiosk_cookie_brings_the_qr_back(wired, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    ws = _ScriptedSocket(['{"action": "get_qr"}'], cookies={"kiosk_token": create_kiosk_token()})

    await websocket_endpoint(ws)

    assert [m["type"] for m in ws.sent] == ["new_qr"]


async def test_a_tablet_keeps_its_name_across_reconnects(wired, monkeypatch):
    """
    The kiosk cookie carries the tablet's own id (`tid`), and the server mints
    it. That is what makes a QR code survive a dropped socket: send_auth_success
    addresses the tablet, not the connection it happened to be on.

    It is never accepted from the client for the same reason — an id a device
    could name for itself would let any phone on the LAN claim a wall tablet's
    name and take delivery of the unlock meant for it.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    tablet = {"kiosk_token": create_kiosk_token()}
    neighbour = {"kiosk_token": create_kiosk_token()}
    names: list[str] = []

    for cookies in (tablet, tablet, neighbour):
        ws = _ScriptedSocket([], cookies=cookies)
        ws._script = [lambda sock=ws: names.append(manager.ws_to_tablet[sock])]
        await websocket_endpoint(ws)

    assert names[0] == names[1], "one tablet, reconnecting, is still one tablet"
    assert names[2] != names[0], "the tablet next to it is a different one"


async def test_a_worker_token_moved_into_the_kiosk_cookie_is_not_a_kiosk(
    wired, monkeypatch, make_worker
):
    """A properly signed token is not automatically a kiosk grant."""
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    worker = await make_worker()
    ws = _ScriptedSocket(
        ['{"action": "get_qr"}'],
        cookies={"kiosk_token": _cookie_for(worker)["worker_code"]},
    )

    await websocket_endpoint(ws)

    # Same signature, same secret, wrong `typ` — the claim decides, not the
    # name of the cookie the string was found in.
    assert [m["type"] for m in ws.sent] == ["kiosk_locked"]


async def test_printing_needs_the_kiosk_cookie_even_with_a_real_grant(
    wired, db, monkeypatch, make_worker
):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    worker = await make_worker()
    token = manager.issue_print_grant(worker.unique_code)
    frame = json.dumps(
        {
            "action": "print",
            "worker_id": worker.unique_code,
            "role": "solderer",
            "amount": 3,
            "print_token": token,
        }
    )
    ws = _ScriptedSocket([frame])

    await websocket_endpoint(ws)

    # A grant proves a worker scanned something; it does not prove they
    # scanned OUR tablet. Both gates, or nothing prints.
    assert [m["type"] for m in ws.sent] == ["kiosk_locked"]
    assert wired == []
    res = await db.execute(select(PrintLog).where(PrintLog.worker_id == worker.id))
    assert res.scalars().all() == []


async def test_a_rotated_password_takes_the_grant_back_from_an_open_socket(wired, monkeypatch):
    """
    Kiosk cookies last a year, and this question used to be asked once per
    socket. A tablet unlocked at 08:00 went on issuing QR codes at 18:00 on a
    password that had been changed at noon, because nothing on the connection
    ever asked again. The cookie itself cannot change — it is parsed from the
    handshake — so asking again is exactly and only how a revocation on our
    side reaches a connection that is already open.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    cookies = {"kiosk_token": create_kiosk_token()}

    def rotate_the_password():
        monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "нове-слово-цеху")

    ws = _ScriptedSocket(
        ['{"action": "get_qr"}', rotate_the_password, '{"action": "get_qr"}'], cookies=cookies
    )

    await websocket_endpoint(ws)

    assert [m["type"] for m in ws.sent] == ["new_qr", "kiosk_locked"]


async def test_a_stale_kiosk_cookie_no_longer_claims_a_tablets_name(wired, monkeypatch):
    """
    `kiosk_device_id` checks the signature and the `typ` claim — not
    `kiosk_ver`. So a cookie minted against a password that has since been
    changed still named a real tablet, and the endpoint handed that name to
    `manager.connect` regardless: the stale device could do nothing else on the
    socket, but it displaced the live tablet in `tablet_to_ws` and took
    delivery of the unlock meant for it.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    stale = create_kiosk_token()
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "нове-слово-цеху")

    names: list[str] = []
    ws = _ScriptedSocket([], cookies={"kiosk_token": stale})
    ws._script = [lambda: names.append(manager.ws_to_tablet[ws])]

    await websocket_endpoint(ws)

    assert names[0] != kiosk_device_id(stale), "a revoked cookie may not name a tablet"
    assert names[0].startswith("anon-")


async def test_an_oversized_frame_closes_the_socket(wired):
    # The application's own twin of uvicorn's --ws-max-size, so the cap holds
    # however the process was started. The largest legitimate frame is a print
    # payload of a few hundred bytes.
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
    the LAN could spend the whole budget and leave the wall tablets unable to
    connect. The refusal happens before `accept()`, and it is 1013 rather than
    the LAN gate's 1008 — this one is temporary, and coming back later is
    exactly what the tablet does by itself.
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


async def test_an_unconfigured_password_leaves_the_plant_printing(wired):
    """
    Deliberately fail-open, and main.py logs CRITICAL about it on every boot.
    A variable nobody got round to setting must not stop the shop floor —
    it just leaves the plant with the LAN gate alone, as before.
    """
    ws = _ScriptedSocket(['{"action": "get_qr"}'])

    await websocket_endpoint(ws)

    assert [m["type"] for m in ws.sent] == ["new_qr"]


async def test_print_with_a_real_grant_logs_and_queues_the_labels(wired, db, make_worker):
    worker = await make_worker(full_name="Друкар Тестовий")
    # What send_auth_success does at the moment the QR unlocks the tablet.
    token = manager.issue_print_grant(worker.unique_code)
    frame = json.dumps(
        {
            "action": "print",
            "worker_id": worker.unique_code,
            "role": "solderer",
            "amount": 3,
            "start_from": 7,
            "print_token": token,
        }
    )
    ws = _ScriptedSocket([frame])

    await websocket_endpoint(ws)

    [reply] = ws.sent
    assert reply["type"] == "print_processing"
    assert "Друкар Тестовий" in reply["message"]

    [job] = wired
    assert job["worker_name"] == "Друкар Тестовий"
    assert job["unique_code"] == worker.unique_code
    assert job["amount"] == 3
    assert job["start_from"] == 7, "the counter continues from today's prints, never restarts"

    # The log row is what feeds today_prints pre-fill on the next QR scan.
    res = await db.execute(select(PrintLog).where(PrintLog.worker_id == worker.id))
    log = res.scalar_one()
    assert job["log_id"] == log.id


# ---------------------------------------------------------------------------
# The station page draws the login code too («СК-9a», 24.10.2026)
#
# The wall kiosk was the only screen that asked for a QR session, so retiring
# it would have ended phone logins. The station page holds a /ws under the same
# kiosk cookie, subscribed to its `station:<code>`, and asks for the code on
# that very socket — no new endpoint, no new Redis shape.
# ---------------------------------------------------------------------------


def _phone() -> str:
    return f"+38050{uuid.uuid4().int % 10_000_000:07d}"


async def _station_login(client, make_worker, monkeypatch, **worker_fields):
    """A station socket draws a code; a phone signs in with it mid-connection.

    Returns the frames the station received and the login's answer.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    phone = _phone()
    await make_worker("worker", phone=phone, **worker_fields)
    answers = []

    async def phone_signs_in():
        [code] = [m["session_id"] for m in ws.sent if m["type"] == "new_qr"]
        answers.append(
            await client.post(
                "/api/v1/auth/login", json={"session_id": code, "contact_info": phone}
            )
        )

    ws = _ScriptedSocket(
        [
            '{"action": "subscribe", "topic": "station:weld_1"}',
            '{"action": "get_qr"}',
            phone_signs_in,
        ],
        cookies={"kiosk_token": create_kiosk_token()},
    )
    await websocket_endpoint(ws)
    return ws.sent, answers[0]


async def test_a_station_socket_draws_a_code_a_phone_can_sign_in_with(
    wired, client, make_worker, monkeypatch
):
    sent, answer = await _station_login(
        client, make_worker, monkeypatch, full_name="Зварник Станційний"
    )

    assert answer.status_code == 200, answer.text
    assert [m["type"] for m in sent] == ["subscribed", "new_qr", "auth_success"]
    assert sent[-1]["worker_full_name"] == "Зварник Станційний"


async def test_a_hidden_worker_is_signed_in_without_a_name_on_the_hall_screen(
    wired, client, make_worker, monkeypatch
):
    sent, answer = await _station_login(
        client, make_worker, monkeypatch, full_name="Прихований Тестовий", is_hidden=True
    )

    assert answer.status_code == 200, answer.text
    assert sent[-1]["type"] == "auth_success"
    assert sent[-1]["worker_full_name"] == ""


async def test_the_log_names_the_station_that_showed_the_code(
    wired, client, make_worker, monkeypatch, caplog
):
    with caplog.at_level(logging.INFO, logger="prometheya"):
        await _station_login(client, make_worker, monkeypatch)

    [line] = [r.getMessage() for r in caplog.records if "QR login" in r.getMessage()]
    assert line.endswith("on station:weld_1")


async def test_the_wall_kiosk_is_logged_as_a_tablet(
    wired, client, make_worker, monkeypatch, caplog
):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    phone = _phone()
    await make_worker("worker", phone=phone)

    async def phone_signs_in():
        code = ws.sent[-1]["session_id"]
        await client.post("/api/v1/auth/login", json={"session_id": code, "contact_info": phone})

    ws = _ScriptedSocket(
        ['{"action": "get_qr"}', phone_signs_in],
        cookies={"kiosk_token": create_kiosk_token()},
    )
    with caplog.at_level(logging.INFO, logger="prometheya"):
        await websocket_endpoint(ws)

    assert [m["type"] for m in ws.sent] == ["new_qr", "auth_success"]
    [line] = [r.getMessage() for r in caplog.records if "QR login" in r.getMessage()]
    assert line.endswith("on tablet")
