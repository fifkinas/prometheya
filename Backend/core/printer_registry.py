"""The printers, and which label goes to which one — as data, with a floor.

Two Godex printers were two module-level serials and an if/else. That shape
answered "which of the two" and nothing else: a third machine had no place to be
named, a roll change was a deploy, and the owner's «выбирать принтер» of
19.08.2026 — choosing the machine a label goes to — was not expressible at all.

This is `core/role_registry.py`'s trade made a second time, and it carries the
same floor for the same reason. Rights that are data can be switched off with a
click; printers that are data can be *misconfigured* with one — and a printer
card with the wrong serial does not fail, it prints battery labels onto the roll
of worker stickers. So:

1.  **`BUILTIN_PRINTERS` below is exactly what the code hardcoded before this
    module existed.** It ships in the image, the migration seeds the table from
    the same numbers, and every lookup falls back to it when `printers` is empty
    or unreadable. A wiped table is a plant that still prints this morning's
    labels.
2.  **The cache never empties itself on a failed read.** `refresh_printers`
    keeps the last good snapshot when the query raises: a database hiccup must
    not turn every printer into an emulation that silently produces nothing.
3.  Lookups stay synchronous, because the print worker resolves a card while
    draining a queue and has no session to hand.

**One backend replica**, same as the role cache: the API refreshes after every
write and at startup. A second replica would need an invalidation key in Redis.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger

# «НЛ-1a»: how a machine's stickers are made — `printers.print_mode`.
PRINT_MODE_TEXT = "text"
PRINT_MODE_PICTURE = "picture"
PRINT_MODES = (PRINT_MODE_TEXT, PRINT_MODE_PICTURE)
# The same two words as a type, for the payloads and the protocols that carry them.
PrintMode = Literal["text", "picture"]


class PrinterRecord:
    """One machine: how to find it, and what its roll is.

    Immutable by convention — the cache hands the same object to every print
    job, and a job that edited it would edit everybody's geometry.
    """

    __slots__ = (
        "address",
        "agent_id",
        "code",
        "darkness",
        "device_fallback",
        "gap_mm",
        "graphic_invert",
        "height_mm",
        "is_active",
        "label_uk",
        "print_mode",
        "speed",
        "transport",
        "usb_serial",
        "width_mm",
    )

    def __init__(
        self,
        code: str,
        label_uk: str,
        usb_serial: str,
        device_fallback: str,
        width_mm: int,
        height_mm: int,
        gap_mm: int,
        darkness: int,
        speed: int,
        is_active: bool = True,
        graphic_invert: bool = False,
        transport: str = "usb",
        agent_id: int | None = None,
        address: str | None = None,
        print_mode: str = "text",
    ) -> None:
        self.code = code
        self.label_uk = label_uk
        self.usb_serial = usb_serial
        self.device_fallback = device_fallback
        self.width_mm = width_mm
        self.height_mm = height_mm
        self.gap_mm = gap_mm
        self.darkness = darkness
        self.speed = speed
        self.is_active = is_active
        # Whether this machine reads a set bit in a `Q` picture as white rather
        # than black. Nobody can answer that from here: it is one checkbox on
        # the printer card so a first test print that comes out as a black
        # rectangle costs one label instead of a deploy.
        self.graphic_invert = graphic_invert
        # How the bytes reach this machine: `usb` is a device node on the
        # factory server, `agent` is a printer standing on a station PC that
        # dials out for its jobs. Last and defaulted because BUILTIN_PRINTERS
        # calls this constructor positionally, and the three machines in the
        # image are all on the server's own USB.
        self.transport = transport
        # The station PC an `agent` printer hangs on («С-2», 27.09.2026): the
        # print path hands its jobs to that PC's outbox without a session.
        self.agent_id = agent_id
        # A `tcp` printer's IPv4 address («Т-3»): the print path connects to it
        # on port 9100 with no session, so it rides the record.
        self.address = address
        # «НЛ-1a»: `text` (resident fonts, what the plant has always printed) or
        # `picture` (the server draws the sticker, services/label_draw.py).
        # Defaulted, so the three machines in the image stay on `text`.
        self.print_mode = print_mode


class LabelKindRecord:
    """One assignment: this kind of sticker prints on that machine.

    `drawn` («НЛ-1b», 05.12.2026) is the kind's own switch «Малюнком»: on a
    printer set to `picture` the sticker is drawn by the server only when this
    is on too (`printer_service.drawn_kind`). Off by default, so turning a
    printer to `picture` changes only the kinds somebody switched.
    """

    __slots__ = ("code", "drawn", "label_uk", "position", "printer_code")

    def __init__(
        self, code: str, label_uk: str, printer_code: str, position: int, drawn: bool = False
    ) -> None:
        self.code = code
        self.label_uk = label_uk
        self.printer_code = printer_code
        self.position = position
        self.drawn = drawn


# Lifted from printer_service as it stood before this module: ^Q20,2,0 ^W30
# ^H12 ^S5 for people, ^Q20,3,0 ^W65 ^H12 ^S4 for batteries. Do not "tidy" these
# numbers — they are the roll that is physically in each machine.
#
# The third printer's serial was read off its own self-test page (254607F6) and
# its roll measured by the owner at 58x40; the gap is the 3 mm the printer itself
# reports. Its fallback is MOCK here and the udev path on the factory server,
# where compose sets PRINTER_SPEC — the migration seeds the column from that env.
BUILTIN_PRINTERS: dict[str, PrinterRecord] = {
    "people": PrinterRecord("people", "Працівники", "250207F4", "MOCK", 30, 20, 2, 12, 5),
    "batteries": PrinterRecord("batteries", "Батареї", "254607DA", "MOCK", 65, 20, 3, 12, 4),
    "spec": PrinterRecord("spec", "Великі наклейки", "254607F6", "MOCK", 58, 40, 3, 12, 4),
}

# The box label rides on `batteries` rather than `spec`, and that is the owner's
# reading of the two rolls rather than an arrangement of the code: 22.08.2026,
# «наклейки на коробку переместить на маленькие но длинные». The 65x20 roll is
# in fact the WIDER of the two (488 usable dots against 432) — what it costs is
# height, and `plan_label` spends that by dropping the box label to a single
# body row. Moving it back is one line here plus a9e4c7b1d503 in reverse.
# The kind code of the unit label, spelled once. Both halves of the floor read
# it — the print stack to route a job, the read stack to pick this kind's runs
# out of `label_runs` («П-0») — and a read module may not import the print one,
# so it lives here, in the module both already depend on.
UNIT_QR_KIND = "unit_qr"
BADGE_KIND = "badge"

BUILTIN_LABEL_KINDS: dict[str, LabelKindRecord] = {
    "people": LabelKindRecord("people", "Етикетки працівників", "people", 1),
    "battery_small": LabelKindRecord("battery_small", "Батарея (мала)", "batteries", 2),
    # Drawn since «НЛ-1a»: the one kind that printed as a picture before the
    # switch existed, so the «НЛ-1b» migration sets it on and nothing changes.
    "battery_spec": LabelKindRecord(
        "battery_spec", "Батарея (характеристики)", "spec", 3, drawn=True
    ),
    "box": LabelKindRecord("box", "Коробка", "batteries", 4),
    # The QR on every assembled battery («З-2», 11.09.2026). On the 58x40 roll
    # because it is the only one with vertical room for a module grid beside
    # three text lines; the «З-0» printer day may send it to `batteries` instead,
    # which is a row edit on «Принтери та формати» — `unit_qr_items` reads the
    # roll off whichever card the kind resolves to. The «З-1» migration seeds the
    # identical row; the two have to agree, the file is only the floor.
    UNIT_QR_KIND: LabelKindRecord(UNIT_QR_KIND, "Етикетка виробу", "spec", 5),
    # A person's badge («Т-1», 03.10.2026): the QR that seats them at a table.
    # On the people roll, 30 x 20, the one the plant already buys; a8d3f1c6e529
    # seeds the row on whichever machine prints the people sticker.
    BADGE_KIND: LabelKindRecord(BADGE_KIND, "Бейдж працівника", "people", 6),
}

_printers: dict[str, PrinterRecord] = dict(BUILTIN_PRINTERS)
_label_kinds: dict[str, LabelKindRecord] = dict(BUILTIN_LABEL_KINDS)
_loaded_from_db = False


def reset_printers() -> None:
    """Back to the map that ships in the image. For tests."""
    global _loaded_from_db
    _printers.clear()
    _printers.update(BUILTIN_PRINTERS)
    _label_kinds.clear()
    _label_kinds.update(BUILTIN_LABEL_KINDS)
    _loaded_from_db = False


def loaded_from_database() -> bool:
    return _loaded_from_db


async def refresh_printers(db: AsyncSession) -> None:
    """Reload both tables into the process cache, or keep what we have.

    Deliberately does not raise: printing is the one thing the shop floor cannot
    wait for a fix on, and the fallback map is a working configuration.
    """
    global _loaded_from_db
    from database.models import LabelKind, Printer

    # Columns, not the entity, for the reason `role_registry._read_roles` gives:
    # this builds a plain map that is cached and read from the print path.
    try:
        printer_rows = (
            await db.execute(
                select(
                    Printer.code,
                    Printer.label_uk,
                    Printer.usb_serial,
                    Printer.device_fallback,
                    Printer.width_mm,
                    Printer.height_mm,
                    Printer.gap_mm,
                    Printer.darkness,
                    Printer.speed,
                    Printer.is_active,
                    Printer.graphic_invert,
                    Printer.transport,
                    Printer.agent_id,
                    Printer.address,
                    Printer.print_mode,
                )
            )
        ).all()
        kind_rows = (
            await db.execute(
                select(
                    LabelKind.code,
                    LabelKind.label_uk,
                    LabelKind.printer_code,
                    LabelKind.position,
                    LabelKind.drawn,
                )
            )
        ).all()
    except Exception as exc:
        logger.warning(f"[ПРИНТЕРИ] Не вдалося прочитати налаштування принтерів: {exc}")
        return

    if not printer_rows:
        logger.warning("[ПРИНТЕРИ] Таблиця принтерів порожня - працюємо за картою з образу")
        return

    _printers.clear()
    for row in printer_rows:
        (
            code,
            label_uk,
            serial,
            device,
            width,
            height,
            gap,
            dark,
            speed,
            active,
            invert,
            transport,
            agent_id,
            address,
            print_mode,
        ) = row
        _printers[code] = PrinterRecord(
            code=code,
            label_uk=label_uk,
            usb_serial=serial,
            device_fallback=device,
            width_mm=width,
            height_mm=height,
            gap_mm=gap,
            darkness=dark,
            speed=speed,
            is_active=bool(active),
            graphic_invert=bool(invert),
            transport=transport,
            agent_id=agent_id,
            address=address,
            print_mode=print_mode or PRINT_MODE_TEXT,
        )

    if kind_rows:
        _label_kinds.clear()
        for kind_code, kind_label, printer_code, position, drawn in kind_rows:
            _label_kinds[kind_code] = LabelKindRecord(
                code=kind_code,
                label_uk=kind_label,
                printer_code=printer_code,
                position=position,
                drawn=bool(drawn),
            )

    _loaded_from_db = True
    logger.info(f"[ПРИНТЕРИ] Завантажено принтерів: {len(_printers)}")


def printer_for(code: str) -> PrinterRecord:
    """The card for one machine, falling back to the map from the image."""
    found = _printers.get(code) or BUILTIN_PRINTERS.get(code)
    if found is None:
        raise KeyError(f"unknown printer code: {code}")
    return found


def printer_for_kind(kind_code: str) -> PrinterRecord:
    """Which machine this kind of sticker goes to, today."""
    kind = _label_kinds.get(kind_code) or BUILTIN_LABEL_KINDS.get(kind_code)
    if kind is None:
        raise KeyError(f"unknown label kind: {kind_code}")
    return printer_for(kind.printer_code)


def kind_drawn(kind_code: str) -> bool:
    """Whether the kind's own switch «Малюнком» is on («НЛ-1b»). An unknown kind: no."""
    kind = _label_kinds.get(kind_code) or BUILTIN_LABEL_KINDS.get(kind_code)
    return kind is not None and kind.drawn


def ordered_printers() -> list[PrinterRecord]:
    return sorted(_printers.values(), key=lambda p: p.code)


def ordered_label_kinds() -> list[LabelKindRecord]:
    return sorted(_label_kinds.values(), key=lambda k: (k.position, k.code))


def ezpl_setup(printer: PrinterRecord, copies: int = 1, extra: str = "") -> str:
    """The command block every label run opens with, built from the card.

    `extra` exists to keep the battery run byte-identical: it has always sent
    `^I8` between ^S and ^XSET and the people run has not. Which of the two
    spellings the printer actually honours is a question for a test print, not
    for a refactor that is supposed to change nothing.
    """
    return (
        "^G1\r\n"
        f"^Q{printer.height_mm},{printer.gap_mm},0\r\n"
        f"^W{printer.width_mm}\r\n"
        f"^H{printer.darkness}\r\n"
        f"^P{copies}\r\n"
        f"^S{printer.speed}\r\n"
        f"{extra}"
        "^XSET,CODEPAGE,16\r\n"
        "^AD\r\n"
    )
