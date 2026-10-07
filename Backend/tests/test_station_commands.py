"""«Перезапустити екран» and «Перезавантажити ПК» from the site («С-4», 27.09.2026).

Two acts and no third: the route knows two kinds, the PC's polkit rule allows
two, and everything else is refused before it reaches a machine. A command is
refused, with the reason, when it would lose labels in flight or reach nobody;
it goes out on the PC's next poll -- at once, when the poll is being held --
and the PC's answer is journaled beside the person's press.
"""

import asyncio
from collections import deque
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from core.errors import ConflictError, NotFoundError, ValidationError
from database.models import AdminActionLog, PrintAgent, Workplace
from services import print_agent_service as agents
from services import station_commands as commands

DEVICES = "/api/v1/admin/devices"
POLL = "/api/v1/agent/poll"
REPORT = {"present": True, "device": "", "serial": ""}


def command_url(agent_id: int) -> str:
    return f"{DEVICES}/agents/{agent_id}/command"


def ack_url(command_id: str) -> str:
    return f"/api/v1/agent/commands/{command_id}/ack"


def bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture(autouse=True)
async def nothing_is_carried_between_tests():
    """The command box and the outbox are process memory; a test is a restart."""
    from core.redis_client import redis_client

    def wipe() -> None:
        commands.reset()
        for store in (agents._outbox, agents._wakeups, agents._issued, agents._futures):
            store.clear()

    wipe()
    for pattern in ("rl:printer_admin*", "rl:station_command*", "rl:devices_read*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    wipe()


async def a_pc(
    db,
    *,
    hostname: str = "station-1",
    version: str = "1.1",
    units: list[str] | None = None,
    seconds_ago: int = 0,
) -> tuple[PrintAgent, str]:
    key = agents.new_key()
    agent = PrintAgent(
        label_uk="",
        hostname=hostname,
        registered_at=datetime.now(UTC),
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(key),
        enrolled_at=datetime.now(UTC),
        last_seen_at=datetime.now(UTC) - timedelta(seconds=seconds_ago),
        agent_version=version,
        last_report={"present": True, "device": "", "kiosk_units": units or []},
    )
    db.add(agent)
    await db.flush()
    return agent, key


async def a_table(db, code: str, label: str = "Збирання 1") -> Workplace:
    table = Workplace(code=code, station_kind="assembly", label_uk=label)
    db.add(table)
    await db.flush()
    return table


def station_of(units: list[str]) -> dict:
    return {"hostname": "station-1", "uptime_seconds": 3600, "kiosk_units": units}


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


# --------------------------------------------------------------------------
# The round trip
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_restart_goes_out_on_the_next_poll_once_and_the_answer_is_journaled(
    db, make_worker, client, auth_cookie, monkeypatch
):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    boss = await make_worker(role="super_admin", tg_chat_id="3410001")
    await a_table(db, "cm_1")
    agent, key = await a_pc(db, units=["cm_1"])

    sent = await client.post(
        command_url(agent.id), json={"kind": "restart_kiosk"}, headers=auth_cookie(boss)
    )
    assert sent.status_code == 200
    assert await journal(db) == ["Перезапустив екран на ПК «station-1» (стіл «Збирання 1»)"]
    assert commands.status_of(agent.id)["status"] == "sent"

    poll = {"printer": REPORT, "agent_version": "1.1", "station": station_of(["cm_1"])}
    first = (await client.post(POLL, json=poll, headers=bearer(key))).json()["data"]
    [command] = first["commands"]
    assert command["kind"] == "restart_kiosk"
    assert first["jobs"] == []
    assert commands.status_of(agent.id)["status"] == "fetched"

    again = (await client.post(POLL, json=poll, headers=bearer(key))).json()["data"]
    assert again["commands"] == [], "a command is handed out once"

    acked = await client.post(ack_url(command["id"]), json={"status": "done"}, headers=bearer(key))
    assert acked.status_code == 200
    status = commands.status_of(agent.id)
    assert status["status"] == "done"
    assert status["answered_at"] is not None
    assert (await journal(db))[-1] == "ПК «station-1»: екран перезапущено"


@pytest.mark.asyncio
async def test_a_command_sent_during_the_hold_releases_the_poll_at_once(
    db, make_worker, client, monkeypatch
):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 10.0)
    boss = await make_worker(role="programmer", tg_chat_id="3410002")
    agent, key = await a_pc(db)

    held = asyncio.create_task(
        client.post(POLL, json={"printer": REPORT, "agent_version": "1.1"}, headers=bearer(key))
    )
    for _ in range(200):
        if agent.id in agents._wakeups and not held.done():
            break
        await asyncio.sleep(0.01)
    started = asyncio.get_running_loop().time()
    await commands.send(db, agent.id, commands.REBOOT, boss)

    answer = await asyncio.wait_for(held, timeout=3)
    assert asyncio.get_running_loop().time() - started < 3, "not the end of the 10-s hold"
    [command] = answer.json()["data"]["commands"]
    assert command["kind"] == "reboot"


@pytest.mark.asyncio
async def test_a_failed_restart_is_journaled_with_the_pcs_own_reason(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3410003")
    agent, _ = await a_pc(db, units=[""])

    await commands.send(db, agent.id, commands.RESTART_KIOSK, boss)
    [command] = commands.take(agent.id)
    assert await commands.answer(db, agent, command["id"], "failed", "Unit not found.")

    status = commands.status_of(agent.id)
    assert status["status"] == "failed"
    assert status["error"] == "Unit not found."
    assert (await journal(db))[-1] == (
        "ПК «station-1» не виконав «Перезапустити екран»: Unit not found."
    )


@pytest.mark.asyncio
async def test_a_reboot_is_journaled_by_its_own_words_with_no_table(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3410004")
    agent, _ = await a_pc(db)

    await commands.send(db, agent.id, commands.REBOOT, boss)
    [command] = commands.take(agent.id)
    await commands.answer(db, agent, command["id"], "done", "")

    assert await journal(db) == [
        "Перезавантажив ПК «station-1»",
        "ПК «station-1» прийняв команду на перезавантаження",
    ]


# --------------------------------------------------------------------------
# The refusals
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_pc_that_is_printing_is_not_rebooted_under_its_labels(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3410005")
    agent, _ = await a_pc(db, units=["cm_2"])
    agents._outbox[agent.id] = deque([{"id": "queued"}])
    agents._issued["in-hand"] = agent.id

    with pytest.raises(ConflictError) as refused:
        await commands.send(db, agent.id, commands.REBOOT, boss)

    assert str(refused.value) == (
        "На ПК «station-1» триває друк: 2 етикетки у черзі. Спробуйте, коли друк закінчиться."
    )
    assert commands.status_of(agent.id) is None
    assert await journal(db) == []


@pytest.mark.asyncio
async def test_a_command_that_would_reach_nobody_or_nothing_is_refused_by_name(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3410006")
    silent, _ = await a_pc(db, hostname="station-2", seconds_ago=120)
    old, _ = await a_pc(db, hostname="station-3", version="1.0", units=["cm_3"])
    blind, _ = await a_pc(db, hostname="station-4")

    with pytest.raises(ConflictError, match="«station-2» не на зв'язку"):
        await commands.send(db, silent.id, commands.REBOOT, boss)
    with pytest.raises(ConflictError, match=r"версії 1.0, а команди виконує агент 1.1"):
        await commands.send(db, old.id, commands.RESTART_KIOSK, boss)
    with pytest.raises(ConflictError, match="немає екрана столу"):
        await commands.send(db, blind.id, commands.RESTART_KIOSK, boss)
    with pytest.raises(ValidationError):
        await commands.send(db, blind.id, "shell", boss)
    with pytest.raises(NotFoundError):
        await commands.send(db, 987654, commands.REBOOT, boss)

    # A PC with no screen may still be rebooted.
    assert (await commands.send(db, blind.id, commands.REBOOT, boss))["status"] == "sent"


@pytest.mark.asyncio
async def test_a_second_press_waits_for_the_first_answer(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3410007")
    agent, _ = await a_pc(db, units=["cm_4"])

    await commands.send(db, agent.id, commands.RESTART_KIOSK, boss)
    with pytest.raises(ConflictError, match="Попередню команду"):
        await commands.send(db, agent.id, commands.REBOOT, boss)

    [command] = commands.take(agent.id)
    with pytest.raises(ConflictError, match="Попередню команду"):
        await commands.send(db, agent.id, commands.REBOOT, boss)

    await commands.answer(db, agent, command["id"], "done", "")
    assert (await commands.send(db, agent.id, commands.REBOOT, boss))["kind"] == "reboot"


@pytest.mark.asyncio
async def test_a_command_nobody_took_expires_and_one_nobody_answered_is_lost(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3410008")
    agent, _ = await a_pc(db)
    later = datetime.now(UTC) + timedelta(seconds=commands.FETCH_WITHIN_SECONDS + 1)

    await commands.send(db, agent.id, commands.REBOOT, boss)
    assert commands.status_of(agent.id, later)["status"] == "expired"
    assert commands.take(agent.id) == [], "an expired command is never handed out"

    # The next press is accepted: an expired command holds nothing.
    await commands.send(db, agent.id, commands.REBOOT, boss)
    [command] = commands.take(agent.id)
    much_later = datetime.now(UTC) + timedelta(seconds=commands.ANSWER_WITHIN_SECONDS + 1)
    assert commands.status_of(agent.id, much_later)["status"] == "lost"
    assert not await commands.answer(db, agent, command["id"], "done", ""), "too late"


@pytest.mark.asyncio
async def test_a_pc_answers_only_for_its_own_command(db, make_worker, client):
    boss = await make_worker(role="super_admin", tg_chat_id="3410009")
    mine, _ = await a_pc(db)
    _, their_key = await a_pc(db, hostname="station-2")

    await commands.send(db, mine.id, commands.REBOOT, boss)
    [command] = commands.take(mine.id)

    answer = await client.post(
        ack_url(command["id"]), json={"status": "done"}, headers=bearer(their_key)
    )
    assert answer.status_code == 404
    assert answer.json()["detail"] == "Такої команди для цього ПК немає."
    assert commands.status_of(mine.id)["status"] == "fetched"


# --------------------------------------------------------------------------
# The door
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_acts_open_at_rank_five_and_two_kinds_only(db, make_worker, client, auth_cookie):
    # «Керівник зміни» holds `manage_devices` since «Х-1» (07.10.2026); the
    # foreman below him does not.
    foreman = await make_worker(role="sub_admin", tg_chat_id="3410010")
    boss = await make_worker(role="super_admin", tg_chat_id="3410011")
    agent, _ = await a_pc(db)

    refused = await client.post(
        command_url(agent.id), json={"kind": "reboot"}, headers=auth_cookie(foreman)
    )
    assert refused.status_code == 403

    unknown = await client.post(
        command_url(agent.id), json={"kind": "shell"}, headers=auth_cookie(boss)
    )
    assert unknown.status_code == 422
    assert commands.status_of(agent.id) is None


@pytest.mark.asyncio
async def test_three_presses_a_minute_per_pc_and_the_next_pc_is_not_charged(
    db, make_worker, client, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="3410012")
    agent, _ = await a_pc(db)
    other, _ = await a_pc(db, hostname="station-2")
    headers = auth_cookie(boss)

    answers = [
        (await client.post(command_url(agent.id), json={"kind": "reboot"}, headers=headers))
        for _ in range(4)
    ]

    assert [a.status_code for a in answers] == [200, 409, 409, 429]
    elsewhere = await client.post(command_url(other.id), json={"kind": "reboot"}, headers=headers)
    assert elsewhere.status_code == 200


@pytest.mark.asyncio
async def test_the_page_shows_each_pcs_last_command(db, make_worker, client, auth_cookie):
    boss = await make_worker(role="super_admin", tg_chat_id="3410013")
    agent, _ = await a_pc(db)
    quiet, _ = await a_pc(db, hostname="station-2")
    await commands.send(db, agent.id, commands.REBOOT, boss)

    page = (await client.get(DEVICES, headers=auth_cookie(boss))).json()["data"]
    by_id = {pc["agent_id"]: pc for pc in page["pcs"]}

    assert by_id[agent.id]["command"]["kind"] == "reboot"
    assert by_id[agent.id]["command"]["status"] == "sent"
    assert by_id[agent.id]["command"]["sent_by"] == boss.full_name
    assert by_id[quiet.id]["command"] is None
