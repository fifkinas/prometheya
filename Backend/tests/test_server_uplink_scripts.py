"""The plant server's cable cutover and its Wi-Fi fallback do what P-171 decided («И-11a»).

`scripts/server/` is bash that drives NetworkManager on the plant server, which
these tests never touch. What they pin, with nmcli, ip, logger, systemctl and
the rest replaced by stubs on PATH that keep a small fake network state:

  * the dispatcher reads only up/down on eno1 and wlp1s0, changes only the
    ZAKARPATTIA profile, keeps .109 on one card (cable up -> Wi-Fi down; Wi-Fi
    up beside the cable -> Wi-Fi down; cable down -> Wi-Fi up), is quiet when
    nothing needs doing, and brings nothing up during a shutdown;
  * to_cable.sh refuses before its first change when the cable has no
    carrier, a ufw rule names wlp1s0, or the Wi-Fi profile is not a manual
    .109; on success the wired profile carries the Wi-Fi profile's own address,
    gateway and DNS, the dispatcher is installed and Wi-Fi's autoconnect stays
    on; a cable that does not reach the gateway is the full rollback.

The scripts are not in the backend image, so inside the container these skip;
CI runs them from the checkout.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "scripts" / "server"
DISPATCHER = "50-prometheya-uplink"

pytestmark = pytest.mark.skipif(
    not (SERVER / "to_cable.sh").is_file(), reason="scripts/server is not in this checkout"
)


def _find_bash() -> str | None:
    """Git Bash on Windows (System32's bash.exe is WSL, a different machine), bash elsewhere."""
    candidates: list[Path] = []
    if sys.platform == "win32":
        for root in (
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            r"C:\Program Files (x86)",
        ):
            candidates.append(Path(root) / "Git" / "bin" / "bash.exe")
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


BASH = _find_bash()
needs_bash = pytest.mark.skipif(BASH is None, reason="no bash on this machine")


def _bash_path(path: Path) -> str:
    """The path as bash reads it: /c/Users/... under Git Bash, unchanged elsewhere."""
    text = path.as_posix()
    if sys.platform == "win32" and re.match(r"^[A-Za-z]:/", text):
        return "/" + text[0].lower() + text[2:]
    return text


# The fake network lives in $FAKE_STATE: <iface>.addr holds the card's address,
# <iface>.link marks a carrier, wifi.active / wired.active the active profiles,
# prof/<name>/<field> each profile's settings as nmcli -g prints them.
FAKE_NMCLI = """#!/bin/bash
printf 'nmcli %s\\n' "$*" >> "$FAKE_CALLS"
S="$FAKE_STATE"
if [ "$1" = --wait ]; then shift 2; fi
if [ "$1" = -t ]; then
    [ -e "$S/wifi.active" ] && echo ZAKARPATTIA
    [ -e "$S/wired.active" ] && echo "Wired connection 1"
    exit 0
fi
if [ "$1" = -g ]; then
    [ -f "$S/prof/$5/$2" ] && cat "$S/prof/$5/$2"
    exit 0
fi
name="$3"
case "$2:$name" in
    up:ZAKARPATTIA)
        [ "${FAKE_WIFI_UP_RC:-0}" = 0 ] || exit "$FAKE_WIFI_UP_RC"
        touch "$S/wifi.active"; echo 192.168.0.109 > "$S/wlp1s0.addr" ;;
    down:ZAKARPATTIA) rm -f "$S/wifi.active" "$S/wlp1s0.addr" ;;
    "up:Wired connection 1")
        touch "$S/wired.active"
        if [ -n "${FAKE_CABLE_ADDR:-}" ]; then echo "$FAKE_CABLE_ADDR" > "$S/eno1.addr"; fi ;;
    "down:Wired connection 1") rm -f "$S/wired.active" "$S/eno1.addr" ;;
    mod:*)
        shift 3
        mkdir -p "$S/prof/$name"
        while [ $# -ge 2 ]; do printf '%s' "$2" > "$S/prof/$name/$1"; shift 2; done ;;
esac
exit 0
"""
FAKE_IP = """#!/bin/bash
S="$FAKE_STATE"
dev="${*: -1}"
case "$*" in
    *"addr show"*)
        if [ -f "$S/$dev.addr" ]; then
            printf '2: %s    inet %s/24 brd 192.168.0.255 scope global %s\\n' "$dev" "$(cat "$S/$dev.addr")" "$dev"
        fi ;;
    *"link show"*)
        if [ -e "$S/$dev.link" ]; then f=BROADCAST,MULTICAST,UP,LOWER_UP; else f=NO-CARRIER,BROADCAST,MULTICAST,UP; fi
        printf '2: %s: <%s> mtu 1500\\n' "$dev" "$f" ;;
esac
exit 0
"""
FAKE_SYSTEMCTL = """#!/bin/bash
printf 'systemctl %s\\n' "$*" >> "$FAKE_CALLS"
case "$1" in
    is-system-running) echo "${FAKE_SYSTEM:-running}" ;;
    is-enabled) echo "${FAKE_DISPATCHER_UNIT:-enabled}" ;;
esac
exit 0
"""
FAKE_RECORDER = """#!/bin/bash
printf '%s %s\\n' "$(basename "$0")" "$*" >> "$FAKE_CALLS"
"""
FAKE_INSTALL = """#!/bin/bash
printf 'install %s\\n' "$*" >> "$FAKE_CALLS"
cp "${@: -2:1}" "${@: -1}"
"""
FAKE_ID = """#!/bin/bash
echo "${FAKE_UID:-0}"
"""
FAKE_UFW = """#!/bin/bash
echo "Status: active"
printf '%s' "${FAKE_UFW_RULES:-}"
"""
FAKE_CURL = """#!/bin/bash
printf 'curl %s\\n' "$*" >> "$FAKE_CALLS"
printf '%s' "${FAKE_HEALTH:-200}"
"""
FAKE_DIG = """#!/bin/bash
echo "${FAKE_DNS:-192.168.0.109}"
"""
FAKE_PING = """#!/bin/bash
printf 'ping %s\\n' "$*" >> "$FAKE_CALLS"
exit "${FAKE_PING_RC:-0}"
"""
FAKE_NM = """#!/bin/bash
printf '%s\\n' "[main]" "plugins=ifupdown,keyfile" "${FAKE_NM_CONFIG:-}"
"""


class Server:
    """A fake plant server in tmp_path: the stubs, the network state, the two scripts."""

    def __init__(self, tmp_path: Path):
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.state = tmp_path / "state"
        self.state.mkdir()
        self.calls = tmp_path / "calls.txt"
        self.calls.write_text("")
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.dispatch_dir = tmp_path / "dispatcher.d"
        self.dispatch_dir.mkdir()
        for name in ("to_cable.sh", DISPATCHER):
            (self.home / name).write_bytes((SERVER / name).read_bytes())
        for name, body in (
            ("nmcli", FAKE_NMCLI),
            ("ip", FAKE_IP),
            ("systemctl", FAKE_SYSTEMCTL),
            ("logger", FAKE_RECORDER),
            ("arping", FAKE_RECORDER),
            ("sleep", FAKE_RECORDER),
            ("install", FAKE_INSTALL),
            ("id", FAKE_ID),
            ("ufw", FAKE_UFW),
            ("curl", FAKE_CURL),
            ("dig", FAKE_DIG),
            ("ping", FAKE_PING),
            ("NetworkManager", FAKE_NM),
        ):
            stub = self.bin / name
            stub.write_bytes(body.encode())
            stub.chmod(0o755)
        # Today's server: Wi-Fi active on a manual .109, the wired profile on DHCP.
        self.profile(
            "ZAKARPATTIA",
            {
                "connection.id": "ZAKARPATTIA",
                "ipv4.method": "manual",
                "ipv4.addresses": "192.168.0.109/24",
                "ipv4.gateway": "192.168.0.1",
                "ipv4.dns": "192.168.0.1,1.1.1.1",
                "connection.autoconnect": "yes",
            },
        )
        self.profile(
            "Wired connection 1",
            {
                "connection.id": "Wired connection 1",
                "ipv4.method": "auto",
                "ipv4.addresses": "",
                "ipv4.gateway": "",
                "ipv4.dns": "",
                "ipv4.dad-timeout": "-1",
                "connection.autoconnect": "yes",
            },
        )
        self.wifi_on()

    def profile(self, name: str, fields: dict[str, str]) -> None:
        folder = self.state / "prof" / name
        folder.mkdir(parents=True, exist_ok=True)
        for field, value in fields.items():
            (folder / field).write_bytes(value.encode())

    def field(self, name: str, field: str) -> str:
        return (self.state / "prof" / name / field).read_text()

    def wifi_on(self) -> None:
        (self.state / "wifi.active").touch()
        (self.state / "wlp1s0.addr").write_text("192.168.0.109\n")
        (self.state / "wlp1s0.link").touch()

    def wifi_off(self) -> None:
        for name in ("wifi.active", "wlp1s0.addr"):
            (self.state / name).unlink(missing_ok=True)

    def cable(self, addr: str | None = "192.168.0.109", carrier: bool = True) -> None:
        if carrier:
            (self.state / "eno1.link").touch()
        else:
            (self.state / "eno1.link").unlink(missing_ok=True)
        if addr:
            (self.state / "eno1.addr").write_text(addr + "\n")
            (self.state / "wired.active").touch()
        else:
            (self.state / "eno1.addr").unlink(missing_ok=True)
            (self.state / "wired.active").unlink(missing_ok=True)

    def holds(self, iface: str) -> bool:
        addr = self.state / f"{iface}.addr"
        return addr.is_file() and addr.read_text().strip() == "192.168.0.109"

    @property
    def wifi_active(self) -> bool:
        return (self.state / "wifi.active").exists()

    def run(self, script: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        environ = dict(os.environ)
        path = f"{_bash_path(self.bin)}:/usr/bin:/bin:/usr/sbin:/sbin"
        environ.update(
            UPLINK_PATH=path,
            TO_CABLE_PATH=path,
            TO_CABLE_DISPATCHER_DIR=_bash_path(self.dispatch_dir),
            FAKE_STATE=_bash_path(self.state),
            FAKE_CALLS=_bash_path(self.calls),
        )
        environ.update(env)
        assert BASH is not None
        return subprocess.run(  # noqa: S603 — our own script under a bash found above
            [BASH, _bash_path(self.home / script), *args],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env=environ,
            timeout=120,
        )

    def calls_of(self, tool: str) -> list[str]:
        return [line for line in self.calls.read_text().splitlines() if line.startswith(tool + " ")]

    def nm_writes(self) -> list[str]:
        """The nmcli calls that change something: mod, up, down."""
        return [
            c for c in self.calls_of("nmcli") if re.search(r" (con|connection) (mod|up|down) ", c)
        ]

    def log(self) -> str:
        return (self.home / "to_cable.txt").read_text()


@pytest.fixture
def server(tmp_path: Path) -> Server:
    return Server(tmp_path)


# --- The dispatcher ---------------------------------------------------------


@needs_bash
@pytest.mark.parametrize("iface", ["docker0", "br-3f2a9c1d", "veth1a2b3c", "wg_client", "lo"])
@pytest.mark.parametrize("action", ["up", "down"])
def test_the_dispatcher_ignores_every_other_interface(server: Server, iface: str, action: str):
    server.wifi_off()
    server.cable(addr=None, carrier=False)
    assert server.run(DISPATCHER, iface, action).returncode == 0
    assert server.calls.read_text() == ""


@needs_bash
@pytest.mark.parametrize("action", ["dhcp4-change", "connectivity-change", "pre-up", "reapply"])
def test_the_dispatcher_ignores_every_other_action(server: Server, action: str):
    server.wifi_off()
    server.cable(addr=None, carrier=False)
    assert server.run(DISPATCHER, "eno1", action).returncode == 0
    assert server.calls.read_text() == ""


@needs_bash
def test_cable_up_with_the_address_takes_wifi_down(server: Server):
    server.cable()
    assert server.run(DISPATCHER, "eno1", "up").returncode == 0
    assert not server.wifi_active
    assert server.nm_writes() == ["nmcli --wait 10 connection down ZAKARPATTIA"]
    assert server.calls_of("systemctl") == ["systemctl try-restart dnsmasq.service"]
    assert server.calls_of("arping") == ["arping -q -U -c 2 -I eno1 192.168.0.109"]
    (line,) = server.calls_of("logger")
    assert line.startswith("logger -t prometheya-uplink -- cable up with 192.168.0.109 on eno1")


@needs_bash
def test_cable_up_twice_acts_once(server: Server):
    server.cable()
    server.run(DISPATCHER, "eno1", "up")
    server.run(DISPATCHER, "eno1", "up")
    assert len(server.nm_writes()) == 1
    assert len(server.calls_of("logger")) == 1


@needs_bash
def test_cable_up_on_another_address_leaves_wifi_alone(server: Server):
    server.cable(addr="192.0.2.50")
    server.run(DISPATCHER, "eno1", "up")
    assert server.wifi_active
    assert server.nm_writes() == []
    assert server.calls_of("logger") == []


@needs_bash
def test_wifi_up_beside_the_cable_goes_down_again(server: Server):
    server.cable()
    server.run(DISPATCHER, "wlp1s0", "up")
    assert not server.wifi_active
    assert server.holds("eno1")
    assert server.nm_writes() == ["nmcli --wait 10 connection down ZAKARPATTIA"]
    assert server.calls_of("arping") == ["arping -q -U -c 2 -I eno1 192.168.0.109"]
    (line,) = server.calls_of("logger")
    assert "taken down again" in line


@needs_bash
def test_wifi_up_without_the_cable_stays_and_moves_the_dns(server: Server):
    server.cable(addr=None, carrier=False)
    server.run(DISPATCHER, "wlp1s0", "up")
    assert server.wifi_active
    assert server.nm_writes() == []
    assert server.calls_of("systemctl") == ["systemctl try-restart dnsmasq.service"]
    assert server.calls_of("arping") == ["arping -q -U -c 2 -I wlp1s0 192.168.0.109"]
    (line,) = server.calls_of("logger")
    assert "Wi-Fi carries 192.168.0.109" in line


@needs_bash
def test_cable_down_brings_wifi_up(server: Server):
    server.wifi_off()
    server.cable(addr=None, carrier=False)
    server.run(DISPATCHER, "eno1", "down")
    assert server.wifi_active
    assert server.nm_writes() == ["nmcli --wait 0 connection up ZAKARPATTIA"]
    (line,) = server.calls_of("logger")
    assert line.endswith("cable down on eno1 - Wi-Fi profile ZAKARPATTIA brought up")


@needs_bash
def test_cable_down_with_wifi_already_up_does_nothing(server: Server):
    server.cable(addr=None, carrier=False)
    server.run(DISPATCHER, "eno1", "down")
    assert server.nm_writes() == []
    assert server.calls_of("logger") == []


@needs_bash
def test_cable_down_during_a_shutdown_brings_nothing_up(server: Server):
    server.wifi_off()
    server.cable(addr=None, carrier=False)
    server.run(DISPATCHER, "eno1", "down", FAKE_SYSTEM="stopping")
    assert not server.wifi_active
    assert server.nm_writes() == []


@needs_bash
def test_a_wifi_that_refuses_to_start_is_said(server: Server):
    server.wifi_off()
    server.cable(addr=None, carrier=False)
    server.run(DISPATCHER, "eno1", "down", FAKE_WIFI_UP_RC="4")
    (line,) = server.calls_of("logger")
    assert "refused to start" in line


@needs_bash
def test_the_cable_drop_and_return_end_on_one_card(server: Server):
    """D6 B then C, as NetworkManager would call the dispatcher."""
    server.wifi_off()
    server.cable()
    server.cable(addr=None, carrier=False)
    server.run(DISPATCHER, "eno1", "down")
    server.run(DISPATCHER, "wlp1s0", "up")
    assert server.holds("wlp1s0") and not server.holds("eno1")
    server.cable()
    server.run(DISPATCHER, "eno1", "up")
    server.run(DISPATCHER, "wlp1s0", "down")
    assert server.holds("eno1") and not server.holds("wlp1s0")
    profiles = {re.sub(r".* (up|down) ", "", c) for c in server.nm_writes()}
    assert profiles == {"ZAKARPATTIA"}


# --- to_cable.sh ------------------------------------------------------------


@needs_bash
def test_to_cable_refuses_without_a_carrier(server: Server):
    server.cable(addr=None, carrier=False)
    assert server.run("to_cable.sh").returncode == 1
    assert "REFUSED: eno1 has no link" in server.log()
    assert server.nm_writes() == []


@needs_bash
def test_to_cable_refuses_a_firewall_rule_on_wlp1s0(server: Server):
    server.cable(addr=None)
    rules = "22/tcp on wlp1s0              ALLOW       192.168.0.0/24\n"
    assert server.run("to_cable.sh", FAKE_UFW_RULES=rules).returncode == 1
    assert "REFUSED: a firewall rule is tied to wlp1s0" in server.log()
    assert "22/tcp on wlp1s0" in server.log()
    assert server.nm_writes() == []


@needs_bash
def test_to_cable_refuses_a_wifi_profile_without_the_manual_address(server: Server):
    server.cable(addr=None)
    server.profile("ZAKARPATTIA", {"ipv4.method": "auto", "ipv4.addresses": ""})
    assert server.run("to_cable.sh").returncode == 1
    assert "is 'auto  gw 192.168.0.1', not a manual 192.168.0.109/24" in server.log()
    assert server.nm_writes() == []


@needs_bash
def test_to_cable_refuses_a_dead_site_before_the_move(server: Server):
    server.cable(addr=None)
    assert server.run("to_cable.sh", FAKE_HEALTH="502").returncode == 1
    assert "health answers '502' before the move" in server.log()
    assert server.nm_writes() == []


@needs_bash
def test_to_cable_refuses_a_config_that_ignores_the_carrier(server: Server):
    server.cable(addr=None)
    assert server.run("to_cable.sh", FAKE_NM_CONFIG="ignore-carrier=*").returncode == 1
    assert "sets 'ignore-carrier=*'" in server.log()
    assert server.nm_writes() == []


@needs_bash
def test_to_cable_moves_the_address_and_keeps_the_fallback(server: Server):
    server.cable(addr=None)
    done = server.run("to_cable.sh", FAKE_CABLE_ADDR="192.168.0.109")
    assert done.returncode == 0, server.log()
    assert server.holds("eno1") and not server.wifi_active
    wired = {
        f: server.field("Wired connection 1", f)
        for f in ("ipv4.method", "ipv4.addresses", "ipv4.gateway", "ipv4.dns", "ipv4.dad-timeout")
    }
    assert wired == {
        "ipv4.method": "manual",
        "ipv4.addresses": "192.168.0.109/24",
        "ipv4.gateway": "192.168.0.1",
        "ipv4.dns": "192.168.0.1,1.1.1.1",
        "ipv4.dad-timeout": "0",
    }
    # D5: Wi-Fi is not switched off for good; the dispatcher is the repository's file.
    assert server.field("ZAKARPATTIA", "connection.autoconnect") == "yes"
    installed = server.dispatch_dir / DISPATCHER
    assert installed.read_bytes() == (SERVER / DISPATCHER).read_bytes()
    assert any("-o root -g root -m 0755" in c for c in server.calls_of("install"))
    assert "systemctl restart dnsmasq" in server.calls_of("systemctl")
    assert server.log().rstrip().endswith("brings it back if the cable drops"), server.log()


@needs_bash
def test_to_cable_rolls_back_when_the_cable_misses_the_gateway(server: Server):
    server.cable(addr=None)
    done = server.run("to_cable.sh", FAKE_CABLE_ADDR="192.168.0.109", FAKE_PING_RC="1")
    assert done.returncode == 2, server.log()
    assert "ROLLBACK: the cable did not carry 192.168.0.109" in server.log()
    assert server.holds("wlp1s0") and server.wifi_active and not server.holds("eno1")
    assert server.field("Wired connection 1", "ipv4.method") == "auto"
    assert server.field("Wired connection 1", "ipv4.addresses") == ""
    assert server.field("Wired connection 1", "ipv4.dad-timeout") == "-1"
    assert not (server.dispatch_dir / DISPATCHER).exists()


@needs_bash
def test_to_cable_rolls_back_when_the_site_does_not_answer_on_the_cable(server: Server):
    server.cable(addr=None)
    # 200 before the move (the refusal reads it once), then nothing on the cable.
    counter = server.state / "health_calls"
    (server.bin / "curl").write_bytes(
        (
            "#!/bin/bash\n"
            f'n=$(cat "{_bash_path(counter)}" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "{_bash_path(counter)}"\n'
            'if [ "$n" = 1 ]; then printf 200; else printf 000; fi\n'
        ).encode()
    )
    done = server.run("to_cable.sh", FAKE_CABLE_ADDR="192.168.0.109")
    assert done.returncode == 2, server.log()
    assert "health answers '000' on the cable" in server.log()
    assert server.wifi_active and not server.holds("eno1")
    assert not (server.dispatch_dir / DISPATCHER).exists()
