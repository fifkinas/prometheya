"""N virtual station PCs against a STAGING stack, from one machine on the plant LAN.

Standard library only, on purpose: the load PC is a station (Debian 13,
Python 3.13, no pip, no sudo), so the HTTP/1.1 client with keep-alive and the
RFC 6455 client with masking and ping/pong are written out here.

    stations_load.py unlock --base http://192.168.0.109:8180 \
        --password-file kiosk_password --cookie-file kiosk_cookie
    stations_load.py run --base http://192.168.0.109:8180 --cookie-file kiosk_cookie \
        --stations 200 --duration 900 --phase both --report run.json

What one virtual station does is read from the code, not from a list
(Frontend/src/features/stations): `StationApp` polls its view every 30 s
(`STATION_POLL_MS`, in the background too) and opens `/ws` once unlocked;
`useStationBeat` posts a beat every 60 s (`PC_BEAT_MS`); the socket subscribes
to `station:<code>`, asks for a login code every 90 s (`QR_REFRESH_MS`),
answers the server's `ping` with `pong`, and refetches the view on a
`topic_update`; the assembly bench also polls its orders and the states of the
run on screen every 30 s. The work is a scan per pack (`POST /production/scan`)
at assembly, welding and soldering, a verdict (`POST /production/test-result`)
at testing, and a label run (`POST /production/units`) at assembly whenever
its printed labels run out. Packs flow through shared pools in that order, so
every scan is a scan a real table could have made.

The rhythms are the plant's (one pack per ~4.5 min per welding table,
soldering in bursts of seven, assembly matching welding, one tester per three
soldering tables); `--speed` divides every work interval and never the polls,
beats or socket timers. Nothing here ever targets production: the base URL is
a required argument and the README names the staging port.
"""

# Jitter and the pack choices are simulation, not security: S311 is wrong here.
# ruff: noqa: S311

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import gzip
import hashlib
import json
import os
import random
import re
import secrets
import sys
import time
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

API = "/api/v1"
KINDS = ("assembly", "welding", "soldering", "testing")
KIND_LETTER = {"assembly": "a", "welding": "w", "soldering": "s", "testing": "t"}
DEFAULT_MIX = "assembly=60,welding=60,soldering=60,testing=20"

# The page's own timers (see the module docstring for where each is read).
STATION_POLL_S = 30.0
PC_BEAT_S = 60.0
QR_REFRESH_S = 90.0
WS_RECONNECT_S = 3.0
WS_RECONNECT_JITTER_S = 0.5

# The work rhythm at --speed 1.
WELD_INTERVAL_S = 270.0  # one pack per 4.5 min per welding table
SOLDER_BURST = 7  # packs per soldering burst
SOLDER_GAP_S = (2.0, 6.0)  # between two scans of one burst
TEST_INTERVAL_S = WELD_INTERVAL_S / 3  # 20 testers for 60 soldering tables
RUN_SIZE = 20  # labels per assembly run
JITTER = (0.7, 1.3)

SAMPLE_EVERY_S = 10.0
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def say(line: str = "") -> None:
    """The harness talks on stdout; ruff's print ban (T20) is for the app."""
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


# --------------------------------------------------------------------------
# Measurements
# --------------------------------------------------------------------------


@dataclass
class Sample:
    t: float  # seconds since the run started, when the request finished
    route: str
    status: int  # 0 = no answer (connection refused, reset, timeout)
    ms: float
    nbytes: int
    phase: str


@dataclass
class Stats:
    t0: float
    samples: list[Sample] = field(default_factory=list)
    net_errors: Counter = field(default_factory=Counter)
    ws: Counter = field(default_factory=Counter)
    ws_close_codes: Counter = field(default_factory=Counter)
    ws_messages: Counter = field(default_factory=Counter)
    ws_open: int = 0
    ws_open_max: int = 0
    scans: Counter = field(default_factory=Counter)
    refusals: Counter = field(default_factory=Counter)
    pipeline: Counter = field(default_factory=Counter)
    timeline: list[dict] = field(default_factory=list)

    def now(self) -> float:
        return time.monotonic() - self.t0

    def record(self, route: str, status: int, ms: float, nbytes: int, phase: str) -> None:
        self.samples.append(Sample(round(self.now(), 3), route, status, ms, nbytes, phase))

    def ws_opened(self) -> None:
        self.ws_open += 1
        self.ws_open_max = max(self.ws_open_max, self.ws_open)

    def ws_closed(self) -> None:
        self.ws_open -= 1


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 1)


def route_table(samples: list[Sample]) -> dict[str, dict]:
    by_route: dict[str, list[Sample]] = defaultdict(list)
    for s in samples:
        by_route[s.route].append(s)
    table = {}
    for route, rows in sorted(by_route.items()):
        answered = [r.ms for r in rows if r.status]
        table[route] = {
            "count": len(rows),
            "status": dict(Counter(str(r.status) for r in rows)),
            "p50_ms": percentile(answered, 0.50),
            "p95_ms": percentile(answered, 0.95),
            "p99_ms": percentile(answered, 0.99),
            "max_ms": round(max(answered), 1) if answered else None,
            "bytes": sum(r.nbytes for r in rows),
        }
    return table


# --------------------------------------------------------------------------
# HTTP/1.1 with keep-alive
# --------------------------------------------------------------------------


class NoAnswerError(Exception):
    """The request got no HTTP answer at all; `kind` names how it failed."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes
    wire_bytes: int
    set_cookies: list[str]

    def json(self) -> object:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None


async def read_head(reader: asyncio.StreamReader) -> tuple[int, dict[str, str], list[str], int]:
    raw = await reader.readuntil(b"\r\n\r\n")
    lines = raw.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    headers: dict[str, str] = {}
    cookies: list[str] = []
    for line in lines[1:]:
        if not line:
            continue
        name, _, value = line.partition(":")
        name = name.strip().lower()
        value = value.strip()
        if name == "set-cookie":
            cookies.append(value)
        headers[name] = value
    return status, headers, cookies, len(raw)


async def read_body(
    reader: asyncio.StreamReader, headers: dict[str, str], method: str, status: int
) -> tuple[bytes, int, bool]:
    """(body, bytes on the wire, connection still usable)."""
    if method == "HEAD" or status in (204, 304) or 100 <= status < 200:
        return b"", 0, True
    if headers.get("transfer-encoding", "").lower() == "chunked":
        parts, wire = [], 0
        while True:
            size_line = await reader.readuntil(b"\r\n")
            wire += len(size_line)
            size = int(size_line.split(b";")[0].strip(), 16)
            if size == 0:
                trailer = await reader.readuntil(b"\r\n")
                wire += len(trailer)
                break
            chunk = await reader.readexactly(size + 2)
            wire += len(chunk)
            parts.append(chunk[:-2])
        body = b"".join(parts)
    elif "content-length" in headers:
        body = await reader.readexactly(int(headers["content-length"]))
        wire = len(body)
    else:
        body = await reader.read()
        return body, len(body), False
    keep = headers.get("connection", "").lower() != "close"
    return body, wire, keep


def decode(body: bytes, headers: dict[str, str]) -> bytes:
    encoding = headers.get("content-encoding", "").lower()
    if encoding == "gzip":
        return gzip.decompress(body)
    if encoding == "deflate":
        return zlib.decompress(body)
    return body


class Conn:
    def __init__(self, host: str, port: int):
        self.host, self.port = host, port
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.used = 0

    async def open(self, timeout: float) -> None:
        self.reader, self.writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port, limit=1 << 22), timeout
        )

    def close(self) -> None:
        if self.writer is not None:
            self.writer.close()
        self.reader = self.writer = None

    async def exchange(self, payload: bytes, method: str) -> tuple[Response, bool]:
        assert self.reader is not None and self.writer is not None  # noqa: S101
        self.writer.write(payload)
        await self.writer.drain()
        status, headers, cookies, head_bytes = await read_head(self.reader)
        body, body_bytes, keep = await read_body(self.reader, headers, method, status)
        self.used += 1
        return Response(
            status, headers, decode(body, headers), head_bytes + body_bytes, cookies
        ), keep


class Client:
    """One station's connections: a small pool, as a browser keeps per origin."""

    def __init__(self, base: str, cookie: str | None, timeout: float, label: str):
        parts = urlsplit(base)
        if parts.scheme != "http":
            raise SystemExit("--base must be http:// (the staging port speaks plain http)")
        self.host = parts.hostname or ""
        self.port = parts.port or 80
        self.origin = f"http://{parts.netloc}"
        self.host_header = parts.netloc
        self.cookie = cookie
        self.timeout = timeout
        self.agent = f"prometheya-loadtest/1 ({label})"
        self.idle: list[Conn] = []

    def build(self, method: str, path: str, body: object | None) -> bytes:
        data = b"" if body is None else json.dumps(body).encode("utf-8")
        head = [
            f"{method} {path} HTTP/1.1",
            f"Host: {self.host_header}",
            f"User-Agent: {self.agent}",
            "Accept: application/json, text/html;q=0.9, */*;q=0.8",
            "Accept-Encoding: gzip",
            "Connection: keep-alive",
        ]
        if self.cookie:
            head.append(f"Cookie: {self.cookie}")
        if method != "GET":
            head += [
                f"Origin: {self.origin}",
                "Content-Type: application/json",
                f"Content-Length: {len(data)}",
            ]
        return ("\r\n".join(head) + "\r\n\r\n").encode("latin-1") + data

    async def request(self, method: str, path: str, body: object | None = None) -> Response:
        payload = self.build(method, path, body)
        for attempt in (0, 1):
            # The retry always takes a fresh socket: the next idle one may be
            # just as stale as the first.
            fresh = attempt == 1 or not self.idle
            conn = Conn(self.host, self.port) if fresh else self.idle.pop()
            reused = conn.reader is not None
            try:
                if not reused:
                    await conn.open(self.timeout)
                response, keep = await asyncio.wait_for(
                    conn.exchange(payload, method), self.timeout
                )
            except (asyncio.IncompleteReadError, ConnectionError, OSError) as exc:
                conn.close()
                # A keep-alive socket the server closed while it sat idle is
                # retried once on a fresh one, exactly as a browser does.
                if reused and attempt == 0:
                    continue
                raise NoAnswerError(type(exc).__name__) from exc
            except TimeoutError as exc:
                conn.close()
                raise NoAnswerError("timeout") from exc
            except (ValueError, asyncio.LimitOverrunError) as exc:
                conn.close()
                raise NoAnswerError("bad_response") from exc
            if keep:
                self.idle.append(conn)
            else:
                conn.close()
            return response
        raise NoAnswerError("retry_exhausted")

    def close(self) -> None:
        for conn in self.idle:
            conn.close()
        self.idle.clear()


# --------------------------------------------------------------------------
# RFC 6455, the client half
# --------------------------------------------------------------------------


class WsClosedError(Exception):
    def __init__(self, code: int | None):
        super().__init__(code)
        self.code = code


class WebSocket:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer
        self.lock = asyncio.Lock()

    @classmethod
    async def connect(cls, client: Client, path: str) -> tuple[WebSocket | None, int]:
        """(socket, HTTP status of the handshake); the socket is None unless 101."""
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(client.host, client.port, limit=1 << 22), client.timeout
        )
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        head = [
            f"GET {path} HTTP/1.1",
            f"Host: {client.host_header}",
            f"User-Agent: {client.agent}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
            f"Origin: {client.origin}",
        ]
        if client.cookie:
            head.append(f"Cookie: {client.cookie}")
        writer.write(("\r\n".join(head) + "\r\n\r\n").encode("latin-1"))
        await writer.drain()
        status, headers, _cookies, _n = await asyncio.wait_for(read_head(reader), client.timeout)
        if status != 101:
            writer.close()
            return None, status
        expected = base64.b64encode(
            hashlib.sha1((key + WS_GUID).encode(), usedforsecurity=False).digest()
        ).decode()
        if headers.get("sec-websocket-accept") != expected:
            writer.close()
            return None, -1
        return cls(reader, writer), status

    async def send(self, opcode: int, payload: bytes) -> None:
        mask = secrets.token_bytes(4)
        n = len(payload)
        if n < 126:
            head = bytes([0x80 | opcode, 0x80 | n])
        elif n < 1 << 16:
            head = bytes([0x80 | opcode, 0x80 | 126]) + n.to_bytes(2, "big")
        else:
            head = bytes([0x80 | opcode, 0x80 | 127]) + n.to_bytes(8, "big")
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        async with self.lock:
            self.writer.write(head + mask + masked)
            await self.writer.drain()

    async def send_json(self, value: dict) -> None:
        await self.send(0x1, json.dumps(value).encode("utf-8"))

    async def recv(self) -> tuple[int, bytes]:
        """One whole message; answers pings and raises WsClosedError on a close."""
        chunks: list[bytes] = []
        first_opcode = 0
        while True:
            b1, b2 = await self.reader.readexactly(2)
            fin, opcode = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = int.from_bytes(await self.reader.readexactly(2), "big")
            elif n == 127:
                n = int.from_bytes(await self.reader.readexactly(8), "big")
            mask = await self.reader.readexactly(4) if b2 & 0x80 else None
            data = await self.reader.readexactly(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:
                code = int.from_bytes(data[:2], "big") if len(data) >= 2 else None
                with contextlib.suppress(Exception):
                    await self.send(0x8, data[:2])
                raise WsClosedError(code)
            if opcode == 0x9:
                await self.send(0xA, data)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                first_opcode = opcode
            chunks.append(data)
            if fin:
                return first_opcode, b"".join(chunks)

    def close(self) -> None:
        self.writer.close()


# --------------------------------------------------------------------------
# The shop: packs moving between stages
# --------------------------------------------------------------------------


@dataclass
class Shop:
    assembled: list[str] = field(default_factory=list)
    welded: list[str] = field(default_factory=list)
    soldered: list[str] = field(default_factory=list)

    def take(self, pool: list[str]) -> str | None:
        return pool.pop(0) if pool else None


@dataclass
class Plan:
    base: str
    cookie: str
    duration: float
    phase: str
    burst_window: float
    speed: float
    cold_assets: bool
    run_size: int
    timeout: float
    prime: bool


class Harness:
    def __init__(self, plan: Plan, stations: list[tuple[str, str]], seed: int):
        self.plan = plan
        self.rng = random.Random(seed)
        self.stats = Stats(t0=time.monotonic())
        self.shop = Shop()
        self.deadline = 0.0
        self.measuring = False
        self.stations = [Station(self, code, kind, i) for i, (code, kind) in enumerate(stations)]
        self.assets: list[str] | None = None
        self.battery_id: int | None = None
        self.measured_from = ""
        self.prime_samples: list[Sample] = []

    def phase_now(self) -> str:
        if not self.measuring:
            return "prime"
        if self.plan.phase == "steady":
            return "steady"
        return "burst" if self.stats.now() < self.plan.burst_window else "steady"

    def running(self) -> bool:
        return time.monotonic() < self.deadline

    async def sleep(self, seconds: float) -> bool:
        """Sleep, but never past the end of the run; False once the run is over."""
        left = self.deadline - time.monotonic()
        if left <= 0:
            return False
        await asyncio.sleep(max(0.0, min(seconds, left)))
        return self.running()

    def jitter(self, seconds: float) -> float:
        return seconds * self.rng.uniform(*JITTER)

    async def call(
        self, client: Client, route: str, method: str, path: str, body: object | None = None
    ) -> Response | None:
        started = time.monotonic()
        phase = self.phase_now()
        try:
            response = await client.request(method, path, body)
        except NoAnswerError as exc:
            self.stats.net_errors[f"{route}: {exc.kind}"] += 1
            self.stats.record(route, 0, (time.monotonic() - started) * 1000, 0, phase)
            return None
        self.stats.record(
            route, response.status, (time.monotonic() - started) * 1000, response.wire_bytes, phase
        )
        return response

    async def sampler(self) -> None:
        seen = 0
        while self.running():
            await asyncio.sleep(SAMPLE_EVERY_S)
            window = self.stats.samples[seen:]
            seen += len(window)
            answered = [s.ms for s in window if s.status]
            row = {
                "t": round(self.stats.now()),
                "phase": self.phase_now(),
                "requests": len(window),
                "rps": round(len(window) / SAMPLE_EVERY_S, 1),
                "errors": sum(1 for s in window if s.status == 0 or s.status >= 500),
                "p50_ms": percentile(answered, 0.5),
                "p95_ms": percentile(answered, 0.95),
                "ws_open": self.stats.ws_open,
                "scans_accepted": self.stats.scans["accepted"],
                "kbytes": round(sum(s.nbytes for s in window) / 1024, 1),
            }
            self.stats.timeline.append(row)
            say(
                f"t={row['t']:>4}s {row['phase']:<6} req={row['requests']:<5} "
                f"rps={row['rps']:<6} err={row['errors']:<3} p50={row['p50_ms']}ms "
                f"p95={row['p95_ms']}ms ws={row['ws_open']} scans={row['scans_accepted']}"
            )

    async def prime(self) -> None:
        """Packs in every pool before the clock starts, so no table waits for stock."""
        say("prime: label runs and first scans at every table (not measured)")
        self.deadline = time.monotonic() + 600
        gate = asyncio.Semaphore(8)

        async def guarded(coro):
            async with gate:
                await coro

        by_kind: dict[str, list[Station]] = defaultdict(list)
        for st in self.stations:
            by_kind[st.kind].append(st)
        await asyncio.gather(*(guarded(st.prime_assembly()) for st in by_kind["assembly"]))
        await asyncio.gather(*(guarded(st.prime_stage(4)) for st in by_kind["welding"]))
        await asyncio.gather(*(guarded(st.prime_stage(2)) for st in by_kind["soldering"]))
        for st in self.stations:
            st.client.close()
        say(
            f"prime: assembled={len(self.shop.assembled)} welded={len(self.shop.welded)} "
            f"soldered={len(self.shop.soldered)}"
        )

    async def run(self) -> None:
        plan = self.plan
        probe = Client(plan.base, plan.cookie, plan.timeout, "probe")
        view = await self.call(probe, "probe", "GET", f"{API}/production/batteries")
        if view is None or view.status != 200:
            status = view.status if view else "no answer"
            raise SystemExit(f"GET /production/batteries answered {status}: cookie or gate wrong")
        rows = (view.json() or {}).get("data") or []
        if rows:
            self.battery_id = int(rows[0]["id"])
        if plan.cold_assets:
            page = await self.call(probe, "probe", "GET", "/station/")
            html = page.body.decode("utf-8", "replace") if page else ""
            self.assets = sorted(set(re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)))
        probe.close()
        self.stats.samples.clear()

        if plan.prime:
            await self.prime()
            self.stats.samples, prime_samples = [], self.stats.samples
        else:
            prime_samples = []

        self.measured_from = datetime.now(UTC).isoformat(timespec="seconds")
        self.stats.t0 = time.monotonic()
        self.deadline = self.stats.t0 + plan.duration
        self.measuring = True
        spread = plan.burst_window if plan.phase in ("burst", "both") else STATION_POLL_S
        tasks = [
            asyncio.create_task(st.live(self.rng.uniform(0, spread), plan.phase != "steady"))
            for st in self.stations
        ]
        sampler = asyncio.create_task(self.sampler())
        await asyncio.gather(*tasks, return_exceptions=False)
        sampler.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sampler
        self.prime_samples = prime_samples


class Station:
    def __init__(self, harness: Harness, code: str, kind: str, index: int):
        self.h = harness
        self.code = code
        self.kind = kind
        self.index = index
        self.device_id = f"loadtest-{code}-{secrets.token_hex(4)}"
        self.client = Client(harness.plan.base, harness.plan.cookie, harness.plan.timeout, code)
        self.printed: list[str] = []
        self.run_serials: list[str] = []
        self.refresh = asyncio.Event()

    # ---- the API, one method per route the page calls ------------------------

    async def get_view(self) -> Response | None:
        return await self.h.call(
            self.client,
            "GET /production/station/{code}",
            "GET",
            f"{API}/production/station/{quote(self.code)}",
        )

    async def beat(self) -> None:
        await self.h.call(
            self.client,
            "POST /production/station/{code}/pc-beat",
            "POST",
            f"{API}/production/station/{quote(self.code)}/pc-beat",
            {"device_id": self.device_id, "touches": 0},
        )

    async def assembly_reads(self) -> None:
        await self.h.call(
            self.client,
            "GET /production/station/{code}/orders",
            "GET",
            f"{API}/production/station/{quote(self.code)}/orders",
        )
        if self.run_serials:
            await self.h.call(
                self.client,
                "GET /production/units?serials",
                "GET",
                f"{API}/production/units?serials={','.join(self.run_serials)}",
            )

    async def mint(self) -> bool:
        body: dict = {"workplace_code": self.code, "quantity": self.h.plan.run_size}
        if self.h.battery_id is not None:
            body["battery_id"] = self.h.battery_id
        r = await self.h.call(
            self.client, "POST /production/units", "POST", f"{API}/production/units", body
        )
        if r is None or r.status != 200:
            self.note_refusal("units", r)
            return False
        units = ((r.json() or {}).get("data") or {}).get("units") or []
        serials = [u["serial"] for u in units]
        self.printed.extend(serials)
        self.run_serials = serials
        self.h.stats.pipeline["labels_minted"] += len(serials)
        return True

    async def scan(self, serial: str) -> bool:
        r = await self.h.call(
            self.client,
            f"POST /production/scan ({self.kind})",
            "POST",
            f"{API}/production/scan",
            {"serial": serial, "workplace_code": self.code, "source": "station"},
        )
        return self.count_scan(r)

    async def verdict(self, serial: str) -> bool:
        r = await self.h.call(
            self.client,
            "POST /production/test-result",
            "POST",
            f"{API}/production/test-result",
            {"serial": serial, "workplace_code": self.code, "verdict": "ok"},
        )
        return self.count_scan(r)

    def count_scan(self, r: Response | None) -> bool:
        if r is not None and r.status == 200:
            if self.h.measuring:
                self.h.stats.scans["accepted"] += 1
            return True
        if self.h.measuring:
            self.h.stats.scans[f"refused_{r.status if r else 'no_answer'}"] += 1
        self.note_refusal(self.kind, r)
        return False

    def note_refusal(self, what: str, r: Response | None) -> None:
        if r is None:
            return
        detail = (r.json() or {}) if r.body else {}
        text = detail.get("detail") if isinstance(detail, dict) else None
        self.h.stats.refusals[f"{what} {r.status}: {str(text)[:140]}"] += 1

    # ---- priming -------------------------------------------------------------

    async def prime_assembly(self) -> None:
        if await self.mint():
            for _ in range(min(8, len(self.printed))):
                serial = self.printed.pop(0)
                if await self.scan(serial):
                    self.h.shop.assembled.append(serial)

    async def prime_stage(self, count: int) -> None:
        source, target = self.pools()
        for _ in range(count):
            serial = self.h.shop.take(source)
            if serial is None:
                return
            if await self.scan(serial):
                target.append(serial)

    def pools(self) -> tuple[list[str], list[str]]:
        shop = self.h.shop
        if self.kind == "welding":
            return shop.assembled, shop.welded
        if self.kind == "soldering":
            return shop.welded, shop.soldered
        return shop.soldered, []

    # ---- the live page ---------------------------------------------------------

    async def live(self, start_delay: float, page_load: bool) -> None:
        h = self.h
        if not await h.sleep(start_delay):
            return
        if page_load:
            await self.load_page()
        view = await self.get_view()
        if view is None or view.status != 200:
            h.stats.pipeline["station_view_refused"] += 1
        first = [self.beat()]
        if page_load:
            first.append(h.call(self.client, "GET /instructions", "GET", f"{API}/instructions"))
            if self.kind == "assembly":
                first.append(
                    h.call(
                        self.client,
                        "GET /production/batteries",
                        "GET",
                        f"{API}/production/batteries",
                    )
                )
            if self.kind == "testing":
                first.append(
                    h.call(
                        self.client,
                        "GET /production/defect-reasons",
                        "GET",
                        f"{API}/production/defect-reasons",
                    )
                )
        await asyncio.gather(*first)
        if page_load and self.kind == "assembly":
            # The morning's first act at the bench: a label run.
            await self.mint()
        loops = [self.poll_loop(), self.beat_loop(), self.socket_loop()]
        if not (page_load and h.plan.phase == "burst"):
            loops.append(self.work_loop())
        else:
            loops.append(self.burst_work())
        await asyncio.gather(*loops)
        self.client.close()

    async def load_page(self) -> None:
        """The HTML shell, and with --cold-assets every script and stylesheet it names."""
        await self.h.call(
            self.client, "GET /station/{code} (page)", "GET", f"/station/{quote(self.code)}"
        )
        if self.h.plan.cold_assets and self.h.assets:
            gate = asyncio.Semaphore(6)  # a browser's connections per origin

            async def one(path: str) -> None:
                async with gate:
                    extra = Client(self.h.plan.base, None, self.h.plan.timeout, self.code)
                    await self.h.call(extra, "GET /assets/* (cold)", "GET", path)
                    extra.close()

            await asyncio.gather(*(one(p) for p in self.h.assets))

    async def poll_loop(self) -> None:
        while await self.h.sleep(STATION_POLL_S):
            await self.get_view()
            if self.kind == "assembly":
                await self.assembly_reads()

    async def beat_loop(self) -> None:
        while await self.h.sleep(PC_BEAT_S):
            await self.beat()

    async def socket_loop(self) -> None:
        h = self.h
        while h.running():
            started = time.monotonic()
            phase = h.phase_now()
            try:
                ws, status = await WebSocket.connect(self.client, "/ws")
            except (
                OSError,
                TimeoutError,
                asyncio.IncompleteReadError,
                asyncio.LimitOverrunError,
                ValueError,
            ) as exc:
                h.stats.net_errors[f"WS /ws: {type(exc).__name__}"] += 1
                h.stats.record(
                    "WS /ws (handshake)", 0, (time.monotonic() - started) * 1000, 0, phase
                )
                h.stats.ws["handshake_failed"] += 1
                if not await h.sleep(self.reconnect_delay()):
                    return
                continue
            h.stats.record(
                "WS /ws (handshake)", status, (time.monotonic() - started) * 1000, 0, phase
            )
            if ws is None:
                h.stats.ws["refused"] += 1
                if not await h.sleep(self.reconnect_delay()):
                    return
                continue
            h.stats.ws["connects"] += 1
            h.stats.ws_opened()
            ended_by_us = await self.talk(ws)
            h.stats.ws_closed()
            ws.close()
            if ended_by_us or not h.running():
                return
            h.stats.ws["drops"] += 1
            if not await h.sleep(self.reconnect_delay()):
                return

    def reconnect_delay(self) -> float:
        return WS_RECONNECT_S + self.h.rng.uniform(-WS_RECONNECT_JITTER_S, WS_RECONNECT_JITTER_S)

    async def talk(self, ws: WebSocket) -> bool:
        """Run one socket until the run ends (True) or the server ends it (False)."""
        h = self.h
        topic = f"station:{self.code}"

        async def qr_timer() -> None:
            while await h.sleep(QR_REFRESH_S):
                await ws.send_json({"action": "get_qr"})

        async def stopper() -> None:
            await h.sleep(h.deadline - time.monotonic())

        try:
            await ws.send_json({"action": "subscribe", "topic": topic})
            await ws.send_json({"action": "get_qr"})
        except (OSError, ConnectionError):
            return False
        timers = asyncio.create_task(qr_timer())
        stop = asyncio.create_task(stopper())
        try:
            while True:
                recv = asyncio.create_task(ws.recv())
                done, _ = await asyncio.wait({recv, stop}, return_when=asyncio.FIRST_COMPLETED)
                if stop in done:
                    recv.cancel()
                    return True
                try:
                    _opcode, data = recv.result()
                except WsClosedError as closed:
                    h.stats.ws_close_codes[str(closed.code)] += 1
                    return False
                except (asyncio.IncompleteReadError, OSError, ConnectionError):
                    h.stats.ws_close_codes["eof"] += 1
                    return False
                try:
                    message = json.loads(data.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                kind = message.get("type") if isinstance(message, dict) else None
                h.stats.ws_messages[str(kind)] += 1
                if kind == "ping":
                    await ws.send_json({"action": "pong"})
                elif kind == "topic_update" and message.get("topic") == topic:
                    self.refresh.set()
        except (OSError, ConnectionError):
            h.stats.ws_close_codes["send_failed"] += 1
            return False
        finally:
            timers.cancel()
            stop.cancel()

    async def refetch_on_push(self) -> None:
        """A `topic_update` refetches the view, as the page's query invalidation does."""
        while self.h.running():
            try:
                await asyncio.wait_for(self.refresh.wait(), timeout=5)
            except TimeoutError:
                continue
            self.refresh.clear()
            await self.get_view()

    async def burst_work(self) -> None:
        """The morning alone: pages up and listening, the first runs printed, no scans."""
        await self.refetch_on_push()

    async def work_loop(self) -> None:
        pusher = asyncio.create_task(self.refetch_on_push())
        speed = self.h.plan.speed
        try:
            if self.kind == "assembly":
                await self.assembly_work(WELD_INTERVAL_S / speed)
            elif self.kind == "welding":
                await self.single_work(WELD_INTERVAL_S / speed)
            elif self.kind == "soldering":
                await self.solder_work(SOLDER_BURST * WELD_INTERVAL_S / speed, speed)
            else:
                await self.single_work(TEST_INTERVAL_S / speed)
        finally:
            pusher.cancel()

    async def assembly_work(self, interval: float) -> None:
        h = self.h
        if not await h.sleep(h.rng.uniform(0, interval)):
            return
        while h.running():
            if not self.printed and not await self.mint():
                if not await h.sleep(30):
                    return
                continue
            serial = self.printed.pop(0)
            if await self.scan(serial):
                h.shop.assembled.append(serial)
                await self.assembly_reads()
            if not await h.sleep(h.jitter(interval)):
                return

    async def single_work(self, interval: float) -> None:
        h = self.h
        source, target = self.pools()
        if not await h.sleep(h.rng.uniform(0, interval)):
            return
        while h.running():
            serial = h.shop.take(source)
            if serial is None:
                h.stats.pipeline[f"starved_{self.kind}"] += 1
                if not await h.sleep(10):
                    return
                continue
            ok = await (self.verdict(serial) if self.kind == "testing" else self.scan(serial))
            if ok and self.kind != "testing":
                target.append(serial)
            if not await h.sleep(h.jitter(interval)):
                return

    async def solder_work(self, burst_every: float, speed: float) -> None:
        h = self.h
        source, target = self.pools()
        if not await h.sleep(h.rng.uniform(0, burst_every)):
            return
        while h.running():
            for _ in range(SOLDER_BURST):
                serial = h.shop.take(source)
                if serial is None:
                    h.stats.pipeline["starved_soldering"] += 1
                    break
                if await self.scan(serial):
                    target.append(serial)
                gap = h.rng.uniform(*SOLDER_GAP_S) / max(1.0, speed)
                if not await h.sleep(gap):
                    return
            if not await h.sleep(h.jitter(burst_every)):
                return


# --------------------------------------------------------------------------
# The command line
# --------------------------------------------------------------------------


def parse_mix(text: str) -> dict[str, int]:
    mix: dict[str, int] = {}
    for part in text.split(","):
        name, _, value = part.partition("=")
        name = name.strip()
        if name not in KINDS:
            raise SystemExit(f"--mix: unknown kind {name!r}; known: {', '.join(KINDS)}")
        mix[name] = int(value)
    return mix


def allocate(n: int, mix: dict[str, int]) -> list[tuple[str, str]]:
    """N stations split by the mix's shares (largest remainder), one of each kind first."""
    total = sum(mix.values())
    kinds = [k for k in KINDS if mix.get(k, 0) > 0]
    counts = dict.fromkeys(kinds, 0)
    if n >= len(kinds):
        for k in kinds:
            counts[k] = 1
    left = n - sum(counts.values())
    exact = {k: left * mix[k] / total for k in kinds}
    for k in kinds:
        counts[k] += int(exact[k])
    order = sorted(kinds, key=lambda k: exact[k] - int(exact[k]), reverse=True)
    for k in order[: n - sum(counts.values())]:
        counts[k] += 1
    for k in kinds:
        if counts[k] > mix[k]:
            raise SystemExit(f"{counts[k]} {k} stations asked, the staging copy has {mix[k]}")
    return [(f"lt_{KIND_LETTER[k]}{i:03d}", k) for k in kinds for i in range(1, counts[k] + 1)]


def read_cookie(path: str) -> str:
    text = Path(path).read_text(encoding="utf-8").strip()
    if not text.startswith("kiosk_token="):
        raise SystemExit(f"{path} does not hold a kiosk_token cookie")
    return text


def cmd_unlock(args: argparse.Namespace) -> int:
    password = Path(args.password_file).read_text(encoding="utf-8").strip()

    async def go() -> Response:
        client = Client(args.base, None, 15.0, "unlock")
        try:
            return await client.request("POST", f"{API}/auth/kiosk-unlock", {"password": password})
        finally:
            client.close()

    response = asyncio.run(go())
    cookie = next(
        (c.split(";", 1)[0] for c in response.set_cookies if c.startswith("kiosk_token=")), None
    )
    if response.status != 200 or not cookie:
        detail = response.json()
        say(f"unlock refused: HTTP {response.status} {detail if isinstance(detail, dict) else ''}")
        return 1
    fd = os.open(args.cookie_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(cookie + "\n")
    say(f"kiosk cookie written to {args.cookie_file} ({len(cookie)} characters, mode 600)")
    return 0


def summary(report: dict) -> list[str]:
    lines = [
        f"stations {report['config']['stations']} ({report['config']['by_kind']}), "
        f"phase {report['config']['phase']}, {report['config']['duration_s']} s, "
        f"speed x{report['config']['speed']}",
        "",
        f"{'route':<48} {'n':>6} {'p50':>7} {'p95':>7} {'p99':>7} {'max':>7}  status",
    ]
    for route, row in report["routes"].items():
        status = " ".join(f"{k}:{v}" for k, v in sorted(row["status"].items()))
        lines.append(
            f"{route[:48]:<48} {row['count']:>6} {row['p50_ms']!s:>7} {row['p95_ms']!s:>7} "
            f"{row['p99_ms']!s:>7} {row['max_ms']!s:>7}  {status}"
        )
    ws = report["ws"]
    lines += [
        "",
        f"websocket: connects {ws['connects']}, refused {ws['refused']}, drops {ws['drops']}, "
        f"handshake failures {ws['handshake_failed']}, open max {ws['open_max']}, "
        f"close codes {ws['close_codes']}",
        f"ws messages: {ws['messages']}",
        f"scans: {report['scans']}",
        f"pipeline: {report['pipeline']}",
        f"network errors: {report['net_errors'] or 'none'}",
    ]
    if report["refusals"]:
        lines.append("refusals (top 8):")
        for text, n in list(report["refusals"].items())[:8]:
            lines.append(f"  {n:>5}  {text}")
    return lines


def cmd_run(args: argparse.Namespace) -> int:
    stations = allocate(args.stations, parse_mix(args.mix))
    plan = Plan(
        base=args.base.rstrip("/"),
        cookie=read_cookie(args.cookie_file),
        duration=float(args.duration),
        phase=args.phase,
        burst_window=float(args.burst_window),
        speed=float(args.speed),
        cold_assets=args.cold_assets,
        run_size=args.run_size,
        timeout=float(args.timeout),
        prime=not args.no_prime,
    )
    if plan.phase == "burst":
        plan.duration = min(plan.duration, plan.burst_window + STATION_POLL_S)
    harness = Harness(plan, stations, args.seed)
    started_at = datetime.now(UTC).isoformat(timespec="seconds")
    say(f"{len(stations)} stations against {plan.base}, {plan.phase}, {plan.duration:.0f} s")
    asyncio.run(harness.run())
    st = harness.stats
    by_kind = Counter(kind for _code, kind in stations)
    report = {
        "config": {
            "base": plan.base,
            "started_at_utc": started_at,
            "measured_from_utc": harness.measured_from,
            "stations": len(stations),
            "by_kind": dict(by_kind),
            "phase": plan.phase,
            "duration_s": plan.duration,
            "burst_window_s": plan.burst_window,
            "speed": plan.speed,
            "cold_assets": plan.cold_assets,
            "run_size": plan.run_size,
            "seed": args.seed,
            "load_host": os.uname().nodename if hasattr(os, "uname") else "",
        },
        "routes": route_table(st.samples),
        "routes_by_phase": {
            phase: route_table([s for s in st.samples if s.phase == phase])
            for phase in sorted({s.phase for s in st.samples})
        },
        "prime_routes": route_table(harness.prime_samples),
        "ws": {
            "connects": st.ws["connects"],
            "refused": st.ws["refused"],
            "drops": st.ws["drops"],
            "handshake_failed": st.ws["handshake_failed"],
            "open_max": st.ws_open_max,
            "close_codes": dict(st.ws_close_codes),
            "messages": dict(st.ws_messages),
        },
        "scans": dict(st.scans),
        "pipeline": dict(st.pipeline),
        "net_errors": dict(st.net_errors.most_common()),
        "refusals": dict(st.refusals.most_common(30)),
        "timeline": st.timeline,
    }
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    say("")
    for line in summary(report):
        say(line)
    say("")
    say(f"report: {args.report}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    unlock = sub.add_parser("unlock", help="mint the kiosk cookie through the unlock route")
    unlock.add_argument("--base", required=True, help="the STAGING base URL, http://host:port")
    unlock.add_argument("--password-file", required=True)
    unlock.add_argument("--cookie-file", required=True)
    unlock.set_defaults(func=cmd_unlock)

    run = sub.add_parser("run", help="drive N virtual stations")
    run.add_argument("--base", required=True, help="the STAGING base URL, http://host:port")
    run.add_argument("--cookie-file", required=True)
    run.add_argument("--stations", type=int, default=200)
    run.add_argument("--duration", type=float, default=900, help="seconds, burst included")
    run.add_argument("--phase", choices=("burst", "steady", "both"), default="both")
    run.add_argument("--burst-window", type=float, default=120, help="all pages load within it")
    run.add_argument("--mix", default=DEFAULT_MIX, help=f"tables per kind ({DEFAULT_MIX})")
    run.add_argument("--speed", type=float, default=1.0, help="divides every work interval")
    run.add_argument("--run-size", type=int, default=RUN_SIZE, help="labels per assembly run")
    run.add_argument("--cold-assets", action="store_true", help="fetch every script and style")
    run.add_argument("--no-prime", action="store_true", help="start with empty pools")
    run.add_argument("--timeout", type=float, default=30)
    run.add_argument("--seed", type=int, default=28102026)
    run.add_argument("--report", default="stations_load.json")
    run.set_defaults(func=cmd_run)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
