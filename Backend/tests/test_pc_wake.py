"""«Увімкнути ПК» («ПГ-3a», P-168 amendment 1, D6.6 and T3).

`waker` is never reached: `pc_wake._ask` is replaced by a fake that answers as
the sidecar would, or not at all. Every MAC is made up (`02:00:00:…`).
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from core.errors import ConflictError
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ
from database.models import AdminActionLog, PrintAgent
from services import device_inventory, pc_wake
from services import print_agent_service as agents
from services import station_commands as commands

DEVICES = "/api/v1/admin/devices"
POLL = "/api/v1/agent/poll"
REPORT = {"present": True, "device": "", "serial": ""}
HALL = "192.168.0"
TARGET_MAC = "02:00:00:00:00:01"


def wake_url(agent_id: int) -> str:
    return f"{DEVICES}/pcs/{agent_id}/wake"


def bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def card(n: int, wake: str = "armed", net: str = HALL, prefix: int = 24) -> dict:
    return {
        "name": "enp1s0",
        "mac": f"02:00:00:00:00:{n:02x}",
        "ipv4": f"{net}.{20 + n}",
        "prefix": prefix,
        "wake": wake,
    }


@pytest.fixture(autouse=True)
async def a_fresh_process():
    def wipe() -> None:
        pc_wake.reset()
        commands.reset()
        for store in (agents._outbox, agents._wakeups, agents._issued, agents._futures):
            store.clear()

    wipe()
    for pattern in ("wake:*", "rl:printer_admin*", "rl:pc_wake*", "rl:devices_read*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    wipe()
    async for key in redis_client.scan_iter("wake:*"):
        await redis_client.delete(key)


class FakeWaker:
    """The sidecar's answers, or None for a socket nobody listens on."""

    def __init__(self, up: bool = True) -> None:
        self.up = up
        self.asked: list[dict] = []

    async def __call__(self, request: dict) -> dict | None:
        self.asked.append(request)
        if not self.up:
            return None
        if request["op"] == "ping":
            return {"ok": True, "nets": ["192.168.0.0/24"]}
        return {"ok": True, "sent": 3, "nets": ["192.168.0.0/24"]}


@pytest.fixture
def waker_up(monkeypatch) -> FakeWaker:
    fake = FakeWaker(up=True)
    monkeypatch.setattr(pc_wake, "_ask", fake)
    return fake


@pytest.fixture
def waker_down(monkeypatch) -> FakeWaker:
    fake = FakeWaker(up=False)
    monkeypatch.setattr(pc_wake, "_ask", fake)
    return fake


async def a_pc(
    db,
    *,
    hostname: str,
    version: str = "1.2",
    net: list[dict] | None = None,
    seconds_ago: int = 600,
    revoked: bool = False,
) -> tuple[PrintAgent, str]:
    key = agents.new_key()
    now = datetime.now(UTC)
    report: dict = {"present": True, "device": "", "kiosk_units": []}
    if net is not None:
        report["net"] = net
    agent = PrintAgent(
        label_uk="",
        hostname=hostname,
        registered_at=now,
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(key),
        enrolled_at=now,
        last_seen_at=now - timedelta(seconds=seconds_ago),
        agent_version=version,
        last_report=report,
        revoked_at=now if revoked else None,
        revoked_by_name="Тест Директор" if revoked else None,
    )
    db.add(agent)
    await db.flush()
    return agent, key


async def journal(db) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Пристрої")
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )


# --- the refusals, verbatim -----------------------------------------------------------


@pytest.mark.asyncio
async def test_a_polling_pc_is_refused(db, make_worker, waker_up):
    boss = await make_worker(role="super_admin", tg_chat_id="3680001")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)], seconds_ago=0)

    with pytest.raises(ConflictError) as refused:
        await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)
    assert refused.value.detail == "ПК «station-3» уже на зв'язку."


@pytest.mark.asyncio
async def test_a_revoked_pc_is_refused(db, make_worker, waker_up):
    boss = await make_worker(role="super_admin", tg_chat_id="3680002")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)], revoked=True)

    with pytest.raises(ConflictError) as refused:
        await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)
    assert refused.value.detail == "ПК «station-3» прибрано з системи — спершу «Повернути ПК»."


@pytest.mark.asyncio
@pytest.mark.parametrize(("version", "net"), [("1.1", None), ("1.2", []), ("1.2", None)])
async def test_a_pc_that_never_reported_a_card_is_refused(db, make_worker, waker_up, version, net):
    boss = await make_worker(role="super_admin", tg_chat_id="3680003")
    agent, _ = await a_pc(db, hostname="station-3", version=version, net=net)

    with pytest.raises(ConflictError) as refused:
        await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)
    assert refused.value.detail == (
        "ПК «station-3» ще не повідомляв свою мережеву адресу — "
        "перший раз його вмикають кнопкою на корпусі."
    )
    assert waker_up.asked == []


@pytest.mark.asyncio
async def test_a_pc_whose_card_said_off_is_refused(db, make_worker, waker_up):
    boss = await make_worker(role="super_admin", tg_chat_id="3680004")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1, wake="off")])

    with pytest.raises(ConflictError) as refused:
        await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)
    assert refused.value.detail == (
        "На ПК «station-3» вмикання по мережі не налаштоване — його вмикають кнопкою на корпусі. "
        "Налаштування — один запуск robustness.sh адміністратором."
    )


@pytest.mark.asyncio
async def test_a_second_press_within_30_seconds_is_refused(db, make_worker, waker_up):
    boss = await make_worker(role="super_admin", tg_chat_id="3680005")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)])
    await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)
    at = datetime.fromisoformat(json.loads(await redis_client.get(f"wake:{agent.id}"))["at"])

    with pytest.raises(ConflictError) as refused:
        await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)
    clock = at.astimezone(KYIV_TZ).strftime("%H:%M")
    assert refused.value.detail == f"Сигнал уже надіслано о {clock} — зачекайте хвилину."


@pytest.mark.asyncio
async def test_nobody_to_send_is_said(db, make_worker, waker_down):
    boss = await make_worker(role="super_admin", tg_chat_id="3680006")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)])

    with pytest.raises(ConflictError) as refused:
        await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)
    assert refused.value.detail == (
        "Нема кому надіслати сигнал: служба вмикання на сервері не відповідає "
        "і жоден інший ПК столів не на зв'язку. Напишіть програмісту."
    )
    assert await redis_client.get(f"wake:{agent.id}") is None


# --- what is sent and remembered ------------------------------------------------------


@pytest.mark.asyncio
async def test_a_wake_goes_out_through_the_waker_and_is_remembered_for_five_minutes(
    db, make_worker, waker_up
):
    boss = await make_worker(role="super_admin", tg_chat_id="3680007")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)])

    shown = await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)

    assert waker_up.asked == [{"v": 1, "op": "wake", "mac": TARGET_MAC}]
    record = json.loads(await redis_client.get(f"wake:{agent.id}"))
    assert record["source"] == "panel"
    assert record["by"] == boss.full_name
    assert record["via"] == ["server"]
    assert 290 < await redis_client.ttl(f"wake:{agent.id}") <= 300
    assert shown["settled"] is False
    assert shown["line"].endswith("— із сервера. ПК вмикається до двох хвилин.")
    assert await journal(db) == ["Увімкнути ПК «station-3»: сигнал із сервера"]


@pytest.mark.asyncio
async def test_an_unknown_card_is_sent_and_the_answer_says_it_never_confirmed(
    db, make_worker, waker_up
):
    boss = await make_worker(role="super_admin", tg_chat_id="3680008")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1, wake="unknown")])

    shown = await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)

    assert waker_up.asked
    assert shown["line"].endswith("ПК ще ні разу не підтвердив, що його можна ввімкнути по мережі.")


@pytest.mark.asyncio
async def test_with_the_waker_down_a_live_neighbour_relays_and_is_named(
    db, make_worker, waker_down
):
    boss = await make_worker(role="super_admin", tg_chat_id="3680009")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)])
    neighbour, _ = await a_pc(db, hostname="station-1", net=[card(2)], seconds_ago=1)

    shown = await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)

    assert agents._wakeups[neighbour.id].is_set(), "its held poll returns at once"
    assert pc_wake._relays[neighbour.id] == [{"mac": TARGET_MAC}]
    assert "— через ПК «station-1». ПК вмикається до двох хвилин." in shown["line"]


@pytest.mark.asyncio
async def test_both_senders_are_named_in_the_line(db, make_worker, waker_up):
    boss = await make_worker(role="super_admin", tg_chat_id="3680010")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)])
    await a_pc(db, hostname="station-1", net=[card(2)], seconds_ago=1)

    shown = await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)

    assert "— із сервера і через ПК «station-1». ПК вмикається до двох хвилин." in shown["line"]


@pytest.mark.asyncio
async def test_a_neighbour_on_another_network_or_below_1_2_is_not_asked(db, make_worker, waker_up):
    boss = await make_worker(role="super_admin", tg_chat_id="3680011")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)])
    elsewhere, _ = await a_pc(db, hostname="station-7", net=[card(7, net="10.0.5")], seconds_ago=1)
    old, _ = await a_pc(db, hostname="station-8", version="1.1", net=[card(8)], seconds_ago=1)

    await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)

    assert pc_wake._relays == {}
    assert elsewhere.id not in agents._wakeups and old.id not in agents._wakeups


@pytest.mark.asyncio
async def test_two_relays_at_most(db, make_worker, waker_down):
    boss = await make_worker(role="super_admin", tg_chat_id="3680012")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)])
    for n in range(2, 5):
        await a_pc(db, hostname=f"station-{n + 10}", net=[card(n)], seconds_ago=n)

    await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)

    assert len(pc_wake._relays) == 2


# --- the verdict --------------------------------------------------------------------------


def test_a_poll_at_149_seconds_is_an_answer_and_none_by_151_is_silence():
    at = datetime(2026, 11, 27, 20, 15, tzinfo=UTC)  # 22:15 in Kyiv
    record = {"at": at.isoformat(), "via": ["server"]}

    answered = {**record, "answered_at": (at + timedelta(seconds=149)).isoformat()}
    ok = pc_wake.verdict(answered, "station-3", at + timedelta(seconds=160))
    assert ok == {
        "at": ok["at"],
        "via": ["server"],
        "settled": True,
        "ok": True,
        "line": "ПК «station-3» на зв'язку з 22:17.",
    }

    late = {**record, "answered_at": (at + timedelta(seconds=151)).isoformat()}
    silent = pc_wake.verdict(late, "station-3", at + timedelta(seconds=160))
    assert silent is not None and silent["settled"] and not silent["ok"]

    waiting = pc_wake.verdict(record, "station-3", at + timedelta(seconds=149))
    assert waiting is not None and waiting["settled"] is False
    assert waiting["line"] == (
        "Сигнал надіслано о 22:15 — із сервера. ПК вмикається до двох хвилин."
    )

    gone = pc_wake.verdict(record, "station-3", at + timedelta(seconds=151))
    assert gone is not None and gone["settled"] and not gone["ok"]
    assert gone["line"] == (
        "ПК «station-3» не відповів на сигнал о 22:15 — перевірте живлення і мережевий кабель."
    )


@pytest.mark.asyncio
async def test_the_first_poll_after_a_wake_settles_it(
    db, make_worker, client, waker_up, monkeypatch
):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    boss = await make_worker(role="super_admin", tg_chat_id="3680013")
    agent, key = await a_pc(db, hostname="station-3", net=[card(1)])
    await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, boss)

    poll = {"printer": REPORT, "agent_version": "1.2"}
    assert (await client.post(POLL, json=poll, headers=bearer(key))).status_code == 200

    record = json.loads(await redis_client.get(f"wake:{agent.id}"))
    shown = pc_wake.verdict(record, "station-3")
    assert shown is not None and shown["settled"] and shown["ok"]


# --- the route --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_route_needs_manage_devices(db, make_worker, client, auth_cookie, waker_up):
    foreman = await make_worker(role="sub_admin", tg_chat_id="3680014")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)])

    answer = await client.post(wake_url(agent.id), headers=auth_cookie(foreman))

    assert answer.status_code == 403


@pytest.mark.asyncio
async def test_an_unknown_pc_is_a_404(db, make_worker, client, auth_cookie, waker_up):
    boss = await make_worker(role="super_admin", tg_chat_id="3680015")

    answer = await client.post(wake_url(999999), headers=auth_cookie(boss))

    assert answer.status_code == 404


@pytest.mark.asyncio
async def test_a_polling_pc_is_a_409_with_the_sentence(
    db, make_worker, client, auth_cookie, waker_up
):
    boss = await make_worker(role="super_admin", tg_chat_id="3680016")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)], seconds_ago=0)

    answer = await client.post(wake_url(agent.id), headers=auth_cookie(boss))

    assert answer.status_code == 409
    assert answer.json()["detail"] == "ПК «station-3» уже на зв'язку."
    assert await journal(db) == []


@pytest.mark.asyncio
async def test_a_press_is_journaled_and_the_page_shows_it(
    db, make_worker, client, auth_cookie, waker_up
):
    boss = await make_worker(role="super_admin", tg_chat_id="3680017")
    agent, _ = await a_pc(db, hostname="station-3", net=[card(1)])

    answer = await client.post(wake_url(agent.id), headers=auth_cookie(boss))

    assert answer.status_code == 200
    assert answer.json()["data"]["settled"] is False
    assert await journal(db) == ["Увімкнути ПК «station-3»: сигнал із сервера"]
    page = (await client.get(DEVICES, headers=auth_cookie(boss))).json()["data"]
    assert page["waker"] == {"ok": True, "nets": ["192.168.0.0/24"]}
    [row] = [pc for pc in page["pcs"] if pc["agent_id"] == agent.id]
    assert row["wake_ready"] == "armed"
    assert row["wake"]["settled"] is False
    assert row["wake_blocked"].startswith("Сигнал уже надіслано о")


@pytest.mark.asyncio
async def test_the_page_names_the_readiness_and_the_dead_waker(
    db, make_worker, client, auth_cookie, waker_down
):
    boss = await make_worker(role="super_admin", tg_chat_id="3680018")
    old, _ = await a_pc(db, hostname="station-4", version="1.1")
    armed, _ = await a_pc(db, hostname="station-5", net=[card(5)])

    page = (await client.get(DEVICES, headers=auth_cookie(boss))).json()["data"]

    assert page["waker"] == {"ok": False, "nets": []}
    rows = {pc["agent_id"]: pc for pc in page["pcs"]}
    assert rows[old.id]["wake_ready"] == "old_agent"
    assert rows[armed.id]["wake_ready"] == "armed"
    assert rows[armed.id]["wake_blocked"].startswith("Нема кому надіслати сигнал")


@pytest.mark.asyncio
async def test_the_poll_answer_carries_wake_once_and_at_most_five(db, client, monkeypatch):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    relay, key = await a_pc(db, hostname="station-1", net=[card(2)], seconds_ago=0)
    pc_wake._queue_relay(relay.id, [f"02:00:00:00:03:{n:02x}" for n in range(1, 8)])

    poll = {"printer": REPORT, "agent_version": "1.2"}
    first = (await client.post(POLL, json=poll, headers=bearer(key))).json()["data"]
    again = (await client.post(POLL, json=poll, headers=bearer(key))).json()["data"]

    assert len(first["wake"]) == 5
    assert "wake" not in again


# --- the cap ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_cap_sheds_kiosk_units_before_net(db, client, monkeypatch):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    agent, key = await a_pc(db, hostname="station-1", seconds_ago=0)
    station = {
        "hostname": "station-1",
        "uptime_seconds": 60,
        "kiosk_units": [f"t{n}" for n in range(8)],
        "net": [card(1)],
    }
    small = len(json.dumps({**REPORT, "uptime_seconds": 60, "net": [card(1)]}).encode()) + 40
    monkeypatch.setattr(device_inventory, "MAX_SUMMARY_BYTES", small)

    poll = {"printer": REPORT, "agent_version": "1.2", "station": station}
    assert (await client.post(POLL, json=poll, headers=bearer(key))).status_code == 200

    await db.refresh(agent)
    assert agent.last_report["kiosk_units"] == []
    assert agent.last_report["net"] == [card(1)]
