"""Unit tests of the emulator smoke's stub site («Т-14e»); run in the kiosk CI job.

    python -m unittest discover -s scripts/station-tablet -p "test_*.py" -v

Two kinds: the shapes are read from the plant's own code (the beat body, the
beat answers, the shell's orders, the screen wire, the shell's route prefix),
so the stub cannot drift into a protocol the plant does not speak; and the
routes are exercised against a stub on a free local port.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import smoke_stub

ROOT = Path(__file__).resolve().parents[2]


def _stop(server) -> None:
    server.shutdown()
    server.server_close()


def _function(path: Path, name: str) -> ast.AST:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == name
        ):
            return node
    raise AssertionError(f"{name} not found in {path}")


def _dict_keys(node: ast.AST) -> set[str]:
    assert isinstance(node, ast.Dict)
    return {k.value for k in node.keys if isinstance(k, ast.Constant)}


class ShapesFromThePlant(unittest.TestCase):
    def test_screen_wire_has_the_servers_keys(self):
        wire = _function(ROOT / "Backend" / "services" / "tablet_screen.py", "wire")
        returned = next(n.value for n in ast.walk(wire) if isinstance(n, ast.Return))
        stub = smoke_stub.screen_wire("off", None, True, smoke_stub.now_iso())
        self.assertEqual(set(stub), _dict_keys(returned))

    def test_beat_answer_has_the_servers_keys(self):
        # Both beat routes answer what `_record` builds; the home beat adds `bound`.
        beat = _function(
            ROOT / "Backend" / "services" / "station_tablets.py", "_record"
        )
        answer = next(
            n.value
            for n in ast.walk(beat)
            if isinstance(n, ast.Assign)
            and any(getattr(t, "id", "") == "answer" for t in n.targets)
        )
        server_keys = _dict_keys(answer) | {"shell_mark"}
        server, _ = smoke_stub.serve(0, None, host="127.0.0.1")
        self.addCleanup(_stop, server)
        client = Client(server)
        client.get("/station")
        status, body = client.post(f"{smoke_stub.PREFIX}/w1_0/tablet", beat_body())
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "success")
        self.assertEqual(set(body["data"]), server_keys)
        home = (ROOT / "Backend" / "services" / "station_tablets.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"bound": table.code', home)
        status, body = client.post(f"{smoke_stub.PREFIX}/tablet-beat", beat_body())
        self.assertEqual(set(body["data"]), server_keys | {"bound"})

    def test_shell_orders_have_the_servers_keys(self):
        orders = _function(ROOT / "Backend" / "services" / "tablet_shell.py", "orders")
        returned = next(n.value for n in ast.walk(orders) if isinstance(n, ast.Return))
        server, _ = smoke_stub.serve(0, None, host="127.0.0.1")
        self.addCleanup(_stop, server)
        client = Client(server)
        client.get("/station")
        client.post(f"{smoke_stub.PREFIX}/tablet-beat", beat_body())
        status, body = client.post(
            f"{smoke_stub.PREFIX}/tablet-shell", {"device_id": DEVICE}
        )
        self.assertEqual(status, 200)
        self.assertEqual(set(body["data"]), _dict_keys(returned))

    def test_beat_body_fields_are_the_servers(self):
        tree = ast.parse(
            (ROOT / "Backend" / "api" / "routers" / "production.py").read_text(
                encoding="utf-8"
            )
        )
        beat = next(
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.ClassDef) and n.name == "TabletBeat"
        )
        fields = {n.target.id for n in beat.body if isinstance(n, ast.AnnAssign)}
        self.assertEqual(
            fields, set(smoke_stub.BEAT_FIELDS) | {"device_id", "bursts", "touches"}
        )

    def test_routes_are_the_shells_and_the_pages(self):
        orders = (
            ROOT
            / "kiosk-android"
            / "app"
            / "src"
            / "main"
            / "kotlin"
            / "ua"
            / "net"
            / "svarog"
            / "kiosk"
            / "Orders.kt"
        )
        self.assertIn(
            f'const val PREFIX = "{smoke_stub.PREFIX}"',
            orders.read_text(encoding="utf-8"),
        )
        client_kt = (
            ROOT
            / "kiosk-android"
            / "core"
            / "src"
            / "main"
            / "kotlin"
            / "ua"
            / "net"
            / "svarog"
            / "kiosk"
            / "core"
            / "ShellOrders.kt"
        )
        text = client_kt.read_text(encoding="utf-8")
        self.assertIn('"$base/tablet-shell"', text)
        self.assertIn('"$base/tablet-beat/commands/$commandId/ack"', text)
        page = (ROOT / "Frontend" / "src" / "api" / "production.api.ts").read_text(
            encoding="utf-8"
        )
        self.assertIn("/station/tablet-beat`", page)
        shell_ts = (
            ROOT / "Frontend" / "src" / "features" / "stations" / "tabletShell.ts"
        ).read_text(encoding="utf-8")
        for call in ("'hello'", "'info'", "'alive'", "'setScreenPlan'"):
            self.assertIn(call, shell_ts)
            self.assertIn(call.replace("'", '"'), smoke_stub.PAGE)
        self.assertIn("args.shell_mark = shellMark", shell_ts)
        self.assertIn("args.shell_mark = data.shell_mark", smoke_stub.PAGE)
        # «Т-17a»: both new fields are copied, on the page and here.
        for field in ("battery_status", "ap"):
            self.assertIn(f"{field}:", shell_ts)
            self.assertIn(f"body.{field} = info.{field}", smoke_stub.PAGE)

    def test_refusal_sentences_are_the_servers(self):
        shell = (ROOT / "Backend" / "services" / "tablet_shell.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(f'NO_SUCH_TABLET = "{smoke_stub.NO_SUCH_TABLET}"', shell)
        routes = (ROOT / "Backend" / "api" / "routers" / "production.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(f'detail="{smoke_stub.NO_SUCH_COMMAND}"', routes)
        policy = (ROOT / "Backend" / "core" / "netpolicy.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(f'STATION_LOCKED_DETAIL = "{smoke_stub.NO_COOKIE}"', policy)

    def test_offer_path_is_the_one_the_shell_takes(self):
        plan_kt = (
            ROOT
            / "kiosk-android"
            / "core"
            / "src"
            / "main"
            / "kotlin"
            / "ua"
            / "net"
            / "svarog"
            / "kiosk"
            / "core"
            / "Plan.kt"
        )
        self.assertIn(
            f'DEFAULT_PATH = "{smoke_stub.APK_PATH}"',
            plan_kt.read_text(encoding="utf-8"),
        )
        self.assertTrue(smoke_stub.APK_PATH_RE.match(smoke_stub.APK_PATH))


DEVICE = "0123456789abcdef0123456789abcdef"


def beat_body(app: str = "Прометея 1.0.0") -> dict:
    return {
        "device_id": DEVICE,
        "model": "sdk_gphone64_x86_64",
        "app": app,
        "battery": 100,
        "plugged": True,
        "screen_on": True,
        "screen_lock": "none",
        "screen_lock_cleared_at": None,
        "bursts": [],
        "touches": 0,
        "battery_status": "full",
        "ap": None,
    }


class Client:
    """A cookie jar of one: what the WebView keeps for the page and hands the shell."""

    def __init__(self, server) -> None:
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        self.cookie: str | None = None

    def _open(self, request):
        if self.cookie:
            request.add_header("Cookie", self.cookie)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                setter = response.headers.get("Set-Cookie")
                if setter:
                    self.cookie = setter.split(";", 1)[0]
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read(), e.headers

    def get(self, path: str):
        return self._open(urllib.request.Request(self.base + path))

    def post(self, path: str, body: object):
        data = json.dumps(body).encode("utf-8")
        status, raw, _ = self._open(
            urllib.request.Request(
                self.base + path,
                data=data,
                headers={"Content-Type": "application/json"},
            )
        )
        return status, json.loads(raw) if raw else None


class Routes(unittest.TestCase):
    def setUp(self) -> None:
        self.server, self.state = smoke_stub.serve(0, None, host="127.0.0.1")
        self.addCleanup(_stop, self.server)
        self.client = Client(self.server)

    def test_the_page_sets_the_kiosk_cookie_once(self):
        status, page, headers = self.client.get("/station")
        self.assertEqual(status, 200)
        self.assertIn(b"PrometheyaKiosk", page)
        self.assertIn("HttpOnly", headers.get("Set-Cookie"))
        self.assertTrue(self.client.cookie.startswith(smoke_stub.KIOSK_COOKIE + "="))
        _, _, again = self.client.get("/station/w1_0")
        self.assertIsNone(again.get("Set-Cookie"))

    def test_a_beat_needs_the_cookie_and_a_valid_body(self):
        status, _ = self.client.post(f"{smoke_stub.PREFIX}/tablet-beat", beat_body())
        self.assertEqual(status, 401)
        self.client.get("/station")
        status, body = self.client.post(
            f"{smoke_stub.PREFIX}/tablet-beat", {**beat_body(), "battery": "full"}
        )
        self.assertEqual(status, 422)
        self.assertEqual(body["detail"][0]["loc"], ["body", "battery"])
        status, _ = self.client.post(
            f"{smoke_stub.PREFIX}/tablet-beat", {**beat_body(), "device_id": "short"}
        )
        self.assertEqual(status, 422)

    def test_the_mark_rides_only_our_shells_beat_and_moves_with_the_offer(self):
        self.client.get("/station")
        _, ours = self.client.post(f"{smoke_stub.PREFIX}/w1_0/tablet", beat_body())
        _, fully = self.client.post(
            f"{smoke_stub.PREFIX}/w1_0/tablet", beat_body(app="Fully 1.61")
        )
        self.assertIn("shell_mark", ours["data"])
        self.assertNotIn("shell_mark", fully["data"])
        self.assertNotIn("bound", ours["data"])
        with tempfile.TemporaryDirectory() as tmp:
            apk = Path(tmp) / "app.apk"
            apk.write_bytes(b"PK\x03\x04 not really an apk")
            self.client.post(
                "/smoke/control", {"offer_apk": str(apk), "offer_version": 2}
            )
            _, after = self.client.post(f"{smoke_stub.PREFIX}/w1_0/tablet", beat_body())
            self.assertNotEqual(ours["data"]["shell_mark"], after["data"]["shell_mark"])
            status, orders = self.client.post(
                f"{smoke_stub.PREFIX}/tablet-shell", {"device_id": DEVICE}
            )
            self.assertEqual(status, 200)
            shell = orders["data"]["shell"]
            self.assertEqual(shell["version_code"], 2)
            self.assertEqual(
                shell["sha256"], hashlib.sha256(apk.read_bytes()).hexdigest()
            )
            self.assertEqual(shell["path"], smoke_stub.APK_PATH)
            status, served, headers = self.client.get(smoke_stub.APK_PATH)
            self.assertEqual((status, served), (200, apk.read_bytes()))
            self.assertEqual(
                headers.get("Content-Type"), "application/vnd.android.package-archive"
            )
        self.client.post("/smoke/control", {"offer_apk": None})
        status, _, _ = self.client.get(smoke_stub.APK_PATH)
        self.assertEqual(status, 404)

    def test_the_shells_own_request_is_answered_as_the_plant_does(self):
        status, _ = self.client.post(
            f"{smoke_stub.PREFIX}/tablet-shell", {"device_id": DEVICE}
        )
        self.assertEqual(status, 401)
        self.client.get("/station")
        status, body = self.client.post(
            f"{smoke_stub.PREFIX}/tablet-shell", {"device_id": DEVICE}
        )
        self.assertEqual((status, body["detail"]), (404, smoke_stub.NO_SUCH_TABLET))
        self.client.post(f"{smoke_stub.PREFIX}/tablet-beat", beat_body())
        status, body = self.client.post(
            f"{smoke_stub.PREFIX}/tablet-shell", {"device_id": DEVICE}
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"], {"commands": [], "pin": None, "shell": None})
        asks = self.state.snapshot()["shell_asks"]
        self.assertEqual([a["status"] for a in asks], [401, 404, 200])
        status, body = self.client.post(
            f"{smoke_stub.PREFIX}/tablet-beat/commands/c1/ack",
            {"device_id": DEVICE, "status": "done"},
        )
        self.assertEqual(status, 404)

    def test_a_command_is_handed_once_and_its_ack_is_taken(self):
        self.client.get("/station")
        ask = f"{smoke_stub.PREFIX}/tablet-shell"
        _, quiet = self.client.post(f"{smoke_stub.PREFIX}/w1_0/tablet", beat_body())
        status, _ = self.client.post("/smoke/control", {"command": "reboot"})
        self.assertEqual(status, 400)
        self.client.post("/smoke/control", {"command": "open_tablet", "minutes": 1})
        _, waits = self.client.post(f"{smoke_stub.PREFIX}/w1_0/tablet", beat_body())
        self.assertNotEqual(quiet["data"]["shell_mark"], waits["data"]["shell_mark"])
        body = {"device_id": DEVICE, "ap": None}
        command = {"id": "smoke-1", "kind": "open_tablet", "minutes": 1}
        self.assertEqual(self.client.post(ask, body)[1]["data"]["commands"], [command])
        self.assertEqual(self.client.post(ask, body)[1]["data"]["commands"], [])
        self.assertEqual(self.state.snapshot()["shell_asks"][-1]["body"], body)
        status, _ = self.client.post(
            f"{smoke_stub.PREFIX}/tablet-beat/commands/smoke-1/ack",
            {"device_id": DEVICE, "status": "done", "error": ""},
        )
        self.assertEqual(status, 200)
        state = self.state.snapshot()
        self.assertTrue(smoke_stub.acked_reading(state, "open_tablet", 1)[0])
        self.assertFalse(smoke_stub.acked_reading(state, "open_tablet", 2)[0])
        self.assertFalse(smoke_stub.acked_reading(state, "retire_kiosk", 1)[0])

    def test_a_beat_takes_the_access_point_in_any_shape(self):
        self.client.get("/station")
        for ap in (None, {"state": "ok", "id": "00:13:10:85:fe:01"}, "nonsense", 5):
            status, _ = self.client.post(
                f"{smoke_stub.PREFIX}/tablet-beat", {**beat_body(), "ap": ap}
            )
            self.assertEqual(status, 200, ap)

    def test_the_screen_follows_the_harness(self):
        self.client.get("/station")
        until = "2030-01-01T00:00:00+00:00"
        self.client.post(
            "/smoke/control", {"screen": "off", "until": until, "by_schedule": False}
        )
        _, body = self.client.post(f"{smoke_stub.PREFIX}/tablet-beat", beat_body())
        screen = body["data"]["screen"]
        self.assertEqual(
            (screen["want"], screen["until"], screen["by_schedule"]),
            ("off", until, False),
        )
        self.assertEqual(body["data"]["bound"], smoke_stub.TABLE)
        self.client.post("/smoke/control", {"screen": "on"})
        _, body = self.client.post(f"{smoke_stub.PREFIX}/tablet-beat", beat_body())
        self.assertEqual(
            (body["data"]["screen"]["want"], body["data"]["screen"]["until"]),
            ("on", None),
        )

    def test_the_gate_probes_are_handed_on_a_table_page_twice(self):
        _, reply = self.client.post(
            "/smoke/info", {"call": "hello", "path": "/station", "info": {}}
        )
        self.assertEqual(reply, {})
        replies = [
            self.client.post(
                "/smoke/info", {"call": "info", "path": "/station/w1_0", "info": {}}
            )[1]
            for _ in range(3)
        ]
        self.assertEqual(
            replies,
            [{"probe": smoke_stub.PROBES[0]}, {"probe": smoke_stub.PROBES[1]}, {}],
        )
        self.assertEqual(self.state.snapshot()["probes_given"], 2)

    def test_a_document_outside_the_station_is_kept_as_seen(self):
        status, _, _ = self.client.get("/panel")
        self.assertEqual(status, 404)
        paths = [r["path"] for r in self.state.snapshot()["requests"]]
        self.assertIn("/panel", paths)

    def test_a_site_that_is_down_answers_nobody_but_the_harness(self):
        self.client.get("/station")
        self.client.post("/smoke/control", {"down": True})
        beat = f"{smoke_stub.PREFIX}/w1_0/tablet"
        for ask in (
            lambda: self.client.get("/station/w1_0"),
            lambda: self.client.post("/smoke/info", {"call": "hello", "path": "/"}),
            lambda: self.client.post(beat, beat_body()),
        ):
            with self.assertRaises(OSError):
                ask()
        status, raw, _ = self.client.get("/smoke/state")
        state = json.loads(raw)
        self.assertEqual((status, state["down"], state["beats"]), (200, True, []))
        self.assertEqual(
            [(u["method"], u["path"], u.get("call")) for u in state["unanswered"]],
            [
                ("GET", "/station/w1_0", None),
                ("POST", "/smoke/info", "hello"),
                ("POST", beat, None),
            ],
        )
        self.client.post("/smoke/control", {"down": False})
        self.assertEqual(self.client.post(beat, beat_body())[0], 200)

    def test_a_digit_the_page_took_is_read_while_the_site_is_down(self):
        self.client.post("/smoke/control", {"down": True})
        self.assertFalse(smoke_stub.typed_reading(self.state.snapshot())[0])
        with self.assertRaises(OSError):
            self.client.post("/smoke/key", {})
        self.assertTrue(smoke_stub.typed_reading(self.state.snapshot())[0])
        self.assertFalse(smoke_stub.typed_reading(self.state.snapshot(), 1)[0])
        self.assertIn('post("/smoke/key"', smoke_stub.PAGE)

    def test_the_pin_reaches_the_shell_as_the_sites_record(self):
        self.client.post("/smoke/control", {"pin": "482913"})
        record = self.state.pin
        self.assertEqual(set(record), {"salt", "hash", "iterations"})
        digest = hashlib.pbkdf2_hmac(
            "sha256", b"482913", bytes.fromhex(record["salt"]), record["iterations"]
        )
        self.assertEqual(record["hash"], digest.hex())
        core = "kiosk-android/core/src/main/kotlin/ua/net/svarog/kiosk/core/PinDoor.kt"
        floor = re.search(
            r"MIN_ITERATIONS = ([\d_]+)", (ROOT / core).read_text(encoding="utf-8")
        )
        self.assertGreaterEqual(record["iterations"], int(floor[1].replace("_", "")))
        self.client.post("/smoke/control", {"pin": None})
        self.assertIsNone(self.state.pin)

    def test_the_browser_may_keep_the_station_page_only_when_told(self):
        def cache(path: str) -> list[str]:
            return self.client.get(path)[2].get_all("Cache-Control")

        self.assertEqual(cache("/station"), ["no-store"])
        self.client.post("/smoke/control", {"keep_page": True})
        self.assertEqual(cache("/station"), ["max-age=86400"])
        self.assertEqual(cache("/station/w1_0"), ["no-store"])
        self.assertEqual(cache("/smoke/state"), ["no-store"])
        self.assertEqual(self.state.snapshot()["kept_pages"], 1)
        # Why the smoke plays it: the plant's worker answers `/station` without the site.
        config = (ROOT / "Frontend" / "vite.config.ts").read_text(encoding="utf-8")
        denied = config.split("navigateFallbackDenylist: [", 1)[1].split("]", 1)[0]
        self.assertNotIn("station", denied)

    def test_the_page_script_is_well_formed(self):
        page = smoke_stub.PAGE % {"prefix": smoke_stub.PREFIX}
        self.assertNotIn("%(", page)
        self.assertIn('var PREFIX = "/api/v1/production/station";', page)
        self.assertTrue(re.search(r"/\^\\/station\\/\(\[A-Za-z0-9_-\]\+\)\$/", page))


def _info(**over) -> dict:
    info = {
        "version": "1.0.0",
        "version_code": 1,
        "device_id": DEVICE,
        "charge": 100,
        "scanner": {"present": False},
        "locked": True,
        "device_owner": True,
    }
    info.update(over)
    return info


def _state(info: dict | None = None, battery: int | None = 100, **over) -> dict:
    info = info if info is not None else _info()
    state = {
        "infos": [
            {"at": "t", "body": {"call": "info", "path": "/station/w1_0", "info": info}}
        ],
        "beats": [
            {"at": "t", "table": "w1_0", "body": {**beat_body(), "battery": battery}}
        ],
        "requests": [],
        "probes_given": 2,
        "shell_asks": [
            {"status": 401, "cookie": False, "body": {"device_id": DEVICE, "ap": None}}
        ],
        "apk_served": 0,
    }
    state.update(over)
    return state


class Readings(unittest.TestCase):
    def test_table_reading_needs_every_field_and_agreement(self):
        holds, detail = smoke_stub.table_reading(_state())
        self.assertTrue(holds, detail)
        self.assertIn("scanner.present=False", detail)
        for broken, word in (
            (_info(version=""), "version"),
            (_info(device_id="short"), "device_id"),
            (_info(charge=None), "charge"),
            (_info(charge=True), "charge"),
            (_info(scanner={}), "scanner.present"),
        ):
            holds, detail = smoke_stub.table_reading(_state(broken))
            self.assertFalse(holds)
            self.assertIn(word, detail)
        holds, detail = smoke_stub.table_reading(_state(battery=50))
        self.assertEqual(
            (holds, detail), (False, "missing or wrong: the beat's battery")
        )
        # «Т-17a»: an absent key fails on either road; a null does not.
        for field in ("ap", "battery_status"):
            silent = _state()
            del silent["beats"][0]["body"][field]
            holds, detail = smoke_stub.table_reading(silent)
            self.assertEqual(
                (holds, detail), (False, f"missing or wrong: the beat's {field}")
            )
        for asks in ([], [{"status": 200, "body": {"device_id": DEVICE}}]):
            holds, detail = smoke_stub.table_reading(_state(shell_asks=asks))
            self.assertFalse(holds)
            self.assertIn("the shell's own request's ap", detail)
        home_only = _state()
        home_only["infos"][0]["body"]["path"] = "/station"
        self.assertFalse(smoke_stub.table_reading(home_only)[0])
        self.assertFalse(smoke_stub.table_reading(_state(beats=[]))[0])

    def test_gate_reading(self):
        self.assertTrue(smoke_stub.gate_reading(_state())[0])
        self.assertFalse(smoke_stub.gate_reading(_state(probes_given=1))[0])
        leaked = _state(requests=[{"method": "POST", "path": "/panel", "cookie": True}])
        holds, detail = smoke_stub.gate_reading(leaked)
        self.assertFalse(holds)
        self.assertIn("POST /panel", detail)

    def test_version_and_served_readings(self):
        self.assertTrue(smoke_stub.version_reading(_state(_info(version_code=2)), 2)[0])
        self.assertFalse(smoke_stub.version_reading(_state(), 2)[0])
        self.assertFalse(smoke_stub.served_reading(_state())[0])
        asked = _state(shell_asks=[{"status": 200, "cookie": True}], apk_served=1)
        self.assertTrue(smoke_stub.served_reading(asked)[0])
        no_cookie = _state(shell_asks=[{"status": 401, "cookie": False}], apk_served=1)
        self.assertFalse(smoke_stub.served_reading(no_cookie)[0])

    def test_kept_and_offline_readings(self):
        self.assertFalse(smoke_stub.kept_reading(_state())[0])
        self.assertTrue(smoke_stub.kept_reading(_state(kept_pages=1))[0])

        hello = {"method": "POST", "path": "/smoke/info", "call": "hello"}
        beat = {"method": "POST", "path": f"{smoke_stub.PREFIX}/w1_0/tablet"}
        page = {"method": "GET", "path": "/station/w1_0"}
        for unanswered, holds in (
            ([hello, beat], True),
            ([beat, {**hello, "call": "info"}], False),
            ([hello, beat, page], False),
            ([], False),
        ):
            reading = smoke_stub.offline_reading(_state(unanswered=unanswered))
            self.assertEqual(reading[0], holds, reading[1])

    def test_the_middle_of_a_button_in_a_window_dump(self):
        window = (
            '<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0">'
            '<node text="" bounds="[0,0][1280,800]">'
            '<node text="Не знімати" bounds="[500,600][780,660]" />'
            "</node></hierarchy>"
        )
        self.assertEqual(smoke_stub.centre(window, "Не знімати"), (640, 630))
        capitals = window.replace("Не знімати", "НЕ ЗНІМАТИ")
        self.assertEqual(smoke_stub.centre(capitals, "Не знімати"), (640, 630))
        self.assertIsNone(smoke_stub.centre(window, "Повторити"))
        self.assertIsNone(smoke_stub.centre("ERROR: could not get idle state.", "x"))

    def test_crashes_are_ours_only(self):
        lines = [
            "12-10 10:00:00.000  901  901 E AndroidRuntime: FATAL EXCEPTION: main",
            "12-10 10:00:00.000  901  901 E AndroidRuntime: Process: com.android.other, PID: 901",
            "12-10 10:00:01.000  902  902 E AndroidRuntime: FATAL EXCEPTION: main",
            "12-10 10:00:01.000  902  902 E AndroidRuntime: Process: ua.net.svarog.kiosk, PID: 902",
            "12-10 10:00:02.000  500  520 E ActivityManager: ANR in ua.net.svarog.kiosk (ua.net.svarog.kiosk/.KioskActivity)",
            "12-10 10:00:03.000  500  520 E ActivityManager: ANR in ua.net.svarog.kioskother",
        ]
        found = smoke_stub.crashes("ua.net.svarog.kiosk", lines)
        self.assertEqual(len(found), 2)
        self.assertIn("FATAL EXCEPTION", found[0])
        self.assertIn("ANR in ua.net.svarog.kiosk (", found[1])
        self.assertEqual(smoke_stub.crashes("ua.net.svarog.kiosk", lines[:2]), [])

    def test_a_crash_is_told_whole_with_the_words_before_it(self):
        lines = [
            "12-10 10:00:00.800  500  520 I ActivityManager: Force stopping ua.net.svarog.kiosk appid=10101: pkg removed",
            "12-10 10:00:00.900  902  902 I PrometheyaKiosk: start after BOOT_COMPLETED",
            "12-10 10:00:00.950  500  520 I ActivityManager: somebody else's line",
            "12-10 10:00:01.000  902  902 E AndroidRuntime: FATAL EXCEPTION: main",
            "12-10 10:00:01.000  902  902 E AndroidRuntime: Process: ua.net.svarog.kiosk, PID: 902",
            "12-10 10:00:01.000  902  902 E AndroidRuntime: java.lang.IllegalStateException: why",
            "12-10 10:00:01.000  902  902 E AndroidRuntime: \tat ua.net.svarog.kiosk.Where",
            "12-10 10:00:01.100  902  902 I Process : Sending signal. PID: 902 SIG: 9",
        ]
        self.assertEqual(
            smoke_stub.crash_story("ua.net.svarog.kiosk", lines),
            [*lines[:2], *lines[3:7]],
        )

    def test_a_crash_story_keeps_the_cause_among_frames_and_repeats(self):
        # The shape of run 34: Android asks for HOME again and again while the package is
        # replaced, then starts a process with the old APK's path.
        ours = "ua.net.svarog.kiosk"
        replaced = f"12-10 10:00:00.100  500  520 I PackageManager: Update package {ours} code path from /old to /new"
        refused = [
            f"12-10 10:00:00.{200 + i}  500  520 E ActivityManager: Failure starting process {ours}"
            for i in range(40)
        ]
        cause = "12-10 10:00:01.000  902  902 E ResourcesManager: failed to add asset path '/old/base.apk'"
        frames = [
            "12-10 10:00:01.000  902  902 E ResourcesManager: \tat android.app.Where"
        ] * 40
        crash = [
            "12-10 10:00:01.100  902  902 E AndroidRuntime: FATAL EXCEPTION: main",
            f"12-10 10:00:01.100  902  902 E AndroidRuntime: Process: {ours}, PID: 902",
            "12-10 10:00:01.100  902  902 E AndroidRuntime: \tat android.app.ActivityThread",
        ]
        self.assertEqual(
            smoke_stub.crash_story(ours, [replaced, *refused, cause, *frames, *crash]),
            [replaced, refused[-1], cause, *crash],
        )

    OURS = "ua.net.svarog.kiosk"

    def race_log(self) -> list[str]:
        """The race as run 34 showed it, with made-up paths and numbers."""
        root = "12-10 10:00:"
        return [
            f"{root}00.100  500  520 I PackageManager: Update package {self.OURS} code path from /data/app/old to /data/app/new; Retain data and using new",
            f"{root}00.700  500  520 I ActivityManager: Start proc 902:{self.OURS}/u0a101 for top-activity",
            f"{root}00.800  902  902 W System  : ClassLoader referenced unknown path: /data/app/old/base.apk",
            f"{root}00.801  902  902 E ResourcesManager: failed to add asset path '/data/app/old/base.apk'",
            f"{root}00.900  902  902 E AndroidRuntime: FATAL EXCEPTION: main",
            f"{root}00.900  902  902 E AndroidRuntime: Process: {self.OURS}, PID: 902",
            f"{root}00.900  902  902 E AndroidRuntime: java.lang.NullPointerException: Attempt to invoke virtual method 'android.content.res.Configuration android.content.res.Resources.getConfiguration()' on a null object reference",
            f"{root}00.900  902  902 E AndroidRuntime: \tat android.app.ActivityThread.handleBindApplication(ActivityThread.java:6880)",
            f"{root}00.900  902  902 E AndroidRuntime: \tat java.lang.reflect.Method.invoke(Native Method)",
            f"{root}00.950  500  520 I ActivityManager: Start proc 903:{self.OURS}/u0a101 for broadcast",
            f"{root}01.000  903  903 D nativeloader: Configuring clns-6 for other apk /data/app/new/base.apk.",
            f"{root}02.400  500  520 I ActivityTaskManager: Displayed {self.OURS}/.KioskActivity for user 0: +1s",
        ]

    def test_androids_own_race_is_let_through_and_said(self):
        allowed, detail = smoke_stub.replaced_home_race(self.OURS, self.race_log())
        self.assertTrue(allowed, detail)
        self.assertIn("SEEN: Android's own race", detail)
        self.assertIn("a new process 0.050 s later", detail)
        self.assertIn("on the glass 1.5 s later", detail)
        # The crash buffer repeats the same crash: it is still one.
        log = self.race_log()
        self.assertTrue(smoke_stub.replaced_home_race(self.OURS, log + log[4:9])[0])

    def test_anything_but_the_whole_race_stays_red(self):
        log = self.race_log()
        # Each line of the signature and of the return is needed.
        for i in (0, 2, 3, 6, 7, 9, 10, 11):
            allowed, detail = smoke_stub.replaced_home_race(
                self.OURS, log[:i] + log[i + 1 :]
            )
            self.assertFalse(allowed, log[i])
            self.assertNotIn("SEEN", detail)
        changed = {
            "a class of ours in the stack": (
                8,
                "java.lang.reflect.Method.invoke",
                f"{self.OURS}.KioskApp.onCreate",
            ),
            "another missing file": (3, "/data/app/old/", "/data/app/other/"),
            "an update of another path": (
                0,
                "from /data/app/old ",
                "from /data/app/elder ",
            ),
            "another null": (
                6,
                "Resources.getConfiguration()",
                "Resources.getAssets()",
            ),
            "another exception": (6, "NullPointerException", "IllegalStateException"),
            "the old version again": (10, "/data/app/new/", "/data/app/old/"),
            "back after five seconds": (11, "10:00:02.400", "10:00:06.000"),
        }
        for what, (i, old, new) in changed.items():
            self.assertIn(old, log[i], what)
            other = [*log[:i], log[i].replace(old, new), *log[i + 1 :]]
            self.assertFalse(smoke_stub.replaced_home_race(self.OURS, other)[0], what)
        # Twice in a run, or beside a crash of our own, is not «once».
        again = [line.replace("10:00:", "10:09:") for line in log]
        self.assertFalse(smoke_stub.replaced_home_race(self.OURS, log + again)[0])
        own = "12-10 10:05:00.000  904  904 E AndroidRuntime: "
        crash = [own + "FATAL EXCEPTION: main", f"{own}Process: {self.OURS}, PID: 904"]
        self.assertFalse(smoke_stub.replaced_home_race(self.OURS, log + crash)[0])
        self.assertFalse(smoke_stub.replaced_home_race(self.OURS, crash)[0])

    def test_the_race_command_answers_by_its_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "logcat.txt"
            for lines, code in ((self.race_log(), 0), (self.race_log()[1:], 1)):
                log.write_text("\n".join(lines), encoding="utf-8")
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(
                        smoke_stub.main(["race", self.OURS, str(log)]), code
                    )

    def test_restrictions_are_read_where_the_platform_keeps_them(self):
        wanted = ["no_safe_boot", "no_add_user", "disallow_config_private_dns"]
        # Android 14's `dumpsys device_policy`, as the first CI run printed it.
        engine = (
            "  Enabled Device Admins (User 0, provisioningState: 3):\n"
            "    ua.net.svarog.kiosk/.AdminReceiver:\n"
            "      userRestrictions:\n"
            "        null\n"
            "      defaultEnabledRestrictionsAlreadySet={}\n"
        )
        # Android 14's `dumpsys user`, cut from the second CI run: the user's
        # own block, then the device-wide one under «Device properties:».
        users = (
            "Users:\n"
            "  UserInfo{0:null:4c13} serialNo=0 isPrimary=true\n"
            "    Restrictions:\n"
            "      no_sms\n"
            "    Device policy restrictions:\n"
            "      no_add_user\n"
            "    Effective restrictions:\n"
            "      no_sms\n"
            "      no_add_user\n"
            "      no_safe_boot\n"
            "      disallow_config_private_dns\n"
            "    UserProperties:\n"
            "        mPropertiesPresent=0\n"
            "\n"
            "Device properties:\n"
            "  Device policy global restrictions:\n"
            "    no_safe_boot\n"
            "    disallow_config_private_dns\n"
            "  Guest restrictions:\n"
            "    no_sms\n"
            "    no_factory_reset\n"
        )
        holds, detail = smoke_stub.restriction_reading(wanted, engine, users)
        self.assertTrue(holds, detail)
        self.assertIn("all 3 set by the device owner", detail)
        # The older header for the user's own block.
        local = users.replace(
            "Device policy restrictions:", "Device policy local restrictions:"
        )
        self.assertTrue(smoke_stub.restriction_reading(wanted, engine, local)[0])
        # Android 13 and older: the admin's own line carries them.
        older = engine.replace(
            "        null\n", "        no_safe_boot\n        no_add_user\n"
        )
        holds, _ = smoke_stub.restriction_reading(wanted[:2], older, "")
        self.assertTrue(holds)
        # A restriction the system set, not the owner, does not count.
        holds, detail = smoke_stub.restriction_reading(["no_sms"], engine, users)
        self.assertFalse(holds)
        # One the owner never set is named.
        holds, detail = smoke_stub.restriction_reading(
            wanted + ["no_factory_reset"], engine, users
        )
        self.assertFalse(holds)
        self.assertEqual(detail, "not set by the device owner: no_factory_reset")
        # Neither dump names the owner's: the effective list decides, and says so.
        holds, detail = smoke_stub.restriction_reading(
            ["no_safe_boot"],
            engine,
            "    Effective restrictions:\n      no_safe_boot\n",
        )
        self.assertTrue(holds)
        self.assertIn("effective", detail)
        self.assertFalse(smoke_stub.restriction_reading([], engine, users)[0])

    def test_the_command_line_answers_by_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps(_state()), encoding="utf-8")
            self.assertEqual(smoke_stub.main(["read", "table", str(path)]), 0)
            self.assertEqual(smoke_stub.main(["read", "version", str(path), "2"]), 1)
            log = Path(tmp) / "logcat-1.txt"
            log.write_text("nothing here\n", encoding="utf-8")
            self.assertEqual(
                smoke_stub.main(["crashes", "ua.net.svarog.kiosk", str(log)]), 0
            )


if __name__ == "__main__":
    unittest.main()
