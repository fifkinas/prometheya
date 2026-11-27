"""«Повернути ПК» and the knock of a revoked PC («ПГ-2», P-168 D4).

26.11.2026: station-1 was revoked on 21.11, stood switched on with its printer
plugged in, and was refused every ten minutes for five days -- seen only in its
own journal. The panel now hears the knock, and a holder of the revoke's own
right returns the PC in one press, its key unchanged.

Addresses are made up (`192.0.2.x`, RFC 5737).
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from api.routers.print_agent import AGENT_REVOKED_DETAIL
from core.redis_client import redis_client
from database.models import AdminActionLog, PrintAgent
from services import print_agent_service as agents
from services.printer_admin_service import AGENT_NOT_RESTORABLE

POLL = "/api/v1/agent/poll"
DEVICES = "/api/v1/admin/devices"
PRINTERS = "/api/v1/admin/printers/agents"
REPORT = {"present": True, "device": "", "serial": ""}


def restore_url(agent_id: int) -> str:
    return f"{PRINTERS}/{agent_id}/restore"


def bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture(autouse=True)
async def no_knocks_carried():
    for pattern in ("agent:knock:*", "rl:printer_admin*", "rl:devices_read*", "rl:agent_*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    async for key in redis_client.scan_iter("agent:knock:*"):
        await redis_client.delete(key)


async def a_pc(
    db, *, hostname: str, revoked: bool = True, key: bool = True
) -> tuple[PrintAgent, str]:
    secret = agents.new_key()
    now = datetime.now(UTC)
    agent = PrintAgent(
        label_uk="",
        hostname=hostname,
        registered_at=now - timedelta(days=10),
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(secret) if key else None,
        enrolled_at=now - timedelta(days=10) if key else None,
        last_seen_at=now - timedelta(days=6) if key else None,
        agent_version="1.1" if key else None,
        last_report={"present": True, "device": ""},
        offline_notified_at=now - timedelta(days=6) if key else None,
        revoked_at=now - timedelta(days=5) if revoked else None,
        revoked_by_name="Тест Директор" if revoked else None,
    )
    db.add(agent)
    await db.flush()
    return agent, secret


async def printers_journal(db) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Принтери")
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )


# --- the restore -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_restore_clears_both_halves_and_the_notice_and_is_journaled(
    db, make_worker, client, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="3690001")
    agent, _ = await a_pc(db, hostname="station-1")
    key_hash = agent.key_hash

    answer = await client.post(restore_url(agent.id), headers=auth_cookie(boss))

    assert answer.status_code == 200
    await db.refresh(agent)
    assert agent.revoked_at is None
    assert agent.revoked_by_name is None
    assert agent.offline_notified_at is None
    # The key is the plant's own and stays: the PC is accepted at its next retry.
    assert agent.key_hash == key_hash
    [line] = await printers_journal(db)
    assert line == "Повернув агента ПК «station-1»"
    actor = (
        await db.execute(
            select(AdminActionLog.admin_name).where(AdminActionLog.action_type == "Принтери")
        )
    ).scalar_one()
    assert actor == boss.full_name


@pytest.mark.asyncio
async def test_a_restored_pc_is_accepted_at_its_next_poll(
    db, make_worker, client, auth_cookie, monkeypatch
):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    boss = await make_worker(role="super_admin", tg_chat_id="3690002")
    agent, secret = await a_pc(db, hostname="station-1")

    refused = await client.post(POLL, json={"printer": REPORT}, headers=bearer(secret))
    assert refused.status_code == 401
    await client.post(restore_url(agent.id), headers=auth_cookie(boss))
    accepted = await client.post(POLL, json={"printer": REPORT}, headers=bearer(secret))

    assert accepted.status_code == 200


@pytest.mark.asyncio
async def test_a_pc_without_a_stored_key_is_a_409_with_the_sentence(
    db, make_worker, client, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="3690003")
    agent, _ = await a_pc(db, hostname="station-9", key=False)

    answer = await client.post(restore_url(agent.id), headers=auth_cookie(boss))

    assert answer.status_code == 409
    assert answer.json()["detail"] == AGENT_NOT_RESTORABLE
    assert AGENT_NOT_RESTORABLE == "Цей ПК не зареєстровано — видайте новий код."
    await db.refresh(agent)
    assert agent.revoked_at is not None
    assert await printers_journal(db) == []


@pytest.mark.asyncio
async def test_a_pc_that_is_not_revoked_is_a_409(db, make_worker, client, auth_cookie):
    boss = await make_worker(role="super_admin", tg_chat_id="3690004")
    agent, _ = await a_pc(db, hostname="station-2", revoked=False)

    answer = await client.post(restore_url(agent.id), headers=auth_cookie(boss))

    assert answer.status_code == 409
    assert answer.json()["detail"] == AGENT_NOT_RESTORABLE
    assert await printers_journal(db) == []


@pytest.mark.asyncio
async def test_the_restore_needs_the_revokes_right(db, make_worker, client, auth_cookie):
    reader = await make_worker(role="hr", tg_chat_id="3690005")
    agent, _ = await a_pc(db, hostname="station-1")

    answer = await client.post(restore_url(agent.id), headers=auth_cookie(reader))

    assert answer.status_code == 403
    await db.refresh(agent)
    assert agent.revoked_at is not None


@pytest.mark.asyncio
async def test_an_unknown_pc_is_a_404(db, make_worker, client, auth_cookie):
    boss = await make_worker(role="super_admin", tg_chat_id="3690006")

    answer = await client.post(restore_url(999999), headers=auth_cookie(boss))

    assert answer.status_code == 404


# --- the knock -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_refused_revoked_poll_leaves_a_knock_for_25_minutes(db, client):
    agent, secret = await a_pc(db, hostname="station-1")

    answer = await client.post(POLL, json={"printer": REPORT}, headers=bearer(secret))

    assert answer.status_code == 401
    assert answer.json()["detail"] == AGENT_REVOKED_DETAIL
    knock = await agents.read_knock(agent.id)
    assert knock is not None
    assert datetime.fromisoformat(knock["at"]) > datetime.now(UTC) - timedelta(minutes=1)
    assert knock["ip"]
    ttl = await redis_client.ttl(f"agent:knock:{agent.id}")
    assert 24 * 60 < ttl <= 25 * 60


@pytest.mark.asyncio
async def test_a_live_pc_and_an_unknown_key_leave_no_knock(db, client, monkeypatch):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    live, secret = await a_pc(db, hostname="station-2", revoked=False)
    live.last_seen_at = datetime.now(UTC)
    await db.flush()

    await client.post(POLL, json={"printer": REPORT}, headers=bearer(secret))
    await client.post(POLL, json={"printer": REPORT}, headers=bearer(agents.new_key()))

    assert [k async for k in redis_client.scan_iter("agent:knock:*")] == []


@pytest.mark.asyncio
async def test_a_failing_knock_does_not_change_the_refusal(db, client, monkeypatch):
    _, secret = await a_pc(db, hostname="station-1")

    async def broken(*args, **kwargs):
        raise ConnectionError("redis is down")

    # Both layers: Redis itself, then the helper as a whole.
    monkeypatch.setattr(redis_client, "set", broken)
    first = await client.post(POLL, json={"printer": REPORT}, headers=bearer(secret))
    monkeypatch.setattr(agents, "note_knock", broken)
    second = await client.post(POLL, json={"printer": REPORT}, headers=bearer(secret))

    for answer in (first, second):
        assert answer.status_code == 401
        assert answer.json()["detail"] == AGENT_REVOKED_DETAIL


@pytest.mark.asyncio
async def test_both_lists_carry_the_knock_of_a_revoked_pc_only(
    db, make_worker, client, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="3690007")
    knocking, _ = await a_pc(db, hostname="station-1")
    silent, _ = await a_pc(db, hostname="station-3")
    live, _ = await a_pc(db, hostname="station-2", revoked=False)
    await agents.note_knock(knocking.id, "192.0.2.45")
    # A knock left before a restore is not shown on a row that is no longer revoked.
    await agents.note_knock(live.id, "192.0.2.46")

    for url in (DEVICES, PRINTERS):
        page = (await client.get(url, headers=auth_cookie(boss))).json()["data"]
        rows = {pc["agent_id"]: pc for pc in page["pcs"]}
        assert rows[knocking.id]["knock"]["ip"] == "192.0.2.45"
        assert rows[knocking.id]["knock"]["at"]
        assert rows[silent.id]["knock"] is None
        assert rows[live.id]["knock"] is None


@pytest.mark.asyncio
async def test_a_malformed_knock_reads_as_none():
    await redis_client.set("agent:knock:424242", "not json", ex=60)
    assert await agents.read_knock(424242) is None
    await redis_client.set("agent:knock:424242", '{"at": 1, "ip": null}', ex=60)
    assert await agents.read_knock(424242) is None
