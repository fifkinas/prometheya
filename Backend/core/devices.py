"""Every device a station PC reports: what is kept of it, how it is recognised,
and what kind of thing it is («С-2», 27.09.2026).

Pure, like `core/print_roles.py`: no session, no clock, no I/O. The agent is
the least trusted of the three identity classes on the factory LAN, and these
functions are the whole of what its device list is allowed to become -- the
strings are cut, the identifiers are shape-checked, and anything that does not
fit is dropped rather than repaired, because a device this server cannot name
is one nobody can act on.

The agent 1.1 walks `/sys/bus/usb/devices` and `/sys/class/drm` and sends one
dict per device. A USB device:

    {"bus_path": "1-1.3", "vendor_id": "195f", "product_id": "0001",
     "manufacturer": "GODEX", "product": "G500", "serial": "254607F6",
     "interfaces": [{"class": "07", "protocol": "02"}]}

A connected display:

    {"connector": "HDMI-A-1", "enabled": true, "mode": "1920x1080"}
"""

import hashlib
import ipaddress
import json
import re

KIND_PRINTER = "printer"
KIND_SCANNER = "scanner"
KIND_HID = "hid"
KIND_DISPLAY = "display"
KIND_OTHER = "other"
KINDS = (KIND_PRINTER, KIND_SCANNER, KIND_HID, KIND_DISPLAY, KIND_OTHER)

# The only vendor this plant's label printers come from. A Godex is a printer
# whatever interface class its firmware announces.
GODEX_VENDOR = "195f"

# USB interface classes, as the kernel spells them in `bInterfaceClass`.
USB_CLASS_HID = "03"
USB_CLASS_PRINTER = "07"
# `bInterfaceProtocol` of a boot-protocol HID interface: 01 a keyboard, 02 a
# mouse. A wedge scanner is a keyboard to the kernel, and nothing in sysfs
# tells it from an office one -- which is why a person promotes it once.
HID_PROTOCOL_KEYBOARD = "01"

# Bounds on what one poll may carry. Thirty-two is a PC with every port used
# twice over through hubs; eighty characters is longer than any product string
# the plant's devices have.
MAX_DEVICES = 32
MAX_TEXT = 80
MAX_INTERFACES = 8
MAX_KIOSK_UNITS = 8
# Ten years: an uptime above it is a number the agent made up.
MAX_UPTIME_SECONDS = 10 * 365 * 24 * 3600
# «ПГ-3a»: the PC's wired cards, the agent's own four.
MAX_NET = 4
NET_WAKE_ARMED = "armed"
NET_WAKE_OFF = "off"
NET_WAKE_UNKNOWN = "unknown"
NET_WAKE_WORDS = (NET_WAKE_ARMED, NET_WAKE_OFF, NET_WAKE_UNKNOWN)

_HEX4 = re.compile(r"^[0-9a-f]{4}$")
_HEX2 = re.compile(r"^[0-9a-f]{2}$")
_BUS_PATH = re.compile(r"^[0-9]{1,3}-[0-9.]{1,32}$")
_CONNECTOR = re.compile(r"^[A-Za-z0-9-]{1,32}$")
# The same shape as a workplace code (`production_service._WORKPLACE_CODE_RE`);
# empty is the single-instance kiosk unit.
_KIOSK_UNIT = re.compile(r"^[0-9a-z_]{0,16}$")
# A Linux interface name (IFNAMSIZ less the NUL), and a MAC as the agent and
# `waker` spell it: lower case, colons.
_NET_NAME = re.compile(r"^[a-z0-9]{1,15}$")
_MAC = re.compile(r"^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$")


def _text(value: object, limit: int = MAX_TEXT) -> str:
    """A string the panel can print: printable characters only, cut to length."""
    if value is None:
        return ""
    return "".join(ch for ch in str(value) if ch.isprintable()).strip()[:limit]


def clean_net(raw: object) -> list[dict] | None:
    """What is kept of the agent's wired cards («ПГ-3a»); None when it sent no list.

    None is an agent below 1.2, which never said; `[]` is a 1.2 agent on a PC
    with no wired card it could name. Each entry is checked alone and dropped
    alone -- one odd card must not cost the PC the card it is woken by -- and
    the fifth and later are cut.
    """
    if not isinstance(raw, list):
        return None
    kept: list[dict] = []
    for item in raw[: MAX_NET * 4]:
        entry = _net_entry(item)
        if entry is not None and entry["mac"] not in {e["mac"] for e in kept}:
            kept.append(entry)
        if len(kept) == MAX_NET:
            break
    return kept


def _net_entry(item: object) -> dict | None:
    if not isinstance(item, dict):
        return None
    name = item.get("name")
    mac = item.get("mac")
    wake = item.get("wake")
    if not (isinstance(name, str) and _NET_NAME.match(name)):
        return None
    if not (isinstance(mac, str) and _MAC.match(mac)):
        return None
    if wake not in NET_WAKE_WORDS:
        return None
    # A card with no address is dropped too: the PC polls through the card that
    # has one, and that is the card the hall's broadcast reaches.
    ipv4 = item.get("ipv4")
    prefix = item.get("prefix")
    if not isinstance(ipv4, str) or len(ipv4) > 15:
        return None
    try:
        address = ipaddress.IPv4Address(ipv4)
    except ValueError:
        return None
    if not (isinstance(prefix, int) and not isinstance(prefix, bool) and 0 <= prefix <= 32):
        return None
    return {"name": name, "mac": mac, "ipv4": str(address), "prefix": prefix, "wake": wake}


def net_network(entry: dict) -> str | None:
    """«192.168.0.0/24» for a card `clean_net` kept; None for anything else."""
    try:
        return str(ipaddress.IPv4Network(f"{entry['ipv4']}/{entry['prefix']}", strict=False))
    except (KeyError, TypeError, ValueError):
        return None


def clean_station(raw: object) -> dict | None:
    """The PC's own facts, or None for an agent that sends none (1.0)."""
    if not isinstance(raw, dict):
        return None
    raw_uptime = raw.get("uptime_seconds")
    uptime: int | None = None
    if (
        isinstance(raw_uptime, int | float)
        and not isinstance(raw_uptime, bool)
        and 0 <= raw_uptime <= MAX_UPTIME_SECONDS
    ):
        uptime = int(raw_uptime)
    units_raw = raw.get("kiosk_units")
    units: list[str] = []
    if isinstance(units_raw, list):
        for unit in units_raw:
            if isinstance(unit, str) and _KIOSK_UNIT.match(unit) and unit not in units:
                units.append(unit)
            if len(units) == MAX_KIOSK_UNITS:
                break
    facts: dict = {
        "hostname": _text(raw.get("hostname")),
        "uptime_seconds": uptime,
        "kiosk_units": units,
    }
    net = clean_net(raw.get("net"))
    if net is not None:
        facts["net"] = net
    update = clean_self_update(raw.get("self_update"))
    if update is not None:
        facts["self_update"] = update
    return facts


# «ПГ-6b», P-175 «The wire»: what an agent of 1.3 says about its own update
# path -- the installer generation root wrote, the versions that did not start
# on this PC, the state directory's free space. Bounded like every other fact.
MAX_GENERATION = 99
MAX_FAILED_VERSIONS = 8
MAX_FREE_KB = 10**9
_VERSION = re.compile(r"^[0-9]{1,4}(?:\.[0-9]{1,4}){0,3}$")


def clean_self_update(raw: object) -> dict | None:
    """`{generation, failed, free_kb}`, or None for an agent that does not update itself.

    None when the generation is missing or not a number: without it the PC
    cannot be told apart from one that has no launcher, and such a PC never
    gets an offer. A bad entry in `failed` is dropped alone; a missing
    `free_kb` is None.
    """
    if not isinstance(raw, dict):
        return None
    generation = raw.get("generation")
    if not (
        isinstance(generation, int)
        and not isinstance(generation, bool)
        and 0 <= generation <= MAX_GENERATION
    ):
        return None
    failed: list[str] = []
    failed_raw = raw.get("failed")
    if isinstance(failed_raw, list):
        for item in failed_raw[: MAX_FAILED_VERSIONS * 4]:
            if isinstance(item, str) and _VERSION.match(item) and item not in failed:
                failed.append(item)
            if len(failed) == MAX_FAILED_VERSIONS:
                break
    free_raw = raw.get("free_kb")
    free_kb = (
        int(free_raw)
        if isinstance(free_raw, int)
        and not isinstance(free_raw, bool)
        and 0 <= free_raw <= MAX_FREE_KB
        else None
    )
    return {"generation": generation, "failed": failed, "free_kb": free_kb}


def _interfaces(raw: object) -> list[dict]:
    kept: list[dict] = []
    if not isinstance(raw, list):
        return kept
    for item in raw[:MAX_INTERFACES]:
        if not isinstance(item, dict):
            continue
        cls = str(item.get("class") or "").lower()
        protocol = str(item.get("protocol") or "").lower()
        if _HEX2.match(cls):
            kept.append({"class": cls, "protocol": protocol if _HEX2.match(protocol) else ""})
    return kept


def clean_devices(raw: object) -> list[dict] | None:
    """What is kept of the agent's device list; None when there is no list.

    None and `[]` are different answers: None is an agent 1.0 that reports only
    its printer, and syncing it would mark every device of the PC absent; `[]`
    is a 1.1 agent on a PC with nothing plugged in, which is a fact.
    """
    if raw is None:
        return None
    if not isinstance(raw, list):
        return []
    kept: list[dict] = []
    for item in raw[:MAX_DEVICES]:
        if not isinstance(item, dict):
            continue
        if "connector" in item:
            connector = str(item.get("connector") or "")
            if _CONNECTOR.match(connector):
                kept.append(
                    {
                        "connector": connector,
                        "enabled": bool(item.get("enabled", True)),
                        "mode": _text(item.get("mode"), 32),
                    }
                )
            continue
        vendor = str(item.get("vendor_id") or "").lower()
        product_id = str(item.get("product_id") or "").lower()
        if not (_HEX4.match(vendor) and _HEX4.match(product_id)):
            continue
        bus_path = str(item.get("bus_path") or "")
        if not _BUS_PATH.match(bus_path):
            bus_path = ""
        serial = _text(item.get("serial"))
        if not serial and not bus_path:
            # Neither a serial nor a port: two such devices of one model would
            # share a key, and one of them would be reported absent forever.
            continue
        kept.append(
            {
                "bus_path": bus_path,
                "vendor_id": vendor,
                "product_id": product_id,
                "manufacturer": _text(item.get("manufacturer")),
                "product": _text(item.get("product")),
                "serial": serial,
                "interfaces": _interfaces(item.get("interfaces")),
            }
        )
    return kept


# The first agent release that sends `station` and `devices`. Below it the PC
# reports its one printer and nothing else, and the panel says so instead of
# listing no devices as if there were none.
DEVICES_SINCE_VERSION = (1, 1)


# The first release that reports its wired cards (`station.net`) and relays a
# wake for a neighbour («ПГ-3a»). Below it the PC is never woken from the panel.
NET_SINCE_VERSION = (1, 2)


def _at_least(agent_version: str | None, since: tuple[int, int]) -> bool:
    parts: list[int] = []
    for piece in (agent_version or "").split(".")[:3]:
        if not piece.isascii() or not piece.isdigit():
            break
        parts.append(int(piece))
    return bool(parts) and tuple(parts) >= since


def reports_devices(agent_version: str | None) -> bool:
    """Whether an agent of this version reports its devices (and takes commands)."""
    return _at_least(agent_version, DEVICES_SINCE_VERSION)


def reports_net(agent_version: str | None) -> bool:
    """Whether an agent of this version reports its cards and relays a wake."""
    return _at_least(agent_version, NET_SINCE_VERSION)


def is_display(device: dict) -> bool:
    return "connector" in device


def device_key(device: dict) -> str:
    """How a device is recognised from one poll to the next.

    By serial when it has one, so a Godex moved to another port stays the same
    row. By port when it has none -- a wedge scanner usually has none, and
    moving it makes a new row and leaves the old one absent, which the panel
    says in so many words.
    """
    if is_display(device):
        return f"drm:{device['connector']}"
    vendor, product = device["vendor_id"], device["product_id"]
    if device.get("serial"):
        return f"usb:{vendor}:{product}:{device['serial']}"
    return f"usb:{device['bus_path']}:{vendor}:{product}"


def classify(device: dict) -> str:
    """The kind the kernel's own words allow -- never `scanner`.

    A scanner is decided by a person (`hid` promoted once) or remembered by
    model; the kernel cannot tell a wedge from a keyboard, and guessing would
    wake a foreman for an office keyboard pulled out at lunch.
    """
    if is_display(device):
        return KIND_DISPLAY
    interfaces = device.get("interfaces") or []
    if device.get("vendor_id") == GODEX_VENDOR or any(
        i["class"] == USB_CLASS_PRINTER for i in interfaces
    ):
        return KIND_PRINTER
    if any(
        i["class"] == USB_CLASS_HID and i["protocol"] == HID_PROTOCOL_KEYBOARD for i in interfaces
    ):
        return KIND_HID
    return KIND_OTHER


def inventory_hash(devices: list[dict]) -> str:
    """One fingerprint for the whole list, independent of order and key order.

    A poll whose fingerprint equals the last one writes no device row: a
    hundred PCs polling every 25 seconds then cost one UPDATE each.
    """
    canonical = sorted(json.dumps(d, sort_keys=True, ensure_ascii=False) for d in devices)
    return hashlib.sha1(json.dumps(canonical).encode(), usedforsecurity=False).hexdigest()
