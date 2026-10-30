"""
The topic channels of batch «З» on /ws: `station:<code>` and `production`.

Two halves, as in the code. The manager's coalescing is driven directly, with
a clock the test moves and a sleep the test releases, so the 2 s window is
exercised without waiting it out. The endpoint's gate is driven through a
scripted socket, as in test_websocket_endpoint.py and for the reason given
there: the TestClient's portal thread cannot share the test's rolled-back
transaction.
"""

import asyncio
import inspect
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import WebSocketDisconnect

import services.ws_manager as wm
from api.routers import websocket as websocket_module
from api.routers.websocket import websocket_endpoint
from core.security import create_access_token, create_kiosk_token
from services.changes import app_version
from services.ws_manager import manager

# «СК-21»: every `subscribed` carries the running build.
BUILD = app_version()

KIOSK_PASSWORD = "correct-horse-battery"

OFF_LAN = (
    "Ця станція приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi станції."
)
LOCKED = "Станцію заблоковано. Введіть пароль планшета."
STALE_COOKIE = "Пароль планшета змінено. Попросіть бригадира ввести новий."


def update(topic: str, reason: str) -> dict:
    return {"type": "topic_update", "topic": topic, "reason": reason}


# --------------------------------------------------------------------------
# The manager: fan-out and the coalescing window
# --------------------------------------------------------------------------


class FakeWS:
    """A socket that remembers everything it was sent."""

    def __init__(self, dead: bool = False):
        self.sent: list[dict] = []
        self.dead = dead

    async def accept(self):
        pass

    async def send_json(self, data):
        if self.dead:
            raise RuntimeError("the socket is dead")
        self.sent.append(data)

    def __hash__(self):
        return id(self)


class Window:
    """A clock the test moves by hand, and a sleep the test releases by hand."""

    def __init__(self):
        self.now = 1000.0
        self.slept: list[float] = []
        self.release = asyncio.Event()

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.slept.append(delay)
        await self.release.wait()
        self.now += delay


@pytest.fixture
def window():
    return Window()


@pytest.fixture
def topics(window):
    fresh = wm.ConnectionManager()
    fresh._monotonic = window.monotonic
    fresh._sleep = window.sleep
    return fresh


async def test_two_changes_inside_the_window_make_one_push_now_and_one_at_its_end(topics, window):
    ws = FakeWS()
    await topics.connect(ws)
    topics.subscribe_topic(ws, "station:weld_1")

    await topics.notify_topic("station:weld_1", "scan")
    window.now += 0.5
    await topics.notify_topic("station:weld_1", "binding")
    window.now += 0.3
    await topics.notify_topic("station:weld_1", "units")

    # The first change of a quiet window goes out at once; the other two wait.
    assert ws.sent == [update("station:weld_1", "scan")]

    trailing = topics.topic_trailing["station:weld_1"]
    window.release.set()
    await trailing

    # One trailing push for both, at the window's end, with the newest reason.
    assert ws.sent == [update("station:weld_1", "scan"), update("station:weld_1", "units")]
    # Scheduled by the second change, 0.5 s into the window: 1.5 s remained.
    assert window.slept == [pytest.approx(1.5)]
    assert topics.topic_trailing == {}
    assert topics.topic_pending == {}


async def test_the_trailing_push_opens_a_window_of_its_own(topics, window):
    ws = FakeWS()
    await topics.connect(ws)
    topics.subscribe_topic(ws, "production")
    window.release.set()

    await topics.notify_topic("production", "scan")
    window.now += 1.0
    await topics.notify_topic("production", "scan")
    await topics.topic_trailing["production"]
    assert len(ws.sent) == 2

    # 0.1 s after the trailing push: still inside a window, so deferred again.
    window.now += 0.1
    await topics.notify_topic("production", "defect")
    assert len(ws.sent) == 2
    await topics.topic_trailing["production"]

    assert ws.sent[-1] == update("production", "defect")
    assert window.slept == [pytest.approx(1.0), pytest.approx(1.9)]


async def test_a_change_after_a_quiet_window_goes_out_at_once(topics, window):
    ws = FakeWS()
    await topics.connect(ws)
    topics.subscribe_topic(ws, "production")

    await topics.notify_topic("production", "scan")
    window.now += 2.0
    await topics.notify_topic("production", "current_battery")

    assert ws.sent == [update("production", "scan"), update("production", "current_battery")]
    assert topics.topic_trailing == {}


async def test_a_push_reaches_only_its_own_topic(topics):
    welding, testing, panel = FakeWS(), FakeWS(), FakeWS()
    for ws in (welding, testing, panel):
        await topics.connect(ws)
    topics.subscribe_topic(welding, "station:weld_1")
    topics.subscribe_topic(testing, "station:test_1")
    topics.subscribe_topic(panel, "production")

    await topics.notify_topic("station:weld_1", "scan")

    assert welding.sent == [update("station:weld_1", "scan")]
    assert testing.sent == []
    assert panel.sent == []


async def test_notify_topic_without_subscribers_is_a_no_op(topics):
    await topics.notify_topic("station:weld_1", "scan")

    assert topics.topic_subscribers == {}
    assert topics.topic_last_sent == {}
    assert topics.topic_trailing == {}


async def test_disconnect_removes_the_socket_from_every_topic(topics):
    leaving, staying = FakeWS(), FakeWS()
    await topics.connect(leaving)
    await topics.connect(staying)
    topics.subscribe_topic(leaving, "station:weld_1")
    topics.subscribe_topic(leaving, "production")
    topics.subscribe_topic(staying, "production")

    topics.disconnect(leaving)

    # A topic whose last subscriber left is gone, not kept as an empty set.
    assert "station:weld_1" not in topics.topic_subscribers
    assert topics.topic_subscribers["production"] == {staying}

    await topics.notify_topic("production", "binding")
    assert leaving.sent == []
    assert staying.sent == [update("production", "binding")]


async def test_one_socket_holds_at_most_the_capped_number_of_topics(topics):
    ws, other = FakeWS(), FakeWS()
    await topics.connect(ws)
    await topics.connect(other)
    held = [f"station:t{i}" for i in range(wm.WS_MAX_TOPICS_PER_SOCKET)]
    for topic in held:
        assert topics.subscribe_topic(ws, topic) is True

    # One more is refused and leaves no trace; asking again for a topic the
    # socket already holds is not counted against it.
    assert topics.subscribe_topic(ws, "station:one_too_many") is False
    assert "station:one_too_many" not in topics.topic_subscribers
    assert topics.subscribe_topic(ws, held[0]) is True
    # The cap is per socket, not per plant.
    assert topics.subscribe_topic(other, "station:one_too_many") is True

    topics.disconnect(ws)
    assert ws not in topics.topics_by_socket
    assert set(topics.topic_subscribers) == {"station:one_too_many"}


async def test_a_dead_socket_is_dropped_from_its_topic(topics):
    dead = FakeWS(dead=True)
    await topics.connect(dead)
    topics.subscribe_topic(dead, "production")

    await topics.notify_topic("production", "scan")

    assert "production" not in topics.topic_subscribers
    assert dead not in topics.active_connections


async def test_shutdown_cancels_a_scheduled_push(topics, window):
    ws = FakeWS()
    await topics.connect(ws)
    topics.subscribe_topic(ws, "production")
    await topics.notify_topic("production", "scan")
    await topics.notify_topic("production", "scan")
    assert "production" in topics.topic_trailing

    await topics.close_topics()
    window.release.set()
    await asyncio.sleep(0)

    assert topics.topic_trailing == {}
    assert topics.topic_pending == {}
    assert ws.sent == [update("production", "scan")]


# --------------------------------------------------------------------------
# The endpoint: who may subscribe to what
# --------------------------------------------------------------------------


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


class _ScriptedSocket:
    """One client's side of the conversation; see test_websocket_endpoint.py."""

    def __init__(self, script, cookies=None, client_host="192.168.0.50"):
        self._script = list(script)
        self.sent: list[dict] = []
        self.cookies = cookies or {}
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
                if inspect.isawaitable(result):
                    await result
                continue
            return item
        raise WebSocketDisconnect(code=1000)

    async def send_json(self, data: dict):
        self.sent.append(data)


@pytest.fixture(autouse=True)
def clean_manager():
    """The endpoint drives the module-level singleton; no test may inherit it."""
    yield
    manager.active_connections.clear()
    manager.dashboard_subscribers.clear()
    manager.topic_subscribers.clear()
    manager.topics_by_socket.clear()
    manager.topic_last_sent.clear()
    manager.topic_pending.clear()
    manager.topic_trailing.clear()
    manager.tablet_to_ws.clear()
    manager.ws_to_tablet.clear()
    manager.connections_per_ip.clear()
    manager.ws_to_ip.clear()


@pytest.fixture
def wired(db, monkeypatch):
    """Point the endpoint's own database reads at the test's transaction."""
    monkeypatch.setattr(websocket_module, "AsyncSessionLocal", lambda: _Handle(db))


def subscribe(topic) -> str:
    return json.dumps({"action": "subscribe", "topic": topic})


def cookie_for(worker) -> dict:
    token = create_access_token({"sub": worker.unique_code}, expires_delta=timedelta(minutes=5))
    return {"worker_code": token}


@pytest.mark.db
async def test_a_station_topic_is_refused_off_the_factory_lan(wired, make_worker):
    # Off the LAN the handshake itself admits only a management cookie, so
    # that is the one socket that can even ask.
    director = await make_worker(role="super_admin")
    ws = _ScriptedSocket(
        [subscribe("station:weld_1"), subscribe("production")],
        cookies=cookie_for(director),
        client_host="203.0.113.7",
    )

    await websocket_endpoint(ws)

    assert ws.sent == [
        {"type": "subscribe_error", "topic": "station:weld_1", "message": OFF_LAN},
        # The production panel is a manager's screen too; that one may watch.
        {"type": "subscribed", "build_id": BUILD, "topic": "production"},
    ]
    assert ws.closed_with is None


@pytest.mark.db
async def test_a_station_topic_needs_the_kiosk_cookie(wired, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    ws = _ScriptedSocket([subscribe("station:weld_1")])

    await websocket_endpoint(ws)

    assert ws.sent == [{"type": "subscribe_error", "topic": "station:weld_1", "message": LOCKED}]
    assert ws.closed_with is None


@pytest.mark.db
async def test_a_rotated_kiosk_password_is_named_as_the_cause(wired, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    minted_before = create_kiosk_token()
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "нове-слово-цеху")
    ws = _ScriptedSocket([subscribe("station:weld_1")], cookies={"kiosk_token": minted_before})

    await websocket_endpoint(ws)

    assert ws.sent == [
        {"type": "subscribe_error", "topic": "station:weld_1", "message": STALE_COOKIE}
    ]


@pytest.mark.db
@pytest.mark.parametrize(
    "topic",
    [
        "station:WELD_1",
        "station:weld-1",
        "station:",
        "station:" + "a" * 17,
        "production\n",
        "productions",
        "dashboard",
        None,
        42,
    ],
)
async def test_an_unknown_topic_is_refused_and_the_socket_stays_open(wired, topic):
    ws = _ScriptedSocket([subscribe(topic), subscribe("production")])

    await websocket_endpoint(ws)

    # Refused with the topic echoed as sent, and the very next frame is still
    # answered: a typo in a topic must not cost the kiosk its socket.
    assert ws.sent == [
        {"type": "subscribe_error", "topic": topic, "message": "Невідомий канал"},
        {"type": "subscribed", "build_id": BUILD, "topic": "production"},
    ]
    assert ws.closed_with is None


@pytest.mark.db
async def test_a_kiosk_gets_the_ack_and_is_subscribed_while_connected(wired, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    checked = {}
    ws = _ScriptedSocket(
        [
            subscribe("station:weld_1"),
            lambda: checked.update(
                subscribed=ws in manager.topic_subscribers.get("station:weld_1", set())
            ),
        ],
        cookies={"kiosk_token": create_kiosk_token()},
    )

    await websocket_endpoint(ws)

    assert ws.sent == [{"type": "subscribed", "build_id": BUILD, "topic": "station:weld_1"}]
    assert checked == {"subscribed": True}
    # ...and the subscription does not outlive the socket.
    assert "station:weld_1" not in manager.topic_subscribers


@pytest.mark.db
async def test_a_topic_past_the_cap_is_refused_and_the_socket_stays_open(wired, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    held = [f"station:t{i}" for i in range(wm.WS_MAX_TOPICS_PER_SOCKET)]
    ws = _ScriptedSocket(
        [subscribe(topic) for topic in held] + [subscribe("station:extra"), subscribe(held[0])],
        cookies={"kiosk_token": create_kiosk_token()},
    )

    await websocket_endpoint(ws)

    assert ws.sent == [
        {"type": "subscribed", "build_id": BUILD, "topic": topic} for topic in held
    ] + [
        {
            "type": "subscribe_error",
            "topic": "station:extra",
            "message": "Забагато каналів на одному з'єднанні. Оновіть сторінку.",
        },
        {"type": "subscribed", "build_id": BUILD, "topic": held[0]},
    ]
    assert ws.closed_with is None
    assert manager.topics_by_socket == {}


@pytest.mark.db
async def test_production_needs_a_station_or_a_manager(wired, monkeypatch, make_worker):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    worker = await make_worker(role="worker")
    director = await make_worker(role="super_admin")

    phone = _ScriptedSocket([subscribe("production")], cookies=cookie_for(worker))
    await websocket_endpoint(phone)
    office = _ScriptedSocket([subscribe("production")], cookies=cookie_for(director))
    await websocket_endpoint(office)

    # A worker's phone on the factory wifi is neither a station nor management.
    assert phone.sent == [{"type": "subscribe_error", "topic": "production", "message": LOCKED}]
    assert office.sent == [{"type": "subscribed", "build_id": BUILD, "topic": "production"}]


@pytest.mark.db
async def test_the_ping_carries_the_running_build(wired, monkeypatch):
    """«СК-21»: a station page left open across a deploy hears the new build here."""
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    monkeypatch.setattr(websocket_module, "PING_SECONDS", 0.01)
    ws = _ScriptedSocket(
        [subscribe("station:weld_1"), lambda: asyncio.sleep(0.1)],
        cookies={"kiosk_token": create_kiosk_token()},
    )

    await websocket_endpoint(ws)

    assert ws.sent[0] == {"type": "subscribed", "build_id": BUILD, "topic": "station:weld_1"}
    pings = [m for m in ws.sent if m["type"] == "ping"]
    assert pings and all(m == {"type": "ping", "build_id": BUILD} for m in pings)
