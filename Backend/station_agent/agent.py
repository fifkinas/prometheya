"""The print agent: one station PC, one printer, one outbound connection.

Batch «М», item «М-2». Standard library only, on purpose — a shop-floor mini-PC
gets Debian's own `python3` and nothing else to keep patched: no venv, no pip,
no wheel that ages into a vulnerability nobody on the floor will notice.

**It dials out and is never dialled into.** The station holds no open port; the
server holds the poll request until a label exists for this printer. That is the
opposite of `PRINT_AGENT_URL` (`services/export_job.py`), where the server posts
the evening workbook INTO an office box over plain http with no credential — the
pattern this one exists not to repeat.

Three things reach the wire and nothing else: a presence report, a request for
work, and whether paper came out. The agent cannot mint a unit, scan anything,
read a person, or reach a printer other than its own.

**The key** is written once by `enroll` and read on every poll. It is a bearer
token for exactly one printer; the server stores only its sha256. It never
appears in a log line here — not at INFO, not at DEBUG, not inside an error.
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
import select
import socket
import ssl
import sys
import time
import tomllib
from pathlib import Path
from typing import Any, NamedTuple

logger = logging.getLogger("prometheya-agent")

AGENT_VERSION = "1.0"

CONFIG_PATH = Path("/etc/prometheya-agent/agent.toml")
KEY_PATH = Path("/etc/prometheya-agent/agent.key")

ENROLL_PATH = "/api/v1/agent/enroll"
POLL_PATH = "/api/v1/agent/poll"
ACK_PATH = "/api/v1/agent/jobs/{job_id}/ack"

# Where a USB printer announces itself on Debian. The same two roots the server
# reads for its own three machines (`printer_service.get_printer_port_by_serial`),
# repeated rather than imported: this file is copied to the station alone.
USB_SYS_ROOT = Path("/sys/class/usbmisc")
USB_DEV_ROOT = Path("/dev/usb")

MOCK_DEVICE = "MOCK"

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
        for i in range(10):
            sys_path = USB_SYS_ROOT / f"lp{i}" / "device" / ".." / "serial"
            node = USB_DEV_ROOT / f"lp{i}"
            if not (sys_path.exists() and node.exists()):
                continue
            try:
                if sys_path.read_text().strip() == self.serial:
                    return str(node)
            except OSError:
                # An lp slot that cannot be read is an ordinary half-detached
                # device; the next one is the answer more often than not.
                continue
        return self.path

    def describe(self) -> dict[str, Any]:
        """The presence report every poll carries. Three facts, no opinions."""
        path = self.resolve()
        present = path == MOCK_DEVICE or (bool(path) and Path(path).is_char_device())
        return {"present": present, "device": path, "serial": self.serial}

    def write(self, data: bytes) -> None:
        """Push one label at the head, opening and closing around it.

        Opened per job rather than held open: a printer switched off and on
        again, or a cable re-seated, invalidates the descriptor, and a
        long-lived one would keep a dead node for the rest of the shift.
        """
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

    def __init__(self, transport: Transport, device: Device, key: str) -> None:
        self.transport = transport
        self.device = device
        self.key = key

    def poll_once(self) -> int:
        """One held request. Answers how many labels came back on it."""
        status, body = self.transport.post(
            POLL_PATH,
            {"printer": self.device.describe(), "agent_version": AGENT_VERSION},
            self.key,
            timeout=POLL_TIMEOUT_SECONDS,
        )
        if status == 401:
            raise RevokedError(_detail(body))
        if status != 200:
            raise ServerRefusedError(status, _detail(body))
        jobs = body.get("data", {}).get("jobs", [])
        for job in jobs:
            self.handle(job)
        return len(jobs)

    def handle(self, job: dict[str, Any]) -> None:
        """Print one label and ack it.

        Every path acks, including the refusals: silence is the one answer
        neither the server nor the person at the table can act on -- it costs
        the whole run its fifteen-second timeout and says nothing about why.
        """
        job_id = str(job.get("id") or "")
        title = str(job.get("title") or "")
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
            self.device.write(data)
        except StalledWriteError:
            self.ack(job_id, "failed", STALLED_ERROR)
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

    def run(self, rounds: int | None = None) -> None:
        """Poll until the process is stopped. `rounds` bounds it for the tests.

        Never re-enrols by itself. A 401 means a person revoked this printer in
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
