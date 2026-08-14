"""
The WebSocket channel: the memory leak (Phase 3) and the signal dashboard (Phase 6).

No database is needed here -- ConnectionManager is exercised directly.
"""

import pytest

import services.ws_manager as wm
from core.security import ROLE_PERMISSIONS, Permission


class FakeWS:
    """A socket that remembers everything it was sent."""

    def __init__(self, dead: bool = False):
        self.sent = []
        self.dead = dead

    async def send_json(self, data):
        if self.dead:
            raise RuntimeError("сокет мертвий")
        self.sent.append(data)

    def __hash__(self):
        return id(self)


@pytest.fixture
def manager():
    return wm.ConnectionManager()


def register(manager, *sockets):
    for ws in sockets:
        manager.active_connections.add(ws)
        manager.ws_to_sessions[ws] = set()


# --------------------------------------------------------------------------
# Session leak
# --------------------------------------------------------------------------


def test_disconnect_releases_every_session_of_a_socket(manager):
    """
    Every get_qr overwrote the reverse map while disconnect cleared only the
    LAST session_id. The tablet cycles its QR continuously, so earlier sessions
    stayed forever holding dead sockets -- which was also remote memory
    exhaustion, because /ws was open to everyone.
    """
    ws = FakeWS()
    register(manager, ws)

    for i in range(100):
        manager.sessions[f"session-{i}"] = ws
        manager.ws_to_sessions[ws].add(f"session-{i}")

    manager.disconnect(ws)

    assert manager.sessions == {}, f"лишилося сесій: {len(manager.sessions)}"
    assert ws not in manager.ws_to_sessions
    assert ws not in manager.active_connections


def test_a_full_kiosk_day_leaves_no_references_after_disconnect(manager):
    """
    The practical memory-leak check for the always-on channel: after a whole
    working day — the QR cycling every 90 s, a dashboard subscription, a print
    grant issued and fully spent — disconnecting every socket must leave the
    manager exactly as it started. Anything surviving here grows forever,
    because the kiosks reconnect around the clock.

    A half-spent grant deliberately survives a disconnect (the tablet reconnects
    on every network hiccup mid-print); it dies by TTL or by exhaustion, so the
    grant here is spent to the end.
    """
    kiosk, dashboard = FakeWS(), FakeWS()
    register(manager, kiosk, dashboard)

    for i in range(50):
        manager.assign_session(f"qr-{i}", kiosk)
    manager.subscribe_dashboard(dashboard)
    token = manager.issue_print_grant("001")
    for _ in range(wm.PRINT_GRANT_MAX_USES):
        assert manager.use_print_grant(token, "001")
    assert not manager.use_print_grant(token, "001"), "an exhausted grant must be refused"

    manager.disconnect(kiosk)
    manager.disconnect(dashboard)

    assert manager.active_connections == set()
    assert manager.dashboard_subscribers == set()
    assert manager.sessions == {}
    assert manager.ws_to_sessions == {}
    assert manager.print_grants == {}


def test_disconnect_does_not_touch_other_sockets(manager):
    a, b = FakeWS(), FakeWS()
    register(manager, a, b)

    manager.sessions["a-1"] = a
    manager.ws_to_sessions[a].add("a-1")
    manager.sessions["b-1"] = b
    manager.ws_to_sessions[b].add("b-1")

    manager.disconnect(a)

    assert "b-1" in manager.sessions
    assert b in manager.active_connections


# --------------------------------------------------------------------------
# Signal dashboard
# --------------------------------------------------------------------------


async def test_subscribers_get_the_signal_and_others_do_not(manager):
    watching, idle = FakeWS(), FakeWS()
    register(manager, watching, idle)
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
    register(manager, ws)
    manager.subscribe_dashboard(ws)

    await manager.notify_dashboard("warehouse")

    assert ws.sent[0] == {"type": "dashboard_update", "reason": "warehouse"}


async def test_a_dead_socket_is_dropped_not_retried_forever(manager):
    """
    The tab was closed without shutting the socket down cleanly. If such a socket
    is not unsubscribed, every timesheet edit for the rest of the shift trips over it.
    """
    dead = FakeWS(dead=True)
    register(manager, dead)
    manager.subscribe_dashboard(dead)

    await manager.notify_dashboard("shift_closed")

    assert dead not in manager.dashboard_subscribers
    assert dead not in manager.active_connections


async def test_disconnect_also_unsubscribes_from_the_dashboard(manager):
    ws = FakeWS()
    register(manager, ws)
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
    for role in ("sub_admin", "shift_supervisor", "director", "super_admin", "hr"):
        assert Permission.VIEW_ALL_LOGS in ROLE_PERMISSIONS[role]
