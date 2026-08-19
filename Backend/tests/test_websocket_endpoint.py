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

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import WebSocketDisconnect
from sqlalchemy.future import select

from api.routers import websocket as websocket_module
from api.routers.websocket import websocket_endpoint
from core.security import create_access_token, create_kiosk_token
from database.models import PrintLog, Worker
from services.ws_manager import manager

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
                item()
                continue
            return item
        raise WebSocketDisconnect(code=1000)

    async def send_json(self, data: dict):
        self.sent.append(data)


@pytest.fixture(autouse=True)
def clean_manager():
    """The manager is a module-level singleton; no test may inherit its state."""
    yield
    manager.active_connections.clear()
    manager.dashboard_subscribers.clear()
    manager.sessions.clear()
    manager.ws_to_sessions.clear()
    manager.print_grants.clear()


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
    ws = _ScriptedSocket(
        [
            '{"action": "get_qr"}',
            lambda: checked.update(
                # The phone must be able to find THIS tablet by the code it shows.
                live=ws.sent[-1]["session_id"] in manager.sessions,
                owner=manager.sessions[ws.sent[-1]["session_id"]].websocket is ws,
            ),
        ]
    )

    await websocket_endpoint(ws)

    [reply] = ws.sent
    assert reply["type"] == "new_qr"
    # token_urlsafe(12), not a truncated UUID: the session id is the only thing
    # standing between a stranger and an unlocked tablet.
    assert len(reply["session_id"]) >= 16
    assert checked == {"live": True, "owner": True}
    # The endpoint's finally must take the tablet's sessions down with it.
    assert reply["session_id"] not in manager.sessions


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
    director = await make_worker(role="director")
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
    director = await make_worker(role="director")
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
    # password — but no QR session is created for it to phish anyone with.
    assert [m["type"] for m in ws.sent] == ["kiosk_locked"]
    assert manager.sessions == {}


async def test_the_kiosk_cookie_brings_the_qr_back(wired, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    ws = _ScriptedSocket(['{"action": "get_qr"}'], cookies={"kiosk_token": create_kiosk_token()})

    await websocket_endpoint(ws)

    assert [m["type"] for m in ws.sent] == ["new_qr"]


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
