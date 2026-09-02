"""Editing the printer cards and the label-to-printer assignment.

This is the screen behind the owner's «выбирать принтер, на который это печатать»
(19.08.2026), and behind adding a roll size without a deploy. It is
`role_service` again, for a different table and with a different failure mode:
a wrong permission bundle produces a 403 somebody complains about, while a wrong
printer card produces battery labels on the roll of worker stickers — discovered
by whoever comes to collect them.

So the guards here are about what cannot be undone from the shop floor:

- **`code` is immutable.** It is the key `label_kinds.printer_code` points at,
  the key `core/printer_registry.BUILTIN_PRINTERS` falls back to, and the key
  four `printer_for_kind` call sites pass by literal. Renaming it would be a
  silent reassignment.
- **A machine a label kind still points at cannot be deleted.** The FK is
  RESTRICT, so this holds against a hand-written DELETE too; what this module
  adds is a Ukrainian sentence instead of a constraint name.
- **Every write refreshes the registry**, so the next print job reads the new
  card rather than the one cached at startup.
- **Every write is logged to `AdminActionLog`** with the old value in the text.
  A roll that suddenly prints 30 mm wide is a question of «who changed what»,
  and the answer has to survive the person not remembering.
"""

import asyncio
import re
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.printer_registry import BUILTIN_PRINTERS, refresh_printers
from database.models import AdminActionLog, LabelKind, Printer, Worker
from services.printer_service import probe_printer, scan_attached_printers

# Latin lowercase, like a role code and for the same reason: `printer_for_kind`
# is called with string literals, and the Ukrainian name lives in `label_uk`.
CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


class PrinterDraft(Protocol):
    """What `create_printer` reads off the request model.

    A Protocol rather than the Pydantic class from `api/routers/admin.py`:
    routers import services, so a service importing a router would close the
    circle. This states the shape without owning it.
    """

    code: str
    label_uk: str
    usb_serial: str
    device_fallback: str
    width_mm: int
    height_mm: int
    gap_mm: int
    darkness: int
    speed: int
    is_active: bool
    graphic_invert: bool

    def model_dump(self) -> dict: ...


class PrinterPatch(Protocol):
    """The same shape for an edit, where every field may be absent.

    `None` means «не чіпати» throughout. `code` is not here at all: renaming
    it would silently reassign every label kind pointing at the old one.
    """

    label_uk: str | None
    usb_serial: str | None
    device_fallback: str | None
    width_mm: int | None
    height_mm: int | None
    gap_mm: int | None
    darkness: int | None
    speed: int | None
    is_active: bool | None
    graphic_invert: bool | None

    def model_dump(self) -> dict: ...


# What the geometry may be. These are not opinions about printing — they are the
# range in which a typo is still a roll rather than a mistake nobody notices:
# ^W300 on a 30 mm roll silently prints one label across ten.
LIMITS = {
    "width_mm": (10, 200),
    "height_mm": (10, 200),
    "gap_mm": (0, 20),
    "darkness": (0, 20),
    "speed": (1, 10),
}


def _printer_dict(printer: Printer, kinds: list[LabelKind], probe: dict | None = None) -> dict:
    return {
        "code": printer.code,
        "label_uk": printer.label_uk,
        "usb_serial": printer.usb_serial,
        "device_fallback": printer.device_fallback,
        "width_mm": printer.width_mm,
        "height_mm": printer.height_mm,
        "gap_mm": printer.gap_mm,
        "darkness": printer.darkness,
        "speed": printer.speed,
        "is_active": printer.is_active,
        "graphic_invert": printer.graphic_invert,
        # Shipped with the code: its card exists in the image as a floor, so a
        # wiped table still prints. The panel greys deletion out for these.
        "is_builtin": printer.code in BUILTIN_PRINTERS,
        # What would stop a deletion, named rather than counted: «Коробка» is
        # what the director needs to move first.
        "label_kinds": [k.label_uk for k in kinds if k.printer_code == printer.code],
        # Where the bytes would actually go if somebody pressed print now —
        # see `printer_service.probe_printer` for why the panel has to say it
        # out loud. Absent on the editing routes, which answer with the row
        # they just wrote and probe nothing.
        **({"probe": probe} if probe else {}),
    }


async def _load_printer(db: AsyncSession, code: str) -> Printer:
    """The row itself, because the callers below edit it."""
    row = (await db.execute(select(Printer).where(Printer.code == code))).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"Принтер «{code}» не знайдено")
    return row


async def _load_label_kind(db: AsyncSession, code: str) -> LabelKind:
    """Same as `_load_printer`, for the assignment table."""
    row = (await db.execute(select(LabelKind).where(LabelKind.code == code))).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"Тип наклейки «{code}» не знайдено")
    return row


async def list_printers(db: AsyncSession) -> dict:
    """Every machine and every assignment, as the panel edits them.

    Read from the tables rather than from the registry cache, for the reason
    `list_roles` gives: this is the screen somebody just saved on, and it has to
    show what was saved.

    `attached_unbound` rides along in the same answer. The owner, 29.08.2026,
    about a GODEX the office had just plugged in — «подключены, но не привязаны»,
    and «на них мы не можем ничего автоматически печатать». `/printers/discover`
    already knew both, but only when somebody pressed «Знайти новий принтер» —
    and nobody presses a button to find out about a machine they do not yet know
    is invisible. One answer and one cache entry, so a card and the ghost beside
    it can never disagree about what is plugged in.
    """
    printers = list((await db.execute(select(Printer).order_by(Printer.code))).scalars().all())
    kinds = list(
        (await db.execute(select(LabelKind).order_by(LabelKind.position, LabelKind.code)))
        .scalars()
        .all()
    )
    # One probe per machine, off the event loop: each one stats up to ten
    # /sys entries (invariant 21). Three printers, so this is a handful of
    # syscalls on a screen that is opened by hand.
    probes = [
        await asyncio.to_thread(probe_printer, str(p.usb_serial), str(p.device_fallback))
        for p in printers
    ]
    return {
        "printers": [
            _printer_dict(p, kinds, probe) for p, probe in zip(printers, probes, strict=True)
        ],
        "label_kinds": [
            {"code": k.code, "label_uk": k.label_uk, "printer_code": k.printer_code} for k in kinds
        ],
        "attached_unbound": await discover_new_printers(db),
    }


async def discover_new_printers(db: AsyncSession) -> list[dict[str, str]]:
    """USB printers plugged in right now that no card describes yet.

    Only the unknown ones: the three machines already on cards are not news,
    and a list that repeated them would make the one serial worth copying
    indistinguishable from the noise. An empty answer is a real answer —
    nothing new is attached — and the panel says so rather than guessing.
    """
    known = set((await db.execute(select(Printer.usb_serial))).scalars().all())
    attached = await asyncio.to_thread(scan_attached_printers)
    return [p for p in attached if p["serial"] not in known]


def _check_geometry(values: dict) -> None:
    for field, (low, high) in LIMITS.items():
        value = values.get(field)
        if value is None:
            continue
        if not low <= value <= high:
            raise ValidationError(f"Значення «{field}» має бути від {low} до {high}")


async def _log(db: AsyncSession, actor: Worker, action: str, description: str) -> None:
    db.add(AdminActionLog(admin_name=actor.full_name, action_type=action, description=description))


async def create_printer(db: AsyncSession, data: PrinterDraft, actor: Worker) -> dict:
    """Add a machine, or a second roll size on a machine that has one."""
    code = (data.code or "").strip().lower()
    if not CODE_PATTERN.match(code):
        raise ValidationError("Код принтера — латиниця, малими літерами, від 2 символів")

    exists = (await db.execute(select(Printer).where(Printer.code == code))).scalar_one_or_none()
    if exists:
        raise ConflictError(f"Принтер з кодом «{code}» вже існує")

    _check_geometry(data.model_dump())
    printer = Printer(
        code=code,
        label_uk=data.label_uk.strip(),
        usb_serial=data.usb_serial.strip(),
        device_fallback=data.device_fallback.strip() or "MOCK",
        width_mm=data.width_mm,
        height_mm=data.height_mm,
        gap_mm=data.gap_mm,
        darkness=data.darkness,
        speed=data.speed,
        is_active=data.is_active,
        graphic_invert=data.graphic_invert,
    )
    db.add(printer)
    await _log(
        db,
        actor,
        "Створення",
        f"Додав принтер «{printer.label_uk}» ({code}), рулон "
        f"{printer.width_mm}x{printer.height_mm} мм, серійний {printer.usb_serial}",
    )
    await db.commit()
    await refresh_printers(db)
    logger.info(f"[ПРИНТЕРИ] {actor.full_name} додав принтер «{printer.label_uk}»")
    return _printer_dict(printer, [])


async def update_printer(db: AsyncSession, code: str, data: PrinterPatch, actor: Worker) -> dict:
    """Edit one card. An omitted field is left exactly as it was."""
    printer = await _load_printer(db, code)

    patch = {k: v for k, v in data.model_dump().items() if v is not None}
    _check_geometry(patch)

    changes = []
    for field, value in patch.items():
        current = getattr(printer, field)
        if isinstance(value, str):
            value = value.strip()
            if field == "device_fallback" and not value:
                value = "MOCK"
        if current == value:
            continue
        changes.append(f"{field}: {current} -> {value}")
        setattr(printer, field, value)

    if not changes:
        kinds = list((await db.execute(select(LabelKind))).scalars().all())
        return _printer_dict(printer, kinds)

    await _log(
        db,
        actor,
        "Зміна",
        f"Змінив принтер «{printer.label_uk}» ({code}): {'; '.join(changes)}",
    )
    await db.commit()
    await refresh_printers(db)
    logger.info(f"[ПРИНТЕРИ] {actor.full_name} змінив «{printer.label_uk}»: {'; '.join(changes)}")

    kinds = list((await db.execute(select(LabelKind))).scalars().all())
    return _printer_dict(printer, kinds)


async def delete_printer(db: AsyncSession, code: str, actor: Worker) -> None:
    """Remove a machine nothing prints on any more."""
    printer = await _load_printer(db, code)

    if code in BUILTIN_PRINTERS:
        # Deleting it would not remove it: `printer_for` falls back to the map
        # in the image, so the row would come back as a card nobody can edit.
        raise ConflictError(
            f"Принтер «{printer.label_uk}» вбудований — його можна вимкнути, але не видалити"
        )

    users = list(
        (await db.execute(select(LabelKind).where(LabelKind.printer_code == code))).scalars().all()
    )
    if users:
        names = ", ".join(f"«{k.label_uk}»" for k in users)
        raise ConflictError(f"Спочатку переназначте наклейки на інший принтер: {names}")

    label = printer.label_uk
    await db.delete(printer)
    await _log(db, actor, "Видалення", f"Видалив принтер «{label}» ({code})")
    await db.commit()
    await refresh_printers(db)
    logger.info(f"[ПРИНТЕРИ] {actor.full_name} видалив принтер «{label}»")


async def assign_label_kind(db: AsyncSession, code: str, printer_code: str, actor: Worker) -> dict:
    """Send one kind of sticker to a different machine.

    The whole point of the table: «выбирать принтер, на который это печатать»
    without a deploy. Refusing an inactive machine here is what makes the
    «Активний» switch mean something at the moment it matters, rather than at
    the moment somebody presses print.
    """
    kind = await _load_label_kind(db, code)

    printer = await _load_printer(db, printer_code)
    if not printer.is_active:
        raise ValidationError(f"Принтер «{printer.label_uk}» вимкнений — увімкніть його спочатку")

    was = kind.printer_code
    if was == printer_code:
        return {"code": kind.code, "label_uk": kind.label_uk, "printer_code": kind.printer_code}

    kind.printer_code = printer_code
    await _log(
        db,
        actor,
        "Зміна",
        f"Наклейки «{kind.label_uk}» тепер друкуються на «{printer.label_uk}» (було {was})",
    )
    await db.commit()
    await refresh_printers(db)
    logger.info(f"[ПРИНТЕРИ] {actor.full_name}: «{kind.label_uk}» -> «{printer.label_uk}»")
    return {"code": kind.code, "label_uk": kind.label_uk, "printer_code": kind.printer_code}
