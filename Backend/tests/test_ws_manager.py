"""
The WebSocket channel: QR session lifetime, the memory leak (Phase 3) and the
signal dashboard (Phase 6).

No database is needed here -- ConnectionManager is exercised directly. Redis is
used if it is up and silently replaced by the in-process fallback if it is not,
so every test below holds on either leg. Ids are unique per test rather than
cleaned up afterwards: the keys carry their own TTL, and a shared Redis must
never be flushed by a test run.
"""

import uuid

import pytest
import pytest_asyncio

import services.ws_manager as wm
from core.security import ROLE_PERMISSIONS, Permission


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """
    Same medicine as test_auth_security.py: the module-level redis client pools
    connections bound to whichever event loop used them first, and every test
    here gets its own loop. Without the disconnect the QR store inherits a
    connection from an earlier loop, dies with «Event loop is closed» and
    silently drops into its in-process fallback — so the Redis leg, which is the
    one that runs in the plant, would never actually be exercised.
    """
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


class BrokenRedis:
    """Redis, unreachable. Every call raises, whatever it is."""

    def __getattr__(self, name):
        def refuse(*args, **kwargs):
            raise ConnectionError("Redis недоступний")

        return refuse


class FakeWS:
    """A socket that remembers everything it was sent."""

    def __init__(self, dead: bool = False):
        self.sent = []
        self.dead = dead

    async def accept(self):
        pass

    async def send_json(self, data):
        if self.dead:
            raise RuntimeError("сокет мертвий")
        self.sent.append(data)

    def __hash__(self):
        return id(self)


@pytest.fixture
def manager():
    return wm.ConnectionManager()


def a_wall() -> str:
    """A tablet id nobody else in this run is using."""
    return f"wall-{uuid.uuid4().hex[:8]}"


async def register(manager, *sockets, screen_id: str | None = None):
    for ws in sockets:
        await manager.connect(ws, screen_id)


# --------------------------------------------------------------------------
# QR session lifetime
#
# A code on a tablet screen used to be bound to the socket object it was born
# on: get_valid_session refused any session whose socket had left
# active_connections, and disconnect() deleted every session that socket owned.
# So a Wi-Fi hiccup, a kiosk unlock or a deploy killed every code on every wall
# while the codes themselves stayed on screen looking perfectly usable — which
# is what the shop floor reported as «QR-код недійсний» (19.08.2026).
# --------------------------------------------------------------------------


async def test_a_code_outlives_the_socket_it_was_drawn_on(manager):
    wall = a_wall()
    first = FakeWS()
    await register(manager, first, screen_id=wall)
    session = await manager.assign_session(f"qr-{uuid.uuid4().hex}", first)

    manager.disconnect(first)

    assert await manager.get_valid_session(session.session_id) is not None


async def test_the_unlock_finds_the_tablet_on_whatever_socket_it_is_on_now(manager):
    """The socket is looked up at delivery time, not remembered from the scan."""
    wall = a_wall()
    before, after = FakeWS(), FakeWS()
    await register(manager, before, screen_id=wall)
    session = await manager.assign_session(f"qr-{uuid.uuid4().hex}", before)

    manager.disconnect(before)
    await register(manager, after, screen_id=wall)

    assert await manager.send_auth_success(session.session_id, "007", "Робітник Тест")
    assert [m["type"] for m in after.sent] == ["auth_success"]
    assert before.sent == [], "the old socket is gone; nothing may be written to it"


async def test_a_station_socket_is_named_by_its_station_topic(manager):
    """«СК-9a»: the login is logged with the kind of screen that showed the code."""
    station, kiosk = FakeWS(), FakeWS()
    await register(manager, station, screen_id=a_wall())
    await register(manager, kiosk, screen_id=a_wall())
    manager.subscribe_topic(station, "production")
    manager.subscribe_topic(station, "station:weld_1")

    assert manager.screen_kind(station) == "station:weld_1"
    assert manager.screen_kind(kiosk) == "screen"


async def test_a_hidden_workers_unlock_carries_no_name(manager):
    """The station page is a hall screen; a hidden worker's name stays off it."""
    wall = a_wall()
    ws = FakeWS()
    await register(manager, ws, screen_id=wall)
    hidden = await manager.assign_session(f"qr-{uuid.uuid4().hex}", ws)
    seen = await manager.assign_session(f"qr-{uuid.uuid4().hex}", ws)

    assert await manager.send_auth_success(
        hidden.session_id, "007", "Робітник Тест", is_hidden=True
    )
    assert await manager.send_auth_success(seen.session_id, "008", "Робітник Тест")

    assert [m["worker_full_name"] for m in ws.sent] == ["", "Робітник Тест"]


AUTH_SUCCESS_KEYS = {"type", "worker_id", "worker_full_name", "seated", "workplace_code"}


async def test_the_unlock_frame_carries_five_keys_and_no_more(manager):
    """
    «СК-9b»: the frame lost `today_prints` and `print_role` with the wall kiosk
    that printed from them. Pinned for a seated and a hidden login alike — the
    hall screen is shown to everybody, so nothing past these five may ride it.
    """
    wall = a_wall()
    ws = FakeWS()
    await register(manager, ws, screen_id=wall)
    seated = await manager.assign_session(f"qr-{uuid.uuid4().hex}", ws, workplace_code="w1_0")
    hidden = await manager.assign_session(f"qr-{uuid.uuid4().hex}", ws)

    assert await manager.send_auth_success(
        seated.session_id, "007", "Робітник Тест", seated_at="w1_0"
    )
    assert await manager.send_auth_success(
        hidden.session_id, "008", "Прихований Тест", is_hidden=True
    )

    assert [set(frame) for frame in ws.sent] == [AUTH_SUCCESS_KEYS, AUTH_SUCCESS_KEYS]
    assert ws.sent[0] == {
        "type": "auth_success",
        "worker_id": "007",
        "worker_full_name": "Робітник Тест",
        "seated": True,
        "workplace_code": "w1_0",
    }
    assert ws.sent[1] == {
        "type": "auth_success",
        "worker_id": "008",
        "worker_full_name": "",
        "seated": False,
        "workplace_code": None,
    }


def test_the_manager_holds_no_print_grants():
    """
    «СК-9b»: a print grant was the wall kiosk's licence to print over the
    socket. The socket prints nothing now, so a grant would be a key to no
    door — and one somebody might wire back in. None of its parts may return.
    """
    gone = (
        "print_grants",
        "issue_print_grant",
        "use_print_grant",
        "_prune_grants",
    )
    for name in gone:
        assert not hasattr(wm.ConnectionManager, name), name
        assert not hasattr(wm.manager, name), name
    for name in ("PrintGrant", "PRINT_GRANT_TTL", "PRINT_GRANT_MAX_USES"):
        assert not hasattr(wm, name), name


async def test_a_code_unlocks_once_and_once_only(manager):
    wall = a_wall()
    ws = FakeWS()
    await register(manager, ws, screen_id=wall)
    session = await manager.assign_session(f"qr-{uuid.uuid4().hex}", ws)

    assert await manager.send_auth_success(session.session_id, "007", "Робітник Тест")
    assert not await manager.send_auth_success(session.session_id, "008", "Хтось Інший")
    assert len(ws.sent) == 1


async def test_a_code_belongs_to_its_own_wall(manager):
    """Two tablets, two codes: neither may unlock the other."""
    left, right = FakeWS(), FakeWS()
    await register(manager, left, screen_id=a_wall())
    await register(manager, right, screen_id=a_wall())
    left_code = await manager.assign_session(f"qr-{uuid.uuid4().hex}", left)

    await manager.send_auth_success(left_code.session_id, "007", "Робітник Тест")

    assert len(left.sent) == 1
    assert right.sent == []


async def test_a_screen_keeps_only_its_last_few_codes(manager):
    """
    Every drawn code used to create a record without clearing the previous one,
    and /ws was open to anyone on the LAN — a loop of requests was remote memory
    exhaustion. A station redraws its table's code all day, so the cap is what
    makes that harmless; the previous code has left the screen anyway.
    """
    wall = a_wall()
    ws = FakeWS()
    await register(manager, ws, screen_id=wall)

    ids = [f"qr-{uuid.uuid4().hex}" for _ in range(wm.MAX_SESSIONS_PER_TABLET + 5)]
    for session_id in ids:
        await manager.assign_session(session_id, ws)

    alive = [i for i in ids if await manager.get_valid_session(i) is not None]
    assert len(alive) == wm.MAX_SESSIONS_PER_TABLET
    # The one on screen is always among them; which of the older ones is evicted
    # first is not worth pinning — they are all off the screen already.
    assert ids[-1] in alive


async def test_claiming_keeps_the_code_alive_without_spending_it(manager):
    """
    /auth/check is polled by the phone while somebody fills in a form or walks
    to a quiet corner. It must push the expiry out and leave the code usable —
    it used to do that only on the very first poll.
    """
    wall = a_wall()
    ws = FakeWS()
    await register(manager, ws, screen_id=wall)
    session = await manager.assign_session(f"qr-{uuid.uuid4().hex}", ws)

    assert await manager.claim_session(session.session_id)
    assert await manager.claim_session(session.session_id), "the window must slide, not latch"

    still_there = await manager.get_valid_session(session.session_id)
    assert still_there is not None
    assert still_there.claimed is True


async def test_the_plant_keeps_working_when_redis_is_down(manager, monkeypatch):
    """
    Redis going away must degrade, not stop the shop floor: codes fall back to
    process memory, which behaves exactly like the old implementation — a
    restart forgets everything — and the store says so once, at CRITICAL.

    The cap has to hold on this leg too, or an open /ws during an outage is
    unbounded memory growth in the one process that is still standing.
    """
    monkeypatch.setattr(wm, "redis_client", BrokenRedis())
    ws = FakeWS()
    await register(manager, ws, screen_id=a_wall())

    ids = [f"qr-{uuid.uuid4().hex}" for _ in range(wm.MAX_SESSIONS_PER_TABLET + 5)]
    for session_id in ids:
        await manager.assign_session(session_id, ws)

    alive = [i for i in ids if await manager.get_valid_session(i) is not None]
    assert alive == ids[-wm.MAX_SESSIONS_PER_TABLET :]

    assert await manager.claim_session(ids[-1])
    assert await manager.send_auth_success(ids[-1], "007", "Робітник Тест")
    assert await manager.get_valid_session(ids[-1]) is None, "spent is spent on this leg too"


# --------------------------------------------------------------------------
# Socket bookkeeping
# --------------------------------------------------------------------------


async def test_a_full_kiosk_day_leaves_no_references_after_disconnect(manager):
    """
    The practical memory-leak check for the always-on channel: after a whole
    working day — the QR cycling all day and a dashboard subscription —
    disconnecting every socket must leave the
    manager's in-process maps exactly as they started. Anything surviving here
    grows forever, because the kiosks reconnect around the clock.

    QR sessions are the deliberate exception and do not live here any more: they
    are in Redis under their own TTL, capped per screen, and outliving the
    socket is the whole point of them.
    """
    kiosk, dashboard = FakeWS(), FakeWS()
    await register(manager, kiosk, screen_id=a_wall())
    await register(manager, dashboard, screen_id=a_wall())

    for _ in range(50):
        await manager.assign_session(f"qr-{uuid.uuid4().hex}", kiosk)
    manager.subscribe_dashboard(dashboard)

    manager.disconnect(kiosk)
    manager.disconnect(dashboard)

    assert manager.active_connections == set()
    assert manager.dashboard_subscribers == set()
    assert manager.screen_to_ws == {}
    assert manager.ws_to_screen == {}


async def test_disconnect_does_not_touch_other_sockets(manager):
    a, b = FakeWS(), FakeWS()
    await register(manager, a, screen_id=a_wall())
    await register(manager, b, screen_id=a_wall())

    manager.disconnect(a)

    assert b in manager.active_connections
    assert b in manager.ws_to_screen


async def test_a_closed_socket_gives_its_slot_back(manager):
    # The per-address cap is only as good as its bookkeeping: a count that is
    # never given back would refuse a tablet its own socket after enough
    # reconnects, which is a denial of service written by us.
    ws = FakeWS()
    await manager.connect(ws, a_wall(), client_ip="192.168.0.7")
    assert manager.connections_per_ip["192.168.0.7"] == 1
    assert manager.has_room_for("192.168.0.7")

    manager.disconnect(ws)

    assert "192.168.0.7" not in manager.connections_per_ip
    assert ws not in manager.ws_to_ip


async def test_a_socket_with_no_peer_is_still_admitted(manager):
    # `client_ip` is optional so that the manager can be exercised without a
    # WebSocket that has a peer at all — which is how every other test in this
    # file drives it, and how a future caller with no handshake would.
    ws = FakeWS()
    await manager.connect(ws, a_wall())

    assert ws in manager.active_connections
    assert manager.connections_per_ip == {}


async def test_a_reconnect_that_overtakes_the_old_handler_stays_reachable(manager):
    """
    The tablet is back before the previous handler's `finally` has run — normal
    on a flaky shop-floor network. The late disconnect must not erase the fresh
    registration and leave the wall unreachable for the rest of the shift.
    """
    wall = a_wall()
    old, new = FakeWS(), FakeWS()
    await register(manager, old, screen_id=wall)
    await register(manager, new, screen_id=wall)

    manager.disconnect(old)

    assert manager.screen_to_ws[wall] is new


async def test_an_unlock_to_a_screen_that_is_away_is_reported_as_a_failure(manager):
    wall = a_wall()
    ws = FakeWS()
    await register(manager, ws, screen_id=wall)
    session = await manager.assign_session(f"qr-{uuid.uuid4().hex}", ws)
    manager.disconnect(ws)

    # The code is spent either way — it reached a phone that used it — but the
    # caller is told, so /auth/login answers «Екран стола не відповідає» instead of
    # reporting a success nobody saw.
    assert not await manager.send_auth_success(session.session_id, "007", "Робітник Тест")


# --------------------------------------------------------------------------
# Signal dashboard
# --------------------------------------------------------------------------


async def test_subscribers_get_the_signal_and_others_do_not(manager):
    watching, idle = FakeWS(), FakeWS()
    await register(manager, watching, idle)
    manager.subscribe_dashboard(watching)

    await manager.notify_dashboard("attendance")

    assert len(watching.sent) == 1
    assert idle.sent == []


async def test_the_push_carries_a_signal_not_data(manager):
    """
    The dashboard is assembled from seven queries with different access rights.
    Pushing the data itself would duplicate the whole authorisation layer in the
    messaging channel -- so the message carries only a type and a reason.
    """
    ws = FakeWS()
    await register(manager, ws)
    manager.subscribe_dashboard(ws)

    await manager.notify_dashboard("warehouse")

    assert ws.sent[0] == {"type": "dashboard_update", "reason": "warehouse"}


async def test_a_dead_socket_is_dropped_not_retried_forever(manager):
    """
    The tab was closed without shutting the socket down cleanly. If such a socket
    is not unsubscribed, every timesheet edit for the rest of the shift trips over it.
    """
    dead = FakeWS(dead=True)
    await register(manager, dead)
    manager.subscribe_dashboard(dead)

    await manager.notify_dashboard("shift_closed")

    assert dead not in manager.dashboard_subscribers
    assert dead not in manager.active_connections


async def test_disconnect_also_unsubscribes_from_the_dashboard(manager):
    ws = FakeWS()
    await register(manager, ws)
    manager.subscribe_dashboard(ws)

    manager.disconnect(ws)
    await manager.notify_dashboard("work_log")

    assert ws not in manager.dashboard_subscribers
    assert ws.sent == []


async def test_notify_without_subscribers_is_a_no_op(manager):
    await manager.notify_dashboard("attendance")
    assert manager.dashboard_subscribers == set()


def test_only_management_may_watch_the_dashboard():
    """
    The signal says somebody edited a timesheet. That is not for the shop floor:
    the right to subscribe matches the right to the dashboard routes themselves.
    """
    assert Permission.VIEW_ALL_LOGS not in ROLE_PERMISSIONS["worker"]
    for role in ("sub_admin", "super_admin", "hr", "shift_lead"):
        assert Permission.VIEW_ALL_LOGS in ROLE_PERMISSIONS[role]
