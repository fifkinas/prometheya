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

**Since 1.3 («ПГ-6a», plan P-175) the agent updates itself, and only this
file.** The poll answer may carry `update` -- an attempt id, a version, its
sha256 and size. The agent acts on it only at the end of a round that brought
no job and no command, after ten minutes without a label on its own clock, and
then checks in order: the version is newer and has not failed here (A1), the
download is small and is the bytes offered (A2), its signature verifies with
`ssh-keygen` against the root-owned `release_signers` (A3), the file names the
offered version and an installer generation this PC has (A4), it compiles and
its `selftest` passes (A5), it is staged with fsync and rename (A6), and one
more round still brings no work (A7). Any «no» is acked with its reason and
nothing on the PC changes. Then it writes `trial` and exits; the launcher
(`scripts/station-agent/prometheya-agent`, root-owned) starts the new version
on trial, and the new version promotes itself once the server answers its
first ack. A compromised server can withhold an update or offer a real one; it
cannot make a PC run a line of its own, because the private half of the
release key is not on the server.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import hashlib
import http.client
import json
import logging
import os
import random
import re
import select
import shutil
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

AGENT_VERSION = "1.4"
# The installer generation (`bootstrap.sh`) whose launcher, unit and signers file
# this release needs (P-175, D1). A PC with a lower one refuses the release
# («installer») and stays on what it runs until a hand runs `bootstrap.sh`.
# Both lines are read as text, by the launcher, the server and A4 below, with
# the regexes `VERSION_LINE_RE` and `INSTALLER_LINE_RE`: keep their shape.
REQUIRES_INSTALLER = 3

CONFIG_PATH = Path("/etc/prometheya-agent/agent.toml")
KEY_PATH = Path("/etc/prometheya-agent/agent.key")

ENROLL_PATH = "/api/v1/agent/enroll"
POLL_PATH = "/api/v1/agent/poll"
ACK_PATH = "/api/v1/agent/jobs/{job_id}/ack"
COMMAND_ACK_PATH = "/api/v1/agent/commands/{command_id}/ack"
RELEASE_PATH = "/api/v1/agent/release/agent.py"
RELEASE_SIG_PATH = "/api/v1/agent/release/agent.py.sig"
UPDATE_ACK_PATH = "/api/v1/agent/update/ack"

# «ПГ-6a» (P-175, D2/D4). The root-owned directory holds the floor file, the
# public half of the release key and the installer generation; nothing the
# agent's own user can write is a trust anchor. The state directory is the
# unit's `StateDirectory=` (systemd names it in the environment), owned by the
# agent's user, and nothing in it is trusted: only the signature decides.
LIB_DIR = Path("/usr/local/lib/prometheya-agent")
STATE_DIR = Path(os.environ.get("STATE_DIRECTORY") or "/var/lib/prometheya-agent")
SSH_KEYGEN = "/usr/bin/ssh-keygen"
RELEASE_IDENTITY = "prometheya-agent-release"
RELEASE_NAMESPACE = "prometheya-agent"

# A2: today's file is ≈ 60 KB; the ceiling is on a hostile answer, not a size.
MAX_RELEASE_BYTES = 512 * 1024
MAX_SIGNATURE_BYTES = 4096
DOWNLOAD_TIMEOUT_SECONDS = 30.0
VERIFY_TIMEOUT_SECONDS = 15.0
SELFTEST_TIMEOUT_SECONDS = 15.0
# D7: an offer is acted on only after this long without a label on this PC.
IDLE_SECONDS = 600.0
# A6: room for the two files and the next download, with a margin.
MIN_FREE_BYTES = 4 * 1024 * 1024
MAX_FAILED = 16
# While on trial `trial.alive` is touched before every request and every slice
# of a sleep, and no request outlasts `POLL_TIMEOUT_SECONDS`: the longest gap
# between two touches stays under the launcher's 60 s, however the server
# fails -- a timeout on every request included (review «pg6r», finding 2).
TRIAL_SLEEP_SLICE_SECONDS = 10.0

# A version is up to four dot-separated numbers, compared as a tuple of ints:
# «1.10» is above «1.9». The two line regexes are the launcher's `sed` lines and
# the server's reader, in Python; one test feeds them all the same text.
VERSION_RE = re.compile(r"^[0-9]{1,6}(?:\.[0-9]{1,6}){0,3}$")
VERSION_LINE_RE = re.compile(r'^AGENT_VERSION = "([0-9]{1,6}(?:\.[0-9]{1,6}){0,3})"$', re.MULTILINE)
INSTALLER_LINE_RE = re.compile(r"^REQUIRES_INSTALLER = ([0-9]{1,4})$", re.MULTILINE)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# The ack statuses and reasons of «The wire». The server turns each reason into
# the sentence the panel shows; a new word here is a word the panel cannot say.
UPDATE_REFUSED = "refused"
UPDATE_STAGED = "staged"
UPDATE_RUNNING = "running"
UPDATE_ROLLED_BACK = "rolled_back"
REASON_VERSION = "version"
REASON_DOWNLOAD = "download"
REASON_SHA256 = "sha256"
REASON_SIGNATURE = "signature"
REASON_INSTALLER = "installer"
REASON_COMPILE = "compile"
REASON_SELFTEST = "selftest"
REASON_DISK = "disk"
REASON_BUSY = "busy"
# What the launcher writes into `last_fallback`.
FALLBACK_REASONS = ("crash", "hang", "network")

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


class UpdateRefusedError(AgentError):
    """One of A1-A7 said no. `reason` is the word of «The wire» the ack carries."""

    def __init__(self, reason: str, why: str = "") -> None:
        super().__init__(why or reason)
        self.reason = reason


class UpdateStagedError(AgentError):
    """A new version is staged and on trial: the loop ends and the process exits 0."""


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


def version_key(value: object) -> tuple[int, int, int, int] | None:
    """A version as four ints, missing places zero; None for anything that is not one."""
    if not isinstance(value, str) or not VERSION_RE.match(value):
        return None
    parts = [int(part) for part in value.split(".")] + [0, 0, 0]
    return parts[0], parts[1], parts[2], parts[3]


def is_newer(candidate: object, running: object) -> bool:
    """True when `candidate` is a version above `running` -- «1.10» above «1.9»."""
    new, old = version_key(candidate), version_key(running)
    return new is not None and (old is None or new > old)


def release_version(text: str) -> str | None:
    """The version a release file names on its own `AGENT_VERSION = "…"` line."""
    match = VERSION_LINE_RE.search(text)
    if match is None or version_key(match.group(1)) is None:
        return None
    return match.group(1)


def release_installer(text: str) -> int | None:
    """The installer generation a release file asks for, or None when it names none."""
    match = INSTALLER_LINE_RE.search(text)
    return int(match.group(1)) if match else None


def _fsync_dir(path: Path) -> None:
    """Make a rename durable. POSIX only; Windows cannot open a folder this way."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_atomic(path: Path, data: bytes) -> None:
    """Write through a temp file, fsync and rename: a power cut leaves old or new, never half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
        os.fsync(fd)
    finally:
        os.close(fd)
    temp.replace(path)
    _fsync_dir(path.parent)


class StateDir:
    """The agent's state directory and the three root-owned files beside the floor (P-175, D4).

    Layout, the launcher's as much as this file's:
    `versions/<v>/agent.py` + `agent.py.sig`, `current` (the version to run,
    and on its second line the attempt that promoted it -- the launcher's
    fall-back after promotion reports that attempt),
    `trial` (a version on trial, and on its second line the attempt id),
    `trial.starts` (the launcher's count), `trial.alive` (touched by the
    version on trial), `failed` (one version per line, never retried here),
    `incoming/` (a download being checked), `last_fallback` (what the launcher
    fell back from: version, reason, attempt -- sent once and removed),
    `current.quick` (the launcher's count of quick exits of `current`),
    `unheard` (an attempt whose `staged` got no answer: version and attempt,
    refused as `busy` on the next round and removed).

    Every read tolerates a missing or mangled file: the directory belongs to
    the agent's user, so nothing in it is believed beyond its shape.
    """

    def __init__(self, root: Path = STATE_DIR, lib: Path = LIB_DIR) -> None:
        self.root = root
        self.versions = root / "versions"
        self.current = root / "current"
        self.trial = root / "trial"
        self.trial_starts = root / "trial.starts"
        self.trial_alive = root / "trial.alive"
        self.failed_path = root / "failed"
        self.incoming = root / "incoming"
        self.last_fallback = root / "last_fallback"
        self.unheard_path = root / "unheard"
        self.signers = lib / "release_signers"
        self.generation_path = lib / "installer_generation"

    def _lines(self, path: Path, limit: int = 64) -> list[str]:
        try:
            with path.open(encoding="utf-8", errors="replace") as handle:
                return [line.strip() for _, line in zip(range(limit), handle, strict=False)]
        except OSError:
            return []

    def generation(self) -> int:
        """The installer generation `bootstrap.sh` wrote; 0 on a PC installed before it."""
        lines = self._lines(self.generation_path, 1)
        try:
            value = int(lines[0]) if lines else 0
        except ValueError:
            return 0
        return value if 0 <= value <= 9999 else 0

    def failed(self) -> list[str]:
        """The versions that did not start on this PC, at most `MAX_FAILED`, well-formed only."""
        kept: list[str] = []
        for line in self._lines(self.failed_path, 256):
            if version_key(line) is not None and line not in kept:
                kept.append(line)
        return kept[-MAX_FAILED:]

    def free_bytes(self) -> int:
        try:
            return shutil.disk_usage(self.root).free
        except OSError:
            return 0

    def facts(self) -> dict[str, Any]:
        """`station.self_update` of «The wire»."""
        return {
            "generation": self.generation(),
            "failed": self.failed(),
            "free_kb": self.free_bytes() // 1024,
        }

    def current_version(self) -> str | None:
        lines = self._lines(self.current, 1)
        return lines[0] if lines and version_key(lines[0]) is not None else None

    def trial_of(self) -> tuple[str, int] | None:
        """(version, attempt) of the version on trial, or None."""
        lines = self._lines(self.trial, 2)
        if not lines or version_key(lines[0]) is None:
            return None
        attempt = lines[1] if len(lines) > 1 else ""
        return lines[0], int(attempt) if attempt.isdigit() and len(attempt) < 12 else 0

    def touch_alive(self) -> None:
        """The launcher's proof of life: a new stamp on `trial.alive`."""
        try:
            with self.trial_alive.open("w", encoding="utf-8") as handle:
                handle.write(f"{time.monotonic():.3f}\n")
        except OSError as exc:
            logger.warning("[АГЕНТ] Не вдалося позначити пробний запуск: %s", exc)

    def write_incoming(self, agent_bytes: bytes, signature: bytes) -> tuple[Path, Path]:
        """The download, on disk for `ssh-keygen` and the self-test; replaces any earlier one."""
        self.incoming.mkdir(parents=True, exist_ok=True)
        agent_path = self.incoming / "agent.py"
        sig_path = self.incoming / "agent.py.sig"
        write_atomic(agent_path, agent_bytes)
        write_atomic(sig_path, signature)
        return agent_path, sig_path

    def clear_incoming(self) -> None:
        for name in ("agent.py", "agent.py.sig", ".agent.py.tmp", ".agent.py.sig.tmp"):
            try:
                (self.incoming / name).unlink()
            except OSError:
                continue

    def stage(self, version: str, agent_bytes: bytes, signature: bytes) -> Path:
        """A6: `versions/<v>/`, each file through temp, fsync and rename."""
        if self.free_bytes() < len(agent_bytes) + len(signature) + MIN_FREE_BYTES:
            raise OSError("no room in the state directory")
        folder = self.versions / version
        folder.mkdir(parents=True, exist_ok=True)
        write_atomic(folder / "agent.py.sig", signature)
        write_atomic(folder / "agent.py", agent_bytes)
        return folder

    def unstage(self, version: str) -> None:
        folder = self.versions / version
        for name in ("agent.py", "agent.py.sig"):
            try:
                (folder / name).unlink()
            except OSError:
                continue
        with contextlib.suppress(OSError):
            folder.rmdir()

    def begin_trial(self, version: str, attempt: int) -> None:
        """The last write before the exit: the launcher reads it on the next start."""
        for path in (self.trial_starts, self.trial_alive):
            try:
                path.unlink()
            except OSError:
                continue
        write_atomic(self.trial, f"{version}\n{attempt}\n".encode())

    def clear_trial(self) -> None:
        for path in (self.trial, self.trial_starts, self.trial_alive):
            try:
                path.unlink()
            except OSError:
                continue

    def promote(self, version: str, attempt: int = 0) -> None:
        """`current = version` and its attempt, the trial gone, the last two good versions kept."""
        previous = self.current_version()
        write_atomic(self.current, f"{version}\n{attempt}\n".encode())
        self.clear_trial()
        keep = {version, previous}
        try:
            folders = list(self.versions.iterdir())
        except OSError:
            return
        for folder in folders:
            if folder.name not in keep and folder.is_dir():
                self.unstage(folder.name)

    def fallback(self) -> tuple[str, str, int] | None:
        """(version, reason, attempt) the launcher left after a fall-back; a mangled note is dropped."""
        if not self.last_fallback.exists():
            return None
        lines = self._lines(self.last_fallback, 3) or [""]
        version = lines[0]
        reason = lines[1] if len(lines) > 1 else ""
        attempt = lines[2] if len(lines) > 2 else ""
        if (
            version_key(version) is None
            or reason not in FALLBACK_REASONS
            or not attempt.isdigit()
            or len(attempt) >= 12
        ):
            self.drop_fallback()
            return None
        return version, reason, int(attempt)

    def drop_fallback(self) -> None:
        with contextlib.suppress(OSError):
            self.last_fallback.unlink()

    def remember_unheard(self, version: str, attempt: int) -> None:
        """A `staged` nobody answered: the server may have written it, so it hears `busy` later."""
        try:
            write_atomic(self.unheard_path, f"{version}\n{attempt}\n".encode())
        except OSError as exc:
            logger.warning("[АГЕНТ] Не вдалося запам'ятати спробу оновлення: %s", exc)

    def unheard(self) -> tuple[str, int] | None:
        """(version, attempt) of the unanswered `staged`; a mangled note is dropped."""
        if not self.unheard_path.exists():
            return None
        lines = self._lines(self.unheard_path, 2) or [""]
        version = lines[0]
        attempt = lines[1] if len(lines) > 1 else ""
        if version_key(version) is None or not attempt.isdigit() or len(attempt) >= 12:
            self.drop_unheard()
            return None
        return version, int(attempt)

    def drop_unheard(self) -> None:
        with contextlib.suppress(OSError):
            self.unheard_path.unlink()


class Offer(NamedTuple):
    """The poll answer's `update`: what the server would have this PC run next."""

    attempt: int
    version: str
    sha256: str
    size: int


def parse_offer(raw: object) -> Offer | None:
    """The offer, or None for an answer without one or with a malformed one."""
    if not isinstance(raw, dict):
        return None
    attempt, version, digest, size = (
        raw.get("attempt"),
        raw.get("version"),
        raw.get("sha256"),
        raw.get("size"),
    )
    if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt <= 0:
        return None
    if not isinstance(version, str) or version_key(version) is None:
        return None
    if not isinstance(digest, str) or not SHA256_RE.match(digest.lower()):
        return None
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= MAX_RELEASE_BYTES:
        return None
    return Offer(attempt, version, digest.lower(), size)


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

    def get(
        self, path: str, key: str, limit: int, timeout: float = DOWNLOAD_TIMEOUT_SECONDS
    ) -> tuple[int, bytes]:
        """Raw bytes, at most `limit` + 1 of them read: one byte over is how «too big» is seen."""
        conn = http.client.HTTPSConnection(
            self.host, self.port, timeout=timeout, context=self.context
        )
        try:
            conn.request("GET", path, headers={"Authorization": f"Bearer {key}"})
            response = conn.getresponse()
            return response.status, response.read(limit + 1)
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
        state: StateDir | None = None,
        config_path: Path = CONFIG_PATH,
    ) -> None:
        self.transport = transport
        self.device = device
        self.key = key
        self.inventory = inventory or Inventory()
        self.state = state or StateDir()
        self.config_path = config_path
        # D7's idle clock, monotonic: None until the first job, so a fresh
        # start counts as idle -- and a restart is no reason to wait ten minutes.
        self.last_job_at: float | None = None
        # (version, attempt) while this process is a version on trial and not
        # yet promoted; set by `run`.
        self.on_trial: tuple[str, int] | None = None

    def poll_body(self) -> dict[str, Any]:
        return {
            "printer": self.device.describe(),
            "agent_version": AGENT_VERSION,
            "station": self.station_facts(),
            "devices": self.inventory.devices(),
        }

    def poll_once(self) -> int:
        """One held request, and then perhaps an update. Answers how many labels came back.

        An offer is acted on only at the end of a round that brought no job and
        no command (D7); one that arrives beside work is refused as `busy`.
        """
        jobs, commands, data = self.poll_round()
        offer = parse_offer(data.get("update"))
        # A version on trial updates nothing until it is promoted; the server
        # has its attempt open and offers no other.
        if offer is not None and self.on_trial is None:
            if jobs or commands:
                self.ack_update(offer.attempt, offer.version, UPDATE_REFUSED, REASON_BUSY)
            else:
                self.consider_update(offer)
        return jobs

    def poll_round(self) -> tuple[int, int, dict[str, Any]]:
        """One held request: (labels, commands, the answer's data).

        The labels are printed before any command is run: a reboot asked for
        in the same answer as a label waits for the paper.
        """
        status, body = self._post(POLL_PATH, self.poll_body(), timeout=POLL_TIMEOUT_SECONDS)
        if status == 401:
            raise RevokedError(_detail(body))
        if status != 200:
            raise ServerRefusedError(status, _detail(body))
        data = body.get("data", {})
        if not isinstance(data, dict):
            data = {}
        jobs = data.get("jobs") or []
        for job in jobs:
            self.handle(job)
        # Before the commands: a reboot asked for in the same answer would
        # otherwise take the neighbour's wake down with this PC.
        self.wake(data.get("wake"))
        commands = data.get("commands") or []
        for command in commands:
            self.command(command)
        return len(jobs), len(commands), data

    # ---- Self-update («ПГ-6a», P-175)

    def idle(self) -> bool:
        """No label for `IDLE_SECONDS` on this agent's own monotonic clock."""
        return self.last_job_at is None or self._now() - self.last_job_at >= IDLE_SECONDS

    def consider_update(self, offer: Offer) -> None:
        """Act on an offer: stage it and end the loop, or ack why not."""
        try:
            if not self.idle():
                raise UpdateRefusedError(REASON_BUSY, "друкували менше 10 хвилин тому")
            staged = self.stage_update(offer)
        except UpdateRefusedError as exc:
            logger.warning("[АГЕНТ] Оновлення до %s відхилено: %s", offer.version, exc)
            self.ack_update(offer.attempt, offer.version, UPDATE_REFUSED, exc.reason)
            return
        finally:
            self.state.clear_incoming()
        if not staged:
            return
        logger.info("[АГЕНТ] Версію %s підготовлено, перезапуск на пробу", offer.version)
        raise UpdateStagedError(offer.version)

    def stage_update(self, offer: Offer) -> bool:
        """D7's A1-A7 in order; the first «no» raises with its reason and nothing is changed.

        True when the version is on trial and the server heard `staged`.
        """
        state = self.state
        # A1
        if not is_newer(offer.version, AGENT_VERSION):
            raise UpdateRefusedError(REASON_VERSION, f"не новіша за {AGENT_VERSION}")
        if offer.version in state.failed():
            raise UpdateRefusedError(REASON_VERSION, "ця версія вже не запустилась на цьому ПК")
        # A2
        agent_bytes = self.download(RELEASE_PATH, MAX_RELEASE_BYTES)
        if (
            len(agent_bytes) != offer.size
            or hashlib.sha256(agent_bytes).hexdigest() != offer.sha256
        ):
            raise UpdateRefusedError(REASON_SHA256, "файл не той, що запропоновано")
        signature = self.download(RELEASE_SIG_PATH, MAX_SIGNATURE_BYTES)
        # A3
        try:
            agent_path, sig_path = state.write_incoming(agent_bytes, signature)
        except OSError as exc:
            raise UpdateRefusedError(REASON_DISK, str(exc)) from exc
        self.verify_release(agent_bytes, sig_path)
        # A4
        try:
            text = agent_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UpdateRefusedError(REASON_VERSION, "файл не UTF-8") from exc
        if release_version(text) != offer.version:
            raise UpdateRefusedError(REASON_VERSION, "файл називає іншу версію")
        needs = release_installer(text)
        if needs is None or needs > state.generation():
            raise UpdateRefusedError(
                REASON_INSTALLER, f"потрібне встановлення {needs}, на ПК {state.generation()}"
            )
        # A5
        try:
            compile(agent_bytes, str(agent_path), "exec", dont_inherit=True)
        except (SyntaxError, ValueError) as exc:
            raise UpdateRefusedError(REASON_COMPILE, str(exc)) from exc
        if self._selftest(agent_path) != 0:
            raise UpdateRefusedError(REASON_SELFTEST, "самоперевірка не пройшла")
        # A6
        try:
            state.stage(offer.version, agent_bytes, signature)
        except OSError as exc:
            state.unstage(offer.version)
            raise UpdateRefusedError(REASON_DISK, str(exc)) from exc
        # A7: one more round. A label that arrives in it is printed here, and
        # the update waits for the next idle stretch. The server re-checks its
        # guards on this poll and repeats the offer only while they all hold:
        # an answer without the same attempt means somebody sat down or
        # scanned since, and that is `busy` too.
        try:
            jobs, commands, data = self.poll_round()
        except BaseException:
            state.unstage(offer.version)
            raise
        if jobs or commands:
            state.unstage(offer.version)
            raise UpdateRefusedError(REASON_BUSY, "прийшла робота")
        if parse_offer(data.get("update")) != offer:
            state.unstage(offer.version)
            raise UpdateRefusedError(REASON_BUSY, "сервер більше не пропонує цю спробу")
        try:
            state.begin_trial(offer.version, offer.attempt)
        except OSError as exc:
            state.unstage(offer.version)
            raise UpdateRefusedError(REASON_DISK, str(exc)) from exc
        code = self.send_update(offer.attempt, offer.version, UPDATE_STAGED)
        if code == 200:
            return True
        # No 200: undo the trial rather than restart into a version the server
        # does not know is coming.
        state.clear_trial()
        state.unstage(offer.version)
        if code == 409:
            # The server re-ran its guards on «staged» and one said no.
            raise UpdateRefusedError(REASON_BUSY, "сервер відмовив у перезапуску")
        if code is None or code >= 500:
            # The server may have written `staged` and lost only the answer;
            # left alone it would close the row as `failed (hang)` in fifteen
            # minutes and halt the version for every PC. It hears `busy`.
            state.remember_unheard(offer.version, offer.attempt)
        return False

    def download(self, path: str, limit: int) -> bytes:
        """A2's transport half: 200, not empty, not over the limit -- or `download`."""
        try:
            status, data = self._get(path, limit)
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            raise UpdateRefusedError(REASON_DOWNLOAD, str(exc)) from exc
        if status != 200 or not data or len(data) > limit:
            raise UpdateRefusedError(REASON_DOWNLOAD, f"HTTP {status}, {len(data)} байт")
        return data

    def verify_release(self, agent_bytes: bytes, sig_path: Path) -> None:
        """A3: `ssh-keygen -Y verify` against the root-owned signers file."""
        code = self._verify(agent_bytes, sig_path)
        if code == 127:
            # No ssh-keygen is an install a hand must finish (`bootstrap.sh`
            # stops without it); it concerns this PC alone and halts nobody.
            raise UpdateRefusedError(REASON_INSTALLER, "немає ssh-keygen")
        if code != 0:
            raise UpdateRefusedError(REASON_SIGNATURE, "підпис не збігся")

    def _verify(self, agent_bytes: bytes, sig_path: Path) -> int:
        """The exit code of the verify; 127 when the tool is missing. A seam for the tests."""
        try:
            done = subprocess.run(  # noqa: S603 -- argv built in this file, no shell
                [
                    SSH_KEYGEN,
                    "-Y",
                    "verify",
                    "-f",
                    str(self.state.signers),
                    "-I",
                    RELEASE_IDENTITY,
                    "-n",
                    RELEASE_NAMESPACE,
                    "-s",
                    str(sig_path),
                ],
                input=agent_bytes,
                capture_output=True,
                timeout=VERIFY_TIMEOUT_SECONDS,
                check=False,
            )
        except FileNotFoundError:
            return 127
        except (OSError, subprocess.SubprocessError):
            return 1
        return done.returncode

    def _selftest(self, agent_path: Path) -> int:
        """`python3 -I <file> selftest`, 15 s at most. A seam for the tests."""
        try:
            done = subprocess.run(  # noqa: S603 -- argv built in this file, no shell
                [
                    sys.executable,
                    "-I",
                    str(agent_path),
                    "--config",
                    str(self.config_path),
                    "selftest",
                ],
                capture_output=True,
                timeout=SELFTEST_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return 1
        return done.returncode

    def ack_update(self, attempt: int, version: str, status: str, reason: str = "") -> bool:
        """POST the attempt's state. True when the server answered 200."""
        return self.send_update(attempt, version, status, reason) == 200

    def send_update(self, attempt: int, version: str, status: str, reason: str = "") -> int | None:
        """POST the attempt's state: the HTTP status, or None when no answer came back."""
        payload = {"attempt": attempt, "version": version, "status": status, "reason": reason}
        try:
            code, body = self._post(UPDATE_ACK_PATH, payload)
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            logger.warning("[АГЕНТ] Стан оновлення не дійшов до сервера: %s", exc)
            return None
        if code != 200:
            logger.warning("[АГЕНТ] Сервер не прийняв стан оновлення: %s", _detail(body) or code)
        return code

    def confirm_trial(self) -> None:
        """A version on trial: ack `running`, and on 200 promote itself (D5)."""
        if self.on_trial is None:
            return
        version, attempt = self.on_trial
        if self.ack_update(attempt, version, UPDATE_RUNNING):
            try:
                self.state.promote(version, attempt)
            except OSError as exc:
                logger.error("[АГЕНТ] Версію %s не закріплено: %s", version, exc)
                return
            self.on_trial = None
            logger.info("[АГЕНТ] Версію %s закріплено", version)

    def report_fallback(self) -> None:
        """Send `rolled_back` once for the launcher's note, then drop the note.

        Kept only when the request did not reach the server; any answer from it
        ends the note, because sending it again would change nothing.
        """
        note = self.state.fallback()
        if note is None:
            return
        version, reason, attempt = note
        payload = {
            "attempt": attempt,
            "version": version,
            "status": UPDATE_ROLLED_BACK,
            "reason": reason,
        }
        try:
            self._post(UPDATE_ACK_PATH, payload)
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            logger.warning("[АГЕНТ] Звіт про відкат не дійшов: %s", exc)
            return
        logger.warning(
            "[АГЕНТ] Версія %s не запустилась (%s), працює %s", version, reason, AGENT_VERSION
        )
        self.state.drop_fallback()

    def report_unheard(self) -> None:
        """Refuse as `busy` the attempt whose `staged` got no answer, once it reaches the server.

        The version never ran: the trial was undone on the spot. Any answer
        from the server ends the note; only a request that did not arrive keeps it.
        """
        note = self.state.unheard()
        if note is None:
            return
        version, attempt = note
        if self.send_update(attempt, version, UPDATE_REFUSED, REASON_BUSY) is None:
            return
        self.state.drop_unheard()

    def mark_alive(self) -> None:
        if self.on_trial is not None:
            self.state.touch_alive()

    def _post(
        self, path: str, payload: dict[str, Any], timeout: float = ACK_TIMEOUT_SECONDS
    ) -> tuple[int, dict[str, Any]]:
        """Every POST of the loop; on trial `trial.alive` is touched first (finding 2)."""
        self.mark_alive()
        return self.transport.post(path, payload, self.key, timeout=timeout)

    def _get(self, path: str, limit: int) -> tuple[int, bytes]:
        self.mark_alive()
        return self.transport.get(path, self.key, limit)

    def _now(self) -> float:
        return time.monotonic()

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
            # «ПГ-6a»: what the server needs to know before it offers an update.
            "self_update": self.state.facts(),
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
        self.last_job_at = self._now()
        self.mark_alive()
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
            self._post(ACK_PATH.format(job_id=job_id), payload)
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
            self._post(COMMAND_ACK_PATH.format(command_id=command_id), payload)
        except OSError as exc:
            logger.warning("[АГЕНТ] Підтвердження команди не дійшло: %s", exc)

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        """The one place this agent starts a program: a fixed argv, no shell."""
        self.mark_alive()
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
        trial = self.state.trial_of()
        self.on_trial = trial if trial is not None and trial[0] == AGENT_VERSION else None
        backoff = BACKOFF_START_SECONDS
        done = 0
        while rounds is None or done < rounds:
            done += 1
            # Every turn, a network error's included: the launcher reads a
            # stale `trial.alive` as a hang (D5).
            self.mark_alive()
            try:
                self.report_fallback()
                self.report_unheard()
                self.confirm_trial()
                self.poll_once()
                backoff = BACKOFF_START_SECONDS
            except UpdateStagedError:
                return
            except RevokedError as exc:
                logger.error("[АГЕНТ] %s", exc or "ключ не діє")
                self._sleep(REVOKED_SLEEP_SECONDS)
            except (ServerRefusedError, OSError, ssl.SSLError, http.client.HTTPException) as exc:
                logger.warning("[АГЕНТ] Сервер недоступний: %s", exc)
                self._sleep(backoff + self._jitter())
                backoff = min(backoff * 2, BACKOFF_CEILING_SECONDS)

    def _sleep(self, seconds: float) -> None:
        # On trial every wait -- a backoff as much as a revoked key's ten
        # minutes -- is sliced and each slice starts with a touch, so the
        # launcher sees the version alive and reads the wait as the network.
        while self.on_trial is not None and seconds > 0:
            self.mark_alive()
            piece = min(seconds, TRIAL_SLEEP_SLICE_SECONDS)
            self._pause_for(piece)
            seconds -= piece
        if seconds > 0:
            self._pause_for(seconds)

    def _pause_for(self, seconds: float) -> None:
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


def selftest(config_path: Path) -> int:
    """A5's check of a release, run by the version before it: 0 when this file can start here.

    The config is read, the printer node resolved without a write, a poll body
    built and serialised. No network, no paper, no key read, nothing written.
    """
    try:
        config = load_config(config_path)
        device = Device(config.device, config.serial)
        device.resolve()
        station = Station(Transport(config.server), device, "", config_path=config_path)
        json.dumps(station.poll_body())
    except Exception as exc:  # any failure at all is a failed self-test
        logger.error("[АГЕНТ] Самоперевірку не пройдено: %s", exc)
        return 1
    logger.info("[АГЕНТ] Самоперевірка %s пройдена", AGENT_VERSION)
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stdout)
    parser = argparse.ArgumentParser(
        prog="prometheya-agent", description="Prometheya station print agent"
    )
    parser.add_argument("--config", default=str(CONFIG_PATH))
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="poll the server and print what it hands over")
    sub.add_parser("selftest", help="read the config and build a poll, offline; exit 0 or 1")
    enroll_parser = sub.add_parser("enroll", help="trade a one-time code for this station's key")
    enroll_parser.add_argument("code", nargs="?", default=os.environ.get("AGENT_ENROLL_CODE", ""))
    args = parser.parse_args(argv)
    if args.command == "selftest":
        return selftest(Path(args.config))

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
