"""The station agent: one PC, what is plugged into it, one outbound connection.

Batch «М», item «М-2». Standard library only, on purpose — a shop-floor mini-PC
gets Debian's own `python3` and nothing else to keep patched: no venv, no pip,
no wheel that ages into a vulnerability nobody on the floor will notice.

**It dials out and is never dialled into.** The station holds no open port; the
server holds the poll request until a label exists for this printer. That is the
opposite of the old `PRINT_AGENT_URL` (removed by «M2-33», 14.11.2026), where the
server posted the evening workbook INTO an office box over plain http with no
credential — the pattern this one exists not to repeat.

Four things reach the wire and nothing else: what this PC is and what is
plugged into it, a request for work, whether paper came out, and whether an act
the site asked for was done. The agent cannot mint a unit, scan anything, read
a person, or reach a printer on another PC.

**The key** is written once by `enroll` and read on every poll. It is a bearer
token for exactly one PC; the server stores only its sha256. It never appears
in a log line here — not at INFO, not at DEBUG, not inside an error.

**Since 1.1 («С-1», 27.09.2026) the PC reports itself.** Every poll carries,
beside the one-printer report 1.0 always sent, the PC's hostname, uptime and
kiosk units, and every USB device and display on it -- a walk over sysfs, no
privilege, no third-party module (`Inventory`). A job names its printer by
serial, so one PC may carry any number of printers and the udev symlink stops
being required. And the poll answer may carry two acts -- restart the kiosk,
reboot the PC -- which run through one seam (`Station._run`) and which the PC's
polkit rule, not this file, decides whether to allow.

**Since 1.2 («ПГ-3a», 27.11.2026) the PC says how it can be woken and wakes a
neighbour.** The station facts carry `net`: every physical wired card with its
MAC, its IPv4 network and whether the kernel keeps it listening for a magic
packet at power-off (`device/power/wakeup`, read off sysfs -- no `ethtool`, no
capability). And the poll answer may carry `wake`: the MACs of a silent table
PC on this PC's own network, each sent as three magic packets to the hall's
broadcast address. Nothing is acked: the proof of a wake is the woken PC's
first poll.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import http.client
import json
import logging
import os
import random
import re
import select
import socket
import ssl
import struct
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any, NamedTuple

logger = logging.getLogger("prometheya-agent")

AGENT_VERSION = "1.2"

CONFIG_PATH = Path("/etc/prometheya-agent/agent.toml")
KEY_PATH = Path("/etc/prometheya-agent/agent.key")

ENROLL_PATH = "/api/v1/agent/enroll"
POLL_PATH = "/api/v1/agent/poll"
ACK_PATH = "/api/v1/agent/jobs/{job_id}/ack"
COMMAND_ACK_PATH = "/api/v1/agent/commands/{command_id}/ack"

# Where a USB printer announces itself on Debian. The same two roots the server
# reads for its own three machines (`printer_service.get_printer_port_by_serial`),
# repeated rather than imported: this file is copied to the station alone.
USB_SYS_ROOT = Path("/sys/class/usbmisc")
USB_DEV_ROOT = Path("/dev/usb")

MOCK_DEVICE = "MOCK"

# Where the kernel lists every USB device and every display connector, and how
# long the PC has been up. Read on every poll: forty small files every 25 s.
USB_DEVICES_ROOT = Path("/sys/bus/usb/devices")
DRM_ROOT = Path("/sys/class/drm")
UPTIME_PATH = Path("/proc/uptime")

# The server keeps at most this many devices of one poll and cuts every string
# at this length (`core/devices.py`); cutting here keeps the poll small.
MAX_DEVICES = 32
MAX_TEXT = 80
MAX_INTERFACES = 8
# A hub is how the other devices are plugged in, not a device anybody names.
USB_CLASS_HUB = "09"

# «ПГ-3a»: the PC's network cards. A physical card has a `device` link; a
# wireless one has `wireless` or `phy80211` beside it. Four is more wired
# ports than any table PC has; the server keeps the same four.
NET_ROOT = Path("/sys/class/net")
MAX_NET = 4
# `device/power/wakeup` -- what the driver arms at power-off. r8169 and the
# Intel drivers set it from the wake options a link file asked for.
WAKEUP_ARMED = "enabled"
WAKEUP_OFF = "disabled"
WAKE_ARMED = "armed"
WAKE_OFF = "off"
WAKE_UNKNOWN = "unknown"
# The magic packet («ПГ-3a», D6.5): six 0xFF and the MAC sixteen times, three
# copies 100 ms apart to the discard port of the limited broadcast -- this
# PC's one card is the hall. The server's `waker` builds the same 102 bytes.
WAKE_ADDRESS = "255.255.255.255"
WAKE_PORT = 9
WAKE_COPIES = 3
WAKE_GAP_SECONDS = 0.1
MAX_WAKE = 5
# Entries of a `wake` list looked at before five MACs are counted: a hostile
# answer cannot make this loop long.
MAX_WAKE_ENTRIES = 32
MAC_RE = re.compile(r"^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$")
# The two ioctls that read a card's IPv4 address and mask, unprivileged.
SIOCGIFADDR = 0x8915
SIOCGIFNETMASK = 0x891B

# Absolute, so the service's PATH decides nothing. Debian's merged /usr puts it
# here.
SYSTEMCTL = "/usr/bin/systemctl"
COMMAND_TIMEOUT_SECONDS = 30.0
KIOSK_UNIT_PATTERN = "station-kiosk*"
# `station-kiosk@<code>.service`, or the single-instance `station-kiosk.service`,
# which reports as the empty unit. The code is a workplace code's shape.
KIOSK_UNIT_RE = re.compile(r"^station-kiosk(?:@([0-9a-z_]{1,16}))?\.service$")

COMMAND_RESTART_KIOSK = "restart_kiosk"
COMMAND_REBOOT = "reboot"

# One label off the widest roll is a few kilobytes; 256 KiB is a ceiling on a
# malformed or hostile job, not a size anybody prints.
MAX_JOB_BYTES = 256 * 1024

CHUNK_SIZE = 512
CHUNK_PAUSE_SECONDS = 0.01

# A Godex out of paper, with the head open or on pause, simply stops taking
# bytes. A blocking write would hang here forever with nobody to tell -- the
# blind spot the server's own `send_to_hardware` still has -- so every chunk
# waits on `select` and gives up, and the person at the table reads a sentence
# about paper instead of watching a spinner.
WRITE_DEADLINE_SECONDS = 10.0

# The server holds a poll for 25 s; the socket ceiling is above that, so an idle
# hold is never mistaken for a dead network.
POLL_TIMEOUT_SECONDS = 40.0
ACK_TIMEOUT_SECONDS = 15.0

BACKOFF_START_SECONDS = 1.0
BACKOFF_CEILING_SECONDS = 30.0
JITTER_SECONDS = 0.5

# A revoked or unknown key is repaired by a person in the panel, never by
# retrying faster.
REVOKED_SLEEP_SECONDS = 600.0

PLAIN_HTTP_REFUSAL = (
    "Агент друку приймається лише через https. Виправте «server» у "
    "/etc/prometheya-agent/agent.toml на https://svarog.net.ua."
)
NO_CONFIG_REFUSAL = "Немає файлу налаштувань {path}. Створіть його за інструкцією «Агент друку»."
NO_KEY_REFUSAL = (
    "Агент не зареєстрований. Візьміть код у панелі (Принтери → Принтери столів) і виконайте: "
    "prometheya-agent enroll КОД"
)

# The one failure text the server owns a sentence for -- `dispatch` turns this
# into «не приймає дані: перевірте папір, кришку головки і паузу на принтері».
# Changing the words here changes what the person at the table reads.
STALLED_ERROR = "write stalled"
# The second: a job names a printer by serial and no node on this PC carries it.
NOT_ATTACHED_ERROR = "printer not attached"
NO_KIOSK_ERROR = "no kiosk unit on this PC"
UNKNOWN_COMMAND_ERROR = "unknown command"
TOO_LARGE_ERROR = "job too large"
BAD_PAYLOAD_ERROR = "job payload is not valid base64"

# The server refuses a longer one whole (`AckIn.error`, 300).
MAX_ERROR_CHARS = 300

# POSIX only, and this file is linted on a Windows workstation. The station is
# Debian, where the flag is what keeps a dead printer from hanging the write.
O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)


class AgentError(Exception):
    """Anything that stops this agent doing its one job."""


class ConfigError(AgentError):
    """The station is set up wrong. A person has to read a sentence and fix it."""


class StalledWriteError(AgentError):
    """The head stopped taking bytes: paper, the cover, or the pause button."""


class NotAttachedError(AgentError):
    """The job names a printer by serial and this PC does not see it."""


class RevokedError(AgentError):
    """The server no longer accepts this key. Only a new enrolment repairs it."""


class ServerRefusedError(AgentError):
    """Any other refusal: backed off and retried -- the network or the LAN rule."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail or f"HTTP {status}")
        self.status = status
        self.detail = detail


class Config(NamedTuple):
    """What the station knows about itself, from one small toml file."""

    server: str
    device: str
    serial: str


def load_config(path: Path = CONFIG_PATH) -> Config:
    """Read agent.toml, refusing plain http before anything is sent anywhere.

    The https rule is enforced at both ends: the server refuses a request that
    did not arrive over TLS, and the agent refuses to dial one. The port-80
    vhost proxies `/api/` too, so without this pair a mistyped `server` would
    put the key on the wire in the clear on a LAN with three station PCs on it.
    """
    if not path.exists():
        raise ConfigError(NO_CONFIG_REFUSAL.format(path=path))
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    server = str(raw.get("server", "")).strip().rstrip("/")
    if not server.startswith("https://"):
        raise ConfigError(PLAIN_HTTP_REFUSAL)
    return Config(
        server=server,
        device=str(raw.get("device", "")).strip(),
        serial=str(raw.get("serial", "")).strip(),
    )


def read_key(path: Path = KEY_PATH) -> str:
    if not path.exists():
        raise ConfigError(NO_KEY_REFUSAL)
    key = path.read_text(encoding="utf-8").strip()
    if not key:
        raise ConfigError(NO_KEY_REFUSAL)
    return key


def write_key(key: str, path: Path = KEY_PATH) -> None:
    """Store the key readable by nobody but this service user.

    Created with the mode in the open call rather than written and then
    chmod-ed: the second shape leaves a moment in which the key is world
    readable, and this file is the whole credential.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, key.encode("utf-8"))
    finally:
        os.close(fd)


class Device:
    """The printer node, and the four syscalls that reach it.

    The syscalls are methods so the tests can watch them: the chunk size, the
    pause between chunks and what happens when the head stops taking bytes are
    the whole contract of this class, and none of it is observable from outside
    without a seam.
    """

    def __init__(self, path: str, serial: str = "") -> None:
        self.path = path
        self.serial = serial

    def resolve(self) -> str:
        """The node to open now: the configured one, else the one with our serial.

        The configured path is a udev symlink (`/dev/godex_assembly`) and is the
        normal answer. The serial scan is what makes the agent work on a station
        where the rule was never installed -- the same fallback the server keeps
        for its own machines, in the other order, because here the symlink is
        the thing the installer was told to create.
        """
        if self.path and (self.path == MOCK_DEVICE or Path(self.path).exists()):
            return self.path
        if not self.serial:
            return self.path
        return self.node_for_serial(self.serial) or self.path

    @staticmethod
    def node_for_serial(serial: str) -> str | None:
        """The lp node whose USB device carries this serial, or None."""
        for i in range(10):
            sys_path = USB_SYS_ROOT / f"lp{i}" / "device" / ".." / "serial"
            node = USB_DEV_ROOT / f"lp{i}"
            if not (sys_path.exists() and node.exists()):
                continue
            try:
                if sys_path.read_text().strip() == serial:
                    return str(node)
            except OSError:
                # An lp slot that cannot be read is an ordinary half-detached
                # device; the next one is the answer more often than not.
                continue
        return None

    def describe(self) -> dict[str, Any]:
        """The presence report every poll carries. Three facts, no opinions."""
        path = self.resolve()
        present = path == MOCK_DEVICE or (bool(path) and Path(path).is_char_device())
        return {"present": present, "device": path, "serial": self.serial}

    def write(self, data: bytes, serial: str = "") -> None:
        """Push one label at the head, opening and closing around it.

        Opened per job rather than held open: a printer switched off and on
        again, or a cable re-seated, invalidates the descriptor, and a
        long-lived one would keep a dead node for the rest of the shift.

        A job that names a serial («С-1») goes to the node carrying it and
        nowhere else -- not the configured device, not MOCK: the server chose
        that printer, and a label on the wrong roll is worse than none. An
        empty serial is a card made before «С», and the configured device
        answers as in 1.0.
        """
        if serial:
            found = self.node_for_serial(serial)
            if found is None:
                raise NotAttachedError(NOT_ATTACHED_ERROR)
            path = found
        else:
            path = self.resolve()
        if path == MOCK_DEVICE:
            logger.info("[АГЕНТ] Емуляція: %d байт не пішли на пристрій", len(data))
            return
        fd = self._open(path)
        try:
            for start in range(0, len(data), CHUNK_SIZE):
                self._write_chunk(fd, data[start : start + CHUNK_SIZE])
                self._pause()
        finally:
            self._close(fd)

    def _write_chunk(self, fd: int, chunk: bytes) -> None:
        sent = 0
        while sent < len(chunk):
            if not self._writable(fd):
                raise StalledWriteError(STALLED_ERROR)
            try:
                sent += self._write(fd, chunk[sent:])
            except BlockingIOError:
                # Writable, and then not: the buffer filled between the two
                # calls. Wait again rather than counting it as a stall.
                continue

    def _open(self, path: str) -> int:
        return os.open(path, os.O_WRONLY | O_NONBLOCK)

    def _writable(self, fd: int) -> bool:
        return bool(select.select([], [fd], [], WRITE_DEADLINE_SECONDS)[1])

    def _write(self, fd: int, chunk: bytes) -> int:
        return os.write(fd, chunk)

    def _close(self, fd: int) -> None:
        os.close(fd)

    def _pause(self) -> None:
        time.sleep(CHUNK_PAUSE_SECONDS)


def _read(path: Path) -> str:
    """The first line of a sysfs attribute, trimmed and cut; empty when absent."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            line = handle.readline()
    except OSError:
        return ""
    return "".join(ch for ch in line if ch.isprintable()).strip()[:MAX_TEXT]


def wake_mac(value: object) -> str | None:
    """A MAC a magic packet may carry, lower case with colons; None for anything else.

    Refused: a malformed string, a multicast or broadcast address (the low bit
    of the first octet), and all zeros -- none of them is a card.
    """
    if not isinstance(value, str):
        return None
    mac = value.strip().lower().replace("-", ":")
    if not MAC_RE.match(mac):
        return None
    raw = bytes.fromhex(mac.replace(":", ""))
    if raw[0] & 1 or raw == bytes(6):
        return None
    return mac


def magic_packet(mac: str) -> bytes:
    """The 102 bytes a card armed for `magic` wakes on: 6 x 0xFF, then the MAC 16 times."""
    return b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16


def _prefix(netmask: bytes) -> int | None:
    """The prefix length of a 4-byte mask; None when it is not ones-then-zeros."""
    bits = int.from_bytes(netmask, "big")
    count = bin(bits).count("1")
    return count if bits == ((1 << 32) - 1) ^ ((1 << (32 - count)) - 1) else None


def ipv4_of(name: str) -> tuple[str, int] | None:
    """The card's IPv4 address and prefix, or None when it holds none.

    Two ioctls on a datagram socket that sends nothing -- the unprivileged way
    the kernel answers it, with no program started and no module beyond the
    standard library. POSIX only; a card without an address raises, and is None.
    """
    try:
        import fcntl
    except ImportError:
        return None
    request = struct.pack("256s", name.encode("ascii", "replace")[:15])
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            address = fcntl.ioctl(probe.fileno(), SIOCGIFADDR, request)
            mask = fcntl.ioctl(probe.fileno(), SIOCGIFNETMASK, request)
    except OSError:
        return None
    prefix = _prefix(mask[20:24])
    if prefix is None:
        return None
    return socket.inet_ntoa(address[20:24]), prefix


class Inventory:
    """What is plugged into this PC, read off sysfs on every poll («С-1»).

    Every USB device that is neither a root hub (`usb1`) nor an interface
    (`1-1.3:1.0`) nor a hub, with the classes of its interfaces -- the server
    tells a printer from a keyboard by them -- and every connected display. The
    roots are arguments so the tests can build a tree in a temporary folder;
    nothing here writes, opens a device node or needs a privilege.
    """

    def __init__(
        self,
        usb_root: Path = USB_DEVICES_ROOT,
        drm_root: Path = DRM_ROOT,
        uptime_path: Path = UPTIME_PATH,
        net_root: Path = NET_ROOT,
    ) -> None:
        self.usb_root = usb_root
        self.drm_root = drm_root
        self.uptime_path = uptime_path
        self.net_root = net_root

    def devices(self) -> list[dict[str, Any]]:
        return (self.usb() + self.displays())[:MAX_DEVICES]

    def usb(self) -> list[dict[str, Any]]:
        try:
            entries = sorted(self.usb_root.iterdir())
        except OSError:
            return []
        found: list[dict[str, Any]] = []
        for entry in entries:
            name = entry.name
            if ":" in name or name.startswith("usb"):
                continue
            vendor = _read(entry / "idVendor").lower()
            if not vendor or _read(entry / "bDeviceClass") == USB_CLASS_HUB:
                continue
            found.append(
                {
                    "bus_path": name,
                    "vendor_id": vendor,
                    "product_id": _read(entry / "idProduct").lower(),
                    "manufacturer": _read(entry / "manufacturer"),
                    "product": _read(entry / "product"),
                    "serial": _read(entry / "serial"),
                    "interfaces": self._interfaces(name),
                }
            )
        return found

    def _interfaces(self, name: str) -> list[dict[str, str]]:
        """`1-1.3:1.0`, `1-1.3:1.1` ... -- siblings of the device, not children."""
        kept: list[dict[str, str]] = []
        for interface in sorted(self.usb_root.glob(f"{name}:*")):
            cls = _read(interface / "bInterfaceClass").lower()
            if cls:
                protocol = _read(interface / "bInterfaceProtocol").lower()
                kept.append({"class": cls, "protocol": protocol})
        return kept[:MAX_INTERFACES]

    def displays(self) -> list[dict[str, Any]]:
        try:
            entries = sorted(self.drm_root.glob("card*-*"))
        except OSError:
            return []
        found: list[dict[str, Any]] = []
        for entry in entries:
            if _read(entry / "status") != "connected":
                continue
            found.append(
                {
                    # `card0-HDMI-A-1` -> `HDMI-A-1`: the card number is the
                    # GPU's, and a station PC has one.
                    "connector": entry.name.split("-", 1)[1],
                    "enabled": _read(entry / "enabled") != "disabled",
                    "mode": _read(entry / "modes"),
                }
            )
        return found

    def uptime_seconds(self) -> int | None:
        try:
            return int(float(_read(self.uptime_path).split()[0]))
        except (ValueError, IndexError):
            return None

    def net(self) -> list[dict[str, Any]]:
        """Every physical wired card: name, MAC, IPv4 network, wake readiness («ПГ-3a»).

        A wireless card is left out -- a table PC is on a cable, and a Wi-Fi
        card does not wake on a packet from the hall. A card whose wake the
        kernel says nothing about (`power/wakeup` missing, or another word) is
        `unknown`, never guessed `armed`.
        """
        try:
            entries = sorted(self.net_root.iterdir())
        except OSError:
            return []
        found: list[dict[str, Any]] = []
        for entry in entries:
            if not (entry / "device").exists():
                continue
            if (entry / "wireless").exists() or (entry / "phy80211").exists():
                continue
            mac = wake_mac(_read(entry / "address"))
            if mac is None:
                continue
            wakeup = _read(entry / "device" / "power" / "wakeup")
            if wakeup == WAKEUP_ARMED:
                wake = WAKE_ARMED
            elif wakeup == WAKEUP_OFF:
                wake = WAKE_OFF
            else:
                wake = WAKE_UNKNOWN
            address = self.ipv4(entry.name)
            found.append(
                {
                    "name": entry.name[:15],
                    "mac": mac,
                    "ipv4": address[0] if address else None,
                    "prefix": address[1] if address else None,
                    "wake": wake,
                }
            )
            if len(found) == MAX_NET:
                break
        return found

    def ipv4(self, name: str) -> tuple[str, int] | None:
        """A seam: a test's fake tree has no real card behind it."""
        return ipv4_of(name)


def parse_kiosk_units(listing: str) -> list[str]:
    """The kiosk units in a `systemctl list-units --plain --no-legend` answer."""
    units: list[str] = []
    for line in listing.splitlines():
        words = line.split()
        match = KIOSK_UNIT_RE.match(words[0]) if words else None
        if match and (match.group(1) or "") not in units:
            units.append(match.group(1) or "")
    return units


def kiosk_unit_name(unit: str) -> str:
    return f"station-kiosk@{unit}.service" if unit else "station-kiosk.service"


class Transport:
    """One POST at a time over TLS, verified against the system CA store.

    A fresh connection per request on purpose: a held poll that outlives a
    router reboot is indistinguishable from one that is merely quiet, and a
    handshake every 25 s on a LAN costs nothing next to a station that goes
    silent for an hour without noticing.
    """

    def __init__(self, server: str) -> None:
        if not server.startswith("https://"):
            raise ConfigError(PLAIN_HTTP_REFUSAL)
        authority = server[len("https://") :].strip("/")
        host, _, port = authority.partition(":")
        self.host = host
        self.port = int(port) if port else 443
        self.context = ssl.create_default_context()

    def post(
        self,
        path: str,
        payload: dict[str, Any],
        key: str | None = None,
        timeout: float = ACK_TIMEOUT_SECONDS,
    ) -> tuple[int, dict[str, Any]]:
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        conn = http.client.HTTPSConnection(
            self.host, self.port, timeout=timeout, context=self.context
        )
        try:
            conn.request("POST", path, json.dumps(payload), headers)
            response = conn.getresponse()
            body = response.read()
            return response.status, _as_json(body)
        finally:
            conn.close()


def _as_json(body: bytes) -> dict[str, Any]:
    """The answer, or an empty one: a proxy's html error page is not a crash."""
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _detail(body: dict[str, Any]) -> str:
    """The server's own sentence, which is the one worth logging."""
    detail = body.get("detail")
    return detail if isinstance(detail, str) else ""


class Station:
    """The loop: report, ask for work, print it, say what happened."""

    def __init__(
        self,
        transport: Transport,
        device: Device,
        key: str,
        inventory: Inventory | None = None,
    ) -> None:
        self.transport = transport
        self.device = device
        self.key = key
        self.inventory = inventory or Inventory()

    def poll_once(self) -> int:
        """One held request. Answers how many labels came back on it.

        The labels are printed before any command is run: a reboot asked for
        in the same answer as a label waits for the paper.
        """
        status, body = self.transport.post(
            POLL_PATH,
            {
                "printer": self.device.describe(),
                "agent_version": AGENT_VERSION,
                "station": self.station_facts(),
                "devices": self.inventory.devices(),
            },
            self.key,
            timeout=POLL_TIMEOUT_SECONDS,
        )
        if status == 401:
            raise RevokedError(_detail(body))
        if status != 200:
            raise ServerRefusedError(status, _detail(body))
        data = body.get("data", {})
        jobs = data.get("jobs", [])
        for job in jobs:
            self.handle(job)
        # Before the commands: a reboot asked for in the same answer would
        # otherwise take the neighbour's wake down with this PC.
        self.wake(data.get("wake"))
        for command in data.get("commands") or []:
            self.command(command)
        return len(jobs)

    def wake(self, entries: object) -> int:
        """Send the magic packets the server asked for («ПГ-3a»). Answers how many MACs.

        At most five well-formed MACs, three copies each; a malformed entry is
        skipped, an answer without the field changes nothing. Nothing is acked
        and a failed send is logged, never raised: a neighbour's wake must not
        cost this PC its poll loop.
        """
        if not isinstance(entries, list):
            return 0
        macs: list[str] = []
        for entry in entries[:MAX_WAKE_ENTRIES]:
            mac = wake_mac(entry.get("mac") if isinstance(entry, dict) else None)
            if mac is not None and mac not in macs:
                macs.append(mac)
            if len(macs) == MAX_WAKE:
                break
        for mac in macs:
            packet = magic_packet(mac)
            try:
                for copy in range(WAKE_COPIES):
                    if copy:
                        self._wake_pause()
                    self._send_wake(packet)
            except OSError as exc:
                logger.warning("[АГЕНТ] Сигнал увімкнення для %s не надіслано: %s", mac, exc)
                continue
            logger.info("[АГЕНТ] Надіслано сигнал увімкнення для %s", mac)
        return len(macs)

    def _send_wake(self, packet: bytes) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sender.sendto(packet, (WAKE_ADDRESS, WAKE_PORT))

    def _wake_pause(self) -> None:
        time.sleep(WAKE_GAP_SECONDS)

    def station_facts(self) -> dict[str, Any]:
        """The PC's own facts; the name every poll, so a rename needs no re-enrolment."""
        return {
            "hostname": socket.gethostname()[:MAX_TEXT],
            "uptime_seconds": self.inventory.uptime_seconds(),
            "kiosk_units": self.kiosk_units(),
            "net": self.inventory.net(),
        }

    def kiosk_units(self) -> list[str]:
        """The kiosk units active on this PC, read from systemd, unprivileged."""
        code, out, _ = self._run(
            [
                SYSTEMCTL,
                "list-units",
                "--plain",
                "--no-legend",
                "--state=active",
                KIOSK_UNIT_PATTERN,
            ]
        )
        return parse_kiosk_units(out) if code == 0 else []

    def handle(self, job: dict[str, Any]) -> None:
        """Print one label and ack it.

        Every path acks, including the refusals: silence is the one answer
        neither the server nor the person at the table can act on -- it costs
        the whole run its fifteen-second timeout and says nothing about why.
        """
        job_id = str(job.get("id") or "")
        title = str(job.get("title") or "")
        serial = str(job.get("serial") or "")
        try:
            data = base64.b64decode(str(job.get("ezpl_b64") or ""), validate=True)
        except (binascii.Error, ValueError):
            self.ack(job_id, "failed", BAD_PAYLOAD_ERROR)
            return
        if len(data) > MAX_JOB_BYTES:
            # Refused before the node is opened: a roll is finite, and a job
            # this size is a mistake upstream, never a label.
            self.ack(job_id, "failed", TOO_LARGE_ERROR)
            return
        try:
            self.device.write(data, serial)
        except StalledWriteError:
            self.ack(job_id, "failed", STALLED_ERROR)
            return
        except NotAttachedError:
            self.ack(job_id, "failed", NOT_ATTACHED_ERROR)
            return
        except OSError as exc:
            self.ack(job_id, "failed", str(exc.strerror or exc))
            return
        logger.info("[АГЕНТ] Надруковано %s", title or job_id)
        self.ack(job_id, "printed")

    def ack(self, job_id: str, status: str, error: str = "") -> None:
        if status != "printed":
            logger.warning("[АГЕНТ] Не надруковано %s: %s", job_id, error)
        payload = {"status": status, "error": error[:MAX_ERROR_CHARS]}
        try:
            self.transport.post(ACK_PATH.format(job_id=job_id), payload, self.key)
        except OSError as exc:
            # A lost ack costs one label: the server times the job out, the run
            # reports it unprinted and the person prints the rest with one tap.
            # Losing the poll loop over it would cost the rest of the shift.
            logger.warning("[АГЕНТ] Підтвердження не дійшло: %s", exc)

    def command(self, command: dict[str, Any]) -> None:
        """One of the two acts the site may ask of this PC, and its ack.

        What this file sends is a request to systemd; whether it is allowed is
        the polkit rule `bootstrap.sh` installs, which grants this service user
        exactly these two and nothing else. A refusal comes back in systemd's
        own words and is acked as such.
        """
        command_id = str(command.get("id") or "")
        kind = str(command.get("kind") or "")
        if kind == COMMAND_RESTART_KIOSK:
            units = self.kiosk_units()
            if not units:
                self.ack_command(command_id, "failed", NO_KIOSK_ERROR)
                return
            code, _, err = self._run([SYSTEMCTL, "restart", *map(kiosk_unit_name, units)])
            if code != 0:
                self.ack_command(command_id, "failed", err.strip() or f"exit {code}")
                return
            logger.info("[АГЕНТ] Екран столу перезапущено")
            self.ack_command(command_id, "done")
        elif kind == COMMAND_REBOOT:
            # Acked first: once the call succeeds there is nobody left to say
            # so. A refusal is logged; the panel reads the answer off the
            # uptime, which starts again from zero only after a real reboot.
            self.ack_command(command_id, "done")
            code, _, err = self._run([SYSTEMCTL, "reboot"])
            if code != 0:
                logger.error("[АГЕНТ] Перезавантаження відхилено: %s", err.strip() or code)
        else:
            self.ack_command(command_id, "failed", UNKNOWN_COMMAND_ERROR)

    def ack_command(self, command_id: str, status: str, error: str = "") -> None:
        if status != "done":
            logger.warning("[АГЕНТ] Команду %s не виконано: %s", command_id, error)
        payload = {"status": status, "error": error[:MAX_ERROR_CHARS]}
        try:
            self.transport.post(COMMAND_ACK_PATH.format(command_id=command_id), payload, self.key)
        except OSError as exc:
            logger.warning("[АГЕНТ] Підтвердження команди не дійшло: %s", exc)

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        """The one place this agent starts a program: a fixed argv, no shell."""
        try:
            done = subprocess.run(  # noqa: S603 -- argv built in this file, no shell
                argv,
                capture_output=True,
                text=True,
                timeout=COMMAND_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return 127, "", str(exc)
        return done.returncode, done.stdout, done.stderr

    def run(self, rounds: int | None = None) -> None:
        """Poll until the process is stopped. `rounds` bounds it for the tests.

        Never re-enrols by itself. A 401 means a person revoked this PC in
        the panel, or the key on this disk was never ours; an agent that
        answered that by registering itself would be a way in.
        """
        backoff = BACKOFF_START_SECONDS
        done = 0
        while rounds is None or done < rounds:
            done += 1
            try:
                self.poll_once()
                backoff = BACKOFF_START_SECONDS
            except RevokedError as exc:
                logger.error("[АГЕНТ] %s", exc or "ключ не діє")
                self._sleep(REVOKED_SLEEP_SECONDS)
            except (ServerRefusedError, OSError, ssl.SSLError, http.client.HTTPException) as exc:
                logger.warning("[АГЕНТ] Сервер недоступний: %s", exc)
                self._sleep(backoff + self._jitter())
                backoff = min(backoff * 2, BACKOFF_CEILING_SECONDS)

    def _sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def _jitter(self) -> float:
        # Three stations that lost the router together must not come back in
        # lockstep. Not a secret, and nothing is derived from it.
        return random.uniform(0, JITTER_SECONDS)  # noqa: S311


def enroll(transport: Transport, code: str, key_path: Path = KEY_PATH) -> int:
    """Trade the panel's one-time code for this station's key.

    The key exists in the response and in the file this writes, and nowhere
    else -- not in a log line, not on screen, not in the journal.
    """
    status, body = transport.post(
        ENROLL_PATH,
        {
            "code": code.strip().upper(),
            "hostname": socket.gethostname()[:80],
            "agent_version": AGENT_VERSION,
        },
    )
    if status != 200:
        logger.error("[АГЕНТ] %s", _detail(body) or f"Реєстрацію відхилено (HTTP {status})")
        return 1
    key = str(body.get("data", {}).get("key") or "")
    if not key:
        logger.error("[АГЕНТ] Сервер не повернув ключ. Створіть новий код у панелі.")
        return 1
    write_key(key, key_path)
    logger.info("[АГЕНТ] Ключ збережено у %s. Запустіть службу друку.", key_path)
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stdout)
    parser = argparse.ArgumentParser(
        prog="prometheya-agent", description="Prometheya station print agent"
    )
    parser.add_argument("--config", default=str(CONFIG_PATH))
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="poll the server and print what it hands over")
    enroll_parser = sub.add_parser("enroll", help="trade a one-time code for this station's key")
    enroll_parser.add_argument("code", nargs="?", default=os.environ.get("AGENT_ENROLL_CODE", ""))
    args = parser.parse_args(argv)

    try:
        config = load_config(Path(args.config))
        transport = Transport(config.server)
        if args.command == "enroll":
            if not args.code:
                logger.error("[АГЕНТ] Вкажіть код реєстрації: prometheya-agent enroll КОД")
                return 2
            return enroll(transport, args.code)
        station = Station(transport, Device(config.device, config.serial), read_key())
    except ConfigError as exc:
        logger.error("[АГЕНТ] %s", exc)
        return 2

    logger.info("[АГЕНТ] Агент друку запущено, пристрій %s", station.device.resolve())
    station.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
