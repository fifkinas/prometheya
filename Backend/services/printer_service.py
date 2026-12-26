# services/printer_service.py
import asyncio
import contextlib
import os
import select as posix_select
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.badges import BADGE_DIGITS
from core.battery_article import SMALL_LABEL_MAX
from core.boxes import BoxRun, box_runs, total_labels
from core.crud import create_print_log, create_trainee_print_log
from core.label_layout_registry import active_layout
from core.logger import logger
from core.printer_condition import (
    CONDITION_UNKNOWN,
    STATUS_COMMAND,
    condition_sentence,
    parse_condition,
    refuses,
)
from core.printer_registry import (
    BADGE_KIND,
    PRINT_MODE_PICTURE,
    UNIT_QR_KIND,
    PrinterRecord,
    kind_drawn,
    ordered_printers,
    printer_for,
    printer_for_kind,
)
from core.security import Permission, permissions_for
from core.stealth import is_unknown_to
from core.timeutils import now_kyiv, today_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    AdminActionLog,
    BatteryCell,
    BatteryConfig,
    BatteryLabelLine,
    CellManufacturer,
    Printer,
    Worker,
)
from services.director_cells import MANUFACTURER_UNKNOWN
from services.foreman_service import (
    may_print_for,
    on_the_floor_today,
    print_reach_of,
    reach_of,
)
from services.label_draw import (
    DrawnSticker,
    StickerContent,
    badge_content,
    box_content,
    draw_once,
    draw_spec,
    draw_sticker,
    people_content,
    picture_job,
    pictures_job,
    roll_dots,
    small_content,
    spec_picture_job,
    unit_content,
)
from services.label_layouts import BATTERY_SMALL_KIND, BOX_KIND, items_for
from services.label_render import (
    AUTO_TITLE,
    DOTS_PER_MM,
    EZPL_CELLS,
    EZPL_FONT,
    FIXED_LABEL_REPAIR,
    QR_INPUT_MODES_TRIED,
    TITLE_FONTS,
    TITLE_ROLES,
    UNIT_QR_BITMAP,
    UNIT_QR_MODES,
    UNIT_QR_NATIVE,
    LabelItem,
    LabelOverflowError,
    LabelRow,
    TextItem,
    TitleSetting,
    TitleSettingError,
    assert_items_fit,
    badge_items,
    effective_title,
    ezpl_field,
    ezpl_graphic,
    ezpl_items,
    ezpl_text_label,
    fit_title,
    fit_warning_sentence,
    font_usable,
    label_png,
    narrower_fonts,
    plan_items,
    plan_label,
    render_items,
    render_label,
    rows_from_pairs,
    title_may_overflow,
    unit_qr_items,
)
from services.removed_numbers import resolve_typed_number

# The one entry point every caller still uses. Behind it the worker fans jobs
# out to one queue per printer, so a run of a hundred box labels cannot hold up
# a welder waiting for six worker stickers.
print_queue: asyncio.Queue[dict] = asyncio.Queue()
_printer_queues: dict[str, asyncio.Queue] = {}

# Which kind of sticker a job is asking for. The two legacy job_type values map
# onto the label kinds seeded by f5c1e8a3b0d7; anything newer sets `label_kind`
# outright. Serials and geometry are no longer here at all — they are rows in
# `printers`, with core/printer_registry.py holding the floor under them.
JOB_TYPE_TO_LABEL_KIND = {
    "workers": "people",
    "batteries": "battery_small",
}


# Where the kernel publishes USB printer serials, and where it puts the nodes.
# Constants rather than literals so a test can point the scan at a fake tree —
# the alternative is a probe no test can exercise on any development machine.
#
# The layout, because getting it wrong is silent. `usbmisc/lpN/device` is a
# symlink to the USB *interface* (`.../usb1/1-1/1-1:1.0`), and an interface has
# no serial: `bInterfaceClass`, `ep_01`, `driver` and so on live there. The
# serial belongs to the device one level up (`.../usb1/1-1`), next to
# `idVendor`, `product` and `manufacturer`. Reading `device/serial` therefore
# found nothing on any real machine, on any of the three printers, ever — the
# scan below has never once matched in production and every job has quietly
# taken the `device_fallback` path instead. Found 25.08.2026 by reading
# /sys on the server; the fake tree in the tests had been built to match the
# code rather than the kernel, so it agreed.
USB_SYS_ROOT = Path("/sys/class/usbmisc")
USB_DEV_ROOT = Path("/dev/usb")


def get_printer_port_by_serial(target_serial: str, default_mock: str) -> str:
    """The device this machine's bytes would go to, found by USB serial first.

    The serial scan used to be skipped whenever `default_mock` held `MOCK`,
    and that one early return is why nothing printed anywhere (owner,
    21.08.2026: «принтеры не работают, не подключены»). `MOCK` is not «not
    configured» — it is the switch that makes printing an emulation, and the
    seeding migration f5c1e8a3b0d7 writes it into `printers.device_fallback`
    from the environment, so one `alembic upgrade` without PRINTER_DEVICE & co.
    silently set all three machines to emulate at once. The panel then said
    «Готово» for every job and nothing came off any roll.

    A plugged-in Godex announces its serial to the kernel whatever the database
    thinks, so the scan is the more reliable answer and now runs first. The
    configured path is the fallback it always should have been — including
    when that path is the word `MOCK`, which after this still means emulate,
    but only when no matching printer is actually attached.
    """
    for i in range(10):
        # Up one from the interface to the device that owns the serial; see the
        # note on USB_SYS_ROOT. The kernel resolves `..` after following
        # `device`, so this lands on `.../usb1/1-1`, not on `usbmisc/lpN`.
        sys_path = USB_SYS_ROOT / f"lp{i}" / "device" / ".." / "serial"
        lp_path = USB_DEV_ROOT / f"lp{i}"
        if sys_path.exists() and lp_path.exists():
            try:
                if sys_path.read_text().strip() == target_serial:
                    return str(lp_path)
            except Exception:  # noqa: S112 — an unreadable lp slot is normal; probe the next one
                continue
    return default_mock


# What the panel is allowed to say about a machine. Codes rather than sentences:
# the Ukrainian belongs on the screen, and a state is also what a test asserts.
# «М-1»: how the bytes reach one machine. `usb` opens a device node in this
# process, the way every printer worked until 17.09.2026; `agent` hands the run
# to the PC the printer is plugged into and waits for it to answer.
TRANSPORT_USB = "usb"
TRANSPORT_AGENT = "agent"
# «Т-3» (03.10.2026): a printer on the network, written to straight from this
# server on the raw-print port every Godex with Ethernet listens on. It is the
# printer at a tablet's table -- Android's web view has no WebUSB, so a tablet
# cannot drive a USB Godex, and nothing stands between the server and paper.
TRANSPORT_TCP = "tcp"
TCP_PORT = 9100
TCP_CONNECT_SECONDS = 3.0
# Sweeps in a row without a connection before a network printer is called
# lost: one missed sweep is a Wi-Fi node restarting, a minute is a cable.
TCP_LOST_AFTER_CHECKS = 3

PROBE_SERIAL = "serial"  # matched by USB serial number — the good case
PROBE_FALLBACK = "fallback"  # serial not found, but the configured path is a device
PROBE_MISSING = "missing"  # nothing usable there: no node, or something that is not one
PROBE_MOCK = "mock"  # emulation — printing succeeds and nothing comes out
PROBE_NETWORK = "network"  # a network printer that answered its last sweep
PROBE_UNREACHABLE = "unreachable"  # a network printer silent for TCP_LOST_AFTER_CHECKS sweeps

# «С-2» (27.09.2026): a run to an emulated device is refused, on the server's
# own USB and on a station PC alike, unless the environment says this is a
# bench. 26.09.2026 is why: table 1_1 assembled all day into `MOCK`, every run
# answered «готово», and no label came out. The flag is set by the test suite
# and the e2e stack, never by the plant's deploy.
MOCK_REFUSAL = (
    "Принтер «{label}» працює в емуляції (MOCK): папір не вийде. "
    "Підключіть Godex і вкажіть його в картці."
)


def emulation_allowed() -> bool:
    """Whether printing into `MOCK` is a bench here rather than a silent loss."""
    return os.getenv("PRINT_EMULATION_ALLOWED", "false").strip().lower() in ("1", "true", "yes")


# The write itself. These three names are shared, deliberately, with
# Backend/station_agent/agent.py: one printer family, one chunk size, one
# deadline, so a stalled head reads the same whichever side of the wire it is
# on. Changing a value here without changing it there is a divergence a
# reader would have to measure to find.
CHUNK_SIZE = 512
CHUNK_PAUSE_SECONDS = 0.01
WRITE_DEADLINE_SECONDS = 10.0

# POSIX only. The server runs on Debian in a container; the flag is absent on
# the Windows workstation this file is also linted and unit-tested on, where
# no test ever opens a real node.
O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)


class StalledWriteError(OSError):
    """The head stopped taking bytes and never started again.

    A Godex out of paper, with the head cover open or sitting on pause, does
    not refuse a write: it stops consuming it. Until 18.09.2026 this path
    opened the node in blocking mode, so the worker thread waited on that
    write for as long as the process lived, holding the printer's drain task
    and every job queued behind it. The repair was a backend restart, and the
    tablet showed a spinner the whole time. `docs/printing.md` carried it as a
    recorded gap; the station agent had already closed it for itself.

    Subclassing OSError is load-bearing for the same reason
    NotAPrinterDeviceError does it: `_attempt_print` catches
    `(FileNotFoundError, OSError)` and must keep catching this one, then tell
    the three failures apart by type. Not FileNotFoundError and not
    NotAPrinterDeviceError: the node exists and it is a printer.
    """


class NotAPrinterDeviceError(OSError):
    """The path is there and it is not a printer.

    A device node is not an ordinary file, and until 04.09.2026 nothing in this
    module knew the difference: `send_to_hardware` opened whatever the row named
    and wrote the label into it. A typed path, a udev rule that produced a plain
    file, a stray leftover — every one of them absorbed the bytes, returned
    without error, and the panel said «Готово» while nothing came off the roll.
    A typo reaches that far more easily than malice does.

    Subclassing OSError is load-bearing: `_attempt_print` catches
    `(FileNotFoundError, OSError)` and must keep catching this. Subclassing
    FileNotFoundError would be wrong — that arm sends the reader after a udev
    rule for a path that does not exist, and this path does exist.
    """


class PrinterConditionError(OSError):
    """The machine said it cannot print, and said so before a byte was written.

    «О-7», 18.09.2026. This is the one exception in this module that is raised
    on purpose rather than met: the state channel read `04` -- paper or cover --
    and the job stops with its first byte still unsent. That is the whole
    difference between this class and StalledWriteError, which is what a machine
    that stopped mid-run leaves behind.

    The rule it enforces, and the one it must never break: a state may refuse a
    job BEFORE any byte is written; it may never resolve one that was. Nothing
    catches this to mark a run printed, and `label_runs.printed` still comes only
    from a completed write.

    OSError for the same reason as the two above: `_attempt_print` catches
    `(FileNotFoundError, OSError)`, and a printer refusing itself has to reach
    the tablet as a printer fault rather than as «Системна помилка принтера.»
    The message carried here is already the Ukrainian sentence the person reads
    -- `core/printer_condition.py` writes it, because it is the same sentence on
    the card, on the phone and in the panel.
    """


class PrinterUnreachableError(OSError):
    """A network printer that did not take a connection on its port.

    An OSError so `_drain_printer` and the run's own handlers treat it as every
    other dead machine. Its own class because the repair is different: a
    cable or a switched-off printer on the network, not a udev rule.
    """


def unreachable_sentence(label: str, address: str | None) -> str:
    """What a person reads when a network printer does not answer.

    A label that already names the printer («Принтер столу «Збирання 2»») is
    said as it is, never wrapped in a second «Принтер «…»» («ПГ-1»).
    """
    subject = label if label.strip().lower().startswith("принтер") else f"Принтер «{label}»"
    return (
        f"{subject} ({address}) не відповідає на порту {TCP_PORT} - "
        "перевірте кабель Ethernet і живлення принтера."
    )


# «О-7»: how often a machine in the server room is asked how it is, and how long
# each question is allowed to take. The two deadlines differ by a factor of
# seven on purpose: a status query is ITSELF a write, and it stalls in exactly
# the states it probes, so the read that stands between a person and their
# labels gets 300 ms and the one nobody is waiting for gets two seconds.
CONDITION_POLL_SECONDS = 20.0
CONDITION_QUERY_DEADLINE_SECONDS = 2.0
CONDITION_PREWRITE_DEADLINE_SECONDS = 0.3
# The answer is two digits. Read wider than that so a firmware that appends
# CR/LF, or a leftover byte the drain missed, does not split one code across
# two reads.
CONDITION_READ_BYTES = 64


def probe_printer(usb_serial: str, device_fallback: str) -> dict[str, str]:
    """Where this machine's bytes would actually go, right now.

    Written because of 20.08.2026: three printers, nothing coming out of any of
    them, and no screen anywhere in the system able to say why. Both plausible
    causes are invisible from the outside and look identical to the person
    pressing the button — the panel says «Готово» either way:

    - `device_fallback` holding `MOCK` with nothing matching on the USB bus.
      Not «not configured yet»: it is the switch that makes printing an
      emulation. The seeding migration reads it from the environment
      (`f5c1e8a3b0d7`), so an `alembic upgrade` run without PRINTER_DEVICE
      & co. sets all three machines to MOCK at once.
    - The path being right and the device node absent, because the udev rule
      naming it was never written. `/dev/godex_spec` was exactly this.

    Same probe `_attempt_print` uses, so this reports the real destination
    rather than a second opinion about it. Touches the filesystem — callers
    hand it to `asyncio.to_thread` (invariant 21).
    """
    # The serial scan comes first here too, for the same reason: a machine on
    # the bench with `MOCK` in its row is still a machine, and the panel has to
    # say so rather than report emulation at something that is plugged in.
    port = get_printer_port_by_serial(usb_serial, device_fallback)
    if port != device_fallback:
        return {"state": PROBE_SERIAL, "device": port}
    if device_fallback == "MOCK":
        return {"state": PROBE_MOCK, "device": "MOCK"}
    # `is_char_device` rather than `exists`, and it answers the question the card
    # is actually asking: a path that exists but is not a device node is not a
    # printer, and drawing the card healthy over it would promise a machine that
    # the sink then refuses. It falls into MISSING with no new state and no
    # frontend change — from the panel's side there is still nothing to print
    # on. (`is_char_device` returns False rather than raising for a path that is
    # not there, so the missing case is unchanged.)
    if Path(device_fallback).is_char_device():
        return {"state": PROBE_FALLBACK, "device": device_fallback}
    return {"state": PROBE_MISSING, "device": device_fallback}


def scan_attached_printers() -> list[dict[str, str]]:
    """Every USB printer the kernel can see right now — serial and device node.

    The reverse question of `get_printer_port_by_serial`: not «where is the
    machine this card names», but «what is plugged in at all». It exists so a
    fourth printer can be added from the panel without anybody logging into
    the server to run `scripts/list_printers.py` — the serial is the one field
    on the creation form that could not be known from a chair in the office
    (owner, 28.08.2026). Same `/sys` layout note as `USB_SYS_ROOT` above; same
    thread rule as `probe_printer` — this touches the filesystem, callers hand
    it to `asyncio.to_thread` (invariant 21).
    """
    found: list[dict[str, str]] = []
    for i in range(10):
        sys_path = USB_SYS_ROOT / f"lp{i}" / "device" / ".." / "serial"
        lp_path = USB_DEV_ROOT / f"lp{i}"
        if not (sys_path.exists() and lp_path.exists()):
            continue
        try:
            serial = sys_path.read_text().strip()
        except Exception:  # noqa: S112 — an unreadable lp slot is normal; probe the next one
            continue
        if serial:
            found.append({"serial": serial, "dev_path": str(lp_path)})
    return found


# What goes before the number on a person's label, and where that text starts.
# A table rather than the `"Св" if welder else "П"` this used to be: that
# conditional printed EVERY unknown role as a solderer, so a third kind of
# label could not exist. «Ст» is two glyphs like «Св» and shares its offset;
# the second letter is what tells a trainee's label from a welder's on the
# shop floor, which is why the trainee prefix is not a bare «С».
LABEL_PREFIXES = {
    "welder": ("Св", 7),
    "solderer": ("П", 26),
    "trainee": ("Ст", 7),
}


def worker_label_text(unique_code: str, role: str) -> tuple[str, int]:
    """What the big line says, and the x the shipped layout centres it at."""
    short_name, specific_x = LABEL_PREFIXES.get(role, LABEL_PREFIXES["solderer"])
    return f"{short_name}_{unique_code}", specific_x


def worker_label_items(final_text: str, specific_x: int, counter: int) -> list[TextItem]:
    """One worker sticker, as the two strings the head is told to burn.

    The coordinates are the ones this label has shipped with: the code in font
    `G` at y=33, the counter in font `D` right-aligned at y=111 by the same
    `230 - len*20` arithmetic. Nothing here is searched and nothing may be
    tidied — this is a label the plant prints hundreds of times a day, and the
    only reason it is written as items rather than as a format string is so the
    preview can be drawn from the same description that becomes the bytes.
    """
    counter_text = str(counter)
    counter_x = 230 - (len(counter_text) * 20)
    return [
        TextItem("G", specific_x, 33, 1, final_text, bold=True),
        TextItem("D", counter_x, 111, 1, counter_text),
    ]


def generate_ezpl_command(
    unique_code: str,
    role: str,
    amount: int,
    start_from: int = 1,
    printer: PrinterRecord | None = None,
) -> tuple[bytes, str]:
    # `printer=None` means «the card for this kind of label», which off a
    # database is the map that ships in the image — so this function still
    # answers on its own, exactly as it did when the geometry was a literal.
    printer = printer or printer_for_kind("people")
    final_text, specific_x = worker_label_text(unique_code, role)
    if drawn_kind("people", printer):
        # «НЛ-1b»: one picture per sticker, each with its own number. One that
        # does not fit sends the whole run by the text path (N3).
        try:
            images = [
                draw_once(people_content(final_text, i), *roll_dots(printer)).image
                for i in range(start_from, amount + start_from)
            ]
        except LabelOverflowError:
            logger.info("[PRINT] people sticker does not fit as a picture; printing it as text")
        else:
            return pictures_job(images, printer), final_text
    labels = [
        worker_label_items(final_text, specific_x, i)
        for i in range(start_from, amount + start_from)
    ]
    return ezpl_items(labels, printer), final_text


def battery_small_items(
    name: str,
    weight: str | None,
    date_str: str,
    unit: str | None = None,
    title: TitleSetting = AUTO_TITLE,
) -> list[TextItem]:
    """One small battery sticker, as the strings the head is told to burn.

    An empty weight drops the LINE, not just the number. «Вага: --- кг» was what
    the label said for a type the old if/elif did not know, and a card with the
    field left empty inherited it — three rows, one of them a row of dashes
    where a number belongs. The owner's answer (21.08.2026): print the name and
    the date, and lay those two out properly.

    The unit comes off the card. It was a literal « кг» here until 04.09.2026,
    when the plant's stickers turned out to read «Вага: 1,95 кг кг» — two cards
    had the unit typed into the number as well, and nothing refused it. `None`
    still falls back to «кг» so a row written before that migration prints what
    it always printed rather than a bare number; `ck_battery_configs_weight_unit`
    is what stops a new one arriving that way.

    65 × 20 mm at 203 dpi is roughly 160 dots tall. Three rows sit at 20/60/100,
    the last glyphs ending near 130. Two rows go to 30/85 instead, so the space
    above, between and below them is even rather than the label looking
    top-heavy with a hole under it.

    Everything goes out through `to_cp1251` further down rather than through the
    codec directly: a model name is a card field now, nothing stops the owner
    naming one «Тягова™», and an encoder that raises here takes the whole run
    down inside the print worker. `ezpl_field` on the date for the same reason
    the name gets it — the router's pattern is not the last line of defence.

    The name follows `fit_title`'s order («Ж-1f»): the card's `title` setting
    (its face a ladder, «Ж-1g»), one line of D (every name of up to 30
    characters, at the literal positions above), a narrower face on one line
    while `AUTO_NARROWER` is on, the «Ж-1e» split. A setting whose line runs
    past the room in every face of its ladder raises `TitleSettingError`.
    """
    full_text = ezpl_field(name)
    weight_value = ezpl_field(weight or "")
    unit_value = ezpl_field(unit or "") or "кг"
    date_line = f"Дата виробництва: {ezpl_field(date_str)}"

    font, name_lines = _small_title(full_text, title)
    if len(name_lines) == 2:
        return _two_line_name(
            name_lines,
            [f"Вага: {weight_value} {unit_value}"] if weight_value else [],
            date_line,
            font,
        )
    if weight_value:
        rows = [(20, name_lines[0]), (60, f"Вага: {weight_value} {unit_value}"), (100, date_line)]
    else:
        rows = [(30, name_lines[0]), (85, date_line)]
    return [
        TextItem(font if index == 0 else "D", 40, y, 1, text, role="title" if index == 0 else "")
        for index, (y, text) in enumerate(rows)
    ]


# The room a name has on the two 65 x 20 stickers: 30 characters of D from
# x = 40, the width their GoLabel templates were written for. In dots, so a
# narrower face's count follows from its own cell («Ж-1f»).
SMALL_TITLE_ROOM = SMALL_LABEL_MAX * EZPL_CELLS[EZPL_FONT][0]
SMALL_ROLL = "65×20"


def _small_title(text: str, title: TitleSetting) -> tuple[str, tuple[str, ...]]:
    """The face and lines of a name on the 65 x 20 stickers; past two lines, one long line.

    The long line is what `assert_items_fit` then refuses before the queue, in
    the sentence it has always used.
    """
    return fit_title(text, SMALL_TITLE_ROOM, title, SMALL_ROLL) or (EZPL_FONT, (text,))


def _two_line_name(
    name_lines: tuple[str, ...], middle: list[str], date_line: str, font: str = EZPL_FONT
) -> list[TextItem]:
    """A 65 x 20 sticker whose name takes two lines («Ж-1e»).

    Only a name longer than the 30 characters one line holds from x=40 gets
    here, so every sticker the plant has printed keeps its literal positions.
    The two name lines are one title line step apart (30 dots, the step
    `label_render` and a saved layout put a second line at), and the rows
    under them keep the 10-dot air the three-row sticker has; four rows end at
    130, where the three-row layout's last glyph ends too. A narrower `font`
    («Ж-1f») takes the same positions: its cell is no taller than D's.
    """
    first, cont = name_lines
    if middle:
        placed = [
            (8, first, "title"),
            (38, cont, "title-cont"),
            (72, middle[0], ""),
            (106, date_line, ""),
        ]
    else:
        placed = [(20, first, "title"), (50, cont, "title-cont"), (100, date_line, "")]
    return [TextItem(font if role else "D", 40, y, 1, text, role=role) for y, text, role in placed]


def battery_small_label(
    name: str,
    weight: str | None,
    date_str: str,
    unit: str | None,
    printer: PrinterRecord,
    title: TitleSetting = AUTO_TITLE,
) -> list[LabelItem]:
    """The small battery sticker as it prints on this printer's roll.

    The layout saved for the roll in «Принтери» → «Макети наклейок» («П-9»),
    or `battery_small_items` when nobody has saved one -- today's bytes.
    `title` is the card's own article setting («Ж-1f»).
    """
    return items_for(
        BATTERY_SMALL_KIND,
        printer,
        {"name": name, "weight": weight, "unit": unit, "date": date_str, "title_setting": title},
        lambda: battery_small_items(name, weight, date_str, unit, title),
    )


# The setup line the small battery run has always sent between ^S and ^XSET
# (`ezpl_setup`'s docstring); its drawn job sends it too.
SMALL_EXTRA = "^I8\r\n"


def generate_battery_ezpl_command(
    name: str,
    weight: str | None,
    date_str: str,
    amount: int,
    printer: PrinterRecord | None = None,
    unit: str | None = None,
    title: TitleSetting = AUTO_TITLE,
) -> bytes:
    # All three come from the battery card. They used to be a format string —
    # `PRO-{тип}-21700-EVE50E-01` — and a two-branch if/elif that knew «6s3p»
    # and «3s9p» and printed «Вага: --- кг» for every battery the plant added
    # afterwards. The unit joined them on 04.09.2026, after a month of «кг кг».
    printer = printer or printer_for_kind("battery_small")
    drawn = drawn_or_none(
        BATTERY_SMALL_KIND, printer, lambda: small_content(name, weight, date_str, unit, title)
    )
    if drawn is not None:
        return picture_job(drawn.image, printer, copies=amount, extra=SMALL_EXTRA)
    items = battery_small_label(name, weight, date_str, unit, printer, title)
    return ezpl_items([items] * amount, printer, extra=SMALL_EXTRA)


def send_to_hardware(device_path: str, data: bytes):
    if device_path == "MOCK":
        logger.info(f"[ПРИНТЕР] Відправлено {len(data)} байт. Емуляція...")
        time.sleep(1.5)
        return
    if not Path(device_path).exists():
        raise FileNotFoundError(f"USB-принтер не знайдено: {device_path}")
    # After the exists() raise, never before it: a symlink whose target is gone
    # is not there at all, and it keeps the loud missing-node message that sends
    # the reader to the udev rule. What is left for this one is the path that IS
    # there and is not a device — the case that used to swallow a whole run in
    # silence.
    if not Path(device_path).is_char_device():
        raise NotAPrinterDeviceError(f"{device_path} існує, але це не пристрій принтера")
    fd = _open_device(device_path)
    try:
        for start in range(0, len(data), CHUNK_SIZE):
            _write_chunk(fd, data[start : start + CHUNK_SIZE])
            time.sleep(CHUNK_PAUSE_SECONDS)
    finally:
        # Closed on the stall as well as on success: the next job opens the node
        # again, so a printer that was refilled, re-seated or switched off and on
        # is met with a fresh descriptor rather than the dead one this job left.
        _close_device(fd)


def _write_chunk(fd: int, chunk: bytes) -> None:
    """One chunk, or the deadline."""
    sent = 0
    while sent < len(chunk):
        if not _device_writable(fd):
            raise StalledWriteError(f"принтер не приймає дані {WRITE_DEADLINE_SECONDS:.0f} с")
        try:
            sent += _write_device(fd, chunk[sent:])
        except BlockingIOError:
            # Writable, and then not: the printer's buffer filled between the
            # two calls. Wait again rather than counting it as a stall.
            continue


# The primitives are module-level and thin on purpose: they are the seam the
# tests replace, the same seam `Device` gives the agent. Nothing in the unit
# suite opens a real device node.
#
# «О-7» added two of them and one keyword. `readable` opens the node O_RDWR so
# the status query can be written and its answer read back on the same
# descriptor -- usblp refuses a second opener with EBUSY, so there is no way to
# read one of these machines without holding the write side too. Every label
# path still opens O_WRONLY, unchanged, which is why the keyword is keyword-only
# and defaults to False rather than being a second positional argument.
def _open_device(path: str, *, readable: bool = False) -> int:
    flags = (os.O_RDWR if readable else os.O_WRONLY) | O_NONBLOCK
    return os.open(path, flags)


def _device_writable(fd: int) -> bool:
    return bool(posix_select.select([], [fd], [], WRITE_DEADLINE_SECONDS)[1])


def _write_device(fd: int, chunk: bytes) -> int:
    return os.write(fd, chunk)


def _close_device(fd: int) -> None:
    os.close(fd)


def _drain_device(fd: int) -> None:
    """Throw away whatever the node is still holding.

    usblp arms its read URB when the node is opened, so the first read of a
    session can hand back an answer to a question somebody asked before the last
    restart. Draining to EAGAIN before every query is what makes the answer that
    follows the answer to THIS question.
    """
    while posix_select.select([fd], [], [], 0)[0]:
        try:
            if not os.read(fd, CONDITION_READ_BYTES):
                return
        except BlockingIOError:
            return


def _query_device(fd: int, command: bytes, deadline: float) -> bytes | None:
    """Ask the machine one question under its own cap.

    Its own cap, and not WRITE_DEADLINE_SECONDS: the query is a write, and it
    stalls in exactly the states it is asking about. A question that waited ten
    seconds for an answer about an open cover would hold the printer's lock for
    ten seconds every time the cover was open, which is when the shop most needs
    the queue to keep moving.

    Returns None when the machine takes the question and says nothing inside the
    deadline -- the bench of 18.09.2026 saw that once in 135 reads on a healthy
    printer, so it is «no change», not a state. A stalled write is different and
    raises: a head that will not even take eight bytes is a fact.
    """
    if not posix_select.select([], [fd], [], deadline)[1]:
        raise StalledWriteError(f"принтер не приймає запит стану {deadline:.1f} с")
    os.write(fd, command)
    if not posix_select.select([fd], [], [], deadline)[0]:
        return None
    return os.read(fd, CONDITION_READ_BYTES)


def query_condition(device_path: str, deadline: float) -> str | None:
    """One status read, start to finish. Blocking -- callers use a thread.

    Every failure below is `unknown` and none of them refuses anything. EINVAL
    (a node that is not bidirectional), EBUSY (somebody else has it open),
    ENODEV (the cable came out) and a stalled query all mean the same thing to
    the person at the machine: the channel is quiet, and paper is still what
    their own eyes decide.
    """
    if device_path == "MOCK":
        return None
    path = Path(device_path)
    if not path.exists() or not path.is_char_device():
        return CONDITION_UNKNOWN
    try:
        fd = _open_device(device_path, readable=True)
    except OSError:
        return CONDITION_UNKNOWN
    try:
        _drain_device(fd)
        answer = _query_device(fd, STATUS_COMMAND, deadline)
    except OSError:
        return CONDITION_UNKNOWN
    finally:
        _close_device(fd)
    return parse_condition(answer)


# «Т-3»: the status query a networked Godex takes. `^XSET,IMMEDIATE,1` first,
# so the `~S,CHECK` after it is answered at once rather than after whatever job
# the printer is still holding. Taken from the EZPL manual for the UES models,
# not yet off a machine on this plant's network -- the first network card's
# «Тестовий друк» is the check. A wrong guess here can only ever read
# `unknown`, and `unknown` refuses nothing.
NETWORK_STATUS_COMMAND = b"^XSET,IMMEDIATE,1\r\n" + STATUS_COMMAND


async def _open_network(address: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """One connection to the raw-print port, or PrinterUnreachableError."""
    try:
        return await asyncio.wait_for(
            asyncio.open_connection(address, TCP_PORT), TCP_CONNECT_SECONDS
        )
    except OSError as exc:  # TimeoutError is an OSError
        raise PrinterUnreachableError(f"{address}:{TCP_PORT}: {exc!r}") from exc


async def _close_network(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()


async def query_condition_network(address: str, deadline: float) -> str | None:
    """One status read over the network.

    Raises PrinterUnreachableError when nothing takes the connection -- that is
    the poller's «lost» count and the run's refusal. Once connected it answers
    like the USB read: silence is None («no change»), a broken exchange is
    `unknown`, and neither refuses a run.
    """
    reader, writer = await _open_network(address)
    try:
        writer.write(NETWORK_STATUS_COMMAND)
        await asyncio.wait_for(writer.drain(), deadline)
        try:
            answer = await asyncio.wait_for(reader.read(CONDITION_READ_BYTES), deadline)
        except TimeoutError:
            return None
    except OSError:
        return CONDITION_UNKNOWN
    finally:
        await _close_network(writer)
    return parse_condition(answer)


async def send_to_network(address: str, data: bytes) -> None:
    """The run in one write, the connection closed after the drain.

    The same deadline as the USB write, and the same StalledWriteError, so a
    head that will not take bytes reads as one cause whichever cable it is on.
    """
    _reader, writer = await _open_network(address)
    try:
        writer.write(data)
        try:
            await asyncio.wait_for(writer.drain(), WRITE_DEADLINE_SECONDS)
        except TimeoutError as exc:
            raise StalledWriteError(
                f"принтер не приймає дані {WRITE_DEADLINE_SECONDS:.0f} с"
            ) from exc
    finally:
        await _close_network(writer)


# Sweeps in a row that found nobody at a network printer's address, by code.
# In memory like the locks: a restart forgets it, and the next three sweeps
# say again what is true.
_network_failures: dict[str, int] = {}


def network_probe(printer) -> dict[str, str]:
    """What the card says about a network printer, from the poller's count.

    Never a connection of its own: the panel lists every card, and a list that
    waited three seconds per silent printer would be the slowest page in the
    plant. The poller asks every twenty seconds; this reads what it found.
    """
    failures = _network_failures.get(printer.code, 0)
    state = PROBE_UNREACHABLE if failures >= TCP_LOST_AFTER_CHECKS else PROBE_NETWORK
    return {"state": state, "device": f"{printer.address}:{TCP_PORT}"}


# One lock per printer code, shared by the drain loop and the poller. The
# process is single (`docker-compose.yml:56`, «NO --workers here, ever»), so an
# asyncio lock is the whole truth about who is holding a node.
_device_locks: dict[str, asyncio.Lock] = {}

# What the last read said, waiting for the poller to write it down. The pre-write
# read happens inside `_attempt_print`, which has no database session and must
# not open one -- a person waiting for labels is not waiting for a commit. The
# poller picks this up on its next tick, so the card is at most twenty seconds
# behind the refusal the person just read on their screen.
_pending_conditions: dict[str, tuple[str, datetime]] = {}


def _device_lock(code: str) -> asyncio.Lock:
    lock = _device_locks.get(code)
    if lock is None:
        lock = asyncio.Lock()
        _device_locks[code] = lock
    return lock


def remember_condition(code: str, condition: str | None) -> None:
    """Hold a state until the poller can commit it. None is «no change»."""
    if condition is None:
        return
    _pending_conditions[code] = (condition, now_kyiv())


async def _notify(websocket, payload: dict) -> None:
    """
    Tell a job's optional observer socket how the print job is going.

    No caller hands a job a socket since «СК-9b» retired the wall kiosk's
    socket print — every HTTP path answers through its response or a `result`
    future — so in production `websocket` is None and this returns at once. It
    stays because the print pipeline's tests read a job's outcome through it.

    A dropped socket is not an error here: the print must carry on regardless. But we catch Exception specifically rather than
    everything: a bare `except` also swallowed CancelledError, breaking a clean
    server shutdown, and did so silently.
    """
    if not websocket:
        return
    try:
        await websocket.send_json(payload)
    except Exception as e:
        logger.debug(f"[PRINT] The observer socket did not take '{payload.get('type')}': {e}")


async def _attempt_print(
    ezpl_bytes: bytes,
    printer: PrinterRecord,
    websocket,
    job_title: str = "",
    run_id: str | None = None,
) -> str:
    """Send one run to one machine. There is no second machine.

    This used to fall back to the other printer, and the owner switched that off
    on 19.08.2026 — «выключить, каждый своё». Each Godex carries a different
    roll, so a battery run rescued onto the worker-sticker printer is not a
    rescue: it is a ruined roll plus a label nobody can use, discovered by
    whoever comes to collect the stickers. A machine that does not answer is a
    fact somebody has to act on, so it is reported and the job stops.
    """
    if printer.transport == TRANSPORT_AGENT:
        # «М-1»: this machine has no device node on this server, so there is
        # nothing here to open. The bytes go to the PC the printer is plugged
        # into and this coroutine waits for that PC to say whether paper came
        # out -- which is the whole reason the agent exists. The exception it
        # raises is an OSError, so the handler below and `_drain_printer` treat
        # a dead station exactly like a dead machine in the server room.
        from services.print_agent_service import dispatch

        try:
            await dispatch(
                printer.agent_id,
                printer.code,
                printer.label_uk,
                ezpl_bytes,
                job_title,
                run_id,
                serial=printer.usb_serial,
            )
            return "success"
        except OSError as exc:
            logger.error(f"[ДРУК] Принтер столу «{printer.label_uk}» не надрукував: {exc}")
            await _notify(websocket, {"type": "print_error", "message": str(exc)})
            raise

    if printer.transport == TRANSPORT_TCP:
        # «Т-3»: the USB path's order -- ask, then write -- under the same lock,
        # over a connection instead of a node. A printer that takes no
        # connection is refused with its address named, before a byte is sent.
        try:
            async with _device_lock(printer.code):
                condition = await query_condition_network(
                    printer.address or "", CONDITION_PREWRITE_DEADLINE_SECONDS
                )
                remember_condition(printer.code, condition)
                if refuses(condition):
                    raise PrinterConditionError(
                        condition_sentence(condition, printer.label_uk, transport=TRANSPORT_TCP)
                    )
                await send_to_network(printer.address or "", ezpl_bytes)
            _network_failures.pop(printer.code, None)
            return "success"
        except OSError as exc:
            if isinstance(exc, PrinterUnreachableError):
                message = unreachable_sentence(printer.label_uk, printer.address)
            elif isinstance(exc, PrinterConditionError):
                message = str(exc)
            elif isinstance(exc, StalledWriteError):
                message = (
                    f"Принтер «{printer.label_uk}» не приймає дані: перевірте папір, "
                    f"кришку головки і паузу на принтері."
                )
            else:
                message = unreachable_sentence(printer.label_uk, printer.address)
            logger.error(f"[ДРУК] Мережевий принтер «{printer.label_uk}» не надрукував: {exc}")
            await _notify(websocket, {"type": "print_error", "message": message})
            raise

    port = get_printer_port_by_serial(printer.usb_serial, printer.device_fallback)
    if port == "MOCK" and not emulation_allowed():
        message = MOCK_REFUSAL.format(label=printer.label_uk)
        logger.error(f"[ДРУК] {message}")
        await _notify(websocket, {"type": "print_error", "message": message})
        raise OSError(message)
    try:
        # «О-7»: ask before writing, under the short deadline, holding the same
        # lock the write holds -- usblp gives EBUSY to a second opener, so the
        # poller and this read must never meet. A machine that says `04` is
        # refused here with its first byte still unsent; every other answer,
        # including silence, lets the run go ahead. The state is remembered for
        # the poller to commit, so the card says the same thing the person on
        # the tablet just read.
        async with _device_lock(printer.code):
            condition = await asyncio.to_thread(
                query_condition, port, CONDITION_PREWRITE_DEADLINE_SECONDS
            )
            remember_condition(printer.code, condition)
            if refuses(condition):
                raise PrinterConditionError(
                    condition_sentence(condition, printer.label_uk, transport=TRANSPORT_USB)
                )
            await asyncio.to_thread(send_to_hardware, port, ezpl_bytes)
        return "success"
    except (FileNotFoundError, OSError) as exc:
        logger.error(
            f"[ДРУК] Принтер «{printer.label_uk}» ({printer.usb_serial}) недоступний: {exc}"
        )
        # The three failures need different people. A missing device NODE is a
        # server-side udev rule that was never written — checking the cable for
        # it wastes a trip to the machine, which is what the old single message
        # sent everyone on. A path that exists and is not a device is the
        # printer card: somebody typed it, and nobody should be sent anywhere.
        # An OSError on a node that really is one is the cable, the power switch
        # or a jammed head.
        if isinstance(exc, FileNotFoundError):
            message = (
                f"Принтер «{printer.label_uk}»: пристрій {port} не існує на сервері. "
                f"Це не кабель - потрібне правило udev."
            )
        elif isinstance(exc, NotAPrinterDeviceError):
            message = (
                f"Принтер «{printer.label_uk}»: шлях {port} існує, але це не пристрій "
                f"принтера. Виправте його в картці принтера."
            )
        elif isinstance(exc, PrinterConditionError):
            # The sentence is already written, and written once:
            # core/printer_condition.py is what the card, the phone and this
            # tablet all read, so a cover left open reads the same in all three.
            message = str(exc)
        elif isinstance(exc, StalledWriteError):
            # Word for word what the agent path produces for its own stall, so
            # one fault reads as one cause whichever transport carried it.
            message = (
                f"Принтер «{printer.label_uk}» не приймає дані: перевірте папір, "
                f"кришку головки і паузу на принтері."
            )
        else:
            message = f"Принтер «{printer.label_uk}» не відповідає. Перевірте живлення і кабель."
        await _notify(websocket, {"type": "print_error", "message": message})
        raise


# ==========================================
# QUEUING JOBS (THE HTTP PATH)
# ==========================================
# Every label is queued over HTTP since «СК-9b» took the wall kiosk's socket
# print away; the phone and the management panel go through these functions.

ALLOWED_PRINT_ROLES = {"welder", "solderer"}


async def _assert_target_on_roster(
    db: AsyncSession, current_user: Worker, target_code: str
) -> None:
    """Refuse a print for somebody outside the caller's own roster.

    The rule is `foreman_service.may_print_for`, the one the roster route
    flags every row with, so this refusal meets a code typed by hand or a
    person who left the list after the page loaded — never a name the screen
    offered.

    The target is looked up first: a code nobody holds answers the 404 it
    always has, so a refusal that names a person is only ever about a person
    who exists.

    And only among the people a roster can hold at all (`on_the_floor_today`):
    a hidden, archived or not-yet-started person answers the same 404 as a
    code nobody holds. The lookup used to find anybody, so a senior typing
    short payroll codes was handed the full names of the director's hidden
    people one 403 at a time (review of N4, 11.09.2026). A holder of
    LEAD_EVERYONE never reaches this function, so nothing changes for him.
    """
    target = await _target_on_the_floor(db, target_code)
    await _assert_on_roster(db, current_user, target)


async def _target_on_the_floor(db: AsyncSession, target_code: str) -> Worker:
    """The person this payroll number names, or the 404 nobody's name is in."""
    # A merged duplicate's number names the card that stayed («ДЛ-1b»), under
    # the same «on the floor today» filter as a live number.
    target = await resolve_typed_number(db, target_code, *on_the_floor_today())
    if target is None:
        raise HTTPException(status_code=404, detail="Працівника з таким номером не знайдено")
    return target


async def _assert_on_roster(db: AsyncSession, current_user: Worker, target: Worker) -> None:
    """The 403 half: this person exists and is simply not the caller's to print for.

    `may_print_for`, not the attendance roster. The two lists were one until
    «Р-2» (owner, 20.09.2026), when the attendance one carried management so
    that somebody could mark the director's day — which handed a senior the
    director's card with a «Друк» button on it. Since «Х-5» (07.10.2026) the
    two hold the same people again for a senior; the print keeps its own
    reader so the next divergence cannot reopen that door.
    """
    reach, own_posts = await print_reach_of(db, current_user)
    if not may_print_for(current_user, target, reach, own_posts):
        raise HTTPException(
            status_code=403,
            detail=f"{target.full_name} не з вашої ділянки - етикетки для нього друкує бригадир.",
        )


NO_PRINT_FOR_OTHERS = (
    "Друк за іншого працівника: у вас немає права «Друкує етикетки за інших». "
    "Попросіть директора додати його вашій посаді."
)
# Since «Л-2a» (07.10.2026) the «ділянка» is the post's group on its dictionary
# card, so the repair names that card: until then it named a control that did
# not exist, and a director who had already set the group read it and found
# nothing left to change. The whole-plant way is LEAD_EVERYONE since «Х-6» (the
# same day) — the read right it used to name no longer widens a roster.
NO_TRADE_FOR_OTHERS = (
    "Друк за іншого працівника: ваша посада не веде жодної ділянки. "
    "Ділянку задає група на картці посади (Огляд → Посади): посада веде посади "
    "своєї групи нижчого рівня. Попросіть директора вказати групу або додати "
    "вашій посаді право «Веде всіх працівників: явка і друк за всіх»."
)


async def assert_may_print_for(db: AsyncSession, current_user: Worker, target: Worker) -> None:
    """The print-for-others gate for a person already loaded («Т-1», the badge).

    The rule `submit_mobile_print_job` applies to a payroll number typed into
    the print form, for a card the screen already holds: oneself always; else
    PRINT_FOR_OTHERS, a post with a trade or the whole-plant read, and on a
    trade the roster `may_print_for` draws.
    """
    if target.id == current_user.id:
        return
    if Permission.PRINT_FOR_OTHERS not in permissions_for(current_user):
        raise HTTPException(status_code=403, detail=NO_PRINT_FOR_OTHERS)
    reach = reach_of(current_user)
    if reach.kind == "no_trade":
        raise HTTPException(status_code=403, detail=NO_TRADE_FOR_OTHERS)
    if reach.kind == "trade":
        await _assert_on_roster(db, current_user, target)


async def submit_mobile_print_job(db: AsyncSession, request, current_user: Worker) -> str:
    """
    Queues label printing for a worker and returns their name.

    By default a person prints for themselves, and that needs nothing beyond
    the route's PRINT_LABELS. A print under somebody else's payroll number puts
    labels into that person's statistics, so it takes two more answers
    (owner, 11.09.2026, item N4):

    - PRINT_FOR_OTHERS, or nobody else at all — otherwise any worker could
      inflate someone else's print statistics;
    - the reach decides how far: LEAD_EVERYONE, the whole plant; else only the
      caller's own roster — a senior's trade, the group leader's «усі інші»
      (LEAD_OUTSIDE_TRADES). A senior welder prints for his welders and their
      trainees — the list the print picker already shows him — and not for a
      solderer; a holder on a post that leads nothing prints for nobody else
      until he is given LEAD_EVERYONE too.

    VIEW_ALL_LOGS alone used to be the whole gate: a read right guarding a
    write, and the reason the senior, who does not hold it, had every print
    from that picker refused. From «Л-1» until «Х-6» (07.10.2026) it was still
    what made the reach the plant; now LEAD_EVERYONE is.

    Since «Л-1» that second answer is `foreman_service.reach_of`, the one
    function the roster itself is built from, so the list a person is shown
    and the list they may print for cannot come apart again.
    """
    if request.role not in ALLOWED_PRINT_ROLES:
        raise HTTPException(status_code=422, detail="Невідома роль для друку етикеток")

    target_code = request.target_worker_code or current_user.unique_code
    # Same 404 the lookup below would give, raised before the query rather than
    # after it: `Worker.unique_code == None` renders as IS NULL, so a card with
    # no payroll number would have matched whichever other card also has none
    # and the labels would have been logged against a stranger.
    if not target_code:
        raise HTTPException(status_code=404, detail="Працівника з таким номером не знайдено")

    if target_code != current_user.unique_code:
        allowed = permissions_for(current_user)
        # The right first and the lookup second: a caller who may print for
        # nobody else learns nothing about which payroll numbers exist.
        if Permission.PRINT_FOR_OTHERS not in allowed:
            raise HTTPException(status_code=403, detail=NO_PRINT_FOR_OTHERS)
        reach = reach_of(current_user)
        if reach.kind == "no_trade":
            # A post with no trade is refused outright, before any lookup: there
            # get_allowed_workers is the whole visible plant, and a bundle the
            # director ticks this right on would print into anybody's
            # statistics — the inflation the right exists to stop. The sentence
            # names the right that is the way to the whole plant (review of N4,
            # 11.09.2026; LEAD_EVERYONE since «Х-6», 07.10.2026).
            raise HTTPException(status_code=403, detail=NO_TRADE_FOR_OTHERS)
        if reach.kind == "trade":
            await _assert_target_on_roster(db, current_user, target_code)
        # `plant` has no on_the_floor_today filter: the panel's roster lists the
        # people who have not started yet with a print button on each card, and a
        # filter would put a 404 under it. Hidden people are on that roster for a
        # supervisor alone («Ж-15c»), so for anybody below him a hidden number is
        # one nobody holds, before a row is written or a label queued.
        elif is_unknown_to(
            current_user,
            (
                await db.execute(select(Worker).where(Worker.unique_code == target_code))
            ).scalar_one_or_none(),
        ):
            raise HTTPException(status_code=404, detail="Працівника з таким номером не знайдено")

    worker, new_log = await create_print_log(
        db, target_code, request.role, request.amount, printed_by_id=current_user.id
    )

    if not worker:
        raise HTTPException(status_code=404, detail="Працівника з таким номером не знайдено")
    if not new_log:
        raise HTTPException(status_code=500, detail="Не вдалося зберегти журнал друку")

    await print_queue.put(
        {
            "job_type": "workers",
            "worker_name": worker.full_name,
            "unique_code": worker.unique_code,
            "role": request.role,
            "amount": request.amount,
            "start_from": request.start_from,
            "log_id": new_log.id,
        }
    )

    logger.info(
        f"[ДРУК] {current_user.full_name} поставив у чергу {request.amount} етикеток "
        f"для {worker.full_name} ({worker.unique_code})"
    )
    return worker.full_name


def trainee_code(number: int) -> str:
    """«21» on the screen becomes «021» on the label.

    Three digits because that is what a worker's code is (auth_service, and
    admin_service when a director types one in), and the two kinds of label
    hang side by side on the same rack.
    """
    return f"{number:03d}"


async def submit_trainee_print_job(db: AsyncSession, request, current_user: Worker) -> str:
    """Queues a label run for a trainee and returns the code it will carry.

    The trainee has no worker card, so there is nobody to look up and nobody to
    404 on: the number IS the identity, and the caller's right to invent one is
    the whole guard (Permission.PRINT_TRAINEE_LABELS, checked in the router).
    """
    code = trainee_code(request.trainee_number)

    new_log = await create_trainee_print_log(db, code, request.amount, current_user.id)
    if not new_log:
        raise HTTPException(status_code=500, detail="Не вдалося зберегти журнал друку")

    await print_queue.put(
        {
            "job_type": "workers",
            "worker_name": f"Стажер {code}",
            "unique_code": code,
            "role": "trainee",
            "amount": request.amount,
            "start_from": request.start_from,
            "log_id": new_log.id,
        }
    )

    logger.info(
        f"[ДРУК] {current_user.full_name} поставив у чергу {request.amount} етикеток "
        f"для стажера {code}"
    )
    return code


async def submit_battery_print_job(db: AsyncSession, request, current_user: Worker) -> str:
    """Queue the small battery label. Returns the model it names.

    The name, the weight and its unit are read here rather than in the drain
    task for the reason the big labels are rendered here: the worker has no
    session.
    """
    row = (
        await db.execute(
            select(
                BatteryConfig.name,
                BatteryConfig.weight,
                BatteryConfig.weight_unit,
                BatteryConfig.label_title_break,
                BatteryConfig.label_title_font,
            ).where(BatteryConfig.id == request.battery_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Батарею не знайдено")
    name: str = row[0]
    weight: str | None = row[1]
    weight_unit: str | None = row[2]
    title = TitleSetting(row[3], row[4])

    # Before the queue, not inside the drain task («Р-3»). The layout is fixed
    # for a 65 x 20 roll and nothing in it reads the printer's width, so a kind
    # pointed at a narrower machine — or a name longer than the roll takes —
    # used to run the text off the edge with nothing said. The drain task has
    # nobody to say it to; this route has the person at the form.
    printer = printer_for_kind("battery_small")
    # «НЛ-1b»: a drawn sticker that fits needs no text check; one that does not
    # fit prints by the text path (N3), which is what is checked then.
    drawn = await asyncio.to_thread(
        drawn_or_none,
        BATTERY_SMALL_KIND,
        printer,
        lambda: small_content(name, weight, request.date_str, weight_unit, title),
    )
    if drawn is None:
        try:
            assert_items_fit(
                battery_small_label(name, weight, request.date_str, weight_unit, printer, title),
                printer,
                FIXED_LABEL_REPAIR,
            )
        except LabelOverflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    await print_queue.put(
        {
            "job_type": "batteries",
            "battery_name": name,
            "battery_weight": weight,
            "battery_weight_unit": weight_unit,
            "title_setting": title,
            "date_str": request.date_str,
            "amount": request.amount,
        }
    )
    logger.info(
        f"[ДРУК] {current_user.full_name} поставив у чергу {request.amount} наклейок «{name}»"
    )
    return name


def label_kind_for_job(job: dict) -> str:
    """Which kind of sticker this job wants.

    `label_kind` if the caller said so; otherwise the legacy `job_type`, whose
    two values are the two label kinds that existed before there were four.
    """
    kind = job.get("label_kind")
    if kind:
        return str(kind)
    return JOB_TYPE_TO_LABEL_KIND.get(job.get("job_type", "workers"), "people")


def printer_for_job(job: dict) -> PrinterRecord:
    """Which machine this job goes to.

    Normally the label kind decides, which is the whole point of the assignment
    screen. `printer_code` addresses ONE machine directly: «does this printer
    answer» is a question about the machine, and routing it by label kind would
    test whichever machine that kind points at today — the wrong one, and
    silently. Since «М-1» a unit label uses it too, because the machine is now
    a property of the table that asked, not of the kind.
    """
    code = job.get("printer_code")
    if code:
        return printer_for(str(code))
    return printer_for_kind(label_kind_for_job(job))


async def _run_one_job(job: dict) -> None:
    """Build the command stream for one job and send it to its machine."""
    kind = label_kind_for_job(job)
    printer = printer_for_job(job)
    websocket = job.get("websocket")
    # What the station's log calls this run. The agent prints it beside the
    # job id, so a person reading a station's journal sees «PRO-2S4P… 0000000123»
    # rather than a hex string.
    title = str(job.get("title") or printer.label_uk)

    if not printer.is_active:
        # The switch on the printer card has to mean something, and the only
        # place it can mean it is here. Without this a director unticking
        # «Активний» changes nothing at all, which is worse than no switch.
        message = f"Принтер «{printer.label_uk}» вимкнений у налаштуваннях."
        logger.warning(f"[ДРУК] Завдання «{kind}» відхилено: {message}")
        await _notify(websocket, {"type": "print_error", "message": message})
        # «М-1»: a caller holding a future gets the refusal, not a bare `True`.
        # This `return` used to let `_drain_printer` resolve the future with
        # success, so a printer switched off in the middle of an awaited run
        # committed serials for labels nobody attempted -- the one way a unit
        # could be born «printed» with no paper behind it.
        result: asyncio.Future | None = job.get("result")
        if result is not None and not result.done():
            result.set_exception(OSError(message))
        return

    await _notify(websocket, {"type": "print_processing", "message": "Відправка на принтер..."})

    # The big labels arrive already drawn: they are bitmaps built from a battery
    # card, and there is no session here to read one with.
    ready = job.get("ezpl")
    if ready is not None:
        await _attempt_print(ready, printer, websocket, title, job.get("run_id"))
        await _notify(
            websocket,
            {"type": "print_success", "message": f"Готово: {title}"},
        )
        return

    if kind == "battery_small":
        # In a thread since «НЛ-1b»: the sticker may be drawn (invariant 21).
        ezpl_bytes = await asyncio.to_thread(
            generate_battery_ezpl_command,
            job.get("battery_name", ""),
            job.get("battery_weight"),
            job.get("date_str", ""),
            job.get("amount", 1),
            printer,
            job.get("battery_weight_unit"),
            job.get("title_setting") or AUTO_TITLE,
        )
        await _attempt_print(ezpl_bytes, printer, websocket, title, job.get("run_id"))
        await _notify(websocket, {"type": "print_success", "message": "Готово: Батареї"})
        return

    # Indexed, not `.get()`: every producer of a worker sticker sets all three,
    # and a job that somehow does not should stop here rather than print a
    # label with «None» on it.
    ezpl_bytes, final_text = await asyncio.to_thread(
        generate_ezpl_command,
        job["unique_code"],
        job["role"],
        job["amount"],
        job.get("start_from", 1),
        printer,
    )
    await _attempt_print(ezpl_bytes, printer, websocket, title, job.get("run_id"))
    await _notify(websocket, {"type": "print_success", "message": f"Готово: {final_text}"})


async def _drain_printer(printer_code: str, queue: asyncio.Queue) -> None:
    """Print everything queued for ONE machine, one run at a time.

    Sequential within a printer on purpose — two runs interleaved on one head
    would produce two half-labels — and separate between printers, because a
    hundred box labels used to sit in front of six worker stickers in the single
    queue and a welder waited out the whole box run to get his.
    """
    logger.info(f"[ДРУК] Воркер принтера «{printer_code}» запущено.")
    while True:
        job = await queue.get()
        # Set by every caller that is holding an HTTP request open for the
        # answer: the diagnostic button, and since «М-1» each label of a unit
        # run on a station printer. The other HTTP jobs carry no future -- their
        # route has answered already -- so this stays None for them.
        result: asyncio.Future | None = job.get("result")
        try:
            await _run_one_job(job)
            if result is not None and not result.done():
                result.set_result(True)
        except asyncio.CancelledError:
            # A server shutdown is not a printing error. Re-raise, or the task
            # never finishes and the container hangs until it is killed.
            raise
        except Exception as e:
            # There are deliberately NO retries here: the printer may already
            # have produced some of the labels, and a retry would print
            # duplicates carrying the same numbers. The failure is surfaced to a
            # person, who decides whether to print again.
            logger.error(f"[ПОМИЛКА ДРУКУ] Завдання втрачено ({printer_code}): {e}", exc_info=True)
            if result is not None and not result.done():
                result.set_exception(e)
            # _attempt_print has already named the machine when it was the
            # machine's fault; this covers everything else.
            await _notify(
                job.get("websocket"),
                {"type": "print_error", "message": "Системна помилка принтера."},
            )
        finally:
            queue.task_done()


# 🔥 FULLY ASYNCHRONOUS WORKER
async def print_worker():
    """The dispatcher: one queue in, one drain task per printer out.

    Every caller still puts onto `print_queue`, so nothing upstream had to know
    that there are now three machines instead of two. The per-printer tasks are
    created on first use and cancelled with this one, so a shutdown does not
    leave a task holding an open device.
    """
    logger.info("[СИСТЕМА] Воркер друку запущено.")
    drains: dict[str, asyncio.Task] = {}
    try:
        while True:
            job = await print_queue.get()
            try:
                printer = printer_for_job(job)
            except KeyError as exc:
                # An unknown label kind is a bug upstream, not a printer fault.
                logger.error(f"[ДРУК] Невідомий тип наклейки у завданні: {job.get('label_kind')}")
                pending: asyncio.Future | None = job.get("result")
                if pending is not None and not pending.done():
                    pending.set_exception(exc)
                await _notify(
                    job.get("websocket"),
                    {"type": "print_error", "message": "Невідомий тип наклейки."},
                )
                print_queue.task_done()
                continue

            queue = _printer_queues.setdefault(printer.code, asyncio.Queue())
            task = drains.get(printer.code)
            if task is None or task.done():
                drains[printer.code] = asyncio.create_task(_drain_printer(printer.code, queue))
            await queue.put(job)
            print_queue.task_done()
    finally:
        for task in drains.values():
            task.cancel()


# ==========================================
# THE BIG LABELS (drawn, not spelled)
# ==========================================
# Both are rendered here, at submit time, and put on the queue as finished
# bytes. The drain task has no database session -- it resolves a printer card
# and writes to a device -- and a label that needs a battery's rows cannot be
# built there. Rendering also costs real CPU, hence asyncio.to_thread
# (invariant 21).


@dataclass(frozen=True)
class BatteryLabelCard:
    """Everything any of the four labels needs from one battery's card."""

    name: str
    units_per_box: int | None
    rows: list[LabelRow]
    # Only the small sticker prints them, and only its preview reads them from
    # here — the print route has always taken them straight off the row.
    weight: str | None = None
    weight_unit: str | None = None
    # «Ж-1f»: the card's own layout for its article on every sticker.
    title: TitleSetting = AUTO_TITLE


async def list_printable_batteries(db: AsyncSession) -> list[dict]:
    """The battery cards the print forms offer, with what their labels need.

    Sits under PRINT_LABELS rather than reusing the director's catalogue route,
    which asks for VIEW_ALL_LOGS — a right the HR manager holds for the
    attendance calendar and a foreman holds by accident of the same bundle.
    Whoever may print needs this list; whoever may not, does not.

    Retired cards are left out. The forms print, they do not administer, and a
    battery the plant stopped making is a wrong sticker waiting in a dropdown.

    Each card carries its cell's maker since «Р-19» (20.09.2026), so the one
    «Батареї» tab can file the dropdown under makers the way «Моделі» files
    the catalogue («Р-3»). Outer joins twice over: a card named by hand has no
    cell, and a cell may have no maker written down — the first is None here
    and the second is the directory's own «Виробник не вказано», the same two
    groups the catalogue draws.
    """
    batteries = (
        await db.execute(
            select(
                BatteryConfig.id,
                BatteryConfig.name,
                BatteryConfig.weight,
                BatteryConfig.weight_unit,
                BatteryConfig.units_per_box,
                BatteryConfig.preferred_label_kind,
                BatteryConfig.cell_code,
                BatteryConfig.label_title_break,
                BatteryConfig.label_title_font,
                BatteryCell.id.label("cell_id"),
                CellManufacturer.name.label("maker"),
            )
            .outerjoin(BatteryCell, BatteryCell.code == BatteryConfig.cell_code)
            .outerjoin(CellManufacturer, CellManufacturer.code == BatteryCell.manufacturer_code)
            .where(BatteryConfig.is_active.isnot(False))
            .order_by(BatteryConfig.name)
        )
    ).all()
    if not batteries:
        return []

    # One query for every card's lines rather than one per card: this list is
    # loaded when the print screen opens, and the catalogue is not small.
    lines = (
        await db.execute(
            select(
                BatteryLabelLine.battery_id,
                BatteryLabelLine.position,
                BatteryLabelLine.label,
                BatteryLabelLine.value,
            )
            .where(BatteryLabelLine.battery_id.in_([row.id for row in batteries]))
            .order_by(BatteryLabelLine.battery_id, BatteryLabelLine.position)
        )
    ).all()

    grouped: dict[int, list[dict]] = {}
    for battery_id, position, label, value in lines:
        grouped.setdefault(battery_id, []).append(
            {"position": position, "label": label, "value": value}
        )

    # «НЛ-3a»: the estimate per card and per sticker the forms print, laid out
    # by the builders -- pure arithmetic, but a whole catalogue of it.
    cards = [
        (
            row.id,
            row.name,
            TitleSetting(row.label_title_break, row.label_title_font),
            [(line["label"] or "", line["value"] or "") for line in grouped.get(row.id, [])],
        )
        for row in batteries
    ]
    warnings = await asyncio.to_thread(_catalogue_fit_warnings, cards)

    return [
        {
            "id": row.id,
            "name": row.name,
            "weight": row.weight,
            "weight_unit": row.weight_unit,
            "units_per_box": row.units_per_box,
            # «Р-19»: which sticker the «Батареї» tab offers first. None means
            # the card does not say, and the tab asks instead of guessing.
            "preferred_label_kind": row.preferred_label_kind,
            "cell_code": row.cell_code,
            "manufacturer": row.maker
            or (MANUFACTURER_UNKNOWN if row.cell_id is not None else None),
            "label_lines": grouped.get(row.id, []),
            "fit_warnings": warnings[row.id],
        }
        for row in batteries
    ]


async def card_rows(db: AsyncSession, battery_ids: list[int]) -> dict[int, list[LabelRow]]:
    """battery id -> its spec sticker's characteristic rows, in one query («НЛ-3b»).

    Empty values dropped as the print drops them (`rows_from_pairs`); a card
    with no lines answers an empty list.
    """
    pairs: dict[int, list[tuple[str, str]]] = {battery_id: [] for battery_id in battery_ids}
    if not battery_ids:
        return {}
    for battery_id, label, value in (
        await db.execute(
            select(BatteryLabelLine.battery_id, BatteryLabelLine.label, BatteryLabelLine.value)
            .where(BatteryLabelLine.battery_id.in_(battery_ids))
            .order_by(BatteryLabelLine.battery_id, BatteryLabelLine.position)
        )
    ).all():
        pairs[battery_id].append((label or "", value or ""))
    return {battery_id: rows_from_pairs(found) for battery_id, found in pairs.items()}


# The stickers the foreman's and the panel's print forms offer for a card.
PRINT_FORM_KINDS = ("battery_spec", BATTERY_SMALL_KIND, BOX_KIND)


def _catalogue_fit_warnings(
    cards: list[tuple[int, str, TitleSetting, list[tuple[str, str]]]],
) -> dict[int, dict[str, str | None]]:
    """`{card id: {kind: «Назва може не влізти…» or None}}` for the print forms. In a thread."""
    printers = {kind: printer_for_kind(kind) for kind in PRINT_FORM_KINDS}
    return {
        card_id: {
            kind: name_fit_warning(
                kind,
                name,
                printers[kind],
                title,
                rows_from_pairs(pairs) if kind == "battery_spec" else None,
            )
            for kind in PRINT_FORM_KINDS
        }
        for card_id, name, title, pairs in cards
    }


async def load_battery_card(
    db: AsyncSession, battery_id: int, include_positions: list[int] | None = None
) -> BatteryLabelCard:
    """Read one battery and the lines its big label carries.

    `include_positions` leaves lines off THIS run without touching the card:
    printing a batch without «Елементи» is a decision about one run, and it must
    not clear a value somebody typed. None means «every line that has a value».

    Columns rather than entities, for the reason `role_registry._read_roles`
    gives: this builds a card to print from, not a row to edit.
    """
    row = (
        await db.execute(
            select(
                BatteryConfig.name,
                BatteryConfig.units_per_box,
                BatteryConfig.weight,
                BatteryConfig.weight_unit,
                BatteryConfig.label_title_break,
                BatteryConfig.label_title_font,
            ).where(BatteryConfig.id == battery_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Батарею не знайдено")
    name, units_per_box, weight, weight_unit, title_break, title_font = row

    lines = (
        await db.execute(
            select(BatteryLabelLine.position, BatteryLabelLine.label, BatteryLabelLine.value)
            .where(BatteryLabelLine.battery_id == battery_id)
            .order_by(BatteryLabelLine.position)
        )
    ).all()

    wanted = set(include_positions) if include_positions is not None else None
    pairs = [
        (label, value) for position, label, value in lines if wanted is None or position in wanted
    ]
    return BatteryLabelCard(
        name=name,
        units_per_box=units_per_box,
        rows=rows_from_pairs(pairs),
        weight=weight,
        weight_unit=weight_unit,
        title=TitleSetting(title_break, title_font),
    )


def default_production_month() -> str:
    """«08.2026» — the current month, which the form lets anybody change.

    «Авто, но можно изменить» (owner, 19.08.2026): the date is right almost
    every time and typing it again for every run is how a wrong month gets onto
    a pallet.
    """
    today = today_kyiv()
    return f"{today.month:02d}.{today.year}"


def box_items(
    name: str, units: int, date_str: str, title: TitleSetting = AUTO_TITLE
) -> list[TextItem]:
    """One box label, as the three strings the head is told to burn.

    Deliberately the twin of `battery_small_items` above: same font, same size,
    same x, same three y positions. That is not tidiness, it is the
    instruction. The owner's own GoLabel template `наКоробку.ezpx` is these
    three lines stacked tight, and the arrangement to copy was named outright
    on 22.08.2026 — the small battery sticker, the one with the model, the
    weight and the date: «в таком же формате нужно сделать и для коробки».

    What was here before was mine and wrong twice over: the two rows had been
    collapsed into one under a double-height title, and «Кількість: 9» had been
    reworded to «У коробці: 9 шт». Neither was asked for. The wording here is
    the wording the plant prints.

    The rows sit at 40-dot intervals — 5 mm, the same step as in the template —
    so nothing is searched and nothing is scaled. The widest line is the fixed
    «Дата виробництва: 08.2026», 25 characters of a 16-dot cell from x=40: 440
    of the 520 the roll has. That leaves the model name 30 characters on one
    line; since «Ж-1e» a longer one goes on two (`_two_line_name`, the small
    sticker's own), and only a name two lines cannot hold is refused.

    `ezpl_field` on the name and the date for the reason it is used next door:
    a model name is a card field, nothing stops one being typed «Тягова™», and
    an encoder that raises inside the print worker takes the whole run with it.
    """
    full_text = ezpl_field(name)
    date_line = f"Дата виробництва: {ezpl_field(date_str)}"
    font, name_lines = _small_title(full_text, title)
    if len(name_lines) == 2:
        return _two_line_name(name_lines, [f"Кількість: {units}"], date_line, font)
    rows = [
        (20, name_lines[0]),
        (60, f"Кількість: {units}"),
        (100, date_line),
    ]
    return [
        TextItem(font if index == 0 else "D", 40, y, 1, text, role="title" if index == 0 else "")
        for index, (y, text) in enumerate(rows)
    ]


def box_label(
    name: str,
    units: int,
    date_str: str,
    printer: PrinterRecord,
    title: TitleSetting = AUTO_TITLE,
) -> list[LabelItem]:
    """The box label as it prints on this printer's roll: the saved layout («П-9») or `box_items`."""
    return items_for(
        BOX_KIND,
        printer,
        {"name": name, "units": units, "date": date_str, "title_setting": title},
        lambda: box_items(name, units, date_str, title),
    )


# ==========================================
# HOW A NAME PRINTS («Ж-1e»)
# ==========================================
# The four stickers a card's name lands on, in the order the card editor lists
# them, with the label kind each one is routed by.
TITLE_FIT_KINDS = (
    ("battery_spec", "Характеристики"),
    (UNIT_QR_KIND, "Етикетка виробу"),
    (BATTERY_SMALL_KIND, "Батарея (мала)"),
    (BOX_KIND, "Коробка"),
)
# What the spec label's rows are counted with: a «підпис: значення» as short as
# a real one gets, so the count is of rows and never of a long value.
_PROBE_ROW = LabelRow("Ємність", "5")
_PROBE_ROWS_MAX = 16


def _title_lines_in(items: Sequence[LabelItem]) -> int:
    """How many lines the name took on a built label: 0, 1 or 2."""
    return sum(1 for item in items if isinstance(item, TextItem) and item.role)


def _title_shape(items: Sequence[LabelItem]) -> tuple[str, tuple[str, ...]]:
    """The face and the lines the name was set in on a built label."""
    titles = [item for item in items if isinstance(item, TextItem) and item.role]
    font = titles[0].font if titles else EZPL_FONT
    return font, tuple(item.text for item in titles)


def _spec_rows_fit(name: str, printer: PrinterRecord, title: TitleSetting = AUTO_TITLE) -> int:
    """How many characteristic rows fit under this name on the spec roll."""
    fits = 0
    for count in range(1, _PROBE_ROWS_MAX + 1):
        try:
            plan_label(name, [_PROBE_ROW] * count, printer, title)
        except LabelOverflowError:
            break
        fits = count
    return fits


def _shape_note(name: str, font: str, lines: tuple[str, ...]) -> str:
    """«1 рядок», «2 рядки (після «…»)», «1 рядок дрібнішим шрифтом» — how the name lies.

    The face is said when it is not D, in words rather than by its letter:
    the ladder («Ж-1g») may print C on one roll and B on another, and the
    person at the card chose «дрібніший», not a letter.
    """
    if len(lines) <= 1:
        note = "1 рядок"
    elif f"{lines[0]} {lines[1]}" == name and lines[0].split():
        note = f"2 рядки (після «{lines[0].split()[-1]}»)"
    else:
        note = "2 рядки"
    if font != EZPL_FONT:
        note += " дрібнішим шрифтом"
    return note


# ==========================================
# THE ESTIMATE ON EVERY SCREEN THAT OFFERS A PRINT («НЛ-3a», «НЛ-3b»)
# ==========================================
# What a name sticker is laid out with when only the name is known: the
# shortest real values, so the name is what is asked about.
_FIT_SERIAL = "0000000000"
_FIT_DATE = "00.00.0000"
_FIT_MONTH = "08.2026"


def drawn_kind(kind: str, printer: PrinterRecord) -> bool:
    """Whether `kind` comes off `printer` drawn by the server — the one rule («НЛ-1b», N1–N4).

    Three things, all of them: the printer is on «Малюнок (рівні поля)», the
    kind's own switch «Малюнком» is on (`label_kinds.drawn`), and no saved
    layout is active for the kind on this roll — a layout someone dragged into
    place in «Макети наклейок» prints by the printer's font, exactly as saved
    (N4). The job builders, the preview, its exactness and the panel's fit
    line all ask this, and nothing else.
    """
    return (
        printer.print_mode == PRINT_MODE_PICTURE
        and kind_drawn(kind)
        and active_layout(kind, printer.width_mm, printer.height_mm) is None
    )


def drawn_or_none(
    kind: str,
    printer: PrinterRecord,
    content: Callable[[], StickerContent],
    cached: bool = True,
) -> DrawnSticker | None:
    """The drawn sticker of `kind`, or None when it prints by the text path.

    None when the kind is not drawn on this printer, and None when it is but
    does not fit at the ladder's floor (N3): such a card prints by the
    printer's font, the way it printed before «НЛ-1b», and the panel's fit
    line says so. Never for the spec sticker, which keeps its 422. `cached`
    False for the stickers that are never the same twice (a unit serial) or
    must not stay in memory (a badge's code).
    """
    if not drawn_kind(kind, printer):
        return None
    try:
        sticker = content()
        return (draw_sticker if cached else draw_once)(sticker, *roll_dots(printer))
    except LabelOverflowError:
        logger.info(f"[PRINT] «{kind}» does not fit as a picture; printing it as text")
        return None


def badge_job(code: str, full_name: str, printer: PrinterRecord) -> bytes:
    """One badge as a complete job: drawn when the kind is, else the text path."""
    drawn = drawn_or_none(
        BADGE_KIND, printer, lambda: badge_content(code, full_name, printer), cached=False
    )
    if drawn is not None:
        return picture_job(drawn.image, printer)
    return ezpl_items([badge_items(code, full_name, printer)], printer)


def name_items(
    kind: str,
    name: str,
    printer: PrinterRecord,
    title: TitleSetting = AUTO_TITLE,
    rows: list[LabelRow] | None = None,
) -> list[LabelItem]:
    """The text-mode layout of a name sticker of `kind` on `printer`, by its own builder.

    Raises `LabelOverflowError` where the print would refuse. `rows` are the
    spec sticker's characteristic rows (none: the name alone, as the card's
    notes have always laid it out).
    """
    if kind == "battery_spec":
        return list(plan_items(plan_label(name, rows or [], printer, title)))
    if kind == UNIT_QR_KIND:
        return unit_qr_label(_FIT_SERIAL, name, _FIT_DATE, printer, UNIT_QR_NATIVE, None, title)
    if kind == BATTERY_SMALL_KIND:
        items = battery_small_label(name, "1,95", _FIT_MONTH, "кг", printer, title)
    else:
        items = box_label(name, 9, _FIT_MONTH, printer, title)
    assert_items_fit(items, printer, FIXED_LABEL_REPAIR)
    return items


def name_fit_warning(
    kind: str,
    name: str,
    printer: PrinterRecord,
    title: TitleSetting = AUTO_TITLE,
    rows: list[LabelRow] | None = None,
) -> str | None:
    """«Назва може не влізти…» when the estimate says the name may be cut, else None («НЛ-3a»).

    Never a refusal: a sticker the builders refuse is refused by the print in
    its own sentence, and a drawn sticker is measured exactly, so both answer
    None here. A printer on «Шрифт принтера» is estimated, and so is a drawn
    kind whose card does not fit even at the ladder's floor: that card prints
    by the text path (N3, «НЛ-1b») and keeps this sentence.
    """
    if not name.strip():
        return None
    if drawn_kind(kind, printer):
        try:
            if _drawn_name(kind, name, printer, title, rows) is not None:
                return None
        except LabelOverflowError:
            return None
        try:
            name_items(kind, name, printer, title, rows)
        except LabelOverflowError:
            return None
        return fit_warning_sentence(printer)
    try:
        items = name_items(kind, name, printer, title, rows)
    except LabelOverflowError:
        return None
    return fit_warning_sentence(printer) if title_may_overflow(items, printer) else None


def _drawn_name(
    kind: str,
    name: str,
    printer: PrinterRecord,
    title: TitleSetting = AUTO_TITLE,
    rows: list[LabelRow] | None = None,
) -> DrawnSticker | None:
    """The drawn name sticker of a drawn `kind`, laid out with the shortest real values.

    None when it does not fit and the card prints by the text path (N3). The
    spec sticker raises `LabelOverflowError` instead: it keeps its refusal.
    """
    if kind == "battery_spec":
        return draw_spec(name, rows or [], printer, title)
    content: Callable[[], StickerContent]
    if kind == UNIT_QR_KIND:
        content = partial(unit_content, _FIT_SERIAL, name, _FIT_DATE, printer, title)
    elif kind == BATTERY_SMALL_KIND:
        content = partial(small_content, name, "1,95", _FIT_MONTH, "кг", title)
    else:
        content = partial(box_content, name, 9, _FIT_MONTH, title)
    return drawn_or_none(kind, printer, content)


def _name_lines(items: Sequence[LabelItem]) -> int:
    return sum(1 for item in items if isinstance(item, TextItem) and item.role in TITLE_ROLES)


def _lines_word(roll: str, lines: int) -> tuple[str, str]:
    if lines <= 1:
        return "one", f"{roll} - в один рядок"
    return "two", f"{roll} - у два рядки"


def name_fit_line(
    kind: str,
    name: str,
    printer: PrinterRecord,
    title: TitleSetting = AUTO_TITLE,
    rows: list[LabelRow] | None = None,
) -> tuple[str, str]:
    """How the name lies on `kind` on `printer`, by that printer's engine («НЛ-3b», P-176 D3).

    `(state, line)`: «one» «58×40 — в один рядок», «two» «58×40 — у два рядки»,
    «warn» the estimate's sentence marked «Приблизно» (text mode), «refused»
    the engine's own refusal (exact in picture mode, the cell's in text mode),
    «none» a roll with no room for the name (the unit label drops it).

    `rows` are the card's characteristic lines, which bound how large the spec
    sticker sets the name; None lays it out alone, as a card with none prints.
    """
    roll = f"{printer.width_mm}×{printer.height_mm}"
    fallback = False
    try:
        if drawn_kind(kind, printer):
            drawn = _drawn_name(kind, name, printer, title, rows)
            if drawn is not None:
                if drawn.title_lines() == 0:
                    return (
                        "none",
                        f"{roll} - артикул не друкується: на цьому рулоні йому немає місця",
                    )
                return _lines_word(roll, drawn.title_lines())
            # Too long to draw even at the floor: this card prints by the
            # printer's font (N3, «НЛ-1b») and keeps the «НЛ-3a» sentence.
            fallback = True
        items = name_items(kind, name, printer, title, rows)
    except LabelOverflowError as exc:
        return "refused", str(exc)
    lines = _name_lines(items)
    if fallback and lines:
        return "warn", f"Приблизно: {fit_warning_sentence(printer)}"
    if lines == 0:
        return "none", f"{roll} - артикул не друкується: на цьому рулоні йому немає місця"
    if title_may_overflow(items, printer):
        return "warn", f"Приблизно: {fit_warning_sentence(printer)}"
    return _lines_word(roll, lines)


def _title_fit_labels(
    name: str, title: TitleSetting, card_rows: list[LabelRow] | None = None
) -> list[dict[str, object]]:
    """Every sticker the name lands on, laid out by its own builder with this setting.

    `note` is the «Ж-1e» sentence; `fit` and `fit_state` are «НЛ-3b»'s line,
    from the engine of the printer the kind goes to (`name_fit_line`).
    """
    labels: list[dict[str, object]] = []
    for kind, caption in TITLE_FIT_KINDS:
        printer = printer_for_kind(kind)
        roll = f"{printer.width_mm}×{printer.height_mm}"
        fit_state, fit = name_fit_line(kind, name, printer, title, card_rows)
        rows: int | None = None
        try:
            font, lines = _title_shape(name_items(kind, name, printer, title))
            if kind == "battery_spec":
                rows = _spec_rows_fit(name, printer, title)
        except LabelOverflowError as exc:
            labels.append(
                {
                    "kind": kind,
                    "caption": caption,
                    "roll": roll,
                    "lines": None,
                    "rows": None,
                    "font": None,
                    "by_setting": isinstance(exc, TitleSettingError),
                    "note": str(exc),
                    "fit": fit,
                    "fit_state": fit_state,
                }
            )
            continue
        if not lines:
            note = f"{caption} {roll}: артикул не друкується - на цьому рулоні йому немає місця"
        else:
            note = f"{caption} {roll}: {_shape_note(name, font, lines)}"
            if rows is not None:
                note += f", рядків характеристик уміщається {rows}"
        if fit_state in ("one", "two") and not drawn_kind(kind, printer):
            # What the «Ж-1e» note said beyond the line count, kept on the line.
            if font != EZPL_FONT:
                fit += " дрібнішим шрифтом"
            if rows is not None:
                fit += f", рядків характеристик уміщається {rows}"
        labels.append(
            {
                "kind": kind,
                "caption": caption,
                "roll": roll,
                "lines": len(lines),
                "rows": rows,
                "font": font,
                "by_setting": False,
                "note": note,
                "fit": fit,
                "fit_state": fit_state,
            }
        )
    return labels


def title_fit_report(
    name: str, title: TitleSetting = AUTO_TITLE, card_rows: list[LabelRow] | None = None
) -> dict:
    """How this name prints on each of the four stickers, computed by the builders themselves.

    Every note is the label actually being laid out for the roll in the
    machine its kind goes to today — the saved layout where there is one — so
    the card editor never shows a count of its own that the print could
    contradict. «1 рядок» is the label as it always was;
    «2 рядки (після «…»)» is the «Ж-1e» second line, naming the word it breaks
    after; «1 рядок дрібнішим шрифтом» a narrower face («Ж-1f», «Ж-1g»);
    anything else is the sentence the print would refuse with, said before
    anybody saves.

    `title` is the card's setting as the editor holds it. The answer carries
    the setting as it applies to this name (`setting`: a break past the last
    word, or a face with no usable cell, reads as automatic), whether the
    AUTOMATIC layout splits the name on any sticker (`auto_split`, the editor's
    amber note), and which narrower faces the card may choose
    (`measured_fonts` — the wire name predates «Ж-1g»; it lists the usable
    faces, C and B, measured or bounded).

    `card_rows` («НЛ-3b») are the saved card's characteristic lines, for the
    spec sticker's `fit` line: they bound how large the name is set there.
    """
    labels = _title_fit_labels(name, title, card_rows)
    applied = effective_title(name, title)
    auto_labels = labels if applied == AUTO_TITLE else _title_fit_labels(name, AUTO_TITLE)
    return {
        "chars": len(name),
        "labels": labels,
        "setting": {"break": applied.break_after, "font": applied.font},
        "auto_split": any(label["lines"] == 2 for label in auto_labels),
        "measured_fonts": measured_title_fonts(),
    }


def measured_title_fonts() -> list[str]:
    """The usable faces a card may choose for its article, widest first: C, then B.

    Usable is measured or bounded (`label_render.font_usable`): since «Ж-1g»
    C and B carry an upper bound on their cell, which is all a line needs to
    be fitted by.
    """
    return [font for font in narrower_fonts() if font in TITLE_FONTS]


# What the card's save and the preview say about a letter with no usable cell.
# Unreachable while C and B carry their bounds; it guards the day one is
# withdrawn with cards still holding it.
FONT_UNSUPPORTED = (
    "Шрифт {font} для артикула не підтримується - оберіть «Автоматично» або "
    "перенесення на другий рядок."
)


def font_refusal(font: str | None) -> str | None:
    """The refusal for a face the card may not choose, or None."""
    if font is None or font_usable(font):
        return None
    return FONT_UNSUPPORTED.format(font=font)


def title_setting_refusal(name: str, title: TitleSetting) -> str | None:
    """Why the card's save refuses this article setting, or None («Ж-1f»).

    Two refusals. A face with no usable cell. And a line the setting puts past
    the room of a sticker that refuses rather than drops, in every face of
    its ladder — the spec label and the two 65 x 20 stickers, laid out by
    their own builders on the roll each kind goes to today; the unit label
    falls back on its own and is not asked.
    Anything else these builders would refuse — a name too long even for the
    automatic layout, a kind pointed at a narrow roll — is not the setting's
    doing, and the print says it as it always has.
    """
    refusal = font_refusal(title.font)
    if refusal is not None:
        return refusal
    if effective_title(name, title) == AUTO_TITLE:
        return None
    for kind in ("battery_spec", BATTERY_SMALL_KIND, BOX_KIND):
        printer = printer_for_kind(kind)
        try:
            if kind == "battery_spec":
                plan_label(name, [], printer, title)
            elif kind == BATTERY_SMALL_KIND:
                battery_small_label(name, "1,95", "08.2026", "кг", printer, title)
            else:
                box_label(name, 9, "08.2026", printer, title)
        except TitleSettingError as exc:
            return str(exc)
        except LabelOverflowError:
            continue
    return None


def _build_label_job(
    title: str,
    rows: list[LabelRow],
    printer: PrinterRecord,
    copies: int,
    setting: TitleSetting = AUTO_TITLE,
) -> bytes:
    """Spell one label as printer commands and repeat it. Runs in a thread.

    This used to draw the label and send it as a `GW` bitmap. On 21.08.2026 the
    plant printed the first real run of box labels and every one came out
    blank, while the two machines fed by `AD` commands printed correctly the
    same afternoon — see the `label_render` docstring for why blank rules out
    a polarity mistake and points at the command itself.

    «НЛ-1a»: a printer switched to «Малюнок (рівні поля)» gets the sticker
    drawn by the server instead (`label_draw`), one `Q` picture and a count.
    """
    if drawn_kind("battery_spec", printer):
        return spec_picture_job(title, rows, printer, copies, setting)
    return ezpl_text_label(title, rows, printer, copies, setting)


async def _render_job(
    title: str,
    rows: list[LabelRow],
    printer: PrinterRecord,
    copies: int,
    setting: TitleSetting = AUTO_TITLE,
) -> bytes:
    try:
        return await asyncio.to_thread(_build_label_job, title, rows, printer, copies, setting)
    except LabelOverflowError as exc:
        # The message is already Ukrainian and already addressed to the person
        # at the print form, who is the only one who can act on it.
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def unit_qr_label(
    serial: str,
    article: str,
    date_text: str,
    printer: PrinterRecord,
    mode: str | None = None,
    input_mode: str | None = None,
    title: TitleSetting = AUTO_TITLE,
) -> list[LabelItem]:
    """One unit label as it prints on this printer's roll: the saved layout («П-9»)
    or `unit_qr_items`, the three tiers the roll decides between."""
    return items_for(
        UNIT_QR_KIND,
        printer,
        {"serial": serial, "article": article, "date": date_text, "title_setting": title},
        lambda: unit_qr_items(serial, article, date_text, printer, mode, input_mode, title),
        mode,
        input_mode,
    )


def build_unit_qr_job(
    serial: str,
    article: str,
    date_text: str,
    printer: PrinterRecord,
    mode: str | None = None,
    title: TitleSetting = AUTO_TITLE,
) -> bytes:
    """One unit label as a complete job. Runs in a thread.

    The unit label's twin of `_build_label_job` («З-2», 11.09.2026): one label
    per job, because every label carries its own serial and one job per serial
    is what lets a reprint be exactly one label. `mode` is None everywhere but
    the diagnostic, which is what makes `UNIT_QR_RENDER` decide at render time.

    No trailer: one job per serial and a trailer per job is one blank label per
    printed one, which is what a run of five put on the floor on 19.09.2026.
    The older kinds keep theirs — see `ezpl_items`.

    «НЛ-1b»: drawn when the kind is (`drawn_kind`) — never for the diagnostic,
    which passes a `mode` to test the printer's own QR command. A drawn label
    that does not fit prints by the text path (N3), so a station's run never
    stops on typography.
    """
    if mode is None:
        drawn = drawn_or_none(
            UNIT_QR_KIND,
            printer,
            lambda: unit_content(serial, article, date_text, printer, title),
            cached=False,
        )
        if drawn is not None:
            return picture_job(drawn.image, printer, trailer=False)
    return ezpl_items(
        [unit_qr_label(serial, article, date_text, printer, mode, None, title)],
        printer,
        trailer=False,
    )


async def render_unit_qr_job(
    serial: str,
    article: str,
    date_text: str,
    printer: PrinterRecord,
    mode: str | None = None,
    title: TitleSetting = AUTO_TITLE,
) -> bytes:
    """`_render_job` for the unit label: off the event loop, an overflow as a 422."""
    try:
        return await asyncio.to_thread(
            build_unit_qr_job, serial, article, date_text, printer, mode, title
        )
    except LabelOverflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def submit_battery_spec_print_job(db: AsyncSession, request, current_user: Worker) -> str:
    """Queue the extended battery label and return the model it names."""
    card = await load_battery_card(db, request.battery_id, request.include_positions)
    if not card.rows:
        raise HTTPException(
            status_code=422,
            detail="У картці батареї немає жодного заповненого рядка - друкувати нічого",
        )

    printer = printer_for_kind("battery_spec")
    ezpl_bytes = await _render_job(card.name, card.rows, printer, request.amount, card.title)
    await print_queue.put({"label_kind": "battery_spec", "ezpl": ezpl_bytes, "title": card.name})

    logger.info(
        f"[ДРУК] {current_user.full_name} поставив у чергу {request.amount} наклейок "
        f"«{card.name}» ({len(card.rows)} рядків)"
    )
    return card.name


async def submit_box_print_job(db: AsyncSession, request, current_user: Worker) -> dict:
    """Queue the box labels for an order, and say what the stack will look like.

    Returns the breakdown rather than just «ok»: the person at the form has
    already been shown it, and the reply is what the toast repeats back.
    """
    card = await load_battery_card(db, request.battery_id)
    if request.total_units is not None:
        runs = box_runs(request.total_units, request.units_per_box)
    else:
        runs = [BoxRun(units=request.units_per_box, labels=request.boxes)]

    date_text = request.date_str or default_production_month()
    printer = printer_for_kind("box")
    # Every job is built before the first is queued, so no run is queued if a
    # later one would overflow («Р-3»). The text guard is the twin of the one
    # in `submit_battery_print_job`: this label's positions are literals for a
    # 65 x 20 roll. A drawn run that fits needs no guard; one that does not
    # fit prints by the text path (N3, «НЛ-1b») and is guarded like it.
    jobs: list[bytes] = []
    for run in runs:
        drawn = await asyncio.to_thread(
            drawn_or_none,
            BOX_KIND,
            printer,
            partial(box_content, card.name, run.units, date_text, card.title),
        )
        if drawn is not None:
            jobs.append(picture_job(drawn.image, printer, copies=run.labels))
            continue
        items = box_label(card.name, run.units, date_text, printer, card.title)
        try:
            assert_items_fit(items, printer, FIXED_LABEL_REPAIR)
        except LabelOverflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        jobs.append(ezpl_items([items] * run.labels, printer))
    for ezpl_bytes in jobs:
        await print_queue.put({"label_kind": "box", "ezpl": ezpl_bytes, "title": card.name})

    labels = total_labels(runs)
    logger.info(
        f"[ДРУК] {current_user.full_name} поставив у чергу {labels} коробкових наклейок "
        f"«{card.name}» на {date_text}"
    )
    return {
        "name": card.name,
        "date_str": date_text,
        "labels": labels,
        "runs": [{"units": run.units, "labels": run.labels} for run in runs],
    }


async def _fixed_preview(items: Sequence[LabelItem], printer: PrinterRecord) -> bytes:
    """The preview of a fixed-coordinate label, refusing where the print would.

    The picture used to be drawn with the overflowing text simply running past
    the edge of the canvas, which reads as a rendering quirk rather than as the
    ruined roll it is. The form now gets the sentence the print route would
    answer with, before anybody presses the button («Р-3»).
    """
    try:
        assert_items_fit(items, printer, FIXED_LABEL_REPAIR)
    except LabelOverflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await _preview_png(items, printer)


async def _preview_png(items: Sequence[LabelItem], printer: PrinterRecord) -> bytes:
    """Placed strings to a PNG, both halves off the event loop (invariant 21)."""
    image = await asyncio.to_thread(render_items, items, printer)
    return await asyncio.to_thread(label_png, image, 3)


async def _drawn_png(sticker: DrawnSticker) -> bytes:
    return await asyncio.to_thread(label_png, sticker.image, 3)


async def render_label_preview(db: AsyncSession, request) -> bytes:
    """The PNG of a label nobody has printed yet (`render_label_preview_exact` without the flag)."""
    png, _ = await render_label_preview_exact(db, request)
    return png


async def render_label_preview_exact(db: AsyncSession, request) -> tuple[bytes, bool]:
    """The PNG of a label nobody has printed yet, and whether it is the sticker itself.

    The flag is True exactly when the picture is the one the head will burn:
    the kind is drawn on its printer (`drawn_kind`) and this card fits drawn.
    A drawn kind whose card falls back to the text path (N3) answers False,
    with the approximate text picture.

    Drawn from the same placed strings that become the bytes sent to the head:
    a preview built by separate code is a drawing of a label rather than the
    label, and nothing notices when the two drift apart.

    All four stickers since 22.08.2026. The two fixed-layout ones were left out
    at first only because nothing could draw them — they were format strings,
    not a layout anything could read back — which left the two labels the plant
    prints most often as the two nobody could check before pressing print.

    Doors in, by kind. `people` needs no database at all: a code, a role and the
    number the run starts at. `battery_small` reads the card. The two big ones
    take either a battery id, for what the card says today, or the draft on the
    card editor's screen — «save it to see it» is the wrong way round for a
    screen whose whole job is arranging those lines.
    """
    if request.kind == "people":
        # A run is a stack of stickers differing only in their number, so the
        # picture is the first one and the form says what follows it.
        code = ezpl_field(request.worker_code or "")
        role = request.role
        if request.trainee_number is not None:
            code, role = trainee_code(request.trainee_number), "trainee"
        if not code:
            raise HTTPException(status_code=422, detail="Оберіть працівника")
        final_text, specific_x = worker_label_text(code, role)
        people_printer = printer_for_kind("people")
        counter = max(request.start_from, 1)
        drawn = await asyncio.to_thread(
            drawn_or_none, "people", people_printer, lambda: people_content(final_text, counter)
        )
        if drawn is not None:
            return await _drawn_png(drawn), True
        items = worker_label_items(final_text, specific_x, counter)
        return await _preview_png(items, people_printer), False

    # «Ж-1f»: a face with no usable cell is refused before anything is drawn —
    # the picture would be laid out by a cell this code does not know.
    refusal = font_refusal(getattr(request, "title_font", None))
    if refusal is not None:
        raise HTTPException(status_code=422, detail=refusal)

    if request.kind == "battery_small":
        if request.battery_id is None:
            raise HTTPException(status_code=422, detail="Оберіть батарею")
        card = await load_battery_card(db, request.battery_id)
        small_printer = printer_for_kind("battery_small")
        small_date = request.date_str or default_production_month()
        drawn = await asyncio.to_thread(
            drawn_or_none,
            BATTERY_SMALL_KIND,
            small_printer,
            lambda: small_content(card.name, card.weight, small_date, card.weight_unit, card.title),
        )
        if drawn is not None:
            return await _drawn_png(drawn), True
        try:
            sticker = battery_small_label(
                card.name,
                card.weight,
                small_date,
                card.weight_unit,
                small_printer,
                card.title,
            )
        except LabelOverflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return await _fixed_preview(sticker, small_printer), False

    if request.lines is not None:
        title = (request.title or "").strip()
        card_rows = rows_from_pairs([(line.label, line.value) for line in request.lines])
        per_box = request.units_per_box
        # The card editor's draft carries the setting on screen, so a chip
        # pressed is a picture redrawn before anybody saves.
        setting = TitleSetting(
            getattr(request, "title_break", None), getattr(request, "title_font", None)
        )
    else:
        card = await load_battery_card(db, request.battery_id, request.include_positions)
        title = card.name
        card_rows = card.rows
        per_box = request.units_per_box or card.units_per_box
        setting = card.title

    if not title:
        raise HTTPException(status_code=422, detail="Вкажіть назву батареї")

    if request.kind == "box":
        box_printer = printer_for_kind("box")
        box_date = request.date_str or default_production_month()
        drawn = await asyncio.to_thread(
            drawn_or_none,
            BOX_KIND,
            box_printer,
            lambda: box_content(title, per_box or 1, box_date, setting),
        )
        if drawn is not None:
            return await _drawn_png(drawn), True
        try:
            box = box_label(title, per_box or 1, box_date, box_printer, setting)
        except LabelOverflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return await _fixed_preview(box, box_printer), False

    rows = card_rows
    printer = printer_for_kind("battery_spec")

    # No refusal for an empty `rows`. `render_label` draws a title on its own
    # (`max(..., default=0)`, `if rows else 0`), and a card being typed up has
    # a name before it has values. The old 422 made the screen whose only job
    # is showing what will print show «тут ничего не рисуется» instead.
    exact = drawn_kind("battery_spec", printer)
    try:
        if exact:
            # «НЛ-1a»: the picture the printer will burn, dot for dot.
            drawn_spec = await asyncio.to_thread(draw_spec, title, rows, printer, setting)
            image = drawn_spec.image
        else:
            image = await asyncio.to_thread(render_label, title, rows, printer, setting)
    except LabelOverflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await asyncio.to_thread(label_png, image, 3), exact


def preview_is_exact(kind: str) -> bool:
    """Whether the preview of `kind` is the label itself, or an approximation («НЛ-1a»).

    Only a drawn sticker is exact: the server made the very picture the head
    burns. Every resident-font sticker is drawn on screen in a monospaced face
    while the printer's own font is proportional, so the screen says so
    («Перегляд приблизний…»). Since «НЛ-1b» that is `drawn_kind` for the kind
    on its printer; the preview route takes the per-card answer from
    `render_label_preview_exact`, which also knows a card that fell back (N3).
    """
    return drawn_kind(kind, printer_for_kind(kind))


# Long enough for a machine that is merely busy with a run somebody else
# started, short enough that the director does not think the page has hung.
TEST_PRINT_TIMEOUT = 30.0

# What each diagnostic label calls itself, in the row above the device. Short
# enough to fit at any size the layout picks, and different enough to be read
# off two labels lying on a desk.
TEST_TEXT_MARK = "ТЕКСТ"
TEST_GRAPHIC_MARK = "РАСТР"

# The serial on a diagnostic unit label. `battery_unit_serial_seq` starts at 1
# and `mint_serial` refuses 0, so this number is never on a real pack: a test
# label that strays onto the floor and gets scanned answers «не знайдено»
# instead of crediting somebody with unit number one. It is still ten digits
# with a valid check digit, so it proves the whole scan path up to the lookup.
TEST_UNIT_SERIAL = "0000000000"

# The same two words as the pair above, because they answer the same question
# about a different command: spelled (`W`) or drawn (`Q`).
TEST_UNIT_MARKS = {UNIT_QR_NATIVE: TEST_TEXT_MARK, UNIT_QR_BITMAP: TEST_GRAPHIC_MARK}


def _test_layout(
    printer: PrinterRecord, device_row: LabelRow, mark: str
) -> tuple[str, list[LabelRow]]:
    """The diagnostic label's title and rows, cut down to what this roll holds.

    The card's name and «Пристрій: …» fit 58 x 40 and 65 x 20. A 30 x 20 roll
    holds thirteen characters a line, so neither fits there and every press of
    «Тестовий друк» on a 30 x 20 card was refused before anything was queued --
    the station printers and the server's people machine alike, seen on
    station-1 on 03.10.2026 as sixteen 422s in a row. There the label falls back
    to the card's code, which is what tells the stack apart, and the method
    row, which is the answer the test exists for; the device is dropped.
    """
    rows = [LabelRow("Спосіб", mark), device_row]
    try:
        plan_label(printer.label_uk, rows, printer)
    except LabelOverflowError:
        return printer.code, [LabelRow("Спосіб", mark)]
    return printer.label_uk, rows


def _build_test_print(printer: PrinterRecord, device_row: LabelRow) -> bytes:
    """Both diagnostic labels as one job. Runs in a worker thread.

    Concatenated rather than queued twice: two queue entries can be separated
    by somebody else's run, and two test labels are only an answer while they
    come off the roll next to each other.
    """
    spelled = ezpl_text_label(*_test_layout(printer, device_row, TEST_TEXT_MARK), printer)
    drawn = render_label(*_test_layout(printer, device_row, TEST_GRAPHIC_MARK), printer)
    return spelled + ezpl_graphic(drawn, printer)


# «НЛ-1a»: the method row of the drawn test sticker.
TEST_PICTURE_MARK = "Малюнок"


def _build_picture_test_print(printer: PrinterRecord, device_row: LabelRow) -> bytes:
    """One sticker drawn by the server, as «Вид наклейок: Малюнок» would print it.

    The card's name, the method, the roll and the device, in the drawn look
    (`label_draw`), whatever the card's mode is today: it is the proof offered
    before the switch. What does not fit the roll is dropped from the end —
    the device first, then the roll — and on the narrowest rolls the card's
    code stands in for its name, as in `_test_layout`. Runs in a worker thread.
    """
    method = LabelRow("Спосіб", TEST_PICTURE_MARK)
    roll = LabelRow("Рулон", f"{printer.width_mm} × {printer.height_mm} мм")
    attempts = (
        (printer.label_uk, [method, roll, device_row]),
        (printer.label_uk, [method, roll]),
        (printer.label_uk, [method]),
    )
    for title, rows in attempts:
        try:
            return picture_job(draw_spec(title, rows, printer).image, printer)
        except LabelOverflowError:
            continue
    # The last resort raises its own refusal when even the code does not fit.
    return picture_job(draw_spec(printer.code, [method], printer).image, printer)


# «НЛ-1b»: the article on a kind's drawn test sticker, and the code on a test
# badge — one digit short of a badge, so scanned it is no badge at all (a code
# of the right length could, however unlikely, be somebody's credential).
TEST_KIND_TITLE = "Тест малюнком"
TEST_BADGE_DATA = "0" * (BADGE_DIGITS - 1)
TEST_BADGE_NAME = "Тест Друку"
# The kinds «Надрукувати пробну малюнком» exists for, in the panel's order.
PICTURE_TEST_KINDS = (
    "people",
    BATTERY_SMALL_KIND,
    "battery_spec",
    BOX_KIND,
    UNIT_QR_KIND,
    BADGE_KIND,
)


def _build_kind_picture_test_print(
    printer: PrinterRecord, kind: str, device_row: LabelRow
) -> bytes:
    """One sticker of `kind` drawn by the server on `printer`, whatever its switches say.

    «Надрукувати пробну малюнком» beside a kind on «Принтери та формати»
    («НЛ-1b», N1): the paper a person looks at before turning «Малюнком» on.
    Sample values a real sticker could carry; nothing is written anywhere.
    Raises `LabelOverflowError` when even the sample does not fit the roll.
    Runs in a worker thread.
    """
    dots = roll_dots(printer)
    month = f"{today_kyiv():%m.%Y}"
    if kind == "battery_spec":
        return _build_picture_test_print(printer, device_row)
    if kind == BATTERY_SMALL_KIND:
        content = small_content(TEST_KIND_TITLE, "1,95", month, "кг")
        return picture_job(draw_once(content, *dots).image, printer, extra=SMALL_EXTRA)
    if kind == BOX_KIND:
        return picture_job(draw_once(box_content(TEST_KIND_TITLE, 9, month), *dots).image, printer)
    if kind == "people":
        final_text, _ = worker_label_text("ТЕСТ", "solderer")
        return pictures_job([draw_once(people_content(final_text, 1), *dots).image], printer)
    if kind == UNIT_QR_KIND:
        content = unit_content(
            TEST_UNIT_SERIAL, TEST_KIND_TITLE, f"{today_kyiv():%d.%m.%Y}", printer
        )
        return picture_job(draw_once(content, *dots).image, printer, trailer=False)
    if kind == BADGE_KIND:
        content = badge_content(TEST_BADGE_DATA, TEST_BADGE_NAME, printer)
        return picture_job(draw_once(content, *dots).image, printer)
    raise ValueError(f"unknown label kind: {kind!r}")


# «Лінійка шрифтів» («Ж-1f», 30.10.2026). The owner wants a long article on
# one line, and the only faces narrower than D on these heads are the internal
# B and C. Since «Ж-1g» they are laid out by an upper bound on their cell
# (`label_render.EZPL_CELLS`), so the ruler is no longer a measurement anybody
# waits on: it shows how each face looks on this roll, Cyrillic included.
RULER_DIGITS = "0123456789" * 4
RULER_CYRILLIC = "АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЬЮЯ"
RULER_FONTS = ("B", "C", "D")
# The rolls the battery stickers print on; a ruler is a question about them.
RULER_ROLLS = ((58, 40), (65, 20))
RULER_X = 16
# One D cell of height and two dots of air: the tightest a row is set. The
# other two faces are smaller than D by the manual's point sizes, so no row
# of theirs is taller than a D row.
RULER_ROW_MIN = 26
RULER_ROW_MAX = 48


def ruler_items(printer: PrinterRecord) -> list[TextItem]:
    """The «лінійка шрифтів» test label: how the narrower faces look on this head.

    For each of B, C and D at multiplier 1: a row of forty digits from x = 16
    and a row of the Ukrainian capitals, the pair's letter printed in D at
    x = 0 in front of the digits (D is sixteen dots wide, so the letter ends
    where the digits start). Forty digits are wider than either roll even in a
    face half as wide as D, so every row runs off the right edge: the count
    of whole digits left on the paper is how many characters of that face a
    line holds. The capitals show whether the face carries Cyrillic in cp1251
    at all.

    Laid out to the roll's height, from 1 mm down, the rows spread evenly up
    to 48 dots apart: six rows on 58 x 40 (48 dots apart), and on 65 x 20 the
    six rows would be 24 dots apart — tighter than D's own cell — so the
    Cyrillic row of B is dropped there and five rows go 28 apart. B is the
    narrowest face and the least likely to be chosen; its digits still print.

    Nothing waits on it since «Ж-1g»: C and B are fitted by an upper bound on
    their cell, so more digits on the paper than the bound implies changes
    nothing, and fewer contradicts the manual — then the bound in
    `label_render.EZPL_CELLS` grows by what is missing.
    """
    height = printer.height_mm * DOTS_PER_MM
    top = DOTS_PER_MM
    rows: list[tuple[str, str]] = []
    for font in RULER_FONTS:
        rows.append((font, RULER_DIGITS))
        rows.append((font, RULER_CYRILLIC))
    step = (height - 2 * top) // len(rows)
    if step < RULER_ROW_MIN:
        rows.remove(("B", RULER_CYRILLIC))
        step = (height - 2 * top) // len(rows)
    if step < RULER_ROW_MIN:
        raise LabelOverflowError(
            "Наклейка занадто низька для лінійки шрифтів. Перевірте розміри в картці принтера."
        )
    step = min(step, RULER_ROW_MAX)
    items: list[TextItem] = []
    y = top
    for font, text in rows:
        if text == RULER_DIGITS:
            items.append(TextItem(EZPL_FONT, 0, y, 1, font))
        items.append(TextItem(font, RULER_X, y, 1, text))
        y += step
    return items


def _build_ruler_print(printer: PrinterRecord) -> bytes:
    """The ruler as one job: one label, then the trailer every job of the older kinds ends with."""
    return ezpl_items([ruler_items(printer)], printer)


def _build_unit_qr_test_print(printer: PrinterRecord, mode: str, date_text: str) -> bytes:
    """The unit-label diagnostic as one job. Runs in a worker thread.

    `bitmap` is one label. `native` is one label per data mode in
    `QR_INPUT_MODES_TRIED`, in that order, each naming its mode on the article
    line («З-0», 11.09.2026): the data-mode field of `W` is the least certain
    part of the command, and a blank label in one mode must not become the
    verdict «W does not work» when another mode would have printed. One job
    for the reason `_build_test_print` gives — the labels are only an answer
    while they come off the roll together.

    No trailer, the same as the production job this diagnoses: what comes off
    the roll must be what a run puts there, or the test answers a question
    nobody asked. Counting is the reading — native is three labels, bitmap is
    one, and a blank after them means the machine feeds one of its own.
    """
    article = f"Тест QR: {TEST_UNIT_MARKS[mode]}"
    if mode == UNIT_QR_BITMAP:
        labels = [unit_qr_label(TEST_UNIT_SERIAL, article, date_text, printer, mode)]
    else:
        labels = [
            unit_qr_label(
                TEST_UNIT_SERIAL,
                f"{article}, режим {input_mode}",
                date_text,
                printer,
                mode,
                input_mode,
            )
            for input_mode in QR_INPUT_MODES_TRIED
        ]
    return ezpl_items(labels, printer, trailer=False)


async def refuse_unless_ready(db: AsyncSession, printer: PrinterRecord) -> dict[str, str]:
    """Refuse, before anything is queued, a machine that would leave the run with no paper.

    The checks «Тестовий друк» has always made, kept in one place since «Т-1»
    (03.10.2026) prints the badge through them too: a switched-off card, a
    station PC that is not ready, a network printer that does not answer or
    has its cover open, a USB card on the emulation or on a missing node.
    Returns the probe, which the diagnostic label prints.
    """
    if not printer.is_active:
        raise HTTPException(
            status_code=409,
            detail=f"Принтер «{printer.label_uk}» вимкнений у налаштуваннях картки",
        )

    if printer.transport == TRANSPORT_AGENT:
        # «М-1»: the same button, asked of the PC that owns the machine. The
        # station printer is where the printer day's verdict actually matters
        # (docs/printing.md: the verdict is per machine), so this diagnostic
        # has to reach it -- and it is the one press that proves the whole
        # chain, enrolment to paper, before a worker depends on it.
        from services.print_agent_service import agent_and_state, not_ready_detail

        agent, probe = await agent_and_state(db, printer)
        refusal = not_ready_detail(printer.label_uk, agent, probe["state"])
        if refusal is not None:
            # «ПГ-1», P-168 D3: the refusal is told to the floor too; never raises.
            from services.table_printer_alert import after_refusal

            await after_refusal(printer)
            raise HTTPException(status_code=503, detail=refusal)
    elif printer.transport == TRANSPORT_TCP:
        # «Т-3»: asked now, not left to the queue -- the press is the proof the
        # address on the card is a printer, and the person is looking at the
        # card while it answers.
        try:
            condition = await query_condition_network(
                printer.address or "", CONDITION_QUERY_DEADLINE_SECONDS
            )
        except PrinterUnreachableError as exc:
            raise HTTPException(
                status_code=503, detail=unreachable_sentence(printer.label_uk, printer.address)
            ) from exc
        remember_condition(printer.code, condition)
        _network_failures.pop(printer.code, None)
        if refuses(condition):
            raise HTTPException(
                status_code=503,
                detail=condition_sentence(condition, printer.label_uk, transport=TRANSPORT_TCP),
            )
        probe = network_probe(printer)
    else:
        probe = await asyncio.to_thread(probe_printer, printer.usb_serial, printer.device_fallback)
        if probe["state"] == PROBE_MOCK and not emulation_allowed():
            raise HTTPException(status_code=503, detail=MOCK_REFUSAL.format(label=printer.label_uk))
        if probe["state"] == PROBE_MISSING:
            # Named before anything is queued: the drain task would report the
            # same thing into a log nobody is reading at that moment.
            raise HTTPException(
                status_code=503,
                detail=f"Пристрій {probe['device']} не існує на сервері. "
                f"Перевірте правило udev для серійного номера {printer.usb_serial}.",
            )
    return probe


async def print_and_wait(
    printer: PrinterRecord,
    ezpl_bytes: bytes,
    title: str,
    label_kind: str,
    probe: dict[str, str],
) -> None:
    """Queue one finished job at `printer` and hold the request until the machine took it.

    The answer «Тестовий друк» gives in its HTTP response, shared since «Т-1»
    (03.10.2026): a badge is written to the database only once its sticker
    has left the queue, so a failure here leaves the old badge in force.
    Every way the machine can fail is one sentence that names it.
    """
    result: asyncio.Future = asyncio.get_running_loop().create_future()
    await print_queue.put(
        {
            "printer_code": printer.code,
            "label_kind": label_kind,
            "ezpl": ezpl_bytes,
            "title": title,
            "result": result,
        }
    )

    try:
        await asyncio.wait_for(result, TEST_PRINT_TIMEOUT)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail=f"Принтер «{printer.label_uk}» не відповів за {int(TEST_PRINT_TIMEOUT)} секунд.",
        ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Пристрій {probe['device']} зник під час друку. "
            f"Перевірте правило udev і кабель.",
        ) from exc
    # Before the OSError arm, never after it: NotAPrinterDeviceError IS an OSError,
    # so below it this branch could not be reached and «Тестовий друк» would
    # answer «принтер не відповідає» about a machine that was never asked.
    except NotAPrinterDeviceError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Шлях {probe['device']} існує, але це не пристрій принтера. "
            f"Виправте його в картці принтера.",
        ) from exc
    except PrinterUnreachableError as exc:
        raise HTTPException(
            status_code=503, detail=unreachable_sentence(printer.label_uk, printer.address)
        ) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Принтер «{printer.label_uk}» не відповідає: {exc}",
        ) from exc


async def queue_test_print(
    db: AsyncSession,
    printer_code: str,
    unit_qr_mode: str | None = None,
    ruler: bool = False,
    actor: Worker | None = None,
    picture: bool = False,
    kind: str | None = None,
) -> dict:
    """One label, at one machine, with the answer in the HTTP response.

    The button behind «Тестовий друк». Most jobs are answered the moment they
    are queued, which is right for a run of stickers and useless for a director
    asking «is this printer alive» — so this job carries a future the drain task
    resolves, and the caller waits on it.

    Goes through the queue rather than writing to the device directly: the
    per-printer worker exists because two runs interleaved on one head produce
    two half-labels, and a diagnostic that can ruin a roll is not one.

    `unit_qr_mode` («З-0», 11.09.2026) swaps the text/bitmap pair for the unit
    label in that mode — `native` or `bitmap` — on this machine, laid out for
    its roll, carrying `TEST_UNIT_SERIAL`: one label for `bitmap`, one per
    candidate data mode for `native` (`_build_unit_qr_test_print`). One press
    per mode on the printer day, nothing written to the database; which label
    comes off the roll readable, and scans, is the verdict docs/printing.md
    records.

    `ruler` («Ж-1f», 30.10.2026) prints the «лінійка шрифтів» instead
    (`ruler_items`): one label, on the two battery rolls only, journalled under
    «Принтери» with who pressed it, because its photograph becomes two numbers
    in the code and the journal is where «which machine, when» is read.

    `picture` («НЛ-1a») prints one sticker drawn by the server
    (`_build_picture_test_print`): the proof the card offers before
    «Вид наклейок» is switched to «Малюнок (рівні поля)». With `kind`
    («НЛ-1b») it is that kind's own sticker with sample values
    (`_build_kind_picture_test_print`), the proof before its «Малюнком».
    """
    if sum((ruler, unit_qr_mode is not None, picture)) > 1:
        raise HTTPException(
            status_code=422, detail="Оберіть один тест: лінійку шрифтів, QR або малюнок"
        )
    if kind is not None and (not picture or kind not in PICTURE_TEST_KINDS):
        raise HTTPException(
            status_code=422, detail="Пробна наклейка малюнком - лише для виду наклейок"
        )
    if unit_qr_mode is not None and unit_qr_mode not in UNIT_QR_MODES:
        # The route types the parameter, so reaching this is a caller bug.
        raise ValueError(f"unknown unit QR mode: {unit_qr_mode!r}")
    try:
        printer = printer_for(printer_code)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Такого принтера немає") from exc

    if ruler and (printer.width_mm, printer.height_mm) not in RULER_ROLLS:
        raise HTTPException(
            status_code=422,
            detail=(
                "Лінійка шрифтів друкується на рулонах 58 × 40 і 65 × 20, а в картці "
                f"«{printer.label_uk}» - {printer.width_mm} × {printer.height_mm}"
            ),
        )

    probe = await refuse_unless_ready(db, printer)

    # Two labels, not one, and this is the whole point of the button today.
    #
    # The first is built the way every real job is now built — `AD` commands,
    # the same envelope the two working machines have taken for years. The
    # second is the bitmap that came out blank on 21.08.2026, in that same
    # envelope. One press, two labels: whichever of them carries readable text
    # says what this machine understands, and that answer decides whether the
    # drawn label ever comes back or whether `ezpl_graphic` and
    # `printers.graphic_invert` go in the next batch.
    #
    # The label says where it came from too, so a stack off three machines can
    # still be told apart after the fact.
    device_row = LabelRow("Пристрій", probe["device"])
    title = f"Тест: {printer.label_uk}"
    if ruler:
        try:
            ezpl_bytes = await asyncio.to_thread(_build_ruler_print, printer)
        except LabelOverflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        title = f"Лінійка шрифтів: {printer.label_uk}"
    elif unit_qr_mode is not None:
        # Addressed by `printer_code` like the pair below, not by the unit_qr
        # kind: the printer day asks what THIS machine does with a QR, which
        # includes the batteries machine the kind does not point at yet.
        try:
            ezpl_bytes = await asyncio.to_thread(
                _build_unit_qr_test_print, printer, unit_qr_mode, f"{today_kyiv():%d.%m.%Y}"
            )
        except LabelOverflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        title = f"Тест QR ({unit_qr_mode}): {printer.label_uk}"
    elif picture and kind is not None:
        try:
            ezpl_bytes = await asyncio.to_thread(
                _build_kind_picture_test_print, printer, kind, device_row
            )
        except LabelOverflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        title = f"Тест малюнком ({kind}): {printer.label_uk}"
    elif picture:
        try:
            ezpl_bytes = await asyncio.to_thread(_build_picture_test_print, printer, device_row)
        except LabelOverflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        title = f"Тест малюнком: {printer.label_uk}"
    else:
        try:
            ezpl_bytes = await asyncio.to_thread(_build_test_print, printer, device_row)
        except LabelOverflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    await print_and_wait(printer, ezpl_bytes, title, "test", probe)

    if ruler and actor is not None:
        db.add(
            AdminActionLog(
                admin_name=actor.full_name,
                action_type="Принтери",
                description=(
                    f"Надрукував лінійку шрифтів на «{printer.label_uk}» "
                    f"({printer.width_mm} × {printer.height_mm} мм, {probe['device']})"
                ),
            )
        )
        await db.commit()

    logger.info(f"[ДРУК] Тестова наклейка «{printer.label_uk}» -> {probe['device']}")
    return {"state": probe["state"], "device": probe["device"]}


async def _poll_conditions_once() -> None:
    """One sweep over the machines on this server's own USB.

    Two sources land in one write: what a pre-write read saw (`remember_condition`,
    held because `_attempt_print` has no session) and what this sweep reads now.
    The fresh reading wins when both exist -- it is the later of the two.

    A printer whose lock is held is skipped, never waited for. A tick that
    queued behind a two-hundred-label run would commit a state minutes old and
    hold a pooled connection while doing it; a skipped tick costs twenty
    seconds, and the job that holds the lock does its own read before it writes.

    Nothing here refreshes the printer registry: the state lives on the row and
    the panel reads the row (`printer_admin_service._printer_dict`), so there is
    no cached copy to keep honest.
    """
    readings: dict[str, tuple[str, datetime]] = dict(_pending_conditions)
    _pending_conditions.clear()
    lost: list = []

    for printer in ordered_printers():
        if not printer.is_active or printer.transport == TRANSPORT_AGENT:
            continue
        lock = _device_lock(printer.code)
        if lock.locked():
            continue
        if printer.transport == TRANSPORT_TCP:
            async with lock:
                condition, gone = await _sweep_network(printer)
            if gone:
                lost.append(printer)
            if condition is not None:
                readings[printer.code] = (condition, now_kyiv())
            continue
        async with lock:
            port = get_printer_port_by_serial(printer.usb_serial, printer.device_fallback)
            condition = await asyncio.to_thread(
                query_condition, port, CONDITION_QUERY_DEADLINE_SECONDS
            )
        # None is «no change» -- an empty read happened once in 135 on the
        # bench, and writing `unknown` for it would make a healthy printer
        # flicker on the card every few minutes.
        if condition is not None:
            readings[printer.code] = (condition, now_kyiv())

    if not readings and not lost:
        return

    async with AsyncSessionLocal() as db:
        for code, (condition, read_at) in readings.items():
            await db.execute(
                update(Printer)
                .where(Printer.code == code)
                .values(last_condition=condition, last_condition_at=read_at)
            )
        await db.commit()
        if lost:
            await _tell_network_printers_lost(db, lost)


async def _sweep_network(printer) -> tuple[str | None, bool]:
    """One network printer's read: its condition, and whether it is lost now.

    Lost is said once, on the sweep that reaches TCP_LOST_AFTER_CHECKS; the
    count keeps rising after it so the card stays «не відповідає» and nobody
    is told twice. A connection resets it, and the next silence counts anew.
    """
    try:
        condition = await query_condition_network(
            printer.address or "", CONDITION_QUERY_DEADLINE_SECONDS
        )
    except PrinterUnreachableError:
        failures = _network_failures.get(printer.code, 0) + 1
        _network_failures[printer.code] = failures
        return CONDITION_UNKNOWN, failures == TCP_LOST_AFTER_CHECKS
    _network_failures.pop(printer.code, None)
    return condition, False


async def _tell_network_printers_lost(db: AsyncSession, printers: list) -> None:
    """`printer_lost` for a network printer: the kind «С-2» sends for a USB one."""
    import html

    from services.device_inventory import Notice, deliver

    notices = [
        Notice(
            code="printer_lost",
            audience=Permission.MANAGE_PRINTERS,
            text=(
                f"<b>Принтер «{html.escape(p.label_uk)}» не відповідає в мережі</b>\n"
                f"Адреса {html.escape(p.address or '')}, порт {TCP_PORT}. "
                "Перевірте кабель Ethernet і живлення принтера."
            ),
        )
        for p in printers
    ]
    await deliver(db, notices)


async def condition_poller():
    """Every twenty seconds, ask each USB printer what is wrong with it.

    Started beside `print_worker` in the lifespan and cancelled with it. The
    first sleep comes before the first sweep on purpose: at boot the printer
    registry may not have been loaded from the database yet, and a sweep over
    the builtin fallback cards would ask about serials this plant may not have.
    """
    logger.info("[СИСТЕМА] Опитування стану принтерів запущено.")
    try:
        while True:
            await asyncio.sleep(CONDITION_POLL_SECONDS)
            try:
                await _poll_conditions_once()
            except Exception:
                # A status channel that stops the process is worse than no
                # status channel: the sweep is diagnostics, printing is work.
                logger.exception("[ДРУК] Опитування стану принтерів не вдалося")
    except asyncio.CancelledError:
        logger.info("[СИСТЕМА] Опитування стану принтерів зупинено.")
        raise
