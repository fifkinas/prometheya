"""«ПГ-3a»: the agent's wired cards and its relay, the `waker` sidecar, `clean_net`.

Nothing here touches a network: the agent's send and the waker's send are
replaced by recorders, the interface table is a list, and the socket tests bind
a Unix socket in a temporary folder. Every MAC is made up (`02:00:00:…`, the
locally administered range), never a card of the plant.
"""

from __future__ import annotations

import json
import re
import socket
import threading
from pathlib import Path
from typing import Any

import pytest

from core.devices import MAX_NET, clean_net, clean_station
from station_agent import agent
from waker import __main__ as waker

MAC_A = "02:00:00:00:00:0a"
MAC_B = "02:00:00:00:00:0b"
NOWHERE = Path("/nonexistent/prometheya-test")


# --- one packet, built twice ------------------------------------------------------


def test_the_agent_and_the_waker_build_the_same_102_bytes():
    expected = b"\xff" * 6 + bytes.fromhex("02000000000a") * 16

    assert agent.magic_packet(MAC_A) == expected
    assert waker.magic_packet(MAC_A) == expected
    assert len(expected) == 102


# --- the agent's cards ------------------------------------------------------------


class FakeCards(agent.Inventory):
    """A sysfs tree in a temporary folder; the addresses come from a dict."""

    def __init__(self, root: Path, addresses: dict[str, tuple[str, int]]) -> None:
        super().__init__(NOWHERE, NOWHERE, NOWHERE, root)
        self.addresses = addresses

    def ipv4(self, name: str) -> tuple[str, int] | None:
        return self.addresses.get(name)


def _card(root: Path, name: str, mac: str, wakeup: str | None, wireless: bool = False) -> None:
    card = root / name
    (card / "device" / "power").mkdir(parents=True)
    (card / "address").write_text(mac + "\n")
    if wakeup is not None:
        (card / "device" / "power" / "wakeup").write_text(wakeup + "\n")
    if wireless:
        (card / "wireless").mkdir()


def test_net_lists_wired_cards_with_their_wake_word_and_skips_wireless(tmp_path):
    _card(tmp_path, "enp1s0", MAC_A, "enabled")
    _card(tmp_path, "enp2s0", MAC_B, "disabled")
    _card(tmp_path, "enp3s0", "02:00:00:00:00:0c", None)
    _card(tmp_path, "wlp4s0", "02:00:00:00:00:0d", "enabled", wireless=True)
    (tmp_path / "lo").mkdir()  # virtual: no `device` link
    inventory = FakeCards(tmp_path, {"enp1s0": ("192.168.0.21", 24)})

    cards = inventory.net()

    assert cards == [
        {"name": "enp1s0", "mac": MAC_A, "ipv4": "192.168.0.21", "prefix": 24, "wake": "armed"},
        {"name": "enp2s0", "mac": MAC_B, "ipv4": None, "prefix": None, "wake": "off"},
        {
            "name": "enp3s0",
            "mac": "02:00:00:00:00:0c",
            "ipv4": None,
            "prefix": None,
            "wake": "unknown",
        },
    ]
    # The server keeps the card it can place on a network, and drops the rest alone.
    assert clean_net(cards) == [cards[0]]


def test_a_pc_without_sysfs_reports_no_card():
    assert agent.Inventory(NOWHERE, NOWHERE, NOWHERE, NOWHERE).net() == []


class Relay(agent.Station):
    def __init__(self) -> None:
        super().__init__(
            None,  # type: ignore[arg-type]
            agent.Device(agent.MOCK_DEVICE),
            "k",
            agent.Inventory(NOWHERE, NOWHERE, NOWHERE, NOWHERE),
        )
        self.sent: list[bytes] = []
        self.pauses = 0

    def _send_wake(self, packet: bytes) -> None:
        self.sent.append(packet)

    def _wake_pause(self) -> None:
        self.pauses += 1


def test_a_wake_list_sends_three_copies_per_mac_and_skips_a_malformed_one():
    relay = Relay()

    done = relay.wake([{"mac": MAC_A}, {"mac": "not-a-mac"}, {"mac": "01:00:5e:00:00:01"}, {}])

    assert done == 1
    assert relay.sent == [agent.magic_packet(MAC_A)] * 3
    assert relay.pauses == 2


def test_a_sixth_mac_is_dropped():
    relay = Relay()
    entries = [{"mac": f"02:00:00:00:00:{n:02x}"} for n in range(1, 7)]

    assert relay.wake(entries) == agent.MAX_WAKE == 5
    assert len(relay.sent) == 15
    assert agent.magic_packet("02:00:00:00:00:06") not in relay.sent


def test_an_answer_without_wake_sends_nothing():
    relay = Relay()

    assert relay.wake(None) == 0
    assert relay.sent == []


def test_a_poll_answer_with_wake_is_relayed_before_the_next_poll():
    class Transport:
        def __init__(self) -> None:
            self.calls = 0

        def post(self, path: str, payload: dict, key: Any = None, timeout: float = 0.0):
            self.calls += 1
            return 200, {"status": "success", "data": {"jobs": [], "wake": [{"mac": MAC_B}]}}

    relay = Relay()
    relay.transport = Transport()  # type: ignore[assignment]
    relay._run = lambda argv: (0, "", "")  # type: ignore[method-assign]

    relay.poll_once()

    assert relay.sent == [agent.magic_packet(MAC_B)] * 3


# --- clean_station keeps `net` --------------------------------------------------------


def _entry(n: int, **over: Any) -> dict:
    entry = {
        "name": f"enp{n}s0",
        "mac": f"02:00:00:00:01:{n:02x}",
        "ipv4": f"192.168.0.{20 + n}",
        "prefix": 24,
        "wake": "armed",
    }
    entry.update(over)
    return entry


def test_clean_station_keeps_a_valid_net():
    facts = {"hostname": "station-1", "uptime_seconds": 5, "kiosk_units": [], "net": [_entry(1)]}

    assert clean_station(facts)["net"] == [_entry(1)]


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "ENP1S0"},
        {"name": "a" * 16},
        {"mac": "02:00:00:00:01"},
        {"mac": "02:00:00:00:01:0A"},
        {"ipv4": "192.168.0.300"},
        {"ipv4": "not an address"},
        {"prefix": 33},
        {"prefix": True},
        {"wake": "maybe"},
    ],
)
def test_a_malformed_entry_is_dropped_alone(bad: dict):
    facts = {"hostname": "s", "net": [_entry(1, **bad), _entry(2)]}

    assert clean_station(facts)["net"] == [_entry(2)]


def test_a_fifth_entry_is_cut():
    kept = clean_net([_entry(n) for n in range(1, 7)])

    assert kept is not None
    assert len(kept) == MAX_NET == 4


def test_a_report_without_net_stores_none():
    assert "net" not in clean_station({"hostname": "s", "kiosk_units": []})


# --- the arming row (row 13 of robustness.sh) -------------------------------------

ROBUSTNESS = Path(__file__).resolve().parents[2] / "scripts" / "station-kiosk" / "robustness.sh"


@pytest.mark.skipif(not ROBUSTNESS.is_file(), reason="scripts/ is not in this checkout")
def test_the_arming_row_writes_a_drop_in_and_never_a_link_file_of_its_own():
    """An own .link replaces the distro default, the card loses its name, the box
    is off the network until somebody comes with a keyboard (P-168 D6.2)."""
    script = ROBUSTNESS.read_text(encoding="utf-8")

    assert "WAKE_DIR=/etc/systemd/network/99-default.link.d" in script
    assert 'WAKE_FILE="$WAKE_DIR/50-prometheya-wake.conf"' in script
    assert "WakeOnLan=magic" in script
    written = re.findall(r"/etc/systemd/network/[^\s\"']*", script)
    assert written and all(p.startswith("/etc/systemd/network/99-default.link.d") for p in written)
    assert not re.search(r"/etc/systemd/network/[^/\s\"']*\.link\b(?!\.d)", script)
    assert "udevadm test-builtin net_setup_link" in script
    assert "reboot the box between shifts" in script


# --- waker ------------------------------------------------------------------------

UP_BRD = waker.IFF_UP | waker.IFF_BROADCAST
HALL = waker.Interface("enp2s0", UP_BRD, "192.168.0.255", "255.255.255.0")
WIFI = waker.Interface("wlp1s0", UP_BRD, "10.1.255.255", "255.255.0.0")
TABLE = [
    waker.Interface("lo", waker.IFF_UP | waker.IFF_LOOPBACK, None, "255.0.0.0"),
    waker.Interface("tun0", UP_BRD | waker.IFF_POINTOPOINT, "10.9.0.255", "255.255.255.0"),
    waker.Interface("eno9", waker.IFF_UP, "10.8.0.255", "255.255.255.0"),
    waker.Interface("docker0", UP_BRD, "172.17.255.255", "255.255.0.0"),
    waker.Interface("br-1a2b", UP_BRD, "172.18.255.255", "255.255.0.0"),
    waker.Interface("veth12", UP_BRD, "172.19.255.255", "255.255.0.0"),
    waker.Interface("wg_client", UP_BRD, "10.7.0.255", "255.255.255.0"),
    HALL,
    WIFI,
]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def a_waker(table: list | None = None) -> tuple[waker.Waker, list[tuple[bytes, str]], Clock]:
    rows = TABLE if table is None else table
    sent: list[tuple[bytes, str]] = []
    clock = Clock()
    w = waker.Waker(
        interfaces=lambda: rows,
        send=lambda packet, brd: sent.append((packet, brd)),
        clock=clock,
        sleep=lambda seconds: None,
    )
    return w, sent, clock


def _line(request: Any) -> bytes:
    return json.dumps(request).encode()


def test_ping_lists_the_networks_a_wired_and_a_wifi_card_are_on():
    w, sent, _ = a_waker()

    assert w.answer(_line({"v": 1, "op": "ping"})) == {
        "ok": True,
        "nets": ["10.1.0.0/16", "192.168.0.0/24"],
    }
    assert sent == []


def test_the_interface_filter_skips_loopback_tunnels_bridges_and_the_unbroadcastable():
    assert [i.name for i in TABLE if not waker.skipped(i)] == ["enp2s0", "wlp1s0"]


def test_a_wake_sends_three_copies_to_port_9_of_every_networks_broadcast():
    w, sent, _ = a_waker()

    answer = w.answer(_line({"v": 1, "op": "wake", "mac": MAC_A}))

    assert answer == {"ok": True, "sent": 3, "nets": ["10.1.0.0/16", "192.168.0.0/24"]}
    one_burst = [(waker.magic_packet(MAC_A), b) for b in ("10.1.255.255", "192.168.0.255")]
    assert sent == one_burst * 3
    assert waker.WAKE_PORT == 9


@pytest.mark.parametrize(
    ("line", "error"),
    [
        (b"x" * 257, waker.ERROR_LINE_TOO_LONG),
        (b"{not json", waker.ERROR_BAD_JSON),
        (b"[1]", waker.ERROR_BAD_JSON),
        (_line({"v": 2, "op": "ping"}), waker.ERROR_VERSION),
        (_line({"v": True, "op": "ping"}), waker.ERROR_VERSION),
        (_line({"v": 1, "op": "shutdown"}), waker.ERROR_UNKNOWN_OP),
        (_line({"v": 1, "op": "wake", "mac": "01:00:5e:00:00:01"}), waker.ERROR_BAD_MAC),
        (_line({"v": 1, "op": "wake", "mac": "ff:ff:ff:ff:ff:ff"}), waker.ERROR_BAD_MAC),
        (_line({"v": 1, "op": "wake", "mac": "00:00:00:00:00:00"}), waker.ERROR_BAD_MAC),
        (_line({"v": 1, "op": "wake", "mac": "02:00:00:00"}), waker.ERROR_BAD_MAC),
    ],
)
def test_every_refusal(line: bytes, error: str):
    w, sent, _ = a_waker()

    assert w.answer(line) == {"ok": False, "error": error}
    assert sent == []


def test_the_same_mac_within_five_seconds_is_refused():
    w, _, clock = a_waker()
    w.wake(MAC_A)
    clock.now += 4.9

    assert w.wake(MAC_A) == {"ok": False, "error": waker.ERROR_SAME_MAC}
    clock.now += 0.2
    assert w.wake(MAC_A)["ok"] is True


def test_more_than_twenty_bursts_a_second_are_refused():
    w, _, _ = a_waker()
    answers = [w.wake(f"02:00:00:00:02:{n:02x}") for n in range(21)]

    assert all(a["ok"] for a in answers[:20])
    assert answers[20] == {"ok": False, "error": waker.ERROR_TOO_MANY}


def test_no_broadcast_network_is_said():
    w, sent, _ = a_waker([TABLE[0]])

    assert w.wake(MAC_A) == {"ok": False, "error": waker.ERROR_NO_NETWORK}
    assert sent == []


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="a Unix socket")
def test_a_stale_socket_file_is_replaced_and_the_socket_answers_one_line(tmp_path):
    path = str(tmp_path / "wake.sock")
    Path(path).write_text("stale")
    w, _, _ = a_waker()
    server = threading.Thread(target=waker.serve, args=(path, w, 1), daemon=True)
    server.start()
    for _ in range(500):
        if Path(path).exists() and not Path(path).is_file():
            break
        threading.Event().wait(0.01)

    answer = waker.ask({"v": 1, "op": "ping"}, path=path)

    server.join(timeout=5)
    assert answer == {"ok": True, "nets": ["10.1.0.0/16", "192.168.0.0/24"]}
    assert Path(path).stat().st_mode & 0o777 == waker.SOCKET_MODE
