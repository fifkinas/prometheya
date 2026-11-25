"""Print a sticker on a Godex plugged straight into this Windows laptop («НЛ-0»).

The owner keeps a spare Godex by the laptop so that a sticker can be printed and
judged here, not on the plant's floor (18.11.2026). The bytes come from the same
builders the plant prints with, so what leaves this head is the plant's label.

No driver and no print queue. Windows binds its own `usbprint` to any USB printer
and publishes a device path a program may open and write to; that path carries the
printer's USB serial, which is how a machine is told apart here.

From the repo root:

    python -I -B -X utf8 scripts/godex_bench.py list
    python -I -B -X utf8 scripts/godex_bench.py sticker small --roll 65x20x3
    python -I -B -X utf8 scripts/godex_bench.py sticker spec --font C --dry-run
    python -I -B -X utf8 scripts/godex_bench.py sticker spec --picture --roll 58x40x3
    python -I -B -X utf8 scripts/godex_bench.py sticker ruler --roll 58x40x3
    python -I -B -X utf8 scripts/godex_bench.py send job.ezpl

Each `sticker` leaves `<kind>.ezpl` and `<kind>.png` (the site's own preview) in
`--out`. `--dry-run` stops there and never touches the printer.

`--picture` («НЛ-1a», the spec sticker only) draws the sticker on this machine
the way a printer switched to «Малюнок (рівні поля)» gets it — one `Q` picture
from `services/label_draw.py` — and says how long the write took.
"""

from __future__ import annotations

import argparse
import ctypes
import re
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GODEX_VENDOR = "195f"
WRITE_CHUNK = 4096
WRITE_TIMEOUT_S = 30

DIGCF_PRESENT = 0x02
DIGCF_DEVICEINTERFACE = 0x10
ERROR_INSUFFICIENT_BUFFER = 122
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 1
FILE_SHARE_WRITE = 2
OPEN_EXISTING = 3
INVALID_HANDLE = wintypes.HANDLE(-1).value

DEVICE_PATH = re.compile(r"vid_([0-9a-f]{4})&pid_([0-9a-f]{4})[^#]*#([^#]+)#", re.IGNORECASE)


class BenchError(Exception):
    """A failure with its cause and repair, printed instead of a traceback."""


class Guid(ctypes.Structure):
    _fields_ = [
        ("data1", ctypes.c_ulong),
        ("data2", ctypes.c_ushort),
        ("data3", ctypes.c_ushort),
        ("data4", ctypes.c_ubyte * 8),
    ]


class InterfaceData(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("guid", Guid),
        ("flags", wintypes.DWORD),
        ("reserved", ctypes.c_size_t),
    ]


# GUID_DEVINTERFACE_USBPRINT, the class every `usbprint` device publishes.
USBPRINT = Guid(
    0x28D78FAD,
    0x5A12,
    0x11D1,
    (ctypes.c_ubyte * 8)(0xAE, 0x5B, 0x00, 0x00, 0xF8, 0x03, 0xA8, 0xC2),
)


def _setupapi() -> ctypes.WinDLL:
    api = ctypes.WinDLL("setupapi", use_last_error=True)
    api.SetupDiGetClassDevsW.restype = wintypes.HANDLE
    api.SetupDiGetClassDevsW.argtypes = [
        ctypes.POINTER(Guid),
        wintypes.LPCWSTR,
        wintypes.HWND,
        wintypes.DWORD,
    ]
    api.SetupDiEnumDeviceInterfaces.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.POINTER(Guid),
        wintypes.DWORD,
        ctypes.POINTER(InterfaceData),
    ]
    api.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(InterfaceData),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    api.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
    return api


def usb_printers() -> list[dict[str, str]]:
    """Every USB printer Windows sees right now, Godex or not."""
    api = _setupapi()
    devices = api.SetupDiGetClassDevsW(
        ctypes.byref(USBPRINT), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if devices == INVALID_HANDLE:
        raise BenchError(
            f"Windows refused the device list: {ctypes.WinError(ctypes.get_last_error())}"
        )
    found = []
    try:
        index = 0
        while True:
            data = InterfaceData(size=ctypes.sizeof(InterfaceData))
            if not api.SetupDiEnumDeviceInterfaces(
                devices, None, ctypes.byref(USBPRINT), index, ctypes.byref(data)
            ):
                return found
            index += 1
            needed = wintypes.DWORD()
            api.SetupDiGetDeviceInterfaceDetailW(
                devices, ctypes.byref(data), None, 0, ctypes.byref(needed), None
            )
            if ctypes.get_last_error() != ERROR_INSUFFICIENT_BUFFER:
                continue
            detail = ctypes.create_string_buffer(needed.value)
            # cbSize of SP_DEVICE_INTERFACE_DETAIL_DATA_W: 8 on 64-bit, 6 on 32-bit.
            wintypes.DWORD.from_buffer(detail).value = (
                8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            )
            if not api.SetupDiGetDeviceInterfaceDetailW(
                devices, ctypes.byref(data), detail, needed, None, None
            ):
                continue
            path = ctypes.wstring_at(ctypes.addressof(detail) + 4)
            match = DEVICE_PATH.search(path)
            vendor, product, serial = match.groups() if match else ("?", "?", "?")
            found.append(
                {
                    "path": path,
                    "vendor": vendor.lower(),
                    "product": product.lower(),
                    "serial": serial,
                }
            )
    finally:
        api.SetupDiDestroyDeviceInfoList(devices)


def plant_serials() -> set[str]:
    sys.path.insert(0, str(REPO / "Backend"))
    from core.printer_registry import BUILTIN_PRINTERS

    return {record.usb_serial.upper() for record in BUILTIN_PRINTERS.values()}


def pick_godex(serial: str | None) -> dict[str, str]:
    """The one Godex to print on; anything ambiguous is refused, not guessed."""
    godexes = [device for device in usb_printers() if device["vendor"] == GODEX_VENDOR]
    if serial:
        godexes = [device for device in godexes if device["serial"].upper() == serial.upper()]
    if not godexes:
        wanted = f" with serial {serial}" if serial else ""
        raise BenchError(
            f"No Godex{wanted} is connected. Plug its USB cable into this laptop and switch it on."
        )
    if len(godexes) > 1:
        names = ", ".join(device["serial"] for device in godexes)
        raise BenchError(f"Several Godex are connected ({names}): name one with --serial.")
    device = godexes[0]
    # A plant machine carries a production roll: only an explicit serial may reach it.
    if not serial and device["serial"].upper() in plant_serials():
        raise BenchError(
            f"Godex {device['serial']} is one of the plant's three printers. "
            "Pass --serial to print on it anyway."
        )
    return device


def write_raw(path: str, payload: bytes) -> None:
    """Send the job to the device, giving up when the printer stops taking bytes."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel.WriteFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_char_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(
        path,
        GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    if handle == INVALID_HANDLE:
        raise BenchError(
            f"Cannot open the printer: {ctypes.WinError(ctypes.get_last_error())}. "
            "Replug the USB cable; close any program printing to it."
        )
    failure: list[str] = []

    def pump() -> None:
        sent = 0
        while sent < len(payload):
            chunk = payload[sent : sent + WRITE_CHUNK]
            written = wintypes.DWORD()
            if not kernel.WriteFile(handle, chunk, len(chunk), ctypes.byref(written), None):
                failure.append(str(ctypes.WinError(ctypes.get_last_error())))
                return
            sent += written.value

    worker = threading.Thread(target=pump, daemon=True)
    worker.start()
    worker.join(WRITE_TIMEOUT_S)
    try:
        if worker.is_alive():
            kernel.CancelIoEx(handle, None)
            worker.join(5)
            raise BenchError(
                f"The printer took no data for {WRITE_TIMEOUT_S} s. "
                "Check the roll, the ribbon and that the head is closed."
            )
        if failure:
            raise BenchError(f"The write failed: {failure[0]}. Replug the USB cable and retry.")
    finally:
        kernel.CloseHandle(handle)


def bench_printer(
    kind_printer: str,
    roll: str | None,
    darkness: int | None,
    speed: int | None,
    print_mode: str = "text",
):
    """The plant's card for this sticker, with the roll that is really in the spare machine."""
    from core.printer_registry import BUILTIN_PRINTERS, PrinterRecord

    base = BUILTIN_PRINTERS[kind_printer]
    width, height, gap = base.width_mm, base.height_mm, base.gap_mm
    if roll:
        match = re.fullmatch(r"(\d+)x(\d+)x(\d+)", roll)
        if not match:
            raise BenchError(
                f"--roll wants WIDTHxHEIGHTxGAP in mm, for example 58x40x3, not {roll}."
            )
        width, height, gap = (int(value) for value in match.groups())
    return PrinterRecord(
        "bench",
        "bench",
        "",
        "MOCK",
        width,
        height,
        gap,
        darkness if darkness is not None else base.darkness,
        speed if speed is not None else base.speed,
        print_mode=print_mode,
    )


def parse_rows(pairs: list[str]) -> list[tuple[str, str]]:
    rows = []
    for pair in pairs:
        caption, separator, value = pair.partition("=")
        if not separator:
            raise BenchError(f"--row wants CAPTION=VALUE, not {pair}.")
        rows.append((caption.strip(), value.strip()))
    return rows


def build_sticker(args: argparse.Namespace):
    """The placed items and the job bytes, through the builders the plant prints with."""
    sys.path.insert(0, str(REPO / "Backend"))
    from services import label_render as render

    setting = render.TitleSetting(break_after=args.break_after, font=args.font)
    home = {
        "small": "batteries",
        "box": "batteries",
        "spec": "spec",
        "unit": "spec",
        "people": "people",
        "badge": "people",
        "ruler": "spec",
    }[args.kind]
    if args.picture and args.kind != "spec":
        raise BenchError("--picture draws the spec sticker only so far («НЛ-1a»).")
    mode = "picture" if args.picture else "text"
    printer = bench_printer(home, args.roll, args.darkness, args.speed, mode)
    copies = args.copies
    if args.picture:
        # Before `printer_service`, whose import wants a DATABASE_URL: the
        # drawn sticker needs only the engine and the vendored font.
        from services import label_draw

        rows = render.rows_from_pairs(parse_rows(args.row))
        drawn = label_draw.draw_spec(args.name, rows, printer, setting)
        return printer, drawn, label_draw.picture_job(drawn.image, printer, copies)
    from services import printer_service as service

    if args.kind == "small":
        items = service.battery_small_items(args.name, args.weight, args.date, args.unit, setting)
        return printer, items, render.ezpl_items([items] * copies, printer, extra="^I8\r\n")
    if args.kind == "box":
        items = service.box_items(args.name, args.units, args.date, setting)
        return printer, items, render.ezpl_items([items] * copies, printer)
    if args.kind == "spec":
        rows = render.rows_from_pairs(parse_rows(args.row))
        items = render.plan_items(render.plan_label(args.name, rows, printer, setting))
        return printer, items, render.ezpl_items([items] * copies, printer)
    if args.kind == "unit":
        items = render.unit_qr_items(args.serial_text, args.name, args.date, printer, title=setting)
        return printer, items, render.ezpl_items([items] * copies, printer, trailer=False)
    if args.kind == "people":
        text, x = service.worker_label_text(args.code, args.role)
        items = service.worker_label_items(text, x, 1)
        labels = [service.worker_label_items(text, x, n + 1) for n in range(copies)]
        return printer, items, render.ezpl_items(labels, printer)
    if args.kind == "badge":
        items = render.badge_items(args.code, args.person, printer)
        return printer, items, render.ezpl_items([items] * copies, printer, trailer=False)
    items = service.ruler_items(printer)
    return printer, items, render.ezpl_items([items], printer)


def command_list(_: argparse.Namespace) -> None:
    printers = usb_printers()
    if not printers:
        print("No USB printer is connected.")
    for device in printers:
        make = "Godex" if device["vendor"] == GODEX_VENDOR else f"vendor {device['vendor']}"
        print(f"{make}  serial {device['serial']}  {device['path']}")


def command_send(args: argparse.Namespace) -> None:
    device = pick_godex(args.serial)
    payload = Path(args.file).read_bytes()
    write_raw(device["path"], payload)
    print(f"Sent {len(payload)} bytes to Godex {device['serial']}.")


def run_sticker(args: argparse.Namespace) -> None:
    printer, items, payload = build_sticker(args)
    from services import label_render as render

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    job = out / f"{args.kind}.ezpl"
    job.write_bytes(payload)
    roll = f"{printer.width_mm}x{printer.height_mm}x{printer.gap_mm}"
    print(f"{args.kind} on {roll}: {len(payload)} bytes, {job}")
    # The preview needs DejaVu Sans Mono, which the backend image has and Windows does
    # not. The job does not depend on it, so a missing font costs only the picture.
    try:
        preview = out / f"{args.kind}.png"
        if args.picture:
            # The drawn sticker is its own preview: the very picture in the job.
            preview.write_bytes(render.label_png(items.image))
            print(f"Drawn at {items.layout.size} px")
        else:
            preview.write_bytes(render.label_png(render.render_items(items, printer)))
        print(f"Preview: {preview}")
    except RuntimeError as error:
        print(f"No preview here: {error}")
    if args.dry_run:
        return
    device = pick_godex(args.serial)
    started = time.perf_counter()
    write_raw(device["path"], payload)
    print(f"Sent to Godex {device['serial']} in {time.perf_counter() - started:.2f} s.")


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Print on a Godex connected to this laptop.")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="USB printers Windows sees now").set_defaults(run=command_list)

    send = commands.add_parser("send", help="send a ready job file as it is")
    send.add_argument("file")
    send.add_argument("--serial")
    send.set_defaults(run=command_send)

    sticker = commands.add_parser("sticker", help="build a sticker and print it")
    sticker.add_argument(
        "kind", choices=["small", "box", "spec", "unit", "people", "badge", "ruler"]
    )
    sticker.add_argument("--roll", help="WIDTHxHEIGHTxGAP in mm; default: the plant's roll")
    sticker.add_argument("--serial")
    sticker.add_argument("--copies", type=int, default=1)
    sticker.add_argument("--darkness", type=int)
    sticker.add_argument("--speed", type=int)
    sticker.add_argument("--dry-run", action="store_true")
    sticker.add_argument(
        "--picture", action="store_true", help="the spec sticker drawn as one picture («НЛ-1a»)"
    )
    sticker.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "godex_bench"))
    sticker.add_argument("--name", default="PRO-6S3P-21700-EVE50E-01 (стрлк)")
    sticker.add_argument("--font", choices=["B", "C"])
    sticker.add_argument("--break-after", type=int)
    sticker.add_argument("--weight", default="1,95")
    sticker.add_argument("--unit", default="кг")
    sticker.add_argument("--date", default="11.2026")
    sticker.add_argument("--units", type=int, default=9)
    sticker.add_argument(
        "--row", action="append", default=[], help="CAPTION=VALUE on the spec label"
    )
    sticker.add_argument("--serial-text", default="0000002808")
    sticker.add_argument("--code", default="1001")
    sticker.add_argument("--role", default="")
    sticker.add_argument("--person", default="Тест Друку")
    sticker.set_defaults(run=run_sticker)
    return root


def main() -> int:
    args = parser().parse_args()
    if getattr(args, "kind", None) == "spec" and not args.row:
        args.row = ["Напруга=21,6 В", "Ємність=15 А·год"]
    try:
        args.run(args)
    except BenchError as error:
        print(f"godex_bench: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
