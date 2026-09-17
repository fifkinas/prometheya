"""The station print agent, held to the server's contract («М-2», 17.09.2026).

The agent runs on a shop-floor mini-PC and is the one piece of this repository
nobody can watch while it works: no panel, no screen, no session. So its whole
behaviour is pinned here — the chunk size it writes, the deadline it gives a
head that stopped taking bytes, the word it puts in the ack that the server
turns into a Ukrainian sentence, and the three things it must never do (spin on
a revoked key, re-enrol itself, or log the key).

Every test is pure: the transport and the four device syscalls are seams, so
nothing here opens a socket or a device node.
"""

from pathlib import Path
from typing import Any

import pytest

from core.printer_registry import PrinterRecord
from services import printer_service as ps
from station_agent import agent


class FakeTransport:
    """The server, answering from a list. Records everything that was sent."""

    def __init__(self, answers: list[Any]) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, dict, str | None]] = []

    def post(
        self, path: str, payload: dict, key: str | None = None, timeout: float = 0.0
    ) -> tuple[int, dict]:
        self.calls.append((path, payload, key))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def acks(self) -> list[dict]:
        return [payload for path, payload, _ in self.calls if "/ack" in path]

    def paths(self) -> list[str]:
        return [path for path, _, _ in self.calls]


class RecordingDevice(agent.Device):
    """A printer node that exists only as four counters."""

    def __init__(self, stall_after: int | None = None, fail: OSError | None = None) -> None:
        super().__init__("/dev/fake_godex")
        self.chunks: list[bytes] = []
        self.opens = 0
        self.closes = 0
        self.pauses = 0
        self.stall_after = stall_after
        self.fail = fail

    def resolve(self) -> str:
        return self.path

    def describe(self) -> dict:
        return {"present": True, "device": self.path, "serial": ""}

    def _open(self, path: str) -> int:
        self.opens += 1
        if self.fail is not None:
            raise self.fail
        return 7

    def _writable(self, fd: int) -> bool:
        return self.stall_after is None or len(self.chunks) < self.stall_after

    def _write(self, fd: int, chunk: bytes) -> int:
        self.chunks.append(bytes(chunk))
        return len(chunk)

    def _close(self, fd: int) -> None:
        self.closes += 1

    def _pause(self) -> None:
        self.pauses += 1


class CountingStation(agent.Station):
    """The loop with its clock replaced: every sleep is a number in a list."""

    def __init__(self, transport: Any, device: agent.Device, key: str = "k") -> None:
        super().__init__(transport, device, key)
        self.sleeps: list[float] = []

    def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def _jitter(self) -> float:
        return 0.0


def _job(data: bytes, job_id: str = "j1") -> dict:
    import base64

    return {"id": job_id, "title": "0000000123", "ezpl_b64": base64.b64encode(data).decode()}


def _jobs(*jobs: dict) -> tuple[int, dict]:
    return (200, {"status": "success", "data": {"jobs": list(jobs)}})


OK_ACK = (200, {"status": "success", "data": {}})


# --------------------------------------------------------------------------
# The device
# --------------------------------------------------------------------------


def test_a_label_goes_out_in_512_byte_chunks_with_a_pause_between_them():
    """The server's own `send_to_hardware` writes this way and the Godex expects it."""
    device = RecordingDevice()

    device.write(b"x" * 1200)

    assert [len(chunk) for chunk in device.chunks] == [512, 512, 176]
    assert device.pauses == 3
    assert (device.opens, device.closes) == (1, 1)


def test_a_head_that_stops_taking_bytes_is_a_stall_and_the_next_job_reopens():
    """Out of paper, head open or on pause: the node never becomes writable again.

    A blocking write would hang here until the shift ended. The deadline turns
    it into one word the server owns a sentence for, and the descriptor is
    closed, so the next label opens the node again rather than inheriting it.
    """
    device = RecordingDevice(stall_after=1)
    station = CountingStation(FakeTransport([OK_ACK]), device)

    station.handle(_job(b"y" * 1024))

    assert station.transport.acks() == [{"status": "failed", "error": agent.STALLED_ERROR}]
    assert device.closes == 1

    station.handle(_job(b"y" * 16, "j2"))
    assert device.opens == 2


def test_a_job_bigger_than_the_cap_is_refused_before_the_node_is_opened():
    device = RecordingDevice()
    station = CountingStation(FakeTransport([OK_ACK]), device)

    station.handle(_job(b"z" * (agent.MAX_JOB_BYTES + 1)))

    assert station.transport.acks() == [{"status": "failed", "error": agent.TOO_LARGE_ERROR}]
    assert device.opens == 0


def test_a_payload_that_is_not_base64_is_refused_the_same_way():
    device = RecordingDevice()
    station = CountingStation(FakeTransport([OK_ACK]), device)

    station.handle({"id": "j9", "title": "", "ezpl_b64": "not base64 at all"})

    assert station.transport.acks() == [{"status": "failed", "error": agent.BAD_PAYLOAD_ERROR}]
    assert device.opens == 0


def test_a_missing_node_is_reported_absent_and_its_job_acks_the_errno(tmp_path):
    """The two halves of «принтер не видно»: the report, and the job that arrives anyway."""
    missing = tmp_path / "godex_assembly"
    device = agent.Device(str(missing))

    assert device.describe() == {"present": False, "device": str(missing), "serial": ""}

    station = CountingStation(FakeTransport([OK_ACK]), device)
    station.handle(_job(b"data"))

    [ack] = station.transport.acks()
    assert ack["status"] == "failed"
    assert ack["error"]


def test_a_regular_file_is_not_a_printer(tmp_path):
    """The case that used to swallow a whole run in silence on the server."""
    ordinary = tmp_path / "not_a_printer"
    ordinary.write_text("")

    assert agent.Device(str(ordinary)).describe()["present"] is False


# --------------------------------------------------------------------------
# The loop
# --------------------------------------------------------------------------


def test_a_revoked_key_stops_polling_and_never_re_enrols():
    """«Відкликано» is repaired by a person with a new code, never by the agent."""
    transport = FakeTransport([(401, {"detail": "Цей принтер відкликано в панелі."})])
    station = CountingStation(transport, RecordingDevice())

    station.run(rounds=2)

    assert station.sleeps == [agent.REVOKED_SLEEP_SECONDS, agent.REVOKED_SLEEP_SECONDS]
    assert agent.ENROLL_PATH not in transport.paths()


def test_an_off_lan_refusal_backs_off_and_never_re_enrols():
    """Split DNS missing, or the PC moved: retry slower, change nothing about the key."""
    transport = FakeTransport(
        [(403, {"detail": "Агент друку приймається лише із заводської мережі."})]
    )
    station = CountingStation(transport, RecordingDevice())

    station.run(rounds=3)

    assert station.sleeps == [1.0, 2.0, 4.0]
    assert agent.ENROLL_PATH not in transport.paths()


def test_the_backoff_doubles_to_its_ceiling_and_resets_on_a_good_poll():
    transport = FakeTransport([(503, {})] * 7 + [_jobs()])
    station = CountingStation(transport, RecordingDevice())

    station.run(rounds=8)

    assert station.sleeps == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    assert station.transport.paths().count(agent.POLL_PATH) == 8


def test_a_poll_carries_the_presence_report_and_the_bearer_key():
    transport = FakeTransport([_jobs()])
    station = CountingStation(transport, RecordingDevice(), key="secret-key")

    station.run(rounds=1)

    [(path, payload, key)] = transport.calls
    assert path == agent.POLL_PATH
    assert payload["printer"]["present"] is True
    assert payload["agent_version"] == agent.AGENT_VERSION
    assert key == "secret-key"


@pytest.mark.asyncio
async def test_a_real_unit_label_arrives_byte_for_byte():
    """The whole point of the transport: what the server rendered is what prints."""
    printer = PrinterRecord(
        "st_a1", "Принтер столу", "", "MOCK", 58, 40, 3, 12, 4, transport="agent"
    )
    ezpl = await ps.render_unit_qr_job(
        "0000000123", "PRO-6S3P-21700-EVE50E-01", "17.09.2026", printer
    )
    device = RecordingDevice()
    station = CountingStation(FakeTransport([OK_ACK]), device)

    station.handle(_job(ezpl))

    assert b"".join(device.chunks) == ezpl
    assert station.transport.acks() == [{"status": "printed", "error": ""}]


# --------------------------------------------------------------------------
# Setting the station up
# --------------------------------------------------------------------------


def test_a_server_that_is_not_https_refuses_to_start(tmp_path):
    """Both ends enforce it: the port-80 vhost proxies /api/ too."""
    config = tmp_path / "agent.toml"
    config.write_text('server = "http://192.168.0.109"\ndevice = "/dev/godex_assembly"\n')

    with pytest.raises(agent.ConfigError) as refused:
        agent.load_config(config)

    assert str(refused.value) == agent.PLAIN_HTTP_REFUSAL

    with pytest.raises(agent.ConfigError):
        agent.Transport("http://192.168.0.109")


def test_a_config_names_the_server_the_device_and_the_serial(tmp_path):
    config = tmp_path / "agent.toml"
    config.write_text(
        'server = "https://svarog.net.ua/"\ndevice = "/dev/godex_assembly"\nserial = "ABC123"\n'
    )

    assert agent.load_config(config) == agent.Config(
        "https://svarog.net.ua", "/dev/godex_assembly", "ABC123"
    )


def test_enrolling_writes_the_key_readable_by_nobody_else_and_logs_none_of_it(tmp_path, caplog):
    key_path = tmp_path / "agent.key"
    transport = FakeTransport(
        [(200, {"status": "success", "data": {"agent_id": 3, "key": "S3CR3T"}})]
    )

    with caplog.at_level("INFO"):
        assert agent.enroll(transport, "ab3k-7xq2", key_path) == 0

    assert key_path.read_text() == "S3CR3T"
    if hasattr(key_path, "stat"):
        assert Path(key_path).stat().st_mode & 0o777 == 0o600
    assert "S3CR3T" not in caplog.text
    # The code is upper-cased on the way out: the panel shows it that way and
    # somebody will type it in lower case.
    [(path, payload, _)] = transport.calls
    assert path == agent.ENROLL_PATH
    assert payload["code"] == "AB3K-7XQ2"


def test_a_refused_code_says_the_servers_sentence_and_writes_nothing(tmp_path, caplog):
    key_path = tmp_path / "agent.key"
    refusal = "Код реєстрації невірний або прострочений."
    transport = FakeTransport([(404, {"detail": refusal})])

    with caplog.at_level("ERROR"):
        assert agent.enroll(transport, "WRONG", key_path) == 1

    assert not key_path.exists()
    assert refusal in caplog.text


def test_a_label_for_a_mock_device_is_swallowed_rather_than_written():
    """A station set up before its printer arrives still enrols and polls cleanly."""
    device = agent.Device(agent.MOCK_DEVICE)
    station = CountingStation(FakeTransport([OK_ACK]), device)

    assert device.describe()["present"] is True
    station.handle(_job(b"anything"))

    assert station.transport.acks() == [{"status": "printed", "error": ""}]
