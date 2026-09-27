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

_HEX4 = re.compile(r"^[0-9a-f]{4}$")
_HEX2 = re.compile(r"^[0-9a-f]{2}$")
_BUS_PATH = re.compile(r"^[0-9]{1,3}-[0-9.]{1,32}$")
_CONNECTOR = re.compile(r"^[A-Za-z0-9-]{1,32}$")
# The same shape as a workplace code (`production_service._WORKPLACE_CODE_RE`);
# empty is the single-instance kiosk unit.
_KIOSK_UNIT = re.compile(r"^[0-9a-z_]{0,16}$")


def _text(value: object, limit: int = MAX_TEXT) -> str:
    """A string the panel can print: printable characters only, cut to length."""
    if value is None:
        return ""
    return "".join(ch for ch in str(value) if ch.isprintable()).strip()[:limit]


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
    return {
        "hostname": _text(raw.get("hostname")),
        "uptime_seconds": uptime,
        "kiosk_units": units,
    }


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


def reports_devices(agent_version: str | None) -> bool:
    """Whether an agent of this version reports its devices (and takes commands)."""
    parts: list[int] = []
    for piece in (agent_version or "").split(".")[:3]:
        if not piece.isdigit():
            break
        parts.append(int(piece))
    return bool(parts) and tuple(parts) >= DEVICES_SINCE_VERSION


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
