"""
The print agent: its credential, its protocol, and the run it makes honest
(«М-1», 17.09.2026).

Three things are pinned here and nowhere else.

**The credential.** An enrolment code is good once, for fifteen minutes, from
the factory LAN, over https. The key it buys exists in exactly one response and
one file on one station PC; this side keeps a sha256 of it. A revoked agent is
told that it was revoked rather than that its key is wrong, because those are
different errands for the person standing at the station.

**The reach.** An agent may print for its own printer and answer for its own
job ids. A poll returns nothing that was queued for anybody else, and an ack
for an id this agent was never handed is a 404 with nothing in it.

**The run.** This is the whole reason the agent exists: before it, a unit label
was «sent», and a serial could be committed for a label that never came out of
a machine. A run on a station printer is now acknowledged label by label, and
what was not acknowledged is handed back to the person by serial. The three
bounds that keep such a run inside nginx's window — fail-fast, the wall-clock
budget, the label cap — are bounds on a *person's* wait, so they are measured
here rather than trusted.

The numbers are shortened in most tests (a suite may not sleep fifteen
seconds); the real ones are pinned once, at the top.
"""

import asyncio
import base64
import contextlib
import time
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException

import core.printer_registry as registry
import services.printer_service as ps
import services.unit_labels as unit_labels
from api.routers.print_agent import (
    AGENT_BAD_CODE_DETAIL,
    AGENT_ENROLL_UNAVAILABLE_DETAIL,
    AGENT_OFF_LAN_DETAIL,
    AGENT_PLAIN_HTTP_DETAIL,
    AGENT_REVOKED_DETAIL,
    AGENT_UNKNOWN_KEY_DETAIL,
)
from core.printer_registry import PrinterRecord
from core.serials import serial_for_people
from database.models import BatteryConfig, PrintAgent, Printer
from services import print_agent_service as agents

ENROLL = "/api/v1/agent/enroll"
POLL = "/api/v1/agent/poll"


def ack_url(job_id: str) -> str:
    return f"/api/v1/agent/jobs/{job_id}/ack"


WAN = {"X-Forwarded-For": "203.0.113.7"}
PLAIN_HTTP = {"X-Forwarded-Proto": "http"}
LABEL = "Принтер столу «Складання 1»"
ARTICLE = "PRO-6S3P-21700-EVE50E-01"
DAY = date(2026, 9, 17)
REPORT = {"present": True, "device": "/dev/godex_assembly", "serial": "254607F6"}
JOB_ACK_404 = "Такого завдання для цього принтера немає."
# A PC that exists only in memory: the dispatch tests below never touch the
# database, and since «С-2» the outbox is keyed by the PC, not the printer.
PC = 9001


# --------------------------------------------------------------------------
# Fixtures and factories
# --------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def nothing_is_carried_between_tests():
    """The in-memory half of an agent dies with the process — and with a test.

    Outboxes, issued job ids, pending futures and aborted runs are deliberately
    not in any table: a backend restart kills a run in flight with the request
    that started it. A test is a restart, so it starts and ends on empty.
    """
    stores = (agents._outbox, agents._wakeups, agents._issued, agents._futures)

    def wipe() -> None:
        for store in stores:
            store.clear()
        agents._aborted_runs.clear()

    wipe()
    yield
    wipe()


@pytest.fixture
async def enroll_budget():
    """Ten enrolments per address per ten minutes, and Redis is not rolled back.

    Several tests here share one address, so without this the last of them
    collects a 429 that belongs to nobody — the `kiosk_budget` precedent in
    test_network_policy.py, for the same reason.
    """
    from core.redis_client import redis_client

    async for key in redis_client.scan_iter("rl:agent_*"):
        await redis_client.delete(key)
    yield


@pytest.fixture
async def pipeline(monkeypatch):
    """The print queue, driven the way the live process drives it.

    `print_worker` is started by the application's lifespan, and ASGITransport
    deliberately does not run it. A run on a station printer is awaited label by
    label, so without the dispatcher nothing here would ever be answered.

    The queue is replaced rather than drained: an `asyncio.Queue` binds itself to
    the first loop that waits on it, and every test here gets a loop of its own,
    so the module-level one would refuse the second test's worker and every
    future of that run would wait for a dispatcher that had already died.
    """
    monkeypatch.setattr(ps, "print_queue", asyncio.Queue())
    ps._printer_queues.clear()
    worker = asyncio.create_task(ps.print_worker())
    yield worker
    worker.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await worker
    ps._printer_queues.clear()


def bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def on_the_map(
    code: str,
    *,
    is_active: bool = True,
    transport: str = ps.TRANSPORT_AGENT,
    agent_id: int | None = None,
    usb_serial: str = "",
):
    """One printer on the registry every print job is routed through."""
    made = PrinterRecord(
        code,
        LABEL,
        usb_serial,
        "MOCK",
        58,
        40,
        3,
        12,
        4,
        is_active=is_active,
        transport=transport,
        agent_id=agent_id,
    )
    registry._printers[code] = made
    return made


async def station_printer(
    db, agent: PrintAgent | None = None, *, usb_serial: str = ""
) -> tuple[Printer, PrintAgent, PrinterRecord]:
    """A printer beside a table, its PC's row, and its place on the map.

    Since «С-2» the PC is the row and the printer points at it; passing an
    agent hangs a second printer on the same PC.
    """
    if agent is None:
        agent = PrintAgent(
            label_uk="",
            registered_at=datetime.now(UTC),
            registered_by_name="Тест Директор",
        )
        db.add(agent)
        await db.flush()
    code = f"st_{uuid.uuid4().hex[:8]}"
    printer = Printer(
        code=code,
        label_uk=LABEL,
        usb_serial=usb_serial,
        device_fallback="MOCK",
        width_mm=58,
        height_mm=40,
        gap_mm=3,
        darkness=12,
        speed=4,
        transport=ps.TRANSPORT_AGENT,
        agent_id=agent.id,
    )
    db.add(printer)
    await db.flush()
    return printer, agent, on_the_map(code, agent_id=agent.id, usb_serial=usb_serial)


async def enrolled(db, agent: PrintAgent) -> str:
    """What the station walks away from `/enroll` holding."""
    key = agents.new_key()
    agent.key_hash = agents._hash_key(key)
    agent.enrolled_at = datetime.now(UTC)
    await db.flush()
    return key


def alive(agent: PrintAgent, *, present: bool = True, seconds_ago: int = 0) -> None:
    agent.last_seen_at = datetime.now(UTC) - timedelta(seconds=seconds_ago)
    agent.last_report = {"present": present, "device": "/dev/godex_assembly"}


async def station(agent_id: int, plan: list[tuple[str, str | None]]) -> list[str]:
    """The agent's own loop, in the two calls it actually makes.

    One label at a time, because that is the pipeline's invariant: the drain
    task is sequential per printer, so a station never has to reason about
    order. A plan shorter than the run is a PC that stopped answering.
    """
    answered: list[str] = []
    for status, error in plan:
        jobs = await agents.wait_for_jobs(agent_id)
        if not jobs:
            break
        job = jobs[0]
        answered.append(job["title"])
        agents.ack(agent_id, job["id"], status, error)
    return answered


def serials(count: int) -> list[str]:
    return [f"{i:010d}" for i in range(1, count + 1)]


def a_battery() -> BatteryConfig:
    """Never added to the session: the label path reads the name and nothing else."""
    return BatteryConfig(name=ARTICLE, norm=1)


# --------------------------------------------------------------------------
# The numbers a person waits on
# --------------------------------------------------------------------------


def test_the_bounds_of_a_persons_wait_are_the_ones_the_design_named():
    # Every test below shortens these so the suite does not sleep through a
    # real timeout. That makes them the one thing no test would otherwise
    # notice changing, and each of them is a promise to somebody standing at a
    # printer: fifteen seconds before a station is called dead, forty before it
    # is called offline, four minutes before a run is cut short, fifteen
    # minutes of life for an enrolment code.
    assert agents.ACK_TIMEOUT_SECONDS == 15.0
    assert agents.OFFLINE_AFTER_SECONDS == 40
    assert agents.POLL_HOLD_SECONDS == 25.0
    assert agents.ENROLL_TTL_SECONDS == 900
    assert agents.MAX_JOB_BYTES == 256 * 1024
    assert unit_labels.RUN_BUDGET_SECONDS == 240.0


# --------------------------------------------------------------------------
# Enrolment
# --------------------------------------------------------------------------


@pytest.mark.db
async def test_an_enrolment_code_is_good_once(client, db, enroll_budget):
    _, agent, _ = await station_printer(db)
    code = await agents.mint_enrollment_code(agent.id, "Тест Директор")

    first = await client.post(ENROLL, json={"code": code, "hostname": "asm-01"})
    assert first.status_code == 200
    key = first.json()["data"]["key"]
    assert agent.key_hash == agents._hash_key(key), "the key itself is never stored"
    assert agent.enrolled_at is not None
    # The PC's own name goes to `hostname`, which every 1.1 poll refreshes;
    # `label_uk` is the name a person gives it on the site («С-2»).
    assert agent.hostname == "asm-01"
    assert agent.label_uk == ""

    # GETDEL, so the second reader of a code somebody read over a shoulder gets
    # the same answer as somebody who invented one.
    second = await client.post(ENROLL, json={"code": code, "hostname": "asm-02"})
    assert second.status_code == 404
    assert second.json()["detail"] == AGENT_BAD_CODE_DETAIL


@pytest.mark.db
async def test_a_code_whose_fifteen_minutes_ran_out_enrols_nothing(client, db, enroll_budget):
    from core.redis_client import redis_client

    _, agent, _ = await station_printer(db)
    code = await agents.mint_enrollment_code(agent.id, "Тест Директор")
    # What the TTL does, done by hand: the suite may not wait a quarter of an
    # hour, and the fifteen minutes themselves are pinned above.
    await redis_client.delete(agents.ENROLL_PREFIX + agents._hash_key(code))

    answer = await client.post(ENROLL, json={"code": code})

    assert answer.status_code == 404
    assert answer.json()["detail"] == AGENT_BAD_CODE_DETAIL
    assert agent.key_hash is None


@pytest.mark.db
async def test_enrolment_from_outside_the_plant_spends_nothing(client, db, enroll_budget):
    _, agent, _ = await station_printer(db)
    code = await agents.mint_enrollment_code(agent.id, "Тест Директор")

    refused = await client.post(ENROLL, json={"code": code}, headers=WAN)

    assert refused.status_code == 403
    # The agent's own sentence, not the worker-login one: an installer who
    # reads «вхід працівників можливий лише з території заводу» while setting
    # up a printer has been told about the wrong thing.
    assert refused.json()["detail"] == AGENT_OFF_LAN_DETAIL
    # The gate runs before the code is consumed, so a stranger cannot burn the
    # installer's code from the internet.
    accepted = await client.post(ENROLL, json={"code": code})
    assert accepted.status_code == 200


@pytest.mark.db
async def test_enrolment_over_plain_http_is_refused_before_the_code_is_read(
    client, db, enroll_budget
):
    _, agent, _ = await station_printer(db)
    code = await agents.mint_enrollment_code(agent.id, "Тест Директор")

    refused = await client.post(ENROLL, json={"code": code}, headers=PLAIN_HTTP)

    assert refused.status_code == 403
    assert refused.json()["detail"] == AGENT_PLAIN_HTTP_DETAIL
    assert agent.key_hash is None
    # The port-80 vhost proxies /api/ too, so without this check a misconfigured
    # agent would put its code and then its key on the wire in the clear.
    assert (await client.post(ENROLL, json={"code": code})).status_code == 200


@pytest.mark.db
async def test_redis_down_says_so_instead_of_blaming_the_code(
    client, db, monkeypatch, enroll_budget
):
    await station_printer(db)

    async def no_redis(code: str):
        raise ConnectionError("Redis не відповів")

    monkeypatch.setattr(agents, "consume_enrollment_code", no_redis)

    answer = await client.post(ENROLL, json={"code": "AB3K-7XQ2"})

    assert answer.status_code == 503
    assert answer.json()["detail"] == AGENT_ENROLL_UNAVAILABLE_DETAIL


@pytest.mark.db
async def test_re_enrolment_lifts_the_revocation_and_kills_the_old_key(client, db, enroll_budget):
    _, agent, _ = await station_printer(db)
    old = await enrolled(db, agent)
    agent.revoked_at = datetime.now(UTC)
    agent.revoked_by_name = "Тест Директор"
    await db.flush()

    code = await agents.mint_enrollment_code(agent.id, "Тест Директор")
    answer = await client.post(ENROLL, json={"code": code, "hostname": "asm-01"})
    new = answer.json()["data"]["key"]

    # The same row: the history of who revoked what and when is the «Принтери»
    # journal, which outlives the row and cannot be rewritten by the next
    # enrolment.
    assert answer.json()["data"]["agent_id"] == agent.id
    assert agent.revoked_at is None and agent.revoked_by_name is None
    assert new != old
    assert await agents.agent_for_key(db, old) is None
    assert (await agents.agent_for_key(db, new)) is agent


# --------------------------------------------------------------------------
# The key, on the two routes that carry one
# --------------------------------------------------------------------------


@pytest.mark.db
async def test_a_poll_with_no_key_at_all_is_refused(client, db):
    await station_printer(db)

    answer = await client.post(POLL, json={"printer": REPORT})

    assert answer.status_code == 401
    assert answer.json()["detail"] == AGENT_UNKNOWN_KEY_DETAIL


@pytest.mark.db
async def test_a_key_this_plant_never_issued_is_refused(client, db):
    await station_printer(db)

    answer = await client.post(POLL, json={"printer": REPORT}, headers=bearer(agents.new_key()))

    assert answer.status_code == 401
    assert answer.json()["detail"] == AGENT_UNKNOWN_KEY_DETAIL


@pytest.mark.db
async def test_a_revoked_agent_is_told_which_of_the_two_things_happened(client, db):
    _, agent, _ = await station_printer(db)
    key = await enrolled(db, agent)
    agent.revoked_at = datetime.now(UTC)
    agent.revoked_by_name = "Тест Директор"
    await db.flush()

    answer = await client.post(POLL, json={"printer": REPORT}, headers=bearer(key))

    assert answer.status_code == 401
    # «Відкликано» is one code away from working; «невірний ключ» means the key
    # on this disk was never ours. The repairs differ, so the sentences do.
    assert answer.json()["detail"] == AGENT_REVOKED_DETAIL


@pytest.mark.db
async def test_a_poll_from_outside_the_plant_is_refused_whatever_it_holds(client, db):
    _, agent, _ = await station_printer(db)
    key = await enrolled(db, agent)

    answer = await client.post(POLL, json={"printer": REPORT}, headers={**bearer(key), **WAN})

    assert answer.status_code == 403
    assert answer.json()["detail"] == AGENT_OFF_LAN_DETAIL


@pytest.mark.db
async def test_a_poll_over_plain_http_is_refused_whatever_it_holds(client, db):
    _, agent, _ = await station_printer(db)
    key = await enrolled(db, agent)

    answer = await client.post(
        POLL, json={"printer": REPORT}, headers={**bearer(key), **PLAIN_HTTP}
    )

    assert answer.status_code == 403
    assert answer.json()["detail"] == AGENT_PLAIN_HTTP_DETAIL


# --------------------------------------------------------------------------
# The poll and the ack
# --------------------------------------------------------------------------


@pytest.mark.db
async def test_a_poll_stamps_the_heartbeat_so_presence_needs_no_memory(client, db, monkeypatch):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    _, agent, _ = await station_printer(db)
    key = await enrolled(db, agent)

    answer = await client.post(
        POLL, json={"printer": REPORT, "agent_version": "1.0.0"}, headers=bearer(key)
    )

    assert answer.status_code == 200
    assert answer.json()["data"]["jobs"] == []
    # A column, not a fact held in one process's memory that a restart forgets.
    assert agent.last_seen_at is not None
    assert agent.last_report == REPORT
    assert agent.agent_version == "1.0.0"


@pytest.mark.db
async def test_the_label_reaches_the_station_and_the_ack_ends_the_wait(client, db):
    _, agent, record = await station_printer(db)
    key = await enrolled(db, agent)
    ezpl = b"^L\r\nAD,1,1,1,1,0,0,0000000001\r\nE\r\n"

    waiting = asyncio.create_task(agents.dispatch(agent.id, record.code, LABEL, ezpl, "0000000001"))
    await asyncio.sleep(0)

    polled = await client.post(POLL, json={"printer": REPORT}, headers=bearer(key))
    [job] = polled.json()["data"]["jobs"]
    assert job["title"] == "0000000001"
    assert base64.b64decode(job["ezpl_b64"]) == ezpl
    assert not waiting.done(), "the server waits for the paper, not for the socket"

    acked = await client.post(ack_url(job["id"]), json={"status": "printed"}, headers=bearer(key))
    assert acked.status_code == 200
    await asyncio.wait_for(waiting, timeout=1)


@pytest.mark.db
async def test_a_poll_carries_nothing_that_was_queued_for_another_printer(client, db, monkeypatch):
    monkeypatch.setattr(agents, "POLL_HOLD_SECONDS", 0.05)
    _, mine, my_printer = await station_printer(db)
    _, theirs, _ = await station_printer(db)
    their_key = await enrolled(db, theirs)
    await enrolled(db, mine)

    waiting = asyncio.create_task(
        agents.dispatch(mine.id, my_printer.code, LABEL, b"^L\r\nE\r\n", "0000000001")
    )
    await asyncio.sleep(0)

    answer = await client.post(POLL, json={"printer": REPORT}, headers=bearer(their_key))

    assert answer.json()["data"]["jobs"] == []
    assert agents.outbox_depth(mine.id) == 1, "the label is still the other station's"
    assert agents.outbox_depth(theirs.id) == 0
    waiting.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await waiting


@pytest.mark.db
async def test_one_pc_with_two_printers_is_one_poll_and_each_job_names_its_printer(client, db):
    # «С-2»: the PC is the row, so a second Godex on the same USB hub is a
    # second card and not a second agent. The job carries the printer's serial
    # and the agent finds the node by it.
    _, agent, first = await station_printer(db, usb_serial="254607F6")
    _, _, second = await station_printer(db, agent, usb_serial="2546A001")
    key = await enrolled(db, agent)

    one = asyncio.create_task(
        agents.dispatch(
            agent.id, first.code, LABEL, b"^L\r\nE\r\n", "0000000001", serial="254607F6"
        )
    )
    two = asyncio.create_task(
        agents.dispatch(
            agent.id, second.code, LABEL, b"^L\r\nE\r\n", "0000000002", serial="2546A001"
        )
    )
    await asyncio.sleep(0)
    assert agents.outbox_depth(agent.id) == 2

    seen = []
    for _ in range(2):
        polled = await client.post(POLL, json={"printer": REPORT}, headers=bearer(key))
        [job] = polled.json()["data"]["jobs"]
        seen.append((job["printer_code"], job["serial"]))
        acked = await client.post(
            ack_url(job["id"]), json={"status": "printed"}, headers=bearer(key)
        )
        assert acked.status_code == 200

    assert seen == [(first.code, "254607F6"), (second.code, "2546A001")]
    await asyncio.wait_for(asyncio.gather(one, two), timeout=1)


async def test_a_card_attached_to_no_pc_names_the_repair():
    with pytest.raises(agents.AgentPrintError) as raised:
        await agents.dispatch(None, "st_x", LABEL, b"^L\r\nE\r\n", "0000000001")

    assert str(raised.value) == agents.NO_PC_DETAIL.format(printer=LABEL)
    assert not agents._outbox


@pytest.mark.db
async def test_an_ack_for_another_agents_job_is_a_404_and_resolves_nothing(client, db):
    _, mine, my_printer = await station_printer(db)
    _, theirs, _ = await station_printer(db)
    my_key = await enrolled(db, mine)
    their_key = await enrolled(db, theirs)

    waiting = asyncio.create_task(
        agents.dispatch(mine.id, my_printer.code, LABEL, b"^L\r\nE\r\n", "0000000001")
    )
    await asyncio.sleep(0)
    polled = await client.post(POLL, json={"printer": REPORT}, headers=bearer(my_key))
    [job] = polled.json()["data"]["jobs"]

    stolen = await client.post(
        ack_url(job["id"]), json={"status": "printed"}, headers=bearer(their_key)
    )

    assert stolen.status_code == 404
    # Nothing in it: an agent that could learn whether some other id exists
    # could map the plant's runs by guessing.
    assert stolen.json()["detail"] == JOB_ACK_404
    assert not waiting.done(), "the label this run is waiting for is still out"
    await client.post(ack_url(job["id"]), json={"status": "printed"}, headers=bearer(my_key))
    await asyncio.wait_for(waiting, timeout=1)


@pytest.mark.db
async def test_an_id_that_was_never_issued_is_the_same_404(client, db):
    _, agent, _ = await station_printer(db)
    key = await enrolled(db, agent)

    answer = await client.post(
        ack_url("deadbeef" * 4), json={"status": "printed"}, headers=bearer(key)
    )

    assert answer.status_code == 404
    assert answer.json()["detail"] == JOB_ACK_404


# --------------------------------------------------------------------------
# Dispatch: what one label's wait can end in
# --------------------------------------------------------------------------


async def test_a_failure_reaches_the_person_in_the_agents_own_words(monkeypatch):
    monkeypatch.setattr(agents, "ACK_TIMEOUT_SECONDS", 1.0)
    told = asyncio.create_task(station(PC, [("failed", "нема паперу у лотку")]))

    with pytest.raises(agents.AgentPrintError) as raised:
        await agents.dispatch(PC, "st_x", LABEL, b"^L\r\nE\r\n", "0000000001")

    assert "нема паперу у лотку" in str(raised.value)
    await told


async def test_a_head_that_stopped_taking_bytes_names_paper_and_not_the_cable(monkeypatch):
    monkeypatch.setattr(agents, "ACK_TIMEOUT_SECONDS", 1.0)
    told = asyncio.create_task(station(PC, [("failed", "write stalled")]))

    with pytest.raises(agents.AgentPrintError) as raised:
        await agents.dispatch(PC, "st_x", LABEL, b"^L\r\nE\r\n", "0000000001")

    # The one failure text this server owns a sentence for: the repair is paper,
    # the head cover or the pause button, and not the cable it would otherwise
    # send somebody to check.
    assert str(raised.value) == (
        f"{LABEL} не приймає дані: "
        f"перевірте папір, кришку головки і паузу на принтері."
    )
    await told


async def test_a_printer_the_pc_does_not_see_names_the_cable(monkeypatch):
    """Agent 1.1 («С-1»): the job's serial is on no node of the PC."""
    monkeypatch.setattr(agents, "ACK_TIMEOUT_SECONDS", 1.0)
    told = asyncio.create_task(station(PC, [("failed", "printer not attached")]))

    with pytest.raises(agents.AgentPrintError) as raised:
        await agents.dispatch(PC, "st_x", LABEL, b"^L\r\nE\r\n", "0000000001", serial="254607F6")

    assert str(raised.value) == (
        f"{LABEL} не підключено до ПК — перевірте кабель USB і живлення принтера."
    )
    await told


async def test_a_station_that_says_nothing_is_named_in_the_refusal(monkeypatch):
    monkeypatch.setattr(agents, "ACK_TIMEOUT_SECONDS", 0.1)

    with pytest.raises(agents.AgentPrintError) as raised:
        await agents.dispatch(PC, "st_x", LABEL, b"^L\r\nE\r\n", "0000000001")

    assert LABEL in str(raised.value)
    assert "не відповів за" in str(raised.value)
    assert "Перевірте кабель принтера і ПК столу." in str(raised.value)


async def test_a_late_ack_resolves_nothing(monkeypatch):
    monkeypatch.setattr(agents, "ACK_TIMEOUT_SECONDS", 0.05)

    with pytest.raises(agents.AgentPrintError):
        await agents.dispatch(PC, "st_x", LABEL, b"^L\r\nE\r\n", "0000000001")

    # The id left `_issued` at the timeout. A label that comes out late
    # duplicates a serial the run has already reported as unprinted, and that is
    # the physical outcome of any reprint: one of the two is discarded.
    assert agents._issued == {}
    assert agents.ack(PC, "whatever", "printed", None) is False


async def test_the_first_failure_spares_the_rest_of_the_run_its_own_wait(monkeypatch):
    monkeypatch.setattr(agents, "ACK_TIMEOUT_SECONDS", 30.0)
    agents.abort_run("run-1")

    started = time.monotonic()
    with pytest.raises(agents.AgentPrintError) as raised:
        await agents.dispatch(PC, "st_x", LABEL, b"^L\r\nE\r\n", "0000000002", "run-1")

    # Without this a two-hundred-label run against an unplugged PC would hold
    # one request for fifty minutes.
    assert time.monotonic() - started < 1.0
    assert "решту запуску скасовано" in str(raised.value)
    assert agents.outbox_depth(PC) == 0


async def test_a_job_larger_than_the_cap_never_reaches_the_station():
    with pytest.raises(agents.AgentPrintError) as raised:
        await agents.dispatch(PC, "st_x", LABEL, b"0" * (agents.MAX_JOB_BYTES + 1), "0000000001")

    assert "завелике" in str(raised.value)
    assert agents.outbox_depth(PC) == 0


# --------------------------------------------------------------------------
# Presence
# --------------------------------------------------------------------------


def test_a_row_the_panel_made_and_nobody_enrolled_is_pending():
    pending = PrintAgent(registered_by_name="Тест")

    assert agents.agent_state(None)["state"] == agents.PROBE_AGENT_PENDING
    assert agents.agent_state(pending)["state"] == agents.PROBE_AGENT_PENDING


def test_a_revoked_agent_is_offline_whatever_it_last_reported():
    agent = PrintAgent(registered_by_name="Тест", key_hash="a" * 64)
    alive(agent)
    agent.revoked_at = datetime.now(UTC)
    agent.revoked_by_name = "Тест"

    assert agents.agent_state(agent)["state"] == agents.PROBE_AGENT_OFFLINE


def test_a_pc_that_has_not_polled_for_forty_seconds_is_offline():
    agent = PrintAgent(registered_by_name="Тест", key_hash="a" * 64)
    alive(agent, seconds_ago=agents.OFFLINE_AFTER_SECONDS + 1)

    assert agents.agent_state(agent)["state"] == agents.PROBE_AGENT_OFFLINE

    # One missed poll plus slack is still alive: the hold is 25 seconds, so a
    # station that answers every 25 must not flicker offline between them.
    alive(agent, seconds_ago=agents.OFFLINE_AFTER_SECONDS - 5)
    assert agents.agent_state(agent)["state"] == ps.PROBE_SERIAL


def test_a_pc_that_has_never_polled_is_offline_rather_than_pending():
    agent = PrintAgent(registered_by_name="Тест", key_hash="a" * 64)
    agent.enrolled_at = datetime.now(UTC)

    assert agents.agent_state(agent)["state"] == agents.PROBE_AGENT_OFFLINE
    assert agents.offline_since(agent) == "ніколи"


def test_a_pc_on_the_line_that_cannot_see_the_printer_is_its_own_case():
    agent = PrintAgent(registered_by_name="Тест", key_hash="a" * 64)
    alive(agent, present=False)

    state = agents.agent_state(agent)

    # A cable to check, not a PC to switch on — two errands, two states.
    assert state["state"] == agents.PROBE_AGENT_NO_DEVICE
    assert state["device"] == "/dev/godex_assembly"


def test_each_refusal_names_the_hand_that_repairs_it():
    agent = PrintAgent(registered_by_name="Тест", key_hash="a" * 64)
    alive(agent)

    unenrolled = PrintAgent(registered_by_name="Тест")
    pending = agents.not_ready_detail(LABEL, unenrolled, agents.PROBE_AGENT_PENDING)
    no_pc = agents.not_ready_detail(LABEL, None, agents.PROBE_AGENT_PENDING)
    offline = agents.not_ready_detail(LABEL, agent, agents.PROBE_AGENT_OFFLINE)
    no_device = agents.not_ready_detail(LABEL, agent, agents.PROBE_AGENT_NO_DEVICE)

    assert "Зареєструйте агент кодом із панелі" in pending
    assert "Прикріпіть його: Принтери → Принтери столів." in no_pc
    assert "Увімкніть ПК столу і перевірте мережевий кабель" in offline
    assert agents.offline_since(agent) in offline
    assert "Перевірте кабель USB і живлення принтера." in no_device
    assert agents.not_ready_detail(LABEL, agent, ps.PROBE_SERIAL) is None


def test_the_one_field_an_agent_writes_is_kept_to_three_keys():
    kept = agents.sanitise_report(
        {"present": 1, "device": "/dev/godex", "serial": "X" * 400, "rm": "-rf /"}
    )

    # The agent is the least trusted of the three identity classes on this LAN,
    # and this is the only field it writes into a row anybody reads.
    assert set(kept) == {"present", "device", "serial"}
    assert kept["present"] is True
    assert len(kept["serial"]) == 120
    assert agents.sanitise_report("not a report at all") == {}


@pytest.mark.db
async def test_presence_is_read_off_the_row_and_never_off_a_device_path(db):
    printer, agent, record = await station_printer(db)
    # A station printer's `device_fallback` is a fact about the wrong machine:
    # the node is chosen by that PC's own udev rule and this server has never
    # seen it. It is «MOCK» here, which for a usb printer would read as an
    # emulator ready to print.
    assert record.device_fallback == "MOCK"

    assert (await agents.probe_agent_printer(db, record))["state"] == agents.PROBE_AGENT_PENDING

    await enrolled(db, agent)
    alive(agent)
    await db.flush()
    assert (await agents.probe_agent_printer(db, printer))["state"] == ps.PROBE_SERIAL


# --------------------------------------------------------------------------
# The run
# --------------------------------------------------------------------------


@pytest.mark.db
async def test_a_station_printer_that_is_not_answering_mints_nothing(db):
    _, agent, record = await station_printer(db)
    await enrolled(db, agent)
    alive(agent, seconds_ago=agents.OFFLINE_AFTER_SECONDS + 10)
    await db.flush()

    with pytest.raises(HTTPException) as raised:
        await unit_labels.queue_unit_labels(db, serials(3), a_battery(), DAY, printer=record)

    # Refused before a serial exists, and refused where the person pressing the
    # button can read it: a job that fails in the queue fails where nobody at
    # the assembly table is looking.
    assert raised.value.status_code == 503
    assert "вимкнений або без мережі" in raised.value.detail
    assert agents.outbox_depth(agent.id) == 0


@pytest.mark.db
async def test_a_pending_agent_refuses_the_run_with_the_code_to_type(db):
    _, _, record = await station_printer(db)

    with pytest.raises(HTTPException) as raised:
        await unit_labels.queue_unit_labels(db, serials(1), a_battery(), DAY, printer=record)

    assert raised.value.status_code == 503
    assert raised.value.detail == agents.AGENT_PENDING_DETAIL.format(printer=LABEL)


@pytest.mark.db
async def test_a_pc_that_cannot_see_its_printer_refuses_the_run(db):
    _, agent, record = await station_printer(db)
    await enrolled(db, agent)
    alive(agent, present=False)
    await db.flush()

    with pytest.raises(HTTPException) as raised:
        await unit_labels.queue_unit_labels(db, serials(1), a_battery(), DAY, printer=record)

    assert raised.value.status_code == 503
    assert raised.value.detail == agents.AGENT_NO_DEVICE_DETAIL.format(
        printer=LABEL, pc=agents.pc_name(agent)
    )


@pytest.mark.db
async def test_a_whole_run_is_confirmed_label_by_label(db, pipeline):
    _, agent, record = await station_printer(db)
    await enrolled(db, agent)
    alive(agent)
    await db.flush()
    wanted = serials(5)

    answering = asyncio.create_task(station(record.agent_id, [("printed", None)] * 5))
    run = await unit_labels.queue_unit_labels(db, wanted, a_battery(), DAY, printer=record)

    assert await answering == wanted, "one label at a time, in the order they were minted"
    # «Надруковано» stops meaning «відправлено»: every one of these was
    # acknowledged by the PC that owns the head.
    assert run.printed == wanted
    assert run.unprinted == []
    assert run.detail is None
    assert run.printer_code == record.code
    assert run.printer_label == LABEL


@pytest.mark.db
async def test_a_run_that_stops_half_way_hands_back_the_serials_that_did_not_print(
    db, pipeline, monkeypatch
):
    monkeypatch.setattr(agents, "ACK_TIMEOUT_SECONDS", 0.2)
    _, agent, record = await station_printer(db)
    await enrolled(db, agent)
    alive(agent)
    await db.flush()
    wanted = serials(5)

    # The station answers twice and then the PC stops: a cable pulled, a reboot.
    answering = asyncio.create_task(station(record.agent_id, [("printed", None)] * 2))
    run = await unit_labels.queue_unit_labels(db, wanted, a_battery(), DAY, printer=record)
    await answering

    assert run.printed == wanted[:2]
    assert run.unprinted == wanted[2:]
    assert run.detail is not None
    assert "Надруковано 2 із 5" in run.detail
    # The last label that did come out, so the person can find the place in the
    # stack where the run stopped.
    assert unit_labels.CAUSE_STOPPED.format(number=serial_for_people(wanted[1])) in run.detail
    assert "Надрукувати решту" in run.detail


@pytest.mark.db
async def test_a_head_out_of_paper_stops_the_run_at_once_and_says_what_to_check(
    db, pipeline, monkeypatch
):
    monkeypatch.setattr(agents, "ACK_TIMEOUT_SECONDS", 30.0)
    _, agent, record = await station_printer(db)
    await enrolled(db, agent)
    alive(agent)
    await db.flush()
    wanted = serials(5)

    answering = asyncio.create_task(station(record.agent_id, [("failed", "write stalled")]))
    started = time.monotonic()
    run = await unit_labels.queue_unit_labels(db, wanted, a_battery(), DAY, printer=record)
    await answering

    # Fail-fast: the four labels behind the stalled one do not each pay their
    # own fifteen seconds, or a person would wait a minute to be told what the
    # first label already knew.
    assert time.monotonic() - started < 5.0
    assert run.printed == []
    assert run.unprinted == wanted
    assert unit_labels.CAUSE_STALLED in run.detail


@pytest.mark.db
async def test_a_run_that_runs_out_of_clock_says_so_instead_of_blaming_the_machine(
    db, pipeline, monkeypatch
):
    monkeypatch.setattr(agents, "ACK_TIMEOUT_SECONDS", 0.3)
    monkeypatch.setattr(unit_labels, "RUN_BUDGET_SECONDS", 0.05)
    _, agent, record = await station_printer(db)
    await enrolled(db, agent)
    alive(agent)
    await db.flush()

    # Nobody answers at all, and the budget fires before the first label's own
    # wait does.
    run = await unit_labels.queue_unit_labels(db, serials(3), a_battery(), DAY, printer=record)

    assert run.printed == []
    assert run.unprinted == serials(3)
    # A run that hits the ceiling has to answer the person before nginx does: a
    # browser that times out leaves nobody knowing which labels came out.
    assert unit_labels.CAUSE_TOO_LONG in run.detail


@pytest.mark.db
async def test_a_printer_switched_off_in_the_panel_mid_run_leaves_the_serial_unprinted():
    code = f"st_{uuid.uuid4().hex[:8]}"
    on_the_map(code, is_active=False)
    future: asyncio.Future = asyncio.get_running_loop().create_future()

    await ps._run_one_job(
        {
            "label_kind": unit_labels.UNIT_QR_KIND,
            "printer_code": code,
            "ezpl": b"^L\r\nE\r\n",
            "title": "0000000001",
            "result": future,
        }
    )

    # This used to return and let the drain task resolve the future with a bare
    # `True` — a serial committed as printed with nothing attempted, the one way
    # a unit could be born «printed» with no paper behind it.
    assert future.done()
    with pytest.raises(OSError) as raised:
        future.result()
    assert str(raised.value) == f"Принтер «{LABEL}» вимкнений у налаштуваннях."
    assert not agents._outbox


@pytest.mark.db
async def test_a_printer_on_this_servers_own_usb_never_reaches_an_agent(db, monkeypatch):
    class Collecting:
        def __init__(self) -> None:
            self.jobs: list[dict] = []

        async def put(self, job: dict) -> None:
            self.jobs.append(job)

    queue = Collecting()
    monkeypatch.setattr(ps, "print_queue", queue)
    code = f"srv_{uuid.uuid4().hex[:8]}"
    record = on_the_map(code, transport=ps.TRANSPORT_USB)

    run = await unit_labels.queue_unit_labels(db, serials(3), a_battery(), DAY, printer=record)

    assert len(queue.jobs) == 3
    assert not agents._outbox, "nothing on this path knows an agent exists"
    # Nothing acks there, and a number nobody measured is not written down as if
    # somebody had.
    assert run.printed is None
    assert run.unprinted == []
    assert run.detail is None
    assert all("result" not in job and "run_id" not in job for job in queue.jobs)
