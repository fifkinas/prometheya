"""The station print agent, held to the server's contract («М-2», 17.09.2026).

The agent runs on a shop-floor mini-PC and is the one piece of this repository
nobody can watch while it works: no panel, no screen, no session. So its whole
behaviour is pinned here — the chunk size it writes, the deadline it gives a
head that stopped taking bytes, the word it puts in the ack that the server
turns into a Ukrainian sentence, and the three things it must never do (spin on
a revoked key, re-enrol itself, or log the key).

Every test is pure: the transport and the four device syscalls are seams, so
nothing here opens a socket or a device node.

Since agent 1.1 («С-1», 27.09.2026) the PC reports itself and everything
plugged into it: the sysfs walk runs over a tree built in `tmp_path`, and the
one place the agent starts a program (`Station._run`) is a seam too, so no test
reads the container's own USB or calls a real `systemctl`.
"""

import re
from pathlib import Path
from typing import Any

import pytest

from core.devices import classify, clean_devices, clean_station, reports_devices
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


NOWHERE = Path("/nonexistent/prometheya-test")


class CountingStation(agent.Station):
    """The loop with its clock replaced: every sleep is a number in a list.

    And its programs: `_run` answers from `runs` (argv prefix -> (rc, out,
    err)) and records every argv, so `systemctl` is never started. The
    inventory points nowhere unless a test hands it a tree.
    """

    def __init__(
        self,
        transport: Any,
        device: agent.Device,
        key: str = "k",
        inventory: agent.Inventory | None = None,
        runs: dict[str, tuple[int, str, str]] | None = None,
    ) -> None:
        super().__init__(
            transport,
            device,
            key,
            inventory or agent.Inventory(NOWHERE, NOWHERE, NOWHERE, NOWHERE),
            # «ПГ-6a»: a state directory and a lib that do not exist -- nothing
            # here reads or writes the container's /var/lib or /usr/local/lib.
            agent.StateDir(NOWHERE / "state", NOWHERE / "lib"),
        )
        self.sleeps: list[float] = []
        self.runs = runs or {}
        self.argvs: list[list[str]] = []

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        self.argvs.append(argv)
        return self.runs.get(argv[1], (0, "", ""))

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


# --------------------------------------------------------------------------
# Agent 1.1: the PC reports itself («С-1», 27.09.2026)
# --------------------------------------------------------------------------


def _usb(root: Path, name: str, **attrs: str) -> None:
    node = root / name
    node.mkdir()
    for attr, value in attrs.items():
        (node / attr).write_text(value + "\n")


def a_station_pc(tmp_path: Path) -> agent.Inventory:
    """The assembly PC as sysfs shows it: a Godex, a keyboard, a mouse, a hub,
    the root hub, one monitor plugged in and one port empty."""
    usb = tmp_path / "usb"
    usb.mkdir()
    _usb(usb, "usb1", idVendor="1d6b", idProduct="0002", bDeviceClass="09")
    _usb(usb, "1-1", idVendor="05e3", idProduct="0608", bDeviceClass="09", product="USB2.0 Hub")
    _usb(
        usb,
        "1-1.3",
        idVendor="195F",
        idProduct="0001",
        bDeviceClass="00",
        manufacturer="GODEX",
        product="G500",
        serial="254607F6",
    )
    _usb(usb, "1-1.3:1.0", bInterfaceClass="07", bInterfaceProtocol="02")
    _usb(usb, "1-1.4", idVendor="0c2e", idProduct="0b61", bDeviceClass="00", product="Scanner")
    _usb(usb, "1-1.4:1.0", bInterfaceClass="03", bInterfaceProtocol="01")
    _usb(usb, "1-1.5", idVendor="046d", idProduct="c077", bDeviceClass="00", product="Mouse")
    _usb(usb, "1-1.5:1.0", bInterfaceClass="03", bInterfaceProtocol="02")
    # A root-hub interface: a colon in the name, never a device.
    _usb(usb, "1-0:1.0", bInterfaceClass="09", bInterfaceProtocol="00")

    drm = tmp_path / "drm"
    drm.mkdir()
    _usb(drm, "card0-HDMI-A-1", status="connected", enabled="enabled", modes="1920x1080")
    _usb(drm, "card0-DP-1", status="disconnected", enabled="disabled")
    # The card itself carries no connector.
    (drm / "card0").mkdir()

    uptime = tmp_path / "uptime"
    uptime.write_text("273600.52 1094000.11\n")
    return agent.Inventory(usb, drm, uptime, NOWHERE)


def test_the_walk_reports_every_device_but_hubs_interfaces_and_empty_ports(tmp_path):
    devices = a_station_pc(tmp_path).devices()

    assert [d.get("bus_path") or d.get("connector") for d in devices] == [
        "1-1.3",
        "1-1.4",
        "1-1.5",
        "HDMI-A-1",
    ]
    godex = devices[0]
    assert godex == {
        "bus_path": "1-1.3",
        "vendor_id": "195f",
        "product_id": "0001",
        "manufacturer": "GODEX",
        "product": "G500",
        "serial": "254607F6",
        "interfaces": [{"class": "07", "protocol": "02"}],
    }
    assert devices[3] == {"connector": "HDMI-A-1", "enabled": True, "mode": "1920x1080"}


def test_what_the_agent_sends_is_what_the_server_keeps_and_classifies(tmp_path):
    """The two halves of one contract, held together: nothing the walk sends is
    dropped by `clean_devices`, and each kind comes out as the kernel allows."""
    sent = a_station_pc(tmp_path).devices()

    kept = clean_devices(sent)

    assert kept == sent
    assert [classify(d) for d in kept] == ["printer", "hid", "other", "display"]


def test_the_walk_caps_the_list_and_cuts_every_string(tmp_path):
    usb = tmp_path / "usb"
    usb.mkdir()
    for n in range(40):
        _usb(usb, f"1-{n + 1}", idVendor="0c2e", idProduct="0b61", product="P" * 200)
    inventory = agent.Inventory(usb, NOWHERE, NOWHERE, NOWHERE)

    devices = inventory.devices()

    assert len(devices) == agent.MAX_DEVICES
    assert {len(d["product"]) for d in devices} == {agent.MAX_TEXT}


def test_a_pc_without_sysfs_reports_nothing_rather_than_failing():
    inventory = agent.Inventory(NOWHERE, NOWHERE, NOWHERE, NOWHERE)

    assert inventory.devices() == []
    assert inventory.uptime_seconds() is None


def test_the_uptime_is_whole_seconds(tmp_path):
    assert a_station_pc(tmp_path).uptime_seconds() == 273600


def test_kiosk_units_are_read_off_a_systemctl_listing():
    listing = (
        "station-kiosk@1_1.service loaded active running Station kiosk 1_1\n"
        "station-kiosk@wt_2.service loaded active running Station kiosk wt_2\n"
        "station-kiosk.service loaded active running Station kiosk\n"
        "station-kiosk@1_1.service loaded active running duplicate line\n"
        "station-kiosk@BAD CODE.service loaded active running\n"
        "prometheya-print-agent.service loaded active running\n"
        "\n"
    )

    assert agent.parse_kiosk_units(listing) == ["1_1", "wt_2", ""]
    assert agent.kiosk_unit_name("1_1") == "station-kiosk@1_1.service"
    assert agent.kiosk_unit_name("") == "station-kiosk.service"


def test_a_poll_carries_the_pc_and_its_devices_and_the_server_accepts_them(tmp_path, monkeypatch):
    monkeypatch.setattr(agent.socket, "gethostname", lambda: "station-1")
    transport = FakeTransport([_jobs()])
    station = CountingStation(
        transport,
        RecordingDevice(),
        inventory=a_station_pc(tmp_path),
        runs={"list-units": (0, "station-kiosk@1_1.service loaded active running x\n", "")},
    )

    station.run(rounds=1)

    [(_, payload, _)] = transport.calls
    assert payload["agent_version"] == agent.AGENT_VERSION
    assert payload["station"] == {
        "hostname": "station-1",
        "uptime_seconds": 273600,
        "kiosk_units": ["1_1"],
        # «ПГ-3a»: a tree with no wired card reports an empty list.
        "net": [],
        # «ПГ-6a»: a PC with no installer generation and no state directory.
        "self_update": {"generation": 0, "failed": [], "free_kb": 0},
    }
    # The server keeps every fact; `self_update` is cleaned by its own reader
    # («The wire», built beside this agent), so it is compared apart.
    cleaned = clean_station(payload["station"]) or {}
    cleaned.pop("self_update", None)
    assert cleaned == {k: v for k, v in payload["station"].items() if k != "self_update"}
    assert len(payload["devices"]) == 4
    # The 1.0 block stays for a server that has not been updated.
    assert payload["printer"]["present"] is True
    assert station.argvs == [
        [
            agent.SYSTEMCTL,
            "list-units",
            "--plain",
            "--no-legend",
            "--state=active",
            "station-kiosk*",
        ]
    ]


def test_a_pc_whose_systemctl_refuses_reports_no_kiosk_rather_than_failing():
    station = CountingStation(
        FakeTransport([_jobs()]), RecordingDevice(), runs={"list-units": (1, "", "no bus")}
    )

    assert station.station_facts()["kiosk_units"] == []


def test_this_release_is_the_one_the_server_reads_devices_from():
    assert reports_devices(agent.AGENT_VERSION)
    assert not reports_devices("1.0")


# ---- A job names its printer by serial


def _lp(tmp_path: Path, monkeypatch, serials: dict[int, str]) -> Path:
    """`/sys/class/usbmisc/lp<n>/device/../serial` and `/dev/usb/lp<n>`, in tmp."""
    sys_root = tmp_path / "usbmisc"
    dev_root = tmp_path / "dev"
    dev_root.mkdir()
    for n, serial in serials.items():
        usb_device = tmp_path / f"usbdev{n}"
        (usb_device / "iface").mkdir(parents=True)
        (usb_device / "serial").write_text(serial + "\n")
        (sys_root / f"lp{n}").mkdir(parents=True)
        (sys_root / f"lp{n}" / "device").symlink_to(usb_device / "iface")
        (dev_root / f"lp{n}").write_text("")
    monkeypatch.setattr(agent, "USB_SYS_ROOT", sys_root)
    monkeypatch.setattr(agent, "USB_DEV_ROOT", dev_root)
    return dev_root


class OpenRecorder(RecordingDevice):
    """Keeps the path the write opened, so the test sees which node was chosen."""

    def __init__(self, path: str) -> None:
        super().__init__()
        self.path = path
        self.opened: list[str] = []

    def _open(self, path: str) -> int:
        self.opened.append(path)
        return super()._open(path)


def _serial_job(serial: str) -> dict:
    job = _job(b"^L\r\nE\r\n")
    job["serial"] = serial
    return job


def test_a_job_with_a_serial_goes_to_the_node_that_carries_it(tmp_path, monkeypatch):
    """Two Godex on one PC: the job names which one, and the config is not asked."""
    dev = _lp(tmp_path, monkeypatch, {0: "AAA111", 1: "254607F6"})
    device = OpenRecorder("/dev/godex_assembly")
    station = CountingStation(FakeTransport([OK_ACK]), device)

    station.handle(_serial_job("254607F6"))

    assert device.opened == [str(dev / "lp1")]
    assert station.transport.acks() == [{"status": "printed", "error": ""}]


def test_a_serial_this_pc_does_not_see_acks_not_attached_and_opens_nothing(tmp_path, monkeypatch):
    _lp(tmp_path, monkeypatch, {0: "AAA111"})
    device = OpenRecorder("/dev/godex_assembly")
    station = CountingStation(FakeTransport([OK_ACK]), device)

    station.handle(_serial_job("254607F6"))

    assert device.opened == []
    assert station.transport.acks() == [{"status": "failed", "error": agent.NOT_ATTACHED_ERROR}]


def test_a_serial_overrides_a_pc_configured_for_mock(tmp_path, monkeypatch):
    """The 26.09 table: the config says MOCK, the server chose a real Godex."""
    dev = _lp(tmp_path, monkeypatch, {0: "254607F6"})
    device = OpenRecorder(agent.MOCK_DEVICE)
    station = CountingStation(FakeTransport([OK_ACK]), device)

    station.handle(_serial_job("254607F6"))

    assert device.opened == [str(dev / "lp0")]


def test_a_job_without_a_serial_still_goes_to_the_configured_device(tmp_path, monkeypatch):
    """A card made before «С»: the plant's one enrolled PC keeps printing."""
    _lp(tmp_path, monkeypatch, {0: "254607F6"})
    device = OpenRecorder("/dev/godex_assembly")
    station = CountingStation(FakeTransport([OK_ACK]), device)

    station.handle(_job(b"data"))

    assert device.opened == ["/dev/godex_assembly"]


# ---- The two acts


def _commands(*commands: dict) -> tuple[int, dict]:
    return (200, {"status": "success", "data": {"jobs": [], "commands": list(commands)}})


def _command_acks(transport: FakeTransport) -> list[tuple[str, dict]]:
    return [(path, payload) for path, payload, _ in transport.calls if "/commands/" in path]


def test_restart_kiosk_restarts_exactly_the_active_kiosk_units_and_acks_done():
    transport = FakeTransport([_commands({"id": "c1", "kind": "restart_kiosk"}), OK_ACK])
    station = CountingStation(
        transport,
        RecordingDevice(),
        runs={
            "list-units": (
                0,
                "station-kiosk@1_1.service loaded active running x\n"
                "station-kiosk@1_2.service loaded active running x\n",
                "",
            )
        },
    )

    station.poll_once()

    assert [
        agent.SYSTEMCTL,
        "restart",
        "station-kiosk@1_1.service",
        "station-kiosk@1_2.service",
    ] in station.argvs
    assert _command_acks(transport) == [
        ("/api/v1/agent/commands/c1/ack", {"status": "done", "error": ""})
    ]


def test_restart_kiosk_on_a_pc_without_one_says_so_and_runs_nothing():
    transport = FakeTransport([_commands({"id": "c2", "kind": "restart_kiosk"}), OK_ACK])
    station = CountingStation(transport, RecordingDevice())

    station.poll_once()

    assert not any(argv[1] == "restart" for argv in station.argvs)
    assert _command_acks(transport) == [
        ("/api/v1/agent/commands/c2/ack", {"status": "failed", "error": agent.NO_KIOSK_ERROR})
    ]


def test_a_refused_restart_is_acked_in_systemds_own_words():
    transport = FakeTransport([_commands({"id": "c3", "kind": "restart_kiosk"}), OK_ACK])
    station = CountingStation(
        transport,
        RecordingDevice(),
        runs={
            "list-units": (0, "station-kiosk.service loaded active running x\n", ""),
            "restart": (4, "", "Access denied\n"),
        },
    )

    station.poll_once()

    assert _command_acks(transport) == [
        ("/api/v1/agent/commands/c3/ack", {"status": "failed", "error": "Access denied"})
    ]


def test_reboot_is_acked_before_the_pc_goes_down():
    """Once the call succeeds nobody is left to say so."""
    order: list[str] = []
    transport = FakeTransport([_commands({"id": "c4", "kind": "reboot"}), OK_ACK])

    class OrderedStation(CountingStation):
        def ack_command(self, command_id: str, status: str, error: str = "") -> None:
            order.append(f"ack {status}")
            super().ack_command(command_id, status, error)

        def _run(self, argv: list[str]) -> tuple[int, str, str]:
            if argv[1] == "reboot":
                order.append("reboot")
            return super()._run(argv)

    station = OrderedStation(transport, RecordingDevice())

    station.poll_once()

    assert order == ["ack done", "reboot"]
    assert [agent.SYSTEMCTL, "reboot"] in station.argvs


def test_labels_in_the_same_answer_print_before_any_command():
    order: list[str] = []
    answer = (
        200,
        {
            "status": "success",
            "data": {"jobs": [_job(b"data")], "commands": [{"id": "c5", "kind": "reboot"}]},
        },
    )

    class OrderedStation(CountingStation):
        def ack(self, job_id: str, status: str, error: str = "") -> None:
            order.append("label")
            super().ack(job_id, status, error)

        def _run(self, argv: list[str]) -> tuple[int, str, str]:
            order.append(argv[1])
            return super()._run(argv)

    station = OrderedStation(FakeTransport([answer, OK_ACK]), RecordingDevice())

    station.poll_once()

    assert order.index("label") < order.index("reboot")


def test_an_unknown_command_is_refused_and_runs_nothing():
    transport = FakeTransport([_commands({"id": "c6", "kind": "rm -rf /"}), OK_ACK])
    station = CountingStation(transport, RecordingDevice())

    station.poll_once()

    assert not any(argv[1] in ("restart", "reboot") for argv in station.argvs)
    assert _command_acks(transport) == [
        (
            "/api/v1/agent/commands/c6/ack",
            {"status": "failed", "error": agent.UNKNOWN_COMMAND_ERROR},
        )
    ]


def test_the_seam_answers_127_when_the_program_is_missing(tmp_path, monkeypatch):
    station = agent.Station(
        FakeTransport([OK_ACK]),  # type: ignore[arg-type]
        RecordingDevice(),
        "k",
        agent.Inventory(NOWHERE, NOWHERE, NOWHERE, NOWHERE),
    )

    code, out, err = station._run([str(tmp_path / "no-such-systemctl"), "reboot"])

    assert (code, out) == (127, "")
    assert err


POLKIT_RULE = (
    Path(__file__).resolve().parents[2] / "scripts" / "station-agent" / "50-prometheya-agent.rules"
)


@pytest.mark.skipif(not POLKIT_RULE.exists(), reason="the checkout carries no scripts here")
def test_the_polkit_rule_admits_exactly_the_units_the_agent_restarts():
    # «С-4»: the agent names the unit, polkit decides. The two must agree, or
    # «Перезапустити екран» is refused on the PC with nothing wrong in either
    # file read alone. The rule's regex is plain enough to be Python's too.
    text = POLKIT_RULE.read_text(encoding="utf-8")
    [pattern] = re.findall(r"/(\^station-kiosk[^/]*\$)/", text)
    admits = re.compile(pattern)

    for unit in ("", "1_2", "a", "0123456789abcdef"):
        assert admits.fullmatch(agent.kiosk_unit_name(unit)), unit
    for other in (
        "station-kiosk@1_2.service;reboot",
        "station-kiosk@../x.service",
        "station-kiosk@0123456789abcdefg.service",
        "prometheya-print-agent.service",
        "ssh.service",
    ):
        assert not admits.fullmatch(other), other
    assert '"printagent"' in text
    assert 'verb === "restart"' in text
    assert "reboot-ignore-inhibit" not in text
