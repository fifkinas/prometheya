# -*- coding: utf-8 -*-
"""
Канал WebSocket: витік пам'яті (Фаза 3) і сигнальний дашборд (Фаза 6).

Бази тут не потрібно — ConnectionManager перевіряється напряму.
"""
import pytest

import services.ws_manager as wm
from core.security import Permission, ROLE_PERMISSIONS


class FakeWS:
    """Сокет, який запам'ятовує все, що йому надіслали."""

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
# Витік сесій
# --------------------------------------------------------------------------

def test_disconnect_releases_every_session_of_a_socket(manager):
    """
    Кожен get_qr перезаписував зворотну мапу, а disconnect чистив лише
    ОСТАННІЙ session_id. Планшет крутить QR безперервно, тож попередні
    сесії лишалися назавжди й тримали мертві сокети — це ще й віддалене
    вичерпання пам'яті, бо /ws був відкритий усім.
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
# Сигнальний дашборд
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
    Дашборд збирається із семи запитів із різними правами доступу. Штовхати
    самі дані в сокет означало б продублювати всю авторизацію в каналі
    повідомлень — тому в повідомленні тільки тип і причина.
    """
    ws = FakeWS()
    register(manager, ws)
    manager.subscribe_dashboard(ws)

    await manager.notify_dashboard("warehouse")

    assert ws.sent[0] == {"type": "dashboard_update", "reason": "warehouse"}


async def test_a_dead_socket_is_dropped_not_retried_forever(manager):
    """
    Вкладку закрили без коректного закриття сокета. Якщо не відписувати
    такий сокет, кожна правка табеля до кінця зміни спотикатиметься об нього.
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
    Сигнал повідомляє, що хтось правив табель. Це не для цеху: право на
    підписку збігається з правом на самі дашбордні маршрути.
    """
    assert Permission.VIEW_ALL_LOGS not in ROLE_PERMISSIONS["worker"]
    for role in ("sub_admin", "shift_supervisor", "director", "super_admin", "hr"):
        assert Permission.VIEW_ALL_LOGS in ROLE_PERMISSIONS[role]
