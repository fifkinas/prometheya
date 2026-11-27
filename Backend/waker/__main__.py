"""`waker` -- the backend's hand in the host's network («ПГ-3a», P-168 D6.4, 27.11.2026).

A table PC that is off is woken by a magic packet, and a packet from a
container on the compose bridge never reaches the hall: a directed broadcast is
not forwarded. So this one small process runs in the host's network namespace
(`network_mode: host`) and does exactly one thing for the backend -- sends the
packet -- and nothing else.

**The door is a Unix stream socket on a shared volume**, `/run/waker/wake.sock`
(a filesystem socket crosses network namespaces; an abstract one does not). No
port, no secret: whoever can open the file is the backend, because only the
backend and this service mount the volume. One JSON line in, one out, at most
256 bytes, two seconds per connection:

    {"v":1,"op":"ping"}                           -> {"ok":true,"nets":["192.168.0.0/24"]}
    {"v":1,"op":"wake","mac":"02:00:00:00:00:01"} -> {"ok":true,"sent":3,"nets":[...]}
                                                  or {"ok":false,"error":"..."}

A wake is three copies of the 102-byte packet, 100 ms apart, to UDP 9 of the
directed broadcast of every IPv4 network the host itself is on, read from the
kernel at each request (`SIOCGIFFLAGS`, `SIOCGIFBRDADDR`, `SIOCGIFNETMASK`) --
no interface name and no address in any file, so the server moving from Wi-Fi
to a cable changes nothing. Skipped: loopback, point-to-point, an interface
without the broadcast flag or down, and by name Docker's own (`docker0`,
`br-*`, `veth*`) and tunnels (`wg*`, `tun*`, `tap*`).

**Refused:** a multicast, broadcast or all-zero MAC; the same MAC again inside
five seconds; more than twenty bursts a second in all; an unknown `op`; `v`
other than 1; a line over 256 bytes; anything that is not a JSON object.

It opens no socket but its own and the datagram it sends, reads no file, runs
no program, and logs one line per request without the caller's text. The
socket path, the clock, the interface table and the send function are
arguments, so every test runs with no network at all.

    python -m waker          serve (the compose service)
    python -m waker ping     ask the socket once; exit 0 when it answers ok
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import socket
import struct
import sys
import time
from collections import deque
from collections.abc import Callable, Iterable
from typing import Any, NamedTuple

logger = logging.getLogger("waker")

SOCKET_PATH = "/run/waker/wake.sock"
SOCKET_MODE = 0o660
MAX_LINE_BYTES = 256
DEADLINE_SECONDS = 2.0
PROTOCOL_VERSION = 1

WAKE_PORT = 9
COPIES = 3
GAP_SECONDS = 0.1
SAME_MAC_SECONDS = 5.0
MAX_BURSTS_PER_SECOND = 20
# More networks than a plant server is on; the answer must stay one short line.
MAX_NETWORKS = 8

SKIPPED_NAMES = ("docker0",)
SKIPPED_PREFIXES = ("br-", "veth", "wg", "tun", "tap")

IFF_UP = 0x1
IFF_BROADCAST = 0x2
IFF_LOOPBACK = 0x8
IFF_POINTOPOINT = 0x10
SIOCGIFFLAGS = 0x8913
SIOCGIFBRDADDR = 0x8919
SIOCGIFNETMASK = 0x891B

MAC_RE = re.compile(r"^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$")

# The refusals, in the backend's words (`services/pc_wake.py` reads `error`).
ERROR_LINE_TOO_LONG = "line too long"
ERROR_BAD_JSON = "bad json"
ERROR_VERSION = "unsupported version"
ERROR_UNKNOWN_OP = "unknown op"
ERROR_BAD_MAC = "bad mac"
ERROR_SAME_MAC = "same mac too soon"
ERROR_TOO_MANY = "too many wakes"
ERROR_NO_NETWORK = "no broadcast network"
ERROR_TIMEOUT = "timeout"


class Interface(NamedTuple):
    """One row of the host's interface table, as the kernel answers it."""

    name: str
    flags: int
    broadcast: str | None
    netmask: str | None


def parse_mac(value: object) -> str | None:
    """A card's MAC, lower case with colons; None for anything a card cannot be.

    The same rule as `station_agent/agent.wake_mac`: malformed, multicast or
    broadcast (the low bit of the first octet), and all zeros are refused.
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
    """6 x 0xFF and the MAC 16 times -- byte for byte the agent's own builder."""
    return b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16


def _ioctl_address(fd: int, request: int, name: str) -> str | None:
    import fcntl

    packed = struct.pack("256s", name.encode("ascii", "replace")[:15])
    try:
        answer = fcntl.ioctl(fd, request, packed)
    except OSError:
        return None
    return socket.inet_ntoa(answer[20:24])


def read_interfaces() -> list[Interface]:
    """The host's interfaces with their flags, broadcast address and mask, by ioctl."""
    import fcntl

    table: list[Interface] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        fd = probe.fileno()
        for _index, name in socket.if_nameindex():
            packed = struct.pack("256s", name.encode("ascii", "replace")[:15])
            try:
                flags = struct.unpack("H", fcntl.ioctl(fd, SIOCGIFFLAGS, packed)[16:18])[0]
            except OSError:
                continue
            table.append(
                Interface(
                    name=name,
                    flags=flags,
                    broadcast=_ioctl_address(fd, SIOCGIFBRDADDR, name),
                    netmask=_ioctl_address(fd, SIOCGIFNETMASK, name),
                )
            )
    return table


def skipped(interface: Interface) -> bool:
    """Whether a packet to this interface's broadcast could reach a table PC."""
    if interface.name in SKIPPED_NAMES or interface.name.startswith(SKIPPED_PREFIXES):
        return True
    flags = interface.flags
    if flags & (IFF_LOOPBACK | IFF_POINTOPOINT):
        return True
    return not (flags & IFF_BROADCAST and flags & IFF_UP)


def broadcast_networks(table: Iterable[Interface]) -> list[tuple[str, str]]:
    """(«192.168.0.0/24», «192.168.0.255») for every network a packet can go to."""
    found: dict[str, str] = {}
    for interface in table:
        if skipped(interface) or not interface.broadcast or not interface.netmask:
            continue
        try:
            mask = int.from_bytes(socket.inet_aton(interface.netmask), "big")
            broadcast = int.from_bytes(socket.inet_aton(interface.broadcast), "big")
        except OSError:
            continue
        prefix = bin(mask).count("1")
        if prefix == 0 or prefix == 32:
            continue
        network = socket.inet_ntoa((broadcast & mask).to_bytes(4, "big"))
        found.setdefault(f"{network}/{prefix}", interface.broadcast)
    return sorted(found.items())[:MAX_NETWORKS]


def send_datagram(packet: bytes, broadcast: str) -> None:
    """One copy of the packet to the discard port of one network's broadcast."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sender.sendto(packet, (broadcast, WAKE_PORT))


def _refused(error: str) -> dict[str, Any]:
    return {"ok": False, "error": error}


class Waker:
    """The rules of one wake. Everything it touches outside itself is an argument."""

    def __init__(
        self,
        interfaces: Callable[[], Iterable[Interface]] = read_interfaces,
        send: Callable[[bytes, str], None] = send_datagram,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.interfaces = interfaces
        self.send = send
        self.clock = clock
        self.sleep = sleep
        self._last_by_mac: dict[str, float] = {}
        self._bursts: deque[float] = deque()

    def answer(self, line: bytes) -> dict[str, Any]:
        """One request line (without its newline) to one answer."""
        if len(line) > MAX_LINE_BYTES:
            return _refused(ERROR_LINE_TOO_LONG)
        try:
            request = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return _refused(ERROR_BAD_JSON)
        if not isinstance(request, dict):
            return _refused(ERROR_BAD_JSON)
        version = request.get("v")
        if isinstance(version, bool) or version != PROTOCOL_VERSION:
            return _refused(ERROR_VERSION)
        op = request.get("op")
        if op == "ping":
            return {"ok": True, "nets": self.nets()}
        if op == "wake":
            return self.wake(request.get("mac"))
        return _refused(ERROR_UNKNOWN_OP)

    def nets(self) -> list[str]:
        return [network for network, _ in broadcast_networks(self.interfaces())]

    def wake(self, raw: object) -> dict[str, Any]:
        mac = parse_mac(raw)
        if mac is None:
            return _refused(ERROR_BAD_MAC)
        now = self.clock()
        last = self._last_by_mac.get(mac)
        if last is not None and now - last < SAME_MAC_SECONDS:
            return _refused(ERROR_SAME_MAC)
        while self._bursts and now - self._bursts[0] >= 1.0:
            self._bursts.popleft()
        if len(self._bursts) >= MAX_BURSTS_PER_SECOND:
            return _refused(ERROR_TOO_MANY)
        networks = broadcast_networks(self.interfaces())
        if not networks:
            return _refused(ERROR_NO_NETWORK)
        self._last_by_mac = {
            m: t for m, t in self._last_by_mac.items() if now - t < SAME_MAC_SECONDS
        }
        self._last_by_mac[mac] = now
        self._bursts.append(now)
        packet = magic_packet(mac)
        for copy in range(COPIES):
            if copy:
                self.sleep(GAP_SECONDS)
            for _network, broadcast in networks:
                self.send(packet, broadcast)
        return {"ok": True, "sent": COPIES, "nets": [network for network, _ in networks]}


def _encode(answer: dict[str, Any]) -> bytes:
    return json.dumps(answer, separators=(",", ":")).encode("utf-8") + b"\n"


def _read_line(conn: socket.socket, clock: Callable[[], float]) -> bytes | None:
    """The request line within the deadline; the over-long tail is kept to be refused."""
    deadline = clock() + DEADLINE_SECONDS
    data = b""
    while b"\n" not in data and len(data) <= MAX_LINE_BYTES:
        remaining = deadline - clock()
        if remaining <= 0:
            return None
        conn.settimeout(remaining)
        chunk = conn.recv(MAX_LINE_BYTES + 2 - len(data))
        if not chunk:
            break
        data += chunk
    head, newline, _ = data.partition(b"\n")
    return head if newline else data


def handle(conn: socket.socket, waker: Waker) -> dict[str, Any]:
    """Read one line, answer it, close. Answers what was said, for the log."""
    with conn:
        try:
            line = _read_line(conn, waker.clock)
        except OSError:
            line = None
        answer = _refused(ERROR_TIMEOUT) if line is None else waker.answer(line)
        with contextlib.suppress(OSError):
            conn.settimeout(DEADLINE_SECONDS)
            conn.sendall(_encode(answer))
    return answer


def bind(path: str) -> socket.socket:
    """The listening socket: the old file unlinked first, the new one 0660."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous = os.umask(0o117)
    try:
        server.bind(path)
    finally:
        os.umask(previous)
    os.chmod(path, SOCKET_MODE)
    server.listen(8)
    return server


def _log(answer: dict[str, Any]) -> None:
    if answer.get("ok"):
        if "sent" in answer:
            logger.info("wake sent to %d network(s)", len(answer.get("nets") or []))
        else:
            logger.info("ping answered, %d network(s)", len(answer.get("nets") or []))
    else:
        logger.info("refused: %s", answer.get("error"))


def serve(path: str = SOCKET_PATH, waker: Waker | None = None, rounds: int | None = None) -> None:
    """Answer one connection after another. `rounds` bounds it for the tests."""
    waker = waker or Waker()
    server = bind(path)
    logger.info("listening on %s", path)
    done = 0
    try:
        while rounds is None or done < rounds:
            conn, _ = server.accept()
            done += 1
            _log(handle(conn, waker))
    finally:
        server.close()


def ask(request: dict[str, Any], path: str = SOCKET_PATH) -> dict[str, Any]:
    """One request to the socket, the blocking way (the healthcheck's)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(DEADLINE_SECONDS)
        client.connect(path)
        client.sendall(_encode(request))
        data = b""
        while b"\n" not in data and len(data) <= MAX_LINE_BYTES:
            chunk = client.recv(MAX_LINE_BYTES + 2 - len(data))
            if not chunk:
                break
            data += chunk
    answer = json.loads(data.partition(b"\n")[0].decode("utf-8"))
    return answer if isinstance(answer, dict) else {}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stdout)
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["ping"]:
        try:
            answer = ask({"v": PROTOCOL_VERSION, "op": "ping"})
        except (OSError, ValueError) as exc:
            print(f"waker does not answer: {exc}")
            return 1
        print(json.dumps(answer))
        return 0 if answer.get("ok") else 1
    if args:
        print("usage: python -m waker [ping]")
        return 2
    serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
