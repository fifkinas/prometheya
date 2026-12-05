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
    python -I -B -X utf8 scripts/godex_bench.py sticker unit --picture --dry-run
    python -I -B -X utf8 scripts/godex_bench.py sticker ruler --roll 58x40x3
    python -I -B -X utf8 scripts/godex_bench.py proofs --out proofs
    python -I -B -X utf8 scripts/godex_bench.py send job.ezpl

Each `sticker` leaves `<kind>.ezpl` and `<kind>.png` (the site's own preview) in
`--out`. `--dry-run` stops there and never touches the printer.

`--picture` draws the sticker on this machine the way the plant does once the
printer is on «Малюнок (рівні поля)» and the kind's «Малюнком» is on — one `Q`
picture from `services/label_draw.py` — and says how long the write took. Every
kind but the ruler («НЛ-1b»; the spec sticker alone since «НЛ-1a»).

`proofs` never prints: every kind drawn at its floor roll with four samples,
numbered PNGs in `--out`, then twenty unit labels with unique serials as picture
jobs and as text jobs, with the two byte totals (the speed question of «НЛ-1b»).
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


def drawn_content(kind: str, sample: dict[str, str], printer, setting):
    """What one kind says when drawn («НЛ-1b»), from the same builders the plant uses."""
    from services import label_draw
    from services import label_render as render

    if kind == "spec":
        rows = render.rows_from_pairs(parse_rows(sample["rows"]))
        return label_draw.spec_content(sample["name"], rows, setting)
    if kind == "small":
        return label_draw.small_content(
            sample["name"], sample["weight"], sample["date"], sample["unit"], setting
        )
    if kind == "box":
        return label_draw.box_content(sample["name"], int(sample["units"]), sample["date"], setting)
    if kind == "unit":
        return label_draw.unit_content(
            sample["serial"], sample["name"], sample["date"], printer, setting
        )
    if kind == "people":
        return label_draw.people_content(sample["text"], int(sample.get("counter", "1")))
    return label_draw.badge_content(sample["code"], sample["person"], printer)


def drawn_job(args: argparse.Namespace, printer, setting):
    """The sticker drawn as the plant draws it once its kind is «Малюнком», and its job.

    Before `printer_service` for every kind but the person's sticker (whose code
    line comes from it), so no DATABASE_URL is needed for the rest.
    """
    from services import label_draw
    from services.label_render import LabelOverflowError

    sample = {
        "name": args.name,
        "rows": args.row,
        "weight": args.weight,
        "unit": args.unit,
        "date": args.date,
        "units": str(args.units),
        "serial": args.serial_text,
        "code": args.code,
        "person": args.person,
    }
    if args.kind == "people":
        from services import printer_service as service

        sample["text"] = service.worker_label_text(args.code, args.role)[0]
    dots = label_draw.roll_dots(printer)
    try:
        if args.kind == "people":
            stickers = [
                label_draw.draw_once(
                    drawn_content("people", {**sample, "counter": str(n + 1)}, printer, setting),
                    *dots,
                )
                for n in range(args.copies)
            ]
            return stickers[0], label_draw.pictures_job([s.image for s in stickers], printer)
        drawn = label_draw.draw_once(drawn_content(args.kind, sample, printer, setting), *dots)
    except LabelOverflowError as error:
        raise BenchError(f"{error} — the plant prints this one by the printer's font.") from error
    trailer = args.kind not in ("unit", "badge")
    extra = "^I8\r\n" if args.kind == "small" else ""
    return drawn, label_draw.picture_job(
        drawn.image, printer, args.copies, trailer=trailer, extra=extra
    )


# The floor map's rolls, by the printer each kind goes to (`BUILTIN_LABEL_KINDS`).
PROOF_HOMES = {
    "people": "people",
    "badge": "people",
    "small": "batteries",
    "box": "batteries",
    "spec": "spec",
    "unit": "spec",
}

# Four samples per kind: short, long, all capitals and digits, Ukrainian with an
# apostrophe, «Щ» and «Ї». Made-up names and codes only.
PROOF_NAMES = (
    "АКБ 12В",
    "PRO-6S3P-21700-EVE50E-01 (стрлк) для дрона-розвідника, посилена",
    "PRO-10S4P-21700 MOLICEL P45B 2026",
    "Щит п'ятисотий Їжак-12",
)
PROOF_PEOPLE = ("ПАЙ_7", "СКЛАДАННЯ_10024567", "QC_A1B2C3", "Щ'ЇЖ_12")
PROOF_PERSONS = (
    "Іван Кит",
    "Олександра Вишнепольська-Щербатенко",
    "ANNA KOVAL 2",
    "Мар'яна Щїпак",
)


def proof_samples(kind: str) -> list[dict[str, str]]:
    base = {
        "rows": ["Напруга=21,6 В", "Ємність=15 А·год"],
        "weight": "1,95",
        "unit": "кг",
        "date": "11.2026",
        "units": "9",
        "serial": "0000002808",
        "code": "0" * 24 + "1",
    }
    if kind == "people":
        return [{**base, "text": text} for text in PROOF_PEOPLE]
    if kind == "badge":
        return [{**base, "person": person} for person in PROOF_PERSONS]
    return [{**base, "name": name} for name in PROOF_NAMES]


def framed(image, number: int, caption: str):
    """The sticker on a white sheet, the number in the corner above it; the sticker untouched."""
    from PIL import Image, ImageDraw
    from services import label_draw

    pad = 12
    head = 44
    sheet = Image.new("L", (image.width + 2 * pad, image.height + head + pad), 235)
    sheet.paste(image.convert("L"), (pad, head))
    draw = ImageDraw.Draw(sheet)
    draw.text((pad, 6), f"{number}", font=label_draw.face(30, bold=True), fill=0)
    draw.text((pad + 60, 12), caption, font=label_draw.face(20), fill=0)
    return sheet


def command_proofs(args: argparse.Namespace) -> None:
    """Every kind drawn dot for dot at its floor roll with four samples, and the N6 byte totals."""
    sys.path.insert(0, str(REPO / "Backend"))
    from services import label_draw
    from services.label_render import AUTO_TITLE, LabelOverflowError

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    number = 0
    for kind, home in PROOF_HOMES.items():
        printer = bench_printer(home, None, None, None, "picture")
        roll = f"{printer.width_mm}x{printer.height_mm}"
        for n, sample in enumerate(proof_samples(kind), start=1):
            number += 1
            try:
                drawn = label_draw.draw_once(
                    drawn_content(kind, sample, printer, AUTO_TITLE),
                    *label_draw.roll_dots(printer),
                )
            except LabelOverflowError as error:
                print(f"{number:2d} {kind}-{roll}-{n}: text path — {error}")
                continue
            path = out / f"{kind}-{roll}-{n}.png"
            framed(drawn.image, number, f"{kind} {roll} мм, зразок {n}").save(path)
            print(f"{number:2d} {path.name}")
    unit_bytes(out, args.count)


def unit_bytes(out: Path, count: int) -> None:
    """N6: `count` unit labels with unique serials, as picture jobs and as text jobs."""
    from core.serials import mint_serial
    from services import label_draw
    from services import printer_service as service

    jobs = out / "unit_jobs"
    jobs.mkdir(exist_ok=True)
    text_printer = bench_printer("spec", None, None, None, "text")
    picture_printer = bench_printer("spec", None, None, None, "picture")
    dots = label_draw.roll_dots(picture_printer)
    totals = {"picture": 0, "text": 0}
    for n in range(1, count + 1):
        serial = mint_serial(2800 + n)
        article = PROOF_NAMES[n % len(PROOF_NAMES)]
        content = label_draw.unit_content(serial, article, "11.2026", picture_printer)
        picture = label_draw.picture_job(
            label_draw.draw_once(content, *dots).image, picture_printer, trailer=False
        )
        text = service.build_unit_qr_job(serial, article, "11.2026", text_printer)
        (jobs / f"{serial}-picture.ezpl").write_bytes(picture)
        (jobs / f"{serial}-text.ezpl").write_bytes(text)
        totals["picture"] += len(picture)
        totals["text"] += len(text)
    print(
        f"{count} unit labels on 58x40: picture {totals['picture']} bytes, "
        f"text {totals['text']} bytes ({jobs})"
    )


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
    if args.picture and args.kind == "ruler":
        raise BenchError("The ruler shows the printer's own fonts; it has no picture.")
    mode = "picture" if args.picture else "text"
    printer = bench_printer(home, args.roll, args.darkness, args.speed, mode)
    copies = args.copies
    if args.picture:
        return (printer, *drawn_job(args, printer, setting))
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
        "--picture",
        action="store_true",
        help="the sticker drawn as one picture («НЛ-1b»)",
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

    proofs = commands.add_parser("proofs", help="every kind drawn as numbered PNGs, no printer")
    proofs.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "godex_proofs"))
    proofs.add_argument("--count", type=int, default=20, help="unit labels for the byte totals")
    proofs.set_defaults(run=command_proofs)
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
