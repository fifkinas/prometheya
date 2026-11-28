"""The table PC's agent updates itself, and never while its table works («ПГ-6b», P-175).

What this file holds the server to: every guard of D6 (S1–S9) refuses the offer
on its own; «Оновити зараз» keeps the guards that protect a working table and
says which one in a sentence; the canary goes first and the rest follow in waves
of five; a version that failed to start on one PC stops for every PC, while a
dead network stops nobody; every attempt is a row, so a deploy in the middle of
a rollout forgets nothing; and Telegram hears a halt once and the end of a
rollout once -- never once per PC.

The symptom this answers (P-175 «What it gives»): station-1 ran agent 1.1 on
28.11.2026 while 1.2 had shipped on 27.11 -- the hand path left it behind.

The release is a fake one in a temp dir, signed by a throwaway key made here;
the server never verifies a signature (the PC does), so the tests need only the
files to be there. `ssh-keygen` is used when the machine has it.
"""

import shutil
import subprocess
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from core.devices import MAX_FAILED_VERSIONS, clean_self_update, clean_station
from core.serials import mint_serial
from database.models import (
    AdminActionLog,
    AgentUpdate,
    BatteryConfig,
    BatteryUnit,
    LabelRun,
    PrintAgent,
    ScanRefusal,
    StageEvent,
    Workplace,
    WorkplaceBinding,
)
from main import CONSTRAINT_MESSAGES
from services import agent_release as rel_mod
from services import print_agent_service as agents
from services import station_commands as commands
from services.production_service import ensure_settings

POLL = "/api/v1/agent/poll"
ACK = "/api/v1/agent/update/ack"
FILE = "/api/v1/agent/release/agent.py"
SIG = "/api/v1/agent/release/agent.py.sig"
DEVICES = "/api/v1/admin/devices"
REPORT = {"present": True, "device": "", "serial": ""}

NEW = "1.4"
OLD = "1.3"


def bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def _write_release(directory: Path, version: str, *, signed: bool, installer: int = 3) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    body = (
        '"""A fake agent for the server\'s tests."""\n'
        f'AGENT_VERSION = "{version}"\n'
        f"REQUIRES_INSTALLER = {installer}\n"
        "print('agent')\n"
    )
    agent_file = directory / "agent.py"
    agent_file.write_bytes(body.encode())
    keygen = shutil.which("ssh-keygen")
    if keygen:
        key = directory / "throwaway_key"
        if not key.exists():
            subprocess.run(  # noqa: S603 — fixed argv, the ssh-keygen found on PATH
                [keygen, "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                check=True,
                capture_output=True,
            )
        public = (directory / "throwaway_key.pub").read_text().split()
        (directory / "release_signers").write_text(
            f'prometheya-agent-release namespaces="prometheya-agent" {public[0]} {public[1]}\n'
        )
        if signed:
            sig = directory / "agent.py.sig"
            sig.unlink(missing_ok=True)
            subprocess.run(  # noqa: S603 — fixed argv, a temp file of this test
                [keygen, "-Y", "sign", "-f", str(key), "-n", "prometheya-agent", str(agent_file)],
                check=True,
                capture_output=True,
            )
    else:
        (directory / "release_signers").write_text("prometheya-agent-release ssh-ed25519 AAAA\n")
        if signed:
            (directory / "agent.py.sig").write_text(
                "-----BEGIN SSH SIGNATURE-----\nZmFrZQ==\n-----END SSH SIGNATURE-----\n"
            )
    return directory


@pytest.fixture
def signed(tmp_path) -> rel_mod.Release:
    release = rel_mod.use_release(_write_release(tmp_path / "signed", NEW, signed=True))
    assert release.signed and release.version == NEW
    return release


@pytest.fixture(autouse=True)
async def a_fresh_process(tmp_path, monkeypatch):
    """Process memory and Redis as a fresh backend has them; the server steady for an hour."""
    from core.redis_client import redis_client

    def wipe() -> None:
        commands.reset()
        agents.reset_stamps()
        for store in (agents._outbox, agents._wakeups, agents._issued, agents._futures):
            store.clear()

    wipe()
    rel_mod.use_release(_write_release(tmp_path / "unsigned", NEW, signed=False))
    monkeypatch.setattr(agents, "PROCESS_STARTED_AT", datetime.now(UTC) - timedelta(hours=1))
    for pattern in (
        "rl:agent_*",
        "rl:printer_admin*",
        "rl:devices_read*",
        "agent_update:*",
    ):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    wipe()
    rel_mod.use_release(None)


@pytest.fixture
def told(monkeypatch) -> list[str]:
    """What would have gone to Telegram, at the device alerts' own door."""
    sent: list[str] = []

    async def deliver(db, notices):
        for notice in notices:
            assert notice.code == "agent_update"
            sent.append(notice.text)

    monkeypatch.setattr("services.device_inventory.deliver", deliver)
    return sent


async def a_table(db, code: str, label: str) -> Workplace:
    table = Workplace(code=code, station_kind="assembly", label_uk=label)
    db.add(table)
    await db.flush()
    return table


async def a_pc(
    db,
    *,
    name: str = "Тестовий ПК 1",
    version: str = OLD,
    generation: int = 3,
    units: list[str] | None = None,
    failed: list[str] | None = None,
    uptime: int = 3600,
    steady_minutes: int = 10,
) -> tuple[PrintAgent, str]:
    """A PC that can update itself and is idle, unless a test says otherwise."""
    key = agents.new_key()
    agent = PrintAgent(
        label_uk=name,
        hostname=f"pc-{agents.new_key()[:6]}",
        registered_at=datetime.now(UTC),
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(key),
        enrolled_at=datetime.now(UTC),
        last_seen_at=datetime.now(UTC),
        agent_version=version,
        last_report={
            "present": True,
            "device": "",
            "kiosk_units": units or [],
            "uptime_seconds": uptime,
            "self_update": {"generation": generation, "failed": failed or [], "free_kb": 900000},
        },
    )
    db.add(agent)
    await db.flush()
    agents._steady_since[agent.id] = datetime.now(UTC) - timedelta(minutes=steady_minutes)
    agents._last_poll[agent.id] = datetime.now(UTC)
    return agent, key


async def a_scan(db, table: Workplace, when: datetime) -> None:
    card = BatteryConfig(name=f"PRO-UPD-{agents.new_key()[:8]}", norm=1)
    db.add(card)
    await db.flush()
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage="welded")
    db.add(unit)
    await db.flush()
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="welded",
            pass_no=1,
            scanned_at=when,
            source="station",
            workplace_id=table.id,
        )
    )
    await db.flush()


async def rows(db, agent_id: int | None = None) -> list[AgentUpdate]:
    query = select(AgentUpdate).order_by(AgentUpdate.id)
    if agent_id is not None:
        query = query.where(AgentUpdate.agent_id == agent_id)
    return list((await db.execute(query.execution_options(populate_existing=True))).scalars())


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


async def done_row(db, agent: PrintAgent, minutes_ago: int) -> None:
    """The PC took N and proved it `minutes_ago`: the row and the version it polls with."""
    at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    db.add(
        AgentUpdate(
            agent_id=agent.id,
            from_version=OLD,
            to_version=NEW,
            by="auto",
            offered_at=at - timedelta(minutes=1),
            staged_at=at - timedelta(seconds=30),
            finished_at=at,
            state="done",
        )
    )
    agent.agent_version = NEW
    await db.flush()


def poll_body(units: list[str] | None = None) -> dict:
    return {
        "printer": REPORT,
        "agent_version": OLD,
        "station": {
            "hostname": "pc",
            "uptime_seconds": 3600,
            "kiosk_units": units or [],
            "self_update": {"generation": 3, "failed": [], "free_kb": 900000},
        },
    }


# --------------------------------------------------------------------------
# The release
# --------------------------------------------------------------------------


def test_versions_compare_as_numbers_so_one_ten_is_above_one_nine():
    assert rel_mod.version_tuple("1.10") > rel_mod.version_tuple("1.9")
    assert rel_mod.version_tuple("1.4") > rel_mod.version_tuple("1.3")
    assert rel_mod.version_tuple("1.x") is None
    assert rel_mod.version_tuple("") is None


def test_a_build_without_the_signature_offers_nothing(tmp_path):
    release = rel_mod.read_release(_write_release(tmp_path / "r", NEW, signed=False))
    assert release.signed is False and release.version is None


def test_the_release_is_read_with_its_version_installer_and_sha256(tmp_path):
    import hashlib

    directory = _write_release(tmp_path / "r", "1.10", signed=True, installer=4)
    release = rel_mod.read_release(directory)
    body = (directory / "agent.py").read_bytes()
    assert release.signed and release.version == "1.10"
    assert release.requires_installer == 4
    assert release.sha256 == hashlib.sha256(body).hexdigest()
    assert release.size == len(body)


def test_a_file_without_the_version_line_is_no_release(tmp_path):
    directory = _write_release(tmp_path / "r", NEW, signed=True)
    (directory / "agent.py").write_text("print('no version here')\n")
    assert rel_mod.read_release(directory).signed is False


def test_read_release_reads_the_trees_own_agent_py():
    """Review «pg6r», finding 7: the server offers the version every PC reads off the same file."""
    from station_agent import agent

    release = rel_mod.read_release(rel_mod.RELEASE_DIR)

    assert release.signed
    assert release.version == agent.AGENT_VERSION
    assert release.version == agent.release_version(release.body.decode("utf-8"))
    assert release.requires_installer == agent.REQUIRES_INSTALLER


@pytest.mark.parametrize(
    "text",
    [
        'AGENT_VERSION = "1.4"\n',
        'AGENT_VERSION = "1.4" \n',
        'AGENT_VERSION = "1.4"\t\n',
        'AGENT_VERSION = "1.4"\r\n',
        'AGENT_VERSION = "1.2.3.4.5"\n',
        'AGENT_VERSION = "1..4"\n',
        'AGENT_VERSION = "1234567"\n',
        'AGENT_VERSION = "1.4; rm -rf /"\n',
        'x = 1\nAGENT_VERSION = "1.10"\nAGENT_VERSION = "9.9"\n',
    ],
)
def test_the_server_reads_the_version_line_exactly_as_the_agent_does(text):
    from station_agent import agent

    found = rel_mod.VERSION_LINE.search(text)

    assert (found.group(1) if found else None) == agent.release_version(text)


@pytest.mark.parametrize(
    "text",
    ["REQUIRES_INSTALLER = 3\n", "REQUIRES_INSTALLER = 3 \n", "REQUIRES_INSTALLER = 12345\n"],
)
def test_the_server_reads_the_installer_line_exactly_as_the_agent_does(text):
    from station_agent import agent

    found = rel_mod.INSTALLER_LINE.search(text)

    assert (int(found.group(1)) if found else None) == agent.release_installer(text)


def test_the_poll_body_fact_is_bounded_and_cleaned():
    facts = clean_self_update(
        {
            "generation": 3,
            "failed": ["1.4", "nope", "1.5;rm", *[f"2.{i}" for i in range(20)]],
            "free_kb": 10**12,
        }
    )
    assert facts is not None
    assert facts["generation"] == 3
    assert facts["failed"][0] == "1.4"
    assert "nope" not in facts["failed"] and "1.5;rm" not in facts["failed"]
    assert len(facts["failed"]) <= MAX_FAILED_VERSIONS
    assert clean_self_update("garbage") is None
    assert "self_update" in clean_station({"hostname": "pc", "self_update": {"generation": 3}})


# --------------------------------------------------------------------------
# D6: all true → one offer and one row; each guard alone refuses
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_pc_whose_every_guard_holds_is_offered_once_and_one_row_is_written(
    db, client, signed, monkeypatch
):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    await a_table(db, "upd_1", "Збирання 1")
    agent, key = await a_pc(db, units=["upd_1"])

    first = (await client.post(POLL, json=poll_body(["upd_1"]), headers=bearer(key))).json()
    offer = first["data"]["update"]
    assert offer["version"] == NEW
    assert offer["sha256"] == signed.sha256 and offer["size"] == signed.size

    again = (await client.post(POLL, json=poll_body(["upd_1"]), headers=bearer(key))).json()
    assert again["data"]["update"]["attempt"] == offer["attempt"], "the open offer is re-sent"
    [row] = await rows(db, agent.id)
    assert (row.state, row.by, row.from_version, row.to_version) == ("offered", "auto", OLD, NEW)


@pytest.mark.asyncio
async def test_without_a_signature_the_poll_carries_no_update(db, client, monkeypatch):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    _, key = await a_pc(db)
    data = (await client.post(POLL, json=poll_body(), headers=bearer(key))).json()["data"]
    assert "update" not in data
    assert await rows(db) == []


async def _seat(db, table, pc):
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=None))


async def _scan(db, table, pc):
    await a_scan(db, table, datetime.now(UTC) - timedelta(minutes=3))


async def _refused_scan(db, table, pc):
    db.add(
        ScanRefusal(
            at=datetime.now(UTC) - timedelta(minutes=2),
            workplace_id=table.id,
            route="scan",
            reason="stage",
            detail="Тест",
        )
    )


async def _in_flight(db, table, pc):
    agents._outbox[pc.id] = deque([{"id": "job"}])


async def _printed(db, table, pc):
    agents._last_acked[pc.id] = datetime.now(UTC) - timedelta(minutes=4)


async def _open_run(db, table, pc):
    db.add(
        LabelRun(
            workplace_id=table.id,
            printer_code="upd_printer",
            label_kind="unit_qr",
            requested=5,
            printed=2,
            source="station",
            state="stopped",
        )
    )


async def _command(db, table, pc):
    commands._latest[pc.id] = commands._Command(
        id="cmd", agent_id=pc.id, kind="reboot", sent_at=datetime.now(UTC), sent_by="Тест"
    )


async def _just_rebooted(db, table, pc):
    command = commands._Command(
        id="cmd", agent_id=pc.id, kind="reboot", sent_at=datetime.now(UTC), sent_by="Тест"
    )
    command.status = "done"
    command.answered_at = datetime.now(UTC) - timedelta(seconds=30)
    commands._latest[pc.id] = command


async def _unsteady(db, table, pc):
    agents._steady_since[pc.id] = datetime.now(UTC) - timedelta(minutes=1)


async def _just_booted(db, table, pc):
    pc.last_report = {**pc.last_report, "uptime_seconds": 60}


async def _server_restarted(db, table, pc):
    agents.PROCESS_STARTED_AT = datetime.now(UTC) - timedelta(minutes=2)


async def _canary_first(db, table, pc):
    other, _ = await a_pc(db, name="Тестовий ПК 0")
    settings = await ensure_settings(db)
    settings.agent_canary_id = other.id


async def _switch_off(db, table, pc):
    (await ensure_settings(db)).agent_auto_update = False


async def _held(db, table, pc):
    pc.update_hold = True


async def _failed_before(db, table, pc):
    db.add(
        AgentUpdate(
            agent_id=pc.id,
            from_version=OLD,
            to_version=NEW,
            by="auto",
            offered_at=datetime.now(UTC) - timedelta(days=2),
            finished_at=datetime.now(UTC) - timedelta(days=2),
            state="failed",
            reason="disk",
        )
    )


async def _busy_a_minute_ago(db, table, pc):
    db.add(
        AgentUpdate(
            agent_id=pc.id,
            from_version=OLD,
            to_version=NEW,
            by="auto",
            offered_at=datetime.now(UTC) - timedelta(minutes=1, seconds=10),
            finished_at=datetime.now(UTC) - timedelta(minutes=1),
            state="refused",
            reason="busy",
        )
    )


async def _failed_on_the_pc(db, table, pc):
    pc.last_report = {
        **pc.last_report,
        "self_update": {"generation": 3, "failed": [NEW], "free_kb": 1},
    }


async def _offline(db, table, pc):
    pc.last_seen_at = datetime.now(UTC) - timedelta(minutes=5)


async def _old_launcher(db, table, pc):
    pc.last_report = {**pc.last_report, "self_update": {"generation": 2, "failed": []}}


GUARDS = [
    ("s1", _seat),
    ("s2", _scan),
    ("s2", _refused_scan),
    ("s3", _in_flight),
    ("s3", _printed),
    ("s3", _open_run),
    ("s4", _command),
    ("s4", _just_rebooted),
    ("s5", _unsteady),
    ("s5", _just_booted),
    ("s6", _server_restarted),
    ("s7", _canary_first),
    ("s8", _switch_off),
    ("held", _held),
    ("s9", _failed_before),
    ("s9", _busy_a_minute_ago),
    ("failed_here", _failed_on_the_pc),
    ("offline", _offline),
    ("old_agent", _old_launcher),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "breaker"), GUARDS, ids=[f.__name__ for _, f in GUARDS])
async def test_each_guard_alone_refuses_the_automatic_offer(db, signed, code, breaker):
    table = await a_table(db, "upd_g", "Збирання 7")
    pc, _ = await a_pc(db, units=["upd_g"])
    now = datetime.now(UTC)
    assert (await rel_mod.check(db, pc, signed, now)).ok, "the baseline is idle"

    await breaker(db, table, pc)
    await db.flush()
    verdict = await rel_mod.check(db, pc, signed, datetime.now(UTC))
    assert not verdict.ok
    assert verdict.code == code
    assert await rel_mod.offer_for(db, pc) is None
    assert [r for r in await rows(db, pc.id) if r.state == "offered"] == []


# --------------------------------------------------------------------------
# D9: «Оновити зараз»
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_button_offers_at_a_seated_idle_table_and_the_poll_carries_it(
    db, client, make_worker, auth_cookie, signed, monkeypatch
):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    boss = await make_worker(role="super_admin", tg_chat_id="3460001")
    table = await a_table(db, "upd_b", "Збирання 2")
    pc, key = await a_pc(db, units=["upd_b"])
    await _seat(db, table, pc)
    await db.flush()
    assert (await rel_mod.check(db, pc, signed, datetime.now(UTC))).code == "s1"

    pressed = await client.post(f"{DEVICES}/agents/{pc.id}/update", headers=auth_cookie(boss))
    assert pressed.status_code == 200, pressed.text
    [row] = await rows(db, pc.id)
    assert (row.by, row.actor_name, row.state) == ("button", boss.full_name, "offered")

    data = (await client.post(POLL, json=poll_body(["upd_b"]), headers=bearer(key))).json()["data"]
    assert data["update"]["attempt"] == row.id


@pytest.mark.asyncio
async def test_the_button_three_minutes_after_a_scan_says_the_table_and_the_minutes(
    db, client, make_worker, auth_cookie, signed
):
    boss = await make_worker(role="super_admin", tg_chat_id="3460002")
    table = await a_table(db, "upd_s", "Пайка 3")
    pc, _ = await a_pc(db, units=["upd_s"])
    await a_scan(db, table, datetime.now(UTC) - timedelta(minutes=3, seconds=10))

    refused = await client.post(f"{DEVICES}/agents/{pc.id}/update", headers=auth_cookie(boss))
    assert refused.status_code == 409
    assert refused.json()["detail"] == (
        "За столом «Пайка 3» сканували 3 хв тому. Агент оновлюють, коли стіл не працює 10 хвилин."
    )
    assert await rows(db) == []


@pytest.mark.asyncio
async def test_the_button_names_the_print_and_the_offline_pc(
    db, client, make_worker, auth_cookie, signed
):
    boss = await make_worker(role="super_admin", tg_chat_id="3460003")
    pc, _ = await a_pc(db, name="Тестовий ПК 5")
    agents._last_acked[pc.id] = datetime.now(UTC) - timedelta(minutes=2, seconds=5)
    refused = await client.post(f"{DEVICES}/agents/{pc.id}/update", headers=auth_cookie(boss))
    assert refused.json()["detail"] == (
        "На ПК «Тестовий ПК 5» друкували 2 хв тому. Агент оновлюють, коли друку немає 10 хвилин."
    )
    agents._last_acked.clear()
    pc.last_seen_at = datetime.now(UTC) - timedelta(minutes=5)
    await db.flush()
    refused = await client.post(f"{DEVICES}/agents/{pc.id}/update", headers=auth_cookie(boss))
    assert refused.json()["detail"] == commands.PC_NOT_ONLINE.format(pc="Тестовий ПК 5")


@pytest.mark.asyncio
async def test_the_three_writes_need_the_right_that_guards_the_reboot(
    db, client, make_worker, auth_cookie, signed
):
    worker = await make_worker()
    pc, _ = await a_pc(db)
    for method, url, body in (
        ("post", f"{DEVICES}/agents/{pc.id}/update", None),
        ("put", f"{DEVICES}/agents/{pc.id}/update-hold", {"held": True}),
        ("put", f"{DEVICES}/agent-updates", {"auto": False}),
    ):
        answer = await client.request(method, url, json=body, headers=auth_cookie(worker))
        assert answer.status_code == 403, url


@pytest.mark.asyncio
async def test_the_hold_and_the_switch_are_journaled(db, client, make_worker, auth_cookie, signed):
    boss = await make_worker(role="super_admin", tg_chat_id="3460004")
    pc, _ = await a_pc(db, name="Тестовий ПК 6")
    held = await client.put(
        f"{DEVICES}/agents/{pc.id}/update-hold", json={"held": True}, headers=auth_cookie(boss)
    )
    assert held.status_code == 200
    off = await client.put(
        f"{DEVICES}/agent-updates", json={"auto": False}, headers=auth_cookie(boss)
    )
    assert off.json()["data"] == {"auto": False, "canary_id": None}
    assert await journal(db) == [
        "Вимкнув оновлення для ПК «Тестовий ПК 6»",
        "Вимкнув самостійне оновлення агентів",
    ]
    await db.refresh(pc)
    assert pc.update_hold is True
    assert (await rel_mod.check(db, pc, signed, datetime.now(UTC), by="button")).code == "held"


# --------------------------------------------------------------------------
# D8: the canary, the waves, the halt
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_rest_wait_thirty_minutes_after_the_canary_took_the_version(db, signed):
    canary, _ = await a_pc(db, name="Тестовий ПК 0")
    pc, _ = await a_pc(db, name="Тестовий ПК 1")

    verdict = await rel_mod.check(db, pc, signed, datetime.now(UTC))
    assert (verdict.code, verdict.canary) == ("s7", "Тестовий ПК 0")
    assert (await rel_mod.check(db, canary, signed, datetime.now(UTC))).ok, "the canary goes first"

    await done_row(db, canary, minutes_ago=20)
    assert (await rel_mod.check(db, pc, signed, datetime.now(UTC))).code == "s7"
    await db.execute(
        AgentUpdate.__table__.update()
        .where(AgentUpdate.agent_id == canary.id)
        .values(finished_at=datetime.now(UTC) - timedelta(minutes=31))
    )
    assert (await rel_mod.check(db, pc, signed, datetime.now(UTC))).ok


@pytest.mark.asyncio
async def test_a_canary_silent_for_a_day_hands_the_turn_on(db, signed):
    silent, _ = await a_pc(db, name="Тестовий ПК 0")
    silent.last_seen_at = datetime.now(UTC) - timedelta(hours=25)
    pc, _ = await a_pc(db, name="Тестовий ПК 1")
    await db.flush()
    assert (await rel_mod.check(db, pc, signed, datetime.now(UTC))).ok


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["held", "installer"])
async def test_a_lowest_id_pc_that_cannot_take_the_release_is_not_the_canary(db, tmp_path, why):
    """Review «pg6r», finding 5: it would have kept every other PC waiting on it for ever."""
    release = rel_mod.use_release(
        _write_release(tmp_path / "needs4", NEW, signed=True, installer=4)
        if why == "installer"
        else _write_release(tmp_path / "plain", NEW, signed=True)
    )
    stuck, _ = await a_pc(db, name="Тестовий ПК 0", generation=3)
    if why == "held":
        stuck.update_hold = True
    pc, _ = await a_pc(db, name="Тестовий ПК 1", generation=4)
    await db.flush()

    verdict = await rel_mod.check(db, pc, release, datetime.now(UTC))

    assert verdict.ok, verdict
    fleet = await rel_mod._fleet(db, release, await ensure_settings(db), datetime.now(UTC))
    assert fleet.canary is not None and fleet.canary.id == pc.id


@pytest.mark.asyncio
async def test_a_held_canary_named_in_the_setting_hands_the_turn_to_the_lowest_id(db, signed):
    first, _ = await a_pc(db, name="Тестовий ПК 0")
    named, _ = await a_pc(db, name="Тестовий ПК 1")
    named.update_hold = True
    (await ensure_settings(db)).agent_canary_id = named.id
    await db.flush()

    fleet = await rel_mod._fleet(db, signed, await ensure_settings(db), datetime.now(UTC))

    assert fleet.canary is not None and fleet.canary.id == first.id


@pytest.mark.asyncio
async def test_the_wave_count_leaves_out_the_asking_pcs_own_open_row(db, signed):
    """Review «pg6r», finding 6: at exactly five in flight a PC's own offer was withheld."""
    canary, _ = await a_pc(db, name="Тестовий ПК 0")
    await done_row(db, canary, minutes_ago=40)
    flying = [await a_pc(db, name=f"Тестовий ПК {i}") for i in range(1, 6)]
    for pc, _ in flying:
        db.add(
            AgentUpdate(
                agent_id=pc.id,
                from_version=OLD,
                to_version=NEW,
                by="auto",
                offered_at=datetime.now(UTC),
                state="offered",
            )
        )
    await db.flush()

    verdict = await rel_mod.check(db, flying[0][0], signed, datetime.now(UTC))

    assert verdict.ok, "four others in flight; its own offer is not a fifth"


@pytest.mark.asyncio
async def test_no_more_than_five_pcs_are_in_flight_after_the_canary(db, signed):
    canary, _ = await a_pc(db, name="Тестовий ПК 0")
    await done_row(db, canary, minutes_ago=40)
    flying = [await a_pc(db, name=f"Тестовий ПК {i}") for i in range(1, 6)]
    for pc, _ in flying:
        db.add(
            AgentUpdate(
                agent_id=pc.id,
                from_version=OLD,
                to_version=NEW,
                by="auto",
                offered_at=datetime.now(UTC),
                state="offered",
            )
        )
    sixth, _ = await a_pc(db, name="Тестовий ПК 6")
    await db.flush()
    assert (await rel_mod.check(db, sixth, signed, datetime.now(UTC))).code == "s7"
    first = await rows(db, flying[0][0].id)
    first[0].state = "done"
    first[0].finished_at = datetime.now(UTC)
    await db.flush()
    assert (await rel_mod.check(db, sixth, signed, datetime.now(UTC))).ok


@pytest.mark.asyncio
async def test_a_bad_signature_halts_every_pc_and_telegram_hears_it_once(db, client, signed, told):
    first, key1 = await a_pc(db, name="Тестовий ПК 0")
    second, key2 = await a_pc(db, name="Тестовий ПК 1")
    third, _ = await a_pc(db, name="Тестовий ПК 2")
    offer = await rel_mod.offer_for(db, first)
    assert offer is not None

    answer = await client.post(
        ACK,
        json={
            "attempt": offer["attempt"],
            "version": NEW,
            "status": "refused",
            "reason": "signature",
        },
        headers=bearer(key1),
    )
    assert answer.status_code == 200
    verdict = await rel_mod.check(db, third, signed, datetime.now(UTC), by="button")
    assert verdict.code == "halted"
    assert verdict.detail == (
        "Версію 1.4 зупинено: вона не запустилась на ПК «Тестовий ПК 0». Чекаємо наступну версію."
    )
    assert told == [
        "Оновлення агентів до 1.4 зупинено: на ПК «Тестовий ПК 0» версія не запустилась "
        "(підпис не збігся). Решта ПК лишаються на своїх версіях."
    ]
    assert await journal(db) == [
        "Агент на ПК «Тестовий ПК 0»: версія 1.4 не запустилась (підпис не збігся), ПК працює на 1.3"
    ]

    # A second halting failure of the same version is a journal line, not a second message.
    db.add(
        AgentUpdate(
            agent_id=second.id,
            from_version=OLD,
            to_version=NEW,
            by="button",
            offered_at=datetime.now(UTC),
            state="offered",
        )
    )
    await db.flush()
    [row] = await rows(db, second.id)
    await client.post(
        ACK,
        json={"attempt": row.id, "version": NEW, "status": "refused", "reason": "compile"},
        headers=bearer(key2),
    )
    assert len(told) == 1


@pytest.mark.asyncio
async def test_a_dead_network_halts_nobody_and_says_nothing(db, client, signed, told):
    first, key = await a_pc(db, name="Тестовий ПК 0")
    second, _ = await a_pc(db, name="Тестовий ПК 1")
    offer = await rel_mod.offer_for(db, first)
    assert offer is not None
    for status in ("staged", "rolled_back"):
        body = {"attempt": offer["attempt"], "version": NEW, "status": status}
        if status == "rolled_back":
            body["reason"] = "network"
        assert (await client.post(ACK, json=body, headers=bearer(key))).status_code == 200

    [row] = await rows(db, first.id)
    assert (row.state, row.reason) == ("deferred", "network")
    assert await rel_mod.halt_of(db, NEW) is None
    assert (await rel_mod.check(db, second, signed, datetime.now(UTC), by="button")).ok
    assert told == []
    assert await journal(db) == []


@pytest.mark.asyncio
async def test_staged_reruns_the_guards_and_a_seat_taken_since_the_offer_is_a_409(
    db, client, signed, told
):
    """Review «pg6r», finding 1: someone sat down between the offer and the restart."""
    table = await a_table(db, "upd_seat", "Збирання 9")
    pc, key = await a_pc(db, units=["upd_seat"])
    offer = await rel_mod.offer_for(db, pc)
    assert offer is not None
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=None))
    await db.commit()

    staged = {"attempt": offer["attempt"], "version": NEW, "status": "staged"}
    answer = await client.post(ACK, json=staged, headers=bearer(key))

    assert answer.status_code == 409
    assert "Тестовий ПК 1" in answer.json()["detail"]
    [row] = await rows(db, pc.id)
    assert row.state == "offered"
    assert agents.updating_pc(pc.id) is None, "a print is not told the PC is updating"

    busy = {**staged, "status": "refused", "reason": "busy"}
    assert (await client.post(ACK, json=busy, headers=bearer(key))).status_code == 200
    [row] = await rows(db, pc.id)
    assert (row.state, row.reason) == ("refused", "busy")
    assert told == [] and await journal(db) == []


@pytest.mark.asyncio
async def test_a_staged_ack_with_every_guard_holding_is_accepted(db, client, signed):
    pc, key = await a_pc(db)
    offer = await rel_mod.offer_for(db, pc)
    assert offer is not None

    staged = {"attempt": offer["attempt"], "version": NEW, "status": "staged"}
    assert (await client.post(ACK, json=staged, headers=bearer(key))).status_code == 200
    [row] = await rows(db, pc.id)
    assert row.state == "staged"


@pytest.mark.asyncio
async def test_refused_busy_after_staged_closes_the_row_without_a_halt(db, client, signed, told):
    """Review «pg6r», finding 3: the PC never heard the 200 of its `staged` and says `busy` later."""
    first, key = await a_pc(db, name="Тестовий ПК 0")
    second, _ = await a_pc(db, name="Тестовий ПК 1")
    offer = await rel_mod.offer_for(db, first)
    assert offer is not None
    staged = {"attempt": offer["attempt"], "version": NEW, "status": "staged"}
    assert (await client.post(ACK, json=staged, headers=bearer(key))).status_code == 200

    busy = {**staged, "status": "refused", "reason": "busy"}
    assert (await client.post(ACK, json=busy, headers=bearer(key))).status_code == 200

    [row] = await rows(db, first.id)
    assert (row.state, row.reason) == ("refused", "busy")
    assert agents.updating_pc(first.id) is None
    assert await rel_mod.settle(db, datetime.now(UTC) + timedelta(minutes=20)) == []
    assert await rel_mod.halt_of(db, NEW) is None
    assert (await rel_mod.check(db, second, signed, datetime.now(UTC), by="button")).ok
    assert told == [] and await journal(db) == []


@pytest.mark.asyncio
async def test_rolled_back_crash_on_a_done_row_fails_it_and_halts_the_version(
    db, client, signed, told
):
    """Review «pg6r», finding 4: the launcher fell back after promotion -- three quick crashes."""
    first, key = await a_pc(db, name="Тестовий ПК 0")
    second, _ = await a_pc(db, name="Тестовий ПК 1")
    offer = await rel_mod.offer_for(db, first)
    assert offer is not None
    for status in ("staged", "running"):
        body = {"attempt": offer["attempt"], "version": NEW, "status": status}
        assert (await client.post(ACK, json=body, headers=bearer(key))).status_code == 200

    back = {"attempt": offer["attempt"], "version": NEW, "status": "rolled_back", "reason": "crash"}
    assert (await client.post(ACK, json=back, headers=bearer(key))).status_code == 200

    [row] = await rows(db, first.id)
    assert (row.state, row.reason) == ("failed", "crash")
    verdict = await rel_mod.check(db, second, signed, datetime.now(UTC), by="button")
    assert verdict.code == "halted"
    assert (await journal(db))[-1] == (
        "Агент на ПК «Тестовий ПК 0»: версія 1.4 не запустилась (впала під час запуску), "
        "ПК працює на 1.3"
    )
    assert len(told) == 1 and "зупинено" in told[0]

    # Said twice, it changes nothing more.
    assert (await client.post(ACK, json=back, headers=bearer(key))).status_code == 200
    assert len(told) == 1


@pytest.mark.asyncio
async def test_a_busy_refusal_is_a_row_and_nothing_else(db, client, signed, told):
    pc, key = await a_pc(db)
    offer = await rel_mod.offer_for(db, pc)
    assert offer is not None
    body = {"attempt": offer["attempt"], "version": NEW, "status": "refused", "reason": "busy"}
    assert (await client.post(ACK, json=body, headers=bearer(key))).status_code == 200
    [row] = await rows(db, pc.id)
    assert (row.state, row.reason) == ("refused", "busy")
    assert told == [] and await journal(db) == []


# --------------------------------------------------------------------------
# The PC's answer: done, the journal, the end of the rollout
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_running_marks_done_journals_it_and_telegram_hears_the_end_of_the_rollout_once(
    db, client, signed, told
):
    first, key1 = await a_pc(db, name="Тестовий ПК 0")
    second, key2 = await a_pc(db, name="Тестовий ПК 1")
    await a_pc(db, name="Старий ПК", version="1.2", generation=0)  # not counted: hand-installed

    for pc, key in ((first, key1), (second, key2)):
        attempt = await rel_mod._insert_attempt(
            db, pc, signed, by="auto", actor_name=None, now=datetime.now(UTC)
        )
        for status in ("staged", "running"):
            answer = await client.post(
                ACK,
                json={"attempt": attempt, "version": NEW, "status": status},
                headers=bearer(key),
            )
            assert answer.status_code == 200, answer.text
        await db.refresh(pc)
        assert pc.agent_version == NEW
        if pc is first:
            assert told == [], "one PC of two is not the end"
            await db.execute(
                AgentUpdate.__table__.update()
                .where(AgentUpdate.agent_id == first.id)
                .values(finished_at=datetime.now(UTC) - timedelta(minutes=31))
            )

    assert [r.state for r in await rows(db)] == ["done", "done"]
    assert await journal(db) == [
        "Агент на ПК «Тестовий ПК 0» оновлено 1.3 → 1.4 (сам)",
        "Агент на ПК «Тестовий ПК 1» оновлено 1.3 → 1.4 (сам)",
    ]
    assert told == ["Агент 1.4 стоїть на всіх ПК, що оновлюються самі: 2."]

    await rel_mod._tell_rollout_end(db, NEW)
    assert len(told) == 1, "one message per rollout, never two"


@pytest.mark.asyncio
async def test_the_button_s_update_is_journaled_with_the_person(
    db, client, make_worker, auth_cookie, signed, told
):
    boss = await make_worker(role="super_admin", tg_chat_id="3460005")
    pc, key = await a_pc(db, name="Тестовий ПК 7")
    pressed = await client.post(f"{DEVICES}/agents/{pc.id}/update", headers=auth_cookie(boss))
    attempt = pressed.json()["data"]["attempt"]
    for status in ("staged", "running"):
        body = {"attempt": attempt, "version": NEW, "status": status}
        assert (await client.post(ACK, json=body, headers=bearer(key))).status_code == 200
    assert (await journal(db))[-1] == (
        f"Агент на ПК «Тестовий ПК 7» оновлено 1.3 → 1.4 (кнопкою — {boss.full_name})"
    )


@pytest.mark.asyncio
async def test_an_answer_about_another_pc_s_attempt_is_a_404(db, client, signed):
    mine, _ = await a_pc(db, name="Тестовий ПК 0")
    _, other_key = await a_pc(db, name="Тестовий ПК 1")
    attempt = await rel_mod._insert_attempt(
        db, mine, signed, by="auto", actor_name=None, now=datetime.now(UTC)
    )
    body = {"attempt": attempt, "version": NEW, "status": "running"}
    assert (await client.post(ACK, json=body, headers=bearer(other_key))).status_code == 404
    wrong = {"attempt": attempt, "version": "1.9", "status": "running"}
    assert (await client.post(ACK, json=wrong, headers=bearer(other_key))).status_code == 404
    bad = {"attempt": attempt, "version": NEW, "status": "installed"}
    assert (await client.post(ACK, json=bad, headers=bearer(other_key))).status_code == 422


# --------------------------------------------------------------------------
# The print's sentence, the lazy closings, a restart in the middle
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_print_that_times_out_while_the_agent_restarts_says_so(
    db, client, signed, monkeypatch
):
    monkeypatch.setattr(agents, "ACK_TIMEOUT_SECONDS", 0.05)
    pc, key = await a_pc(db, name="Тестовий ПК 3")
    offer = await rel_mod.offer_for(db, pc)
    assert offer is not None
    body = {"attempt": offer["attempt"], "version": NEW, "status": "staged"}
    assert (await client.post(ACK, json=body, headers=bearer(key))).status_code == 200

    with pytest.raises(agents.AgentPrintError) as caught:
        await agents.dispatch(pc.id, "upd_printer", "Принтер столу", b"^L\nE\n", "Тест")
    assert str(caught.value) == "ПК «Тестовий ПК 3» саме оновлює агент — повторіть друк за хвилину."

    agents.clear_updating(pc.id)
    with pytest.raises(agents.AgentPrintError) as caught:
        await agents.dispatch(pc.id, "upd_printer", "Принтер столу", b"^L\nE\n", "Тест")
    assert "Перевірте кабель принтера" in str(caught.value)


@pytest.mark.asyncio
async def test_rows_nobody_moved_on_are_closed_lazily(db, client, signed, told):
    offered_pc, offered_key = await a_pc(db, name="Тестовий ПК 0")
    staged_pc, _ = await a_pc(db, name="Тестовий ПК 1")
    long_ago = datetime.now(UTC) - timedelta(minutes=20)
    for pc, state in ((offered_pc, "offered"), (staged_pc, "staged")):
        db.add(
            AgentUpdate(
                agent_id=pc.id,
                from_version=OLD,
                to_version=NEW,
                by="auto",
                offered_at=long_ago,
                staged_at=long_ago if state == "staged" else None,
                state=state,
            )
        )
    await db.flush()

    hung = await rel_mod.settle(db, datetime.now(UTC))
    await rel_mod.announce_failures(db, hung)
    deferred, failed = await rows(db)
    assert (deferred.state, deferred.reason) == ("deferred", None)
    assert (failed.state, failed.reason) == ("failed", "hang")
    assert (await journal(db)) == [
        "Агент на ПК «Тестовий ПК 1»: версія 1.4 не запустилась (зависла після запуску), "
        "ПК працює на 1.3"
    ]
    assert len(told) == 1, "a hang halts the version: one message"

    # The PC that took its offer late still says «running», and the row follows it.
    body = {"attempt": deferred.id, "version": NEW, "status": "running"}
    assert (await client.post(ACK, json=body, headers=bearer(offered_key))).status_code == 200
    [row] = await rows(db, offered_pc.id)
    assert row.state == "done"


@pytest.mark.asyncio
async def test_a_backend_restart_mid_rollout_forgets_nothing_and_waits_five_minutes(db, signed):
    pc, _ = await a_pc(db)
    offer = await rel_mod.offer_for(db, pc)
    assert offer is not None

    # The deploy: process memory is gone, the rows are not.
    agents.reset_stamps()
    agents.PROCESS_STARTED_AT = datetime.now(UTC)
    [row] = await rows(db, pc.id)
    assert row.state == "offered"
    assert (await rel_mod.check(db, pc, signed, datetime.now(UTC))).code == "s6"
    assert await rel_mod.offer_for(db, pc) is None

    agents.PROCESS_STARTED_AT = datetime.now(UTC) - timedelta(minutes=6)
    agents._steady_since[pc.id] = datetime.now(UTC) - timedelta(minutes=4)
    again = await rel_mod.offer_for(db, pc)
    assert again is not None and again["attempt"] == offer["attempt"]


# --------------------------------------------------------------------------
# The two downloads
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_downloads_refuse_a_wrong_key_and_a_build_without_a_signature(db, client):
    _, key = await a_pc(db)
    assert (await client.get(FILE, headers=bearer("not-a-key"))).status_code == 401
    missing = await client.get(FILE, headers=bearer(key))
    assert missing.status_code == 404
    assert missing.json()["detail"] == rel_mod.UNSIGNED
    assert (await client.get(SIG, headers=bearer(key))).status_code == 404


@pytest.mark.asyncio
async def test_the_downloads_hand_out_the_bytes_and_are_rate_limited(db, client, signed):
    _, key = await a_pc(db)
    body = await client.get(FILE, headers=bearer(key))
    assert body.status_code == 200 and body.content == signed.body
    sig = await client.get(SIG, headers=bearer(key))
    assert sig.status_code == 200 and sig.content == signed.signature
    assert (
        await client.get(FILE, headers={**bearer(key), "X-Forwarded-Proto": "http"})
    ).status_code == 403
    codes = [(await client.get(SIG, headers=bearer(key))).status_code for _ in range(40)]
    assert 429 in codes


# --------------------------------------------------------------------------
# The panel's payload
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_devices_page_carries_each_pc_s_line_and_the_strip(
    db, client, make_worker, auth_cookie, signed
):
    boss = await make_worker(role="super_admin", tg_chat_id="3460006")
    waiting, _ = await a_pc(db, name="Тестовий ПК 0")
    newest, _ = await a_pc(db, name="Тестовий ПК 1", version=NEW)
    old, _ = await a_pc(db, name="Тестовий ПК 2", version="1.2", generation=0)
    page = (await client.get(DEVICES, headers=auth_cookie(boss))).json()["data"]

    assert page["agent_release"] == {
        "version": NEW,
        "signed": True,
        "auto": True,
        "canary_id": None,
        "canary_name": "Тестовий ПК 0",
    }
    lines = {pc["agent_id"]: pc["agent_update"] for pc in page["pcs"]}
    assert lines[waiting.id]["state"] == "waits" and lines[waiting.id]["can_update"] is True
    assert lines[newest.id]["state"] == "newest"
    assert lines[old.id]["state"] == "old_agent" and lines[old.id]["can_update"] is False


@pytest.mark.asyncio
async def test_without_a_signature_the_page_says_so_and_no_card_offers_the_button(
    db, client, make_worker, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="3460007")
    pc, _ = await a_pc(db)
    page = (await client.get(DEVICES, headers=auth_cookie(boss))).json()["data"]
    assert page["agent_release"]["signed"] is False
    [line] = [p["agent_update"] for p in page["pcs"] if p["agent_id"] == pc.id]
    assert (line["state"], line["can_update"]) == ("unsigned", False)


# --------------------------------------------------------------------------
# The schema
# --------------------------------------------------------------------------


def test_every_named_constraint_of_the_attempts_has_its_message():
    for name in (
        "fk_agent_updates_agent",
        "ck_agent_updates_by",
        "ck_agent_updates_state",
        "uq_agent_updates_one_open",
        "fk_production_settings_agent_canary",
    ):
        assert CONSTRAINT_MESSAGES.get(name), name


@pytest.mark.asyncio
async def test_the_database_holds_one_open_attempt_per_pc(db):
    pc, _ = await a_pc(db)
    for _ in range(2):
        db.add(
            AgentUpdate(
                agent_id=pc.id, from_version=OLD, to_version=NEW, by="auto", state="offered"
            )
        )
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.flush()
    assert "uq_agent_updates_one_open" in str(caught.value)


@pytest.mark.asyncio
async def test_the_guard_queries_walk_their_indexes(db):
    """Invariant 20: S1–S3 read the indexes whose leading column is the table.

    Seeded with refused scans spread over a month, analysed, sequential scans
    off so that the plan names the index the query is shaped for.
    """
    table = await a_table(db, "upd_x", "Збирання 9")
    now = datetime.now(UTC)
    for i in range(400):
        db.add(
            ScanRefusal(
                at=now - timedelta(hours=i * 2),
                workplace_id=table.id,
                route="scan",
                reason="stage",
                detail="Тест",
            )
        )
    await db.flush()
    await db.execute(text("ANALYZE scan_refusals"))
    await db.execute(text("SET LOCAL enable_seqscan = off"))

    connection = await db.connection()

    async def plan(query) -> str:
        compiled = query.compile(
            dialect=connection.dialect, compile_kwargs={"render_postcompile": True}
        )
        result = await connection.exec_driver_sql("EXPLAIN " + str(compiled), compiled.params)
        return "\n".join(result.scalars())

    cutoff = now - timedelta(minutes=10)
    stage_q, refusal_q = rel_mod.scan_queries([table.id], cutoff)
    assert "ix_stage_events_workplace_scanned" in await plan(stage_q)
    # Either bounded index serves: the table's (workplace_id, at), or (at) when
    # the ten minutes are the narrower cut. Never a walk of the whole table.
    refusals = await plan(refusal_q)
    assert "Seq Scan" not in refusals
    assert "ix_scan_refusals_workplace_at" in refusals or "ix_scan_refusals_at" in refusals
    assert "uq_workplace_bindings_open_wp" in await plan(rel_mod.seated_query([table.id]))
    assert "ix_label_runs_open_workplace" in await plan(rel_mod.open_run_query([table.id]))
    count = (await db.execute(select(func.count()).select_from(ScanRefusal))).scalar_one()
    assert count >= 400
