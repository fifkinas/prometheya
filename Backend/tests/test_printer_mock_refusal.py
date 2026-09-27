"""A run to an emulated printer is refused, unless this is a bench («С-2»,
27.09.2026).

26.09.2026: table 1_1 assembled all day into `MOCK`, every run answered
«готово», and no label came out. `MOCK` stays what it is -- the emulation a
bench needs -- and from «С-2» on a run into it answers with the sentence that
names the repair, on the server's own USB and on a station PC alike. The
switch is `PRINT_EMULATION_ALLOWED`, set by the test suite and the e2e stack
and never by the plant's deploy.
"""

import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException

import core.printer_registry as registry
import services.printer_service as ps
import services.unit_labels as unit_labels
from core.printer_registry import PrinterRecord
from database.models import BatteryConfig, PrintAgent, Printer, StationDevice
from services import print_agent_service as agents

LABEL = "Принтер столу «Збирання 1»"


@pytest.fixture
def no_bench(monkeypatch):
    """The plant: the variable is absent."""
    monkeypatch.delenv("PRINT_EMULATION_ALLOWED", raising=False)


def server_mock(code: str | None = None) -> PrinterRecord:
    code = code or f"srv_{uuid.uuid4().hex[:8]}"
    record = PrinterRecord(
        code, LABEL, "NOT_PLUGGED_IN", "MOCK", 58, 40, 3, 12, 4, transport=ps.TRANSPORT_USB
    )
    registry._printers[code] = record
    return record


async def a_station(db, *, device: str = "MOCK") -> tuple[PrintAgent, Printer, PrinterRecord]:
    agent = PrintAgent(
        label_uk="",
        hostname="station-1",
        registered_at=datetime.now(UTC),
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(agents.new_key()),
        enrolled_at=datetime.now(UTC),
        last_seen_at=datetime.now(UTC),
        last_report={"present": True, "device": device},
    )
    db.add(agent)
    await db.flush()
    card = Printer(
        code=f"st_{uuid.uuid4().hex[:8]}",
        label_uk=LABEL,
        usb_serial="254607F6",
        device_fallback="MOCK",
        width_mm=30,
        height_mm=20,
        gap_mm=2,
        darkness=12,
        speed=5,
        transport=ps.TRANSPORT_AGENT,
        agent_id=agent.id,
    )
    db.add(card)
    await db.flush()
    record = PrinterRecord(
        card.code,
        LABEL,
        "254607F6",
        "MOCK",
        30,
        20,
        2,
        12,
        5,
        transport=ps.TRANSPORT_AGENT,
        agent_id=agent.id,
    )
    registry._printers[card.code] = record
    return agent, card, record


def test_the_bench_is_read_from_the_environment_each_time(monkeypatch):
    monkeypatch.delenv("PRINT_EMULATION_ALLOWED", raising=False)
    assert not ps.emulation_allowed()
    monkeypatch.setenv("PRINT_EMULATION_ALLOWED", "true")
    assert ps.emulation_allowed()
    monkeypatch.setenv("PRINT_EMULATION_ALLOWED", "no")
    assert not ps.emulation_allowed()


@pytest.mark.asyncio
async def test_a_run_into_the_servers_mock_is_refused_before_a_serial_is_minted(db, no_bench):
    record = server_mock()

    with pytest.raises(HTTPException) as refused:
        await unit_labels.queue_unit_labels(
            db,
            ["0000000001"],
            BatteryConfig(name="PRO-6S3P", norm=1),
            date(2026, 9, 28),
            printer=record,
        )

    assert refused.value.status_code == 503
    assert refused.value.detail == (
        "Принтер «Принтер столу «Збирання 1»» працює в емуляції (MOCK): папір не вийде. "
        "Підключіть Godex і вкажіть його в картці."
    )


@pytest.mark.asyncio
async def test_the_drain_task_refuses_mock_too(no_bench):
    """The queue's last door: a job that reached it by another path says why."""
    with pytest.raises(OSError) as refused:
        await ps._attempt_print(b"^L\r\nE\r\n", server_mock(), None, "0000000001")

    assert "працює в емуляції (MOCK)" in str(refused.value)


@pytest.mark.asyncio
async def test_on_a_bench_the_emulation_still_runs(monkeypatch):
    monkeypatch.setenv("PRINT_EMULATION_ALLOWED", "true")

    assert await ps._attempt_print(b"^L\r\nE\r\n", server_mock(), None, "0000000001") == "success"


@pytest.mark.asyncio
async def test_a_station_pc_configured_for_mock_is_its_own_state_and_refuses(db, no_bench):
    agent, card, _ = await a_station(db)

    got, probe = await agents.agent_and_state(db, card)

    assert got is not None and got.id == agent.id
    assert probe["state"] == agents.PROBE_AGENT_MOCK
    assert agents.not_ready_detail(LABEL, agent, probe["state"]) == (
        "Принтер столу «Принтер столу «Збирання 1»» працює в емуляції (MOCK): папір не вийде. "
        "Підключіть Godex до ПК столу і прикріпіть його: Принтери → Принтери столів."
    )


@pytest.mark.asyncio
async def test_a_station_mock_is_allowed_on_a_bench(db, monkeypatch):
    monkeypatch.setenv("PRINT_EMULATION_ALLOWED", "true")
    agent, card, _ = await a_station(db)

    _, probe = await agents.agent_and_state(db, card)

    assert agents.not_ready_detail(LABEL, agent, probe["state"]) is None


@pytest.mark.asyncio
async def test_the_attached_godex_decides_whatever_the_agent_is_configured_with(db, no_bench):
    """Agent 1.1 names the printer by serial, so the configured MOCK is moot."""
    agent, card, _ = await a_station(db)
    row = StationDevice(
        agent_id=agent.id,
        kind="printer",
        device_key="usb:195f:0001:254607F6",
        vendor_id="195f",
        product_id="0001",
        serial="254607F6",
        label_uk="",
        present=True,
        first_seen_at=datetime.now(UTC),
        last_seen_at=datetime.now(UTC),
        printer_id=card.id,
    )
    db.add(row)
    await db.flush()

    _, probe = await agents.agent_and_state(db, card)
    assert probe["state"] == ps.PROBE_SERIAL

    row.present = False
    row.absent_since = datetime.now(UTC)
    await db.flush()
    _, probe = await agents.agent_and_state(db, card)
    assert probe["state"] == agents.PROBE_AGENT_NO_DEVICE


@pytest.mark.asyncio
async def test_the_test_print_on_a_server_mock_says_so(
    db, make_worker, client, auth_cookie, no_bench
):
    boss = await make_worker(role="super_admin", tg_chat_id="3500001")
    record = server_mock()

    answer = await client.post(
        f"/api/v1/admin/printers/{record.code}/test", headers=auth_cookie(boss)
    )

    assert answer.status_code == 503
    assert "працює в емуляції (MOCK)" in answer.json()["detail"]
