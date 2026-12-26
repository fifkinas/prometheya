"""The stub site of the emulator smoke («Т-14e»): the four routes the tablet shell
speaks to, shaped as the plant's server answers them, and nothing more.

    python3 scripts/station-tablet/smoke_stub.py serve --port 8765 --log smoke-stub.log
    python3 scripts/station-tablet/smoke_stub.py read table state.json
    python3 scripts/station-tablet/smoke_stub.py crashes ua.net.svarog.kiosk logcat-*.txt
    python3 scripts/station-tablet/smoke_stub.py race ua.net.svarog.kiosk logcat-*.txt
    python3 scripts/station-tablet/smoke_stub.py centre window.xml "Не знімати"

The emulator reaches the CI runner as `10.0.2.2`, so the debug shell built with
`-PkioskOrigin=http://10.0.2.2:8765` opens this server's `/station`. Plain
Python standard library, no third-party package.

What the shell really exchanges, copied, not invented:

- `GET /station`, `GET /station/<code>` -- the station page. Here it is a small
  page that does what `Frontend/src/features/stations/tabletShell.ts` does with
  our shell: `hello` then `info` over `window.PrometheyaKiosk`, `alive`, the
  beat `POST …/station/tablet-beat` (bare `/station`) or `…/station/<code>/tablet`
  with the body `readingFromInfo` builds, and `setScreenPlan` with the answer's
  `screen` and `shell_mark`; the bare page opens the table the answer's `bound`
  names (`useTabletHome.ts`). The page also sets the kiosk cookie, as the plant's
  lock card does, so the shell's own request must carry it.
- the beat routes answer `{status: "success", data: {tablet_id, name, commands,
  kiosk_id, screen, shell_mark?, bound?}}` -- `Backend/services/station_tablets.py`
  `_record` / `record_home_beat`, the screen as `tablet_screen.wire` writes it;
- `POST …/station/tablet-shell` -- the shell's own native request
  (`Backend/api/routers/production.py`, `services/tablet_shell.py`): the kiosk
  cookie or 401, a device that never beat 404, else `{commands, pin, shell}`; a
  command is handed once, and while it waits the beat's `shell_mark` differs;
- `POST …/station/tablet-beat/commands/<id>/ack` -- 200 for a command that was
  handed out, 404 for any other;
- `GET /kiosk/<name>.apk` -- the offered APK, or 404 as nginx's `try_files`.

Beside them, the harness's own routes under `/smoke/`, which the shell never
calls: the page reports what the bridge answered (`/smoke/info`, `/smoke/plan`,
`/smoke/event`, `/smoke/error`) and is handed the load-gate probes in reply;
the script reads `GET /smoke/state` and steers the screen, the offer and the one
waiting command by `POST /smoke/control`, which can also let the browser keep
`/station` (`keep_page`) and take the site away (`down`): then nobody but the
script gets an answer, and the page loads without the site. The plant's page does
so from its service worker, which `http://10.0.2.2`, no secure context, cannot
have; to the shell the two are the same load that does not fail. A request to any
other path is answered 404 and kept, so a document the load gate should have
refused shows up in the state.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import sys
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree

PREFIX = "/api/v1/production/station"
TABLE = "w1_0"
KIOSK_COOKIE = "kiosk_token"
APK_PATH = "/kiosk/prometheya-kiosk.apk"
# The shell refuses any other offer path (`ShellOrders.kt`, `tablet_shell.SHELL_PATH_RE`).
APK_PATH_RE = re.compile(r"^/kiosk/[A-Za-z0-9._-]{1,80}\.apk$")
TABLE_RE = re.compile(r"^/station/([A-Za-z0-9_-]{1,64})$")
BEAT_RE = re.compile(r"^" + re.escape(PREFIX) + r"/([A-Za-z0-9_-]{1,64})/tablet$")
ACK_RE = re.compile(
    r"^" + re.escape(PREFIX) + r"/tablet-beat/commands/([^/]{1,64})/ack$"
)
MAX_BODY = 64 * 1024

# The sentences the plant's server says on those refusals (`services/tablet_shell.py`,
# `api/routers/production.py`, `core/netpolicy.py`); nobody reads them here.
NO_SUCH_TABLET = "Такого планшета сайт не знає"
NO_SUCH_COMMAND = "Такої команди для цього планшета немає"
NO_COOKIE = "Стіл заблоковано. Введіть пароль планшета."

# The load-gate probes handed to the station page, in order (P-154 D2.4): a link
# and a form post, both to a document of our origin outside `/station`.
PROBES = [{"method": "GET", "path": "/panel"}, {"method": "POST", "path": "/panel"}]

# The harness's own two addresses: they answer also while the site is `down`.
HARNESS = ("/smoke/state", "/smoke/control")

# The two acts of the site's shell box (`ShellCommand` in `ShellOrders.kt`).
COMMANDS = ("open_tablet", "retire_kiosk")
PIN_ITERATIONS = 600_000

# `TabletBeat` in `Backend/api/routers/production.py`: (type, max length). `object`
# is a field the server takes in any shape («Т-17a»).
BEAT_FIELDS = {
    "model": (str, 200),
    "app": (str, 100),
    "battery": (int, None),
    "plugged": (bool, None),
    "screen_on": (bool, None),
    "screen_lock": (str, 16),
    "screen_lock_cleared_at": (int, None),
    "dark_proven": (bool, None),
    "outbox": (int, None),
    "storage_persisted": (bool, None),
    "battery_status": (object, None),
    "ap": (object, None),
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def screen_wire(want: str, until: str | None, by_schedule: bool, now: str) -> dict:
    """The `screen` of both beat answers, as `tablet_screen.wire` writes it."""
    return {
        "want": want,
        "until": until,
        "by_schedule": by_schedule,
        "on_at": "07:00",
        "off_at": "19:00",
        "weekdays": 63,
        "server_now": now,
        "manual": want,
    }


def shell_mark(offer: dict | None, waiting: str | None = None) -> str:
    """`tablet_shell.shell_mark`: the waiting command, the offer, and no word of the PIN: the
    smoke sets one only before a start of the shell, which asks for its orders by itself."""
    seed = "|".join(
        (waiting or "-", "-", str(offer["version_code"]) if offer is not None else "-")
    )
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


def pin_record(pin: str) -> dict:
    """The service PIN as the site sends it: a salted hash the shell checks a try against."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, PIN_ITERATIONS)
    return {"salt": salt.hex(), "hash": digest.hex(), "iterations": PIN_ITERATIONS}


def beat_problems(body: object) -> list[str]:
    """What `TabletBeat` would refuse with 422; an empty list means the body passes."""
    if not isinstance(body, dict):
        return ["body is not an object"]
    problems = []
    device_id = body.get("device_id")
    if not isinstance(device_id, str) or not 8 <= len(device_id) <= 64:
        problems.append("device_id")
    for key, (kind, limit) in BEAT_FIELDS.items():
        value = body.get(key)
        if value is None:
            continue
        if kind is int and (isinstance(value, bool) or not isinstance(value, int)):
            problems.append(key)
        elif kind is not int and not isinstance(value, kind):
            problems.append(key)
        elif limit is not None and len(value) > limit:
            problems.append(key)
    if (
        not isinstance(body.get("bursts", []), list)
        or len(body.get("bursts", [])) > 600
    ):
        problems.append("bursts")
    touches = body.get("touches", 0)
    if isinstance(touches, bool) or not isinstance(touches, int):
        problems.append("touches")
    return problems


class State:
    """Everything the stub saw and the harness set; one lock, read whole by `snapshot`."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.screen = "on"
        self.screen_until: str | None = None
        self.by_schedule = True
        self.offer: dict | None = None
        self.apk: bytes | None = None
        self.devices: set[str] = set()
        self.requests: list[dict] = []
        self.beats: list[dict] = []
        self.infos: list[dict] = []
        self.plans: list[dict] = []
        self.events: list[dict] = []
        self.errors: list[dict] = []
        self.shell_asks: list[dict] = []
        self.command: dict | None = None
        self.commands_given: dict[str, str] = {}
        self.acks: list[dict] = []
        self.apk_served = 0
        self.probes_given = 0
        self.pin: dict | None = None
        self.keep_page = False
        self.kept_pages = 0
        self.down = False
        self.unanswered: list[dict] = []

    def control(self, change: dict) -> dict:
        """`{screen?: on|off, until?: iso|null, by_schedule?: bool, offer_apk?: path|null,
        offer_version?: int, command?: open_tablet|retire_kiosk, minutes?: int, keep_page?: bool,
        down?: bool, pin?: digits|null}`."""
        with self.lock:
            if "pin" in change:
                self.pin = pin_record(change["pin"]) if change["pin"] else None
            if "keep_page" in change:
                self.keep_page = bool(change["keep_page"])
            if "down" in change:
                self.down = bool(change["down"])
            if change.get("screen") in ("on", "off"):
                self.screen = change["screen"]
                self.screen_until = change.get("until")
                self.by_schedule = bool(change.get("by_schedule", True))
            if "offer_apk" in change:
                path = change["offer_apk"]
                if path is None:
                    self.offer, self.apk = None, None
                else:
                    data = Path(path).read_bytes()
                    code = int(change.get("offer_version", 0))
                    if code < 1:
                        raise ValueError("offer_version must be a positive integer")
                    self.apk = data
                    self.offer = {
                        "version_code": code,
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "path": APK_PATH,
                    }
            if "command" in change:
                if change["command"] not in COMMANDS:
                    raise ValueError(f"command must be one of {COMMANDS}")
                number = len(self.commands_given) + 1
                self.command = {"id": f"smoke-{number}", "kind": change["command"]}
                if "minutes" in change:
                    self.command["minutes"] = int(change["minutes"])
            return {
                "screen": self.screen,
                "until": self.screen_until,
                "offer": self.offer,
                "command": self.command,
                "keep_page": self.keep_page,
                "down": self.down,
            }

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "screen": self.screen,
                "offer": self.offer,
                "devices": sorted(self.devices),
                "requests": list(self.requests),
                "beats": list(self.beats),
                "infos": list(self.infos),
                "plans": list(self.plans),
                "events": list(self.events),
                "errors": list(self.errors),
                "shell_asks": list(self.shell_asks),
                "acks": list(self.acks),
                "apk_served": self.apk_served,
                "probes_given": self.probes_given,
                "kept_pages": self.kept_pages,
                "down": self.down,
                "unanswered": list(self.unanswered),
            }


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>smoke stub: station</title></head>
<body><p id="where">station page of the emulator smoke stub</p>
<script>
(function () {
  "use strict";
  var PREFIX = "%(prefix)s";
  var m = /^\\/station\\/([A-Za-z0-9_-]+)$/.exec(location.pathname);
  var table = m ? m[1] : null;
  function post(path, body) {
    return fetch(path, { method: "POST", headers: { "Content-Type": "application/json" },
                         body: JSON.stringify(body) })
      .then(function (r) { return r.ok ? r.json() : {}; })
      .catch(function () { return {}; });
  }
  window.onerror = function (message) { post("/smoke/error", { message: String(message), path: location.pathname }); };
  var port = window.PrometheyaKiosk;
  if (!port || typeof port.postMessage !== "function") {
    post("/smoke/error", { message: "no bridge on this page", path: location.pathname });
    return;
  }
  // A scanner is a keyboard: a digit reaches the page only while the page has the focus.
  document.addEventListener("keydown", function (e) {
    if (/^[0-9]$/.test(e.key)) post("/smoke/key", {});
  });
  var next = 0;
  var waiting = {};
  port.onmessage = function (event) {
    var msg;
    try { msg = typeof event.data === "string" ? JSON.parse(event.data) : event.data; } catch (e) { return; }
    if (!msg || typeof msg !== "object") return;
    if (msg.event) { post("/smoke/event", msg); return; }
    var resolve = waiting[String(msg.id)];
    if (!resolve) return;
    delete waiting[String(msg.id)];
    resolve(msg);
  };
  function ask(call, args) {
    next += 1;
    var id = "p" + next;
    return new Promise(function (resolve) {
      var timer = setTimeout(function () { delete waiting[id]; resolve({ ok: false, error: "failed" }); }, 5000);
      waiting[id] = function (answer) { clearTimeout(timer); resolve(answer); };
      port.postMessage(JSON.stringify({ id: id, call: call, args: args || {} }));
    });
  }
  function epochMs(raw) {
    if (typeof raw === "number") return Math.round(raw);
    if (typeof raw === "string" && raw) { var ms = Date.parse(raw); return isFinite(ms) ? ms : null; }
    return null;
  }
  function probe(p) {
    if (p.method === "POST") {
      var form = document.createElement("form");
      form.method = "post";
      form.action = p.path;
      document.body.appendChild(form);
      form.submit();
    } else {
      location.assign(p.path);
    }
  }
  var greeted = false;
  function beat() {
    var call = greeted ? "info" : "hello";
    ask(call).then(function (answer) {
      ask("alive");
      if (!answer.ok || !answer.value || typeof answer.value !== "object") {
        return post("/smoke/error", { message: call + " failed: " + answer.error, path: location.pathname });
      }
      greeted = true;
      var info = answer.value;
      var lock = info.screen_lock;
      var body = {
        device_id: info.device_id,
        model: typeof info.model === "string" && info.model ? info.model : null,
        app: typeof info.app === "string" && info.app ? info.app : "Прометея",
        battery: typeof info.charge === "number" ? Math.round(info.charge) : null,
        plugged: typeof info.cable === "boolean" ? info.cable : null,
        screen_on: info.screen && typeof info.screen.on === "boolean" ? info.screen.on : null,
        screen_lock: lock === "none" || lock === "cleared" || lock === "stuck" ? lock : null,
        screen_lock_cleared_at: epochMs(info.screen_lock_cleared_at),
        bursts: [],
        touches: 0
      };
      // Copied as they come: a shell that leaves one out must show here as an absent key.
      if ("battery_status" in info) body.battery_status = info.battery_status;
      if ("ap" in info) body.ap = info.ap;
      var url = table ? PREFIX + "/" + encodeURIComponent(table) + "/tablet" : PREFIX + "/tablet-beat";
      return post("/smoke/info", { call: call, path: location.pathname, info: info }).then(function (harness) {
        return post(url, body).then(function (envelope) {
          var data = envelope && envelope.data ? envelope.data : {};
          var args = {};
          if (data.screen) args.screen = data.screen;
          if (data.shell_mark) args.shell_mark = data.shell_mark;
          var after = Object.keys(args).length ? ask("setScreenPlan", args).then(function (reply) {
            return post("/smoke/plan", { sent: args, reply: reply });
          }) : Promise.resolve();
          return after.then(function () {
            if (!table && data.bound) { location.assign("/station/" + encodeURIComponent(data.bound)); return "left"; }
            if (harness && harness.probe) { probe(harness.probe); }
          });
        });
      });
    }).then(function (left) {
      if (left !== "left") setTimeout(beat, 3000);
    }, function (e) {
      post("/smoke/error", { message: String(e), path: location.pathname });
      setTimeout(beat, 3000);
    });
  }
  beat();
})();
</script></body></html>
"""


def make_handler(state: State, log):
    class Handler(BaseHTTPRequestHandler):
        server_version = "smoke-stub"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args) -> None:
            log(f"{self.address_string()} {fmt % args}")

        # -- plumbing --------------------------------------------------------

        def _cookie(self) -> str | None:
            for part in (self.headers.get("Cookie") or "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == KIOSK_COOKIE and value:
                    return value
            return None

        def _body(self) -> object:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(length, MAX_BODY)) if length > 0 else b""
            if not raw:
                return None
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return raw.decode("utf-8", "replace")

        def _send(
            self, code: int, body: bytes, kind: str, extra: dict | None = None
        ) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            for name, value in {"Cache-Control": "no-store", **(extra or {})}.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, value: object, extra: dict | None = None) -> None:
            body = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self._send(code, body, "application/json", extra)

        def _note(self) -> None:
            with state.lock:
                state.requests.append(
                    {
                        "at": now_iso(),
                        "method": self.command,
                        "path": self.path,
                        "cookie": self._cookie() is not None,
                    }
                )

        def _gone(self) -> bool:
            """While the site is `down`: the connection is closed without a word, and that is kept."""
            path = self.path.split("?", 1)[0]
            if not state.down or path in HARNESS:
                return False
            body = self._body() if path == "/smoke/info" else None
            entry = {"at": now_iso(), "method": self.command, "path": path}
            if isinstance(body, dict):
                entry["call"] = body.get("call")
            with state.lock:
                state.unanswered.append(entry)
            self.close_connection = True
            return True

        # -- verbs -----------------------------------------------------------

        def do_GET(self) -> None:
            if self._gone():
                return
            self._note()
            path = self.path.split("?", 1)[0]
            if path == "/station" or TABLE_RE.match(path):
                extra = {}
                if self._cookie() is None:
                    extra["Set-Cookie"] = (
                        f"{KIOSK_COOKIE}=smoke-{secrets.token_hex(8)}; Path=/; HttpOnly; SameSite=Lax"
                    )
                with state.lock:
                    if state.keep_page and path == "/station":
                        extra["Cache-Control"] = "max-age=86400"
                        state.kept_pages += 1
                page = (PAGE % {"prefix": PREFIX}).encode("utf-8")
                self._send(200, page, "text/html; charset=utf-8", extra)
                return
            if path == "/smoke/state":
                self._json(200, state.snapshot())
                return
            if APK_PATH_RE.match(path):
                with state.lock:
                    offer, apk = state.offer, state.apk
                    if offer is not None and apk is not None and path == offer["path"]:
                        state.apk_served += 1
                    else:
                        apk = None
                if apk is None:
                    self._send(404, b"", "text/plain")
                else:
                    self._send(200, apk, "application/vnd.android.package-archive")
                return
            self._send(404, b"not here", "text/plain")

        def do_POST(self) -> None:
            if self._gone():
                return
            self._note()
            path = self.path.split("?", 1)[0]
            body = self._body()
            if path.startswith("/smoke/"):
                self._smoke(path, body)
                return
            if path == f"{PREFIX}/tablet-beat":
                self._beat(body, table=None)
                return
            match = BEAT_RE.match(path)
            if match:
                self._beat(body, table=match.group(1))
                return
            if path == f"{PREFIX}/tablet-shell":
                self._shell(body)
                return
            match = ACK_RE.match(path)
            if match:
                self._ack(match.group(1), body)
                return
            self._send(404, b"not here", "text/plain")

        # -- the plant's routes ----------------------------------------------

        def _beat(self, body: object, table: str | None) -> None:
            if self._cookie() is None:
                self._json(401, {"detail": NO_COOKIE})
                return
            problems = beat_problems(body)
            if problems:
                self._json(
                    422,
                    {
                        "detail": [
                            {"loc": ["body", p], "msg": "invalid"} for p in problems
                        ]
                    },
                )
                return
            assert isinstance(body, dict)
            now = now_iso()
            with state.lock:
                state.devices.add(body["device_id"])
                state.beats.append({"at": now, "table": table, "body": body})
                answer: dict = {
                    "tablet_id": 1,
                    "name": "Планшет 1",
                    "commands": [],
                    "kiosk_id": "smoke",
                    "screen": screen_wire(
                        state.screen, state.screen_until, state.by_schedule, now
                    ),
                }
                # `station_tablets.record_beat`: the mark rides only a tablet whose app says «Прометея…».
                if str(body.get("app") or "").startswith("Прометея"):
                    waiting = state.command["id"] if state.command else None
                    answer["shell_mark"] = shell_mark(state.offer, waiting)
            if table is None:
                answer["bound"] = TABLE
            self._json(200, {"status": "success", "data": answer})

        def _shell(self, body: object) -> None:
            cookie = self._cookie() is not None
            device_id = body.get("device_id") if isinstance(body, dict) else None
            with state.lock:
                known = isinstance(device_id, str) and device_id in state.devices
                offer, pin = state.offer, state.pin
                commands = []
                if cookie and known and state.command is not None:
                    commands.append(state.command)
                    state.commands_given[state.command["id"]] = state.command["kind"]
                    state.command = None
            if not cookie:
                status, value = 401, {"detail": NO_COOKIE}
            elif not isinstance(device_id, str) or not 8 <= len(device_id) <= 64:
                status, value = (
                    422,
                    {"detail": [{"loc": ["body", "device_id"], "msg": "invalid"}]},
                )
            elif not known:
                status, value = 404, {"detail": NO_SUCH_TABLET}
            else:
                status = 200
                value = {
                    "status": "success",
                    "data": {"commands": commands, "pin": pin, "shell": offer},
                }
            with state.lock:
                state.shell_asks.append(
                    {
                        "at": now_iso(),
                        "device_id": device_id,
                        "cookie": cookie,
                        "status": status,
                        "body": body,
                    }
                )
            self._json(status, value)

        def _ack(self, command_id: str, body: object) -> None:
            if self._cookie() is None:
                self._json(401, {"detail": NO_COOKIE})
                return
            with state.lock:
                kind = state.commands_given.get(command_id)
                if kind is not None:
                    said = body.get("status") if isinstance(body, dict) else None
                    state.acks.append({"at": now_iso(), "kind": kind, "status": said})
            if kind is None:
                self._json(404, {"detail": NO_SUCH_COMMAND})
            else:
                self._json(200, {"status": "success", "data": None})

        # -- the harness's routes --------------------------------------------

        def _smoke(self, path: str, body: object) -> None:
            if path == "/smoke/control":
                try:
                    self._json(
                        200, state.control(body if isinstance(body, dict) else {})
                    )
                except (OSError, ValueError) as e:
                    self._json(400, {"detail": str(e)})
                return
            entry = {"at": now_iso(), "body": body}
            reply: dict = {}
            with state.lock:
                if path == "/smoke/info":
                    state.infos.append(entry)
                    on_table = isinstance(body, dict) and TABLE_RE.match(
                        str(body.get("path", ""))
                    )
                    if on_table and state.probes_given < len(PROBES):
                        reply = {"probe": PROBES[state.probes_given]}
                        state.probes_given += 1
                elif path == "/smoke/plan":
                    state.plans.append(entry)
                elif path == "/smoke/event":
                    state.events.append(entry)
                elif path == "/smoke/error":
                    state.errors.append(entry)
                else:
                    reply = {"detail": "unknown"}
            self._json(200, reply)

    return Handler


def serve(
    port: int, log_path: Path | None, host: str = "0.0.0.0"
) -> tuple[ThreadingHTTPServer, State]:
    """Starts the stub on [port] in a daemon thread; port 0 picks a free one (the tests)."""
    state = State()
    lock = threading.Lock()
    # Open for the stub's whole life; the process ends with the job.
    handle = open(log_path, "a", encoding="utf-8") if log_path is not None else None

    def log(line: str) -> None:
        if handle is None:
            return
        with lock:
            handle.write(f"{now_iso()} {line}\n")
            handle.flush()

    server = ThreadingHTTPServer((host, port), make_handler(state, log))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, state


# ==========================================
# THE SMOKE'S READINGS
# ==========================================
# emulator_smoke.sh saves `GET /smoke/state` to a file and asks one of these;
# each answers (holds, what it saw), so the script prints the detail beside
# PASS or FAIL and the logic is tested here rather than in shell.


def _bodies(entries: object) -> list[dict]:
    if not isinstance(entries, list):
        return []
    return [
        e["body"]
        for e in entries
        if isinstance(e, dict) and isinstance(e.get("body"), dict)
    ]


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def table_reading(state: dict) -> tuple[bool, str]:
    """S3: the bridge's `info` on the table page, and the beat built from it.

    The version and the scanner flag are read from the raw `info` the page
    reported; the device id and the battery from the beat body, which must agree
    with that `info` -- the page copies them as `readingFromInfo` does.
    """
    infos = [
        b
        for b in _bodies(state.get("infos"))
        if b.get("call") == "info" and TABLE_RE.match(str(b.get("path", "")))
    ]
    beats = [
        b
        for b in state.get("beats", [])
        if isinstance(b, dict) and b.get("table") == TABLE
    ]
    if not infos:
        return False, "no `info` answer from the table page"
    if not beats:
        return False, "no beat from the table page"
    info = infos[-1].get("info") if isinstance(infos[-1].get("info"), dict) else {}
    body = beats[-1].get("body") if isinstance(beats[-1].get("body"), dict) else {}
    scanner = info.get("scanner") if isinstance(info.get("scanner"), dict) else {}
    problems = []
    if not isinstance(info.get("version"), str) or not info["version"]:
        problems.append("version")
    device = info.get("device_id")
    if not isinstance(device, str) or not 8 <= len(device) <= 64:
        problems.append("device_id")
    elif body.get("device_id") != device:
        problems.append("the beat's device_id")
    if not _is_int(info.get("charge")):
        problems.append("charge")
    elif body.get("battery") != info["charge"]:
        problems.append("the beat's battery")
    if not isinstance(scanner.get("present"), bool):
        problems.append("scanner.present")
    # «Т-17a»: the key is there on both roads. Its value may be null, and the
    # emulator's own access point proves nothing about the hall's.
    asks = _bodies(state.get("shell_asks"))
    if "ap" not in body:
        problems.append("the beat's ap")
    if not asks or "ap" not in asks[-1]:
        problems.append("the shell's own request's ap")
    if "battery_status" not in body:
        problems.append("the beat's battery_status")
    if problems:
        return False, "missing or wrong: " + ", ".join(problems)
    return True, (
        f"version {info['version']} (code {info.get('version_code')}), device {device[:8]}..., "
        f"battery {info['charge']}, scanner.present={scanner['present']}, "
        f"locked={info.get('locked')}, device_owner={info.get('device_owner')}, "
        f"battery_status={body['battery_status']}, ap={json.dumps(body['ap'])}"
    )


def gate_reading(state: dict) -> tuple[bool, str]:
    """S3: both probes were handed to the page, and neither document reached the stub."""
    given = state.get("probes_given", 0)
    leaked = [
        f"{r.get('method')} {r.get('path')}"
        for r in state.get("requests", [])
        if isinstance(r, dict)
        and str(r.get("path", "")).split("?", 1)[0].startswith("/panel")
    ]
    if leaked:
        return False, "reached the stub: " + ", ".join(leaked)
    if given < len(PROBES):
        return False, f"{given} of {len(PROBES)} probes handed to the page"
    return True, "GET and POST /panel handed to the page; neither reached the stub"


def version_reading(state: dict, code: int) -> tuple[bool, str]:
    """S6: the shell's latest `info` names the version it was updated to."""
    infos = [
        b.get("info")
        for b in _bodies(state.get("infos"))
        if isinstance(b.get("info"), dict)
    ]
    if not infos:
        return False, "no `info` at all"
    seen = infos[-1].get("version_code")
    return seen == code, f"the latest info says version_code {seen}"


def served_reading(state: dict) -> tuple[bool, str]:
    """S6: the shell asked its own route with the kiosk cookie and fetched the offered APK."""
    asks = [a for a in state.get("shell_asks", []) if isinstance(a, dict)]
    answered = [a for a in asks if a.get("status") == 200 and a.get("cookie")]
    served = state.get("apk_served", 0)
    detail = f"{len(asks)} orders asks ({len(answered)} answered with the cookie), APK served {served}x"
    return bool(answered) and served >= 1, detail


def acked_reading(state: dict, kind: str, count: int) -> tuple[bool, str]:
    """S9, S10: the shell answered `done` to [count] commands of [kind]."""
    said = [
        a.get("status")
        for a in state.get("acks", [])
        if isinstance(a, dict) and a.get("kind") == kind
    ]
    return said.count("done") >= count, f"{kind}: acks {said}"


def kept_reading(state: dict) -> tuple[bool, str]:
    """S11: `/station` went out as a page the browser may keep, so the next load needs no site."""
    kept = state.get("kept_pages", 0)
    return kept > 0, f"/station sent to be kept {kept}x"


def offline_reading(state: dict) -> tuple[bool, str]:
    """S11: a page loaded and ran with the site away, and no document was asked of the site.

    A freshly loaded page says `hello` first, so its unanswered `hello` is a page that began
    after the site went; a `GET /station` among the unanswered means it was not the cache's.
    """
    unanswered = [u for u in state.get("unanswered", []) if isinstance(u, dict)]
    asked = [
        u.get("path")
        for u in unanswered
        if u.get("method") == "GET"
        and re.match(r"/station(/|$)", str(u.get("path", "")))
    ]
    if asked:
        return False, f"the page was asked of the site: {', '.join(map(str, asked))}"
    if not any(u.get("call") == "hello" for u in unanswered):
        return False, f"no page began without the site ({len(unanswered)} unanswered)"
    return (
        True,
        f"a page began without the site, from its cache ({len(unanswered)} unanswered)",
    )


def typed_reading(state: dict, before: int = 0) -> tuple[bool, str]:
    """S11: digits the page took while the site was away, so no box of the shell's had the focus."""
    unanswered = [u for u in state.get("unanswered", []) if isinstance(u, dict)]
    took = sum(u.get("path") == "/smoke/key" for u in unanswered)
    return took > before, f"the page took {took} digits"


def centre(window: str, text: str) -> tuple[int, int] | None:
    """S9, S11: the middle of the view saying [text] in a `uiautomator dump`, or None."""
    try:
        root = ElementTree.fromstring(window)
    except ElementTree.ParseError:
        return None
    for node in root.iter("node"):
        bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
        # A Button may draw its words in capitals; the dump then says them so.
        if bounds and node.get("text", "").casefold() == text.casefold():
            left, top, right, bottom = map(int, bounds.groups())
            return (left + right) // 2, (top + bottom) // 2
    return None


def crashes(package: str, lines: list[str]) -> list[str]:
    """S8: `FATAL EXCEPTION` blocks whose process is [package], and `ANR in [package]` lines."""
    found = []
    anr = re.compile(r"ANR in " + re.escape(package) + r"(?:[\s(:]|$)")
    process = re.compile(r"Process: " + re.escape(package) + r"(?:,|\s|$)")
    for i, line in enumerate(lines):
        if "FATAL EXCEPTION" in line:
            # The block's own «Process:» line, the first within the next three.
            named = next(
                (nxt for nxt in lines[i + 1 : i + 4] if "Process: " in nxt), ""
            )
            if process.search(named):
                found.append(line.strip())
        elif anr.search(line):
            found.append(line.strip())
    return found


def crash_story(package: str, lines: list[str]) -> list[str]:
    """S8's log: each crash of [package] whole, after the last words of its process.

    With them what Android itself said of the package just before (started, stopped,
    replaced): a crash inside the silent update may be Android's race and not the shell's.
    Before the crash a stack's frames and a repeated line are left out: run 34 had both by
    the dozen, and they pushed out the one line that named the cause.
    """
    system = re.compile(
        r" (?:Activity(?:Task)?Manager|Package(?:Manager|Installer)\w*) *:"
    )
    frame = re.compile(r": \s+at ")
    story = []
    for header in crashes(package, lines):
        at = next(i for i, line in enumerate(lines) if line.strip() == header)
        pid = header.split()[2]
        own = [i for i, line in enumerate(lines) if line.split()[2:3] == [pid]]
        words = [i for i in own if i < at and not frame.search(lines[i])]
        # The last time each thing was said, by its text without the clock and the pids.
        said = {
            line.split(None, 4)[-1]: i
            for i, line in enumerate(lines[:at])
            if package in line and system.search(line) and not frame.search(line)
        }
        before = sorted({*words[-25:], *sorted(said.values())[-15:]})
        after = [i for i in own if i >= at and "AndroidRuntime" in lines[i]][:60]
        story += [lines[i].rstrip()[:300] for i in before + (after or [at])]
    return story


# How soon after Android's own crash the new version must be on the glass.
RACE_RETURN = timedelta(seconds=5)
_SAID = re.compile(
    r"(\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\s+(\d+)\s+\d+\s+[VDIWEF]\s+(\S.*)$"
)


def _said(line: str) -> tuple[datetime, str, str] | None:
    """A logcat line as (time, pid, «Tag: text»); the year is any leap year."""
    m = _SAID.match(line.strip())
    if m is None:
        return None
    at = datetime.strptime(f"2028-{m[1]}+0000", "%Y-%m-%d %H:%M:%S.%f%z")
    return at, m[2], m[3]


def replaced_home_race(package: str, lines: list[str]) -> tuple[bool, str]:
    """S8: is the run's one crash Android's own race inside a silent update, and nothing more?

    The installer kills the shell, Android asks for its HOME again at once, and a process
    started with the old APK's path falls in `handleBindApplication` before any class of ours
    is loaded (run 34, `docs/stations.md`). Every line of that signature must be there, once in
    a run, and the new version on the glass within RACE_RETURN. The detail names what is missing.
    """
    # One crash can stand in two files: the running logcat and the crash buffer.
    found = list(dict.fromkeys(crashes(package, lines)))
    if len(found) != 1:
        return False, f"{len(found)} crashes or ANRs, the race is allowed once"
    head = _said(found[0])
    if head is None or "FATAL EXCEPTION" not in head[2]:
        return False, "not a crash of a process"
    fell, pid, _ = head
    said = list(dict.fromkeys(s for s in map(_said, lines) if s is not None))
    near = [s for s in said if abs(s[0] - fell) <= 2 * RACE_RETURN]
    own = [text for _, p, text in near if p == pid]
    stack = [t.split(":", 1)[1].strip() for t in own if t.startswith("AndroidRuntime:")]

    unknown = [
        m[1]
        for t in own
        if (m := re.search(r"ClassLoader referenced unknown path: (/\S+)/base\.apk", t))
    ]
    if not unknown:
        return False, "no «ClassLoader referenced unknown path» from the process"
    old = unknown[0]
    if not any(f"failed to add asset path '{old}/base.apk'" in t for t in own):
        return False, "no «failed to add asset path» of the same path"
    replaced = re.compile(
        rf"PackageManager\s*: Update package {re.escape(package)} code path from "
        rf"{re.escape(old)} to ([^\s;]+)"
    )
    new = next(
        (m[1] for at, _, t in near if at <= fell and (m := replaced.match(t))), None
    )
    if new is None:
        return False, "the path was not the one an update had just replaced"
    causes = [
        t for t in stack if re.match(r"(?:Caused by: )?[\w.$]+(?:Exception|Error)\b", t)
    ]
    if len(causes) != 1 or not (
        causes[0].startswith("java.lang.NullPointerException: ")
        and "android.content.res.Resources.getConfiguration()" in causes[0]
    ):
        return False, "another exception"
    frames = [t.removeprefix("at ") for t in stack if t.startswith("at ")]
    if not any(
        f.startswith("android.app.ActivityThread.handleBindApplication(")
        for f in frames
    ):
        return False, "not in handleBindApplication"
    if not all(re.match(r"(?:android|java|com\.android)\.", f) for f in frames):
        return False, "a frame that is not Android's own"

    after = [s for s in near if fell <= s[0] <= fell + RACE_RETURN]
    started = next(
        (
            (at, m[1])
            for at, _, t in after
            if (
                m := re.match(
                    rf"ActivityManager\s*: Start proc (\d+):{re.escape(package)}/", t
                )
            )
            and m[1] != pid
        ),
        None,
    )
    if started is None:
        return False, "it was the race, but no new process came"
    if not any(p == started[1] and f"{new}/base.apk" in t for _, p, t in after):
        return (
            False,
            "it was the race, but the next process did not load the new version",
        )
    shown = next(
        (
            at
            for at, _, t in after
            if at >= started[0]
            and re.match(rf"ActivityTaskManager\s*: Displayed {re.escape(package)}/", t)
        ),
        None,
    )
    if shown is None:
        return (
            False,
            f"it was the race, but nothing on the glass within {RACE_RETURN.seconds} s",
        )
    return True, (
        "SEEN: Android's own race, once: the update replaced the shell while Android started its HOME "
        f"with the old APK's path; a new process {(started[0] - fell).total_seconds():.3f} s later, "
        f"the new version on the glass {(shown - fell).total_seconds():.1f} s later"
    )


def _blocks(text: str, headers: tuple[str, ...]) -> set[str]:
    """The restriction names under any of [headers]: every line indented deeper than its header."""
    names: set[str] = set()
    depth: int | None = None
    for line in text.splitlines():
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        if depth is not None and indent > depth:
            names.update(re.findall(r"\b(?:no|disallow)_[a-z_]+\b", line))
            continue
        depth = indent if line.strip() in headers else None
    return names


def restriction_reading(
    wanted: list[str], device_policy: str, users: str
) -> tuple[bool, str]:
    """S7: every restriction of `Restrictions.always(sdk, release = false)` is in force.

    Read where the platform keeps it. Up to Android 13 the owner's restrictions
    sit under its admin's `userRestrictions:` in `dumpsys device_policy`; since
    Android 14's policy engine that line says `null` and UserManager holds them
    in `dumpsys user` -- the user's «Device policy restrictions:» and «Device
    policy global restrictions:» under «Device properties:» (the older «...local
    restrictions:» is read too). The system's own («Restrictions:», «Guest
    restrictions:») never count. Only when both dumps are silent does «Effective
    restrictions:» decide, and the detail says so.
    """
    wanted = [w for w in wanted if w]
    if not wanted:
        return False, "the restriction list is empty"
    admin = _blocks(device_policy, ("userRestrictions:",))
    owner = _blocks(
        users,
        (
            "Device policy restrictions:",
            "Device policy global restrictions:",
            "Device policy local restrictions:",
        ),
    )
    effective = _blocks(users, ("Effective restrictions:",))
    missing = [w for w in wanted if w not in admin | owner]
    if not missing:
        return True, (
            f"all {len(wanted)} set by the device owner "
            f"(dumpsys device_policy: {len(admin & set(wanted))}, "
            f"dumpsys user, device-policy restrictions: {len(owner & set(wanted))})"
        )
    if not admin and not owner and all(w in effective for w in wanted):
        return True, (
            f"all {len(wanted)} in dumpsys user's effective restrictions "
            "(neither dump names the owner's own)"
        )
    return False, "not set by the device owner: " + " ".join(missing)


def _read(argv: list[str]) -> int:
    name, path, *rest = argv
    state = json.loads(Path(path).read_text(encoding="utf-8"))
    if name == "table":
        holds, detail = table_reading(state)
    elif name == "gate":
        holds, detail = gate_reading(state)
    elif name == "version":
        holds, detail = version_reading(state, int(rest[0]))
    elif name == "served":
        holds, detail = served_reading(state)
    elif name == "acked":
        holds, detail = acked_reading(state, rest[0], int(rest[1]))
    elif name == "kept":
        holds, detail = kept_reading(state)
    elif name == "offline":
        holds, detail = offline_reading(state)
    elif name == "typed":
        holds, detail = typed_reading(state, int(rest[0]))
    else:
        raise SystemExit(f"unknown reading: {name}")
    print(detail, flush=True)
    return 0 if holds else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="The emulator smoke's stub site («Т-14e»)."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("serve", help="serve the stub site until killed")
    run.add_argument("--port", type=int, default=8765)
    run.add_argument("--log", type=Path, default=None)
    read = sub.add_parser("read", help="one reading of a saved /smoke/state")
    read.add_argument(
        "reading",
        nargs="+",
        help="table|gate|served|kept|offline <state.json>, typed <state.json> <before>, "
        "version <state.json> <code>, or acked <state.json> <kind> <count>",
    )
    middle = sub.add_parser("centre", help="where a view stands in a uiautomator dump")
    middle.add_argument("window", type=Path)
    middle.add_argument("text")
    crash = sub.add_parser(
        "crashes", help="crashes and ANRs of a package in logcat files"
    )
    crash.add_argument("--story", action="store_true", help="each crash whole")
    crash.add_argument("package")
    crash.add_argument("files", nargs="+", type=Path)
    race = sub.add_parser(
        "race", help="is the run's one crash Android's race of a silent update"
    )
    race.add_argument("package")
    race.add_argument("files", nargs="+", type=Path)
    rule = sub.add_parser(
        "restrictions", help="the restriction list against the two dumps"
    )
    rule.add_argument("wanted", type=Path, help="one restriction per line")
    rule.add_argument("device_policy", type=Path, help="dumpsys device_policy")
    rule.add_argument("users", type=Path, help="dumpsys user")
    args = parser.parse_args(argv)
    if args.command == "read":
        return _read(args.reading)
    if args.command == "restrictions":
        holds, detail = restriction_reading(
            args.wanted.read_text(encoding="utf-8").split(),
            args.device_policy.read_text(encoding="utf-8", errors="replace"),
            args.users.read_text(encoding="utf-8", errors="replace"),
        )
        print(detail, flush=True)
        return 0 if holds else 1
    if args.command == "centre":
        found_at = centre(
            args.window.read_text(encoding="utf-8", errors="replace"), args.text
        )
        if found_at is not None:
            print(*found_at)
        return 0 if found_at is not None else 1
    if args.command in ("crashes", "race"):
        lines: list[str] = []
        for path in args.files:
            lines += path.read_text(encoding="utf-8", errors="replace").splitlines()
        if args.command == "race":
            allowed, detail = replaced_home_race(args.package, lines)
            print(detail)
            return 0 if allowed else 1
        found = (crash_story if args.story else crashes)(args.package, lines)
        for line in found:
            print(line)
        return 1 if found else 0
    server, _ = serve(args.port, args.log)
    print(f"smoke stub on :{server.server_address[1]}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
