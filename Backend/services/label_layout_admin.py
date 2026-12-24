"""«Принтери» → «Макети наклейок»: the versions of a layout, read, drawn, saved and brought back («П-9»).

The routes' side of `label_layouts`. Every write follows `printer_admin_service`:
a journal line under «Принтери» with what changed, then the registry refreshed,
so the next label off the queue already prints the new version.

**The history is the table.** A save INSERTs the next version and moves the
`is_active` flag to it; «Повернути цю версію» INSERTs a copy of the old one as
the newest. Nothing updates a template and nothing deletes a row. Two saves of
one key are serialised by an advisory lock, and a save drawn over an older
version than the newest is refused with who saved the newer one and when --
the canvas's `stale_version`, said again for a layout.

**«Як у коді» switches the saved versions off** rather than copying the code's
layout into a row: the builders adapt to the job -- the unit label re-centres on
the article it carries, the battery sticker without a weight sets two rows
instead of three -- and only the builders themselves print that. With no
version active the registry falls back to them, byte for byte.
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.label_layout_registry import refresh_label_layouts
from core.logger import logger
from core.printer_registry import (
    BUILTIN_LABEL_KINDS,
    UNIT_QR_KIND,
    PrinterRecord,
    ordered_label_kinds,
    ordered_printers,
    printer_for,
    printer_for_kind,
)
from core.stealth import stealth_mask
from core.timeutils import to_kyiv, today_kyiv
from database.models import AdminActionLog, LabelLayout, Printer, Worker, Workplace
from services import printer_service
from services.label_layouts import (
    BATTERY_SMALL_KIND,
    EDITABLE_KINDS,
    FIELDS,
    FREE_COUNT_MAX,
    FREE_MAX,
    KNOWN_FONTS,
    MEASURED_FONTS,
    clean_items,
    fill_layout,
    template_of,
    unit_qr_modules,
    validate_layout,
)
from services.label_render import (
    DOTS_PER_MM,
    EZPL_CELLS,
    MARGIN_MM,
    MAX_MULTIPLIER,
    QR_MAX_MUL,
    QR_MIN_MUL,
    QR_QUIET_MODULES,
    UNIT_QR_NATIVE,
    LabelItem,
    LabelOverflowError,
    ezpl_items,
    label_png,
    render_items,
    unit_qr_items,
)

JOURNAL_ACTION = "Принтери"

# The widest article the card's name allows (27, `SPEC_TITLE_MAX`) and still a
# real article in the grammar: the sample is what the editor draws, so it is the
# longest name a sticker will ever carry rather than a short one that flatters
# the layout. The serial is the diagnostic one, never on a real pack.
SAMPLE_ARTICLE = "PRO-99S99P-ABCDEFGH-ABCD-99"
SAMPLE_WEIGHT = "1,95"
SAMPLE_UNIT = "кг"
SAMPLE_UNITS = 9

NOTE_MAX = 200

UNKNOWN_KIND = "Цей вид наклейки не редагується в макетах"
STALE_VERSION = (
    "{name} вже зберіг версію {version} о {time}. Ваші зміни не записано - відкрийте макет заново"
)
STALE_VERSION_NAMELESS = (
    "Хтось уже зберіг версію {version} о {time}. Ваші зміни не записано - відкрийте макет заново"
)


def sample_data(kind: str) -> dict[str, Any]:
    """One job's values for the editor's picture and the test print of a draft."""
    today = today_kyiv()
    if kind == UNIT_QR_KIND:
        return {
            "serial": printer_service.TEST_UNIT_SERIAL,
            "article": SAMPLE_ARTICLE,
            "date": f"{today:%d.%m.%Y}",
        }
    if kind == BATTERY_SMALL_KIND:
        return {
            "name": SAMPLE_ARTICLE,
            "weight": SAMPLE_WEIGHT,
            "unit": SAMPLE_UNIT,
            "date": f"{today:%m.%Y}",
        }
    return {"name": SAMPLE_ARTICLE, "units": SAMPLE_UNITS, "date": f"{today:%m.%Y}"}


def _code_items(kind: str, printer: PrinterRecord, data: dict[str, Any]) -> list[LabelItem]:
    """What the code's own builder lays out for this kind on this roll."""
    if kind == UNIT_QR_KIND:
        return unit_qr_items(data["serial"], data["article"], data["date"], printer, UNIT_QR_NATIVE)
    if kind == BATTERY_SMALL_KIND:
        return list(
            printer_service.battery_small_items(
                data["name"], data["weight"], data["date"], data["unit"]
            )
        )
    return list(printer_service.box_items(data["name"], data["units"], data["date"]))


def code_layout(kind: str, printer: PrinterRecord) -> list[dict[str, Any]]:
    """The code's layout for this roll as a template.

    A roll the kind cannot be laid out on at all -- the unit label on a 20 x 10,
    where not even the symbol alone fits -- is refused in the builder's own
    sentence: there is nothing to draw, so the editor must not open on it
    («П-9b», a layout made ahead for a roll no card holds yet).
    """
    data = sample_data(kind)
    try:
        return template_of(kind, _code_items(kind, printer, data), data)
    except LabelOverflowError as exc:
        raise ValidationError(str(exc)) from exc


def _kind_label(kind: str) -> str:
    for record in ordered_label_kinds():
        if record.code == kind:
            return record.label_uk
    return BUILTIN_LABEL_KINDS[kind].label_uk


def _roll_printer(width: int, height: int, printers: list[PrinterRecord]) -> PrinterRecord:
    """A machine with this roll, or a stand-in: a layout is drawn for the roll, not the card."""
    for printer in printers:
        if printer.width_mm == width and printer.height_mm == height:
            return printer
    return PrinterRecord("roll", f"Рулон {width} × {height}", "", "MOCK", width, height, 3, 12, 4)


async def _kind_printers(db: AsyncSession) -> dict[str, list[PrinterRecord]]:
    """Every machine each kind prints on: its own, and for the unit label each table's."""
    machines: dict[str, list[PrinterRecord]] = {}
    for kind in EDITABLE_KINDS:
        try:
            machines[kind] = [printer_for_kind(kind)]
        except KeyError:
            machines[kind] = []
    codes = (
        (
            await db.execute(
                select(Printer.code)
                .join(Workplace, Workplace.printer_id == Printer.id)
                .distinct()
                .order_by(Printer.code)
            )
        )
        .scalars()
        .all()
    )
    for code in codes:
        try:
            printer = printer_for(code)
        except KeyError:
            continue
        if all(known.code != printer.code for known in machines[UNIT_QR_KIND]):
            machines[UNIT_QR_KIND].append(printer)
    return machines


def plant_rolls() -> list[dict[str, Any]]:
    """Every distinct roll the plant's cards hold, each with the machines holding it.

    Across every card, not only the ones a kind prints on: the band offers
    «like the batteries roll» for the unit label too, and picking a roll is
    where 65 x 25 stops being typed for 65 x 20 («П-9b»).
    """
    rolls: dict[tuple[int, int], list[dict[str, str]]] = {}
    for printer in ordered_printers():
        rolls.setdefault((printer.width_mm, printer.height_mm), []).append(
            {"code": printer.code, "label_uk": printer.label_uk}
        )
    return [
        {"w": width, "h": height, "printers": machines}
        for (width, height), machines in sorted(rolls.items())
    ]


async def layouts_on_roll(db: AsyncSession, width: int, height: int) -> list[dict[str, Any]]:
    """The printing version of every kind on this roll: what a card taking it prints from now.

    One query, for the printer card's save: a card set to a roll somebody laid
    out ahead prints that layout from its first label, and the save says so.
    """
    rows = (
        await db.execute(
            select(LabelLayout.label_kind, LabelLayout.version)
            .where(
                LabelLayout.roll_w_mm == width,
                LabelLayout.roll_h_mm == height,
                LabelLayout.is_active.is_(True),
            )
            .order_by(LabelLayout.label_kind)
        )
    ).all()
    return [
        {"kind": kind, "label_uk": _kind_label(kind), "version": version} for kind, version in rows
    ]


def _printers_on(width: int, height: int, printers: list[PrinterRecord]) -> list[dict[str, str]]:
    return [
        {"code": printer.code, "label_uk": printer.label_uk}
        for printer in printers
        if printer.width_mm == width and printer.height_mm == height
    ]


def _version_dict(row: LabelLayout) -> dict[str, Any]:
    return {
        "version": row.version,
        "is_active": row.is_active,
        "created_by_name": row.created_by_name,
        "created_at": row.created_at,
        "note": row.note,
    }


def _key(kind: str, width: int, height: int) -> tuple[ColumnElement[bool], ...]:
    return (
        LabelLayout.label_kind == kind,
        LabelLayout.roll_w_mm == width,
        LabelLayout.roll_h_mm == height,
    )


async def _versions(db: AsyncSession, kind: str, width: int, height: int) -> list[LabelLayout]:
    return list(
        (
            await db.execute(
                select(LabelLayout)
                .where(*_key(kind, width, height))
                .order_by(LabelLayout.version.desc())
            )
        )
        .scalars()
        .all()
    )


def _assert_kind(kind: str) -> None:
    if kind not in EDITABLE_KINDS:
        raise NotFoundError(UNKNOWN_KIND)


async def list_layouts(db: AsyncSession) -> list[dict[str, Any]]:
    """One row per kind and roll the plant prints it on, plus any roll that still has versions."""
    machines = await _kind_printers(db)
    rows = (
        await db.execute(
            select(LabelLayout).order_by(
                LabelLayout.label_kind,
                LabelLayout.roll_w_mm,
                LabelLayout.roll_h_mm,
                LabelLayout.version.desc(),
            )
        )
    ).scalars()
    saved: dict[tuple[str, int, int], list[LabelLayout]] = {}
    for row in rows:
        saved.setdefault((row.label_kind, row.roll_w_mm, row.roll_h_mm), []).append(row)

    result: list[dict[str, Any]] = []
    for kind in EDITABLE_KINDS:
        rolls: list[tuple[int, int]] = []
        for printer in machines[kind]:
            if (printer.width_mm, printer.height_mm) not in rolls:
                rolls.append((printer.width_mm, printer.height_mm))
        for key_kind, width, height in saved:
            if key_kind == kind and (width, height) not in rolls:
                rolls.append((width, height))
        for width, height in rolls:
            versions = saved.get((kind, width, height), [])
            active = next((row for row in versions if row.is_active), None)
            result.append(
                {
                    "kind": kind,
                    "label_uk": _kind_label(kind),
                    "roll": {"w": width, "h": height},
                    "printers": _printers_on(width, height, machines[kind]),
                    "active": _version_dict(active) if active is not None else None,
                    "versions": len(versions),
                }
            )
    return result


async def layout_detail(db: AsyncSession, kind: str, width: int, height: int) -> dict[str, Any]:
    """Everything the editor needs to draw one kind on one roll."""
    _assert_kind(kind)
    machines = await _kind_printers(db)
    printers = machines[kind]
    versions = await _versions(db, kind, width, height)
    active = next((row for row in versions if row.is_active), None)
    return {
        "kind": kind,
        "label_uk": _kind_label(kind),
        "roll": {"w": width, "h": height},
        "printers": _printers_on(width, height, printers),
        "fields": [
            {
                "name": spec.name,
                "caption": spec.caption,
                "widest": spec.widest,
                "optional": spec.optional,
            }
            for spec in FIELDS[kind]
        ],
        "cells": {font: list(EZPL_CELLS[font]) for font in KNOWN_FONTS},
        "measured_fonts": list(MEASURED_FONTS),
        "dots_per_mm": DOTS_PER_MM,
        "margin_dots": MARGIN_MM * DOTS_PER_MM,
        "qr_modules": unit_qr_modules() if kind == UNIT_QR_KIND else None,
        "qr_quiet_modules": QR_QUIET_MODULES,
        "mult_max": MAX_MULTIPLIER,
        "mul_min": QR_MIN_MUL,
        "mul_max": QR_MAX_MUL,
        "free_max": FREE_MAX,
        "free_count_max": FREE_COUNT_MAX,
        "code_items": code_layout(kind, _roll_printer(width, height, printers)),
        "active_items": list(active.items) if active is not None else None,
        "active_version": active.version if active is not None else None,
        "newest_version": versions[0].version if versions else 0,
        "versions": [_version_dict(row) for row in versions],
    }


def _draw(kind: str, items: list[dict[str, Any]], printer: PrinterRecord) -> bytes:
    """The draft with the sample values, as the PNG the canvas shows. Runs in a thread."""
    filled = fill_layout(
        kind, items, sample_data(kind), UNIT_QR_NATIVE, roll=(printer.width_mm, printer.height_mm)
    )
    return label_png(render_items(filled, printer), 3)


async def preview_layout(
    db: AsyncSession, kind: str, width: int, height: int, raw_items: Any
) -> dict[str, Any]:
    """The server's own picture of a draft, refused as the save would refuse it."""
    _assert_kind(kind)
    items = clean_items(kind, raw_items)
    warnings = validate_layout(kind, items, width, height)
    printers = (await _kind_printers(db))[kind]
    png = await asyncio.to_thread(_draw, kind, items, _roll_printer(width, height, printers))
    return {"png": base64.b64encode(png).decode("ascii"), "warnings": warnings}


async def _lock_key(db: AsyncSession, kind: str, width: int, height: int) -> None:
    """Serialise the writes of one key: two first saves would otherwise both be version 1."""
    key = f"label_layout:{kind}:{width}x{height}"
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(key))))


async def _stale(db: AsyncSession, actor: Worker, row: LabelLayout) -> ConflictError:
    """The 409 over a newer layout. A saver hidden from `actor` is left out of the sentence."""
    mask = await stealth_mask(db, actor)
    saver = mask.author(row.created_by_name)
    named = bool(saver) and saver != mask.word
    stamp = to_kyiv(row.created_at)
    time = stamp.strftime("%H:%M %d.%m") if stamp else "-"
    template = STALE_VERSION if named else STALE_VERSION_NAMELESS
    return ConflictError(
        template.format(name=saver, version=row.version, time=time),
        code="stale_version",
    )


async def _insert_active(
    db: AsyncSession,
    actor: Worker,
    kind: str,
    width: int,
    height: int,
    items: list[dict[str, Any]],
    note: str,
    versions: list[LabelLayout],
) -> int:
    """The next version, printing from now on. The old active row goes off first:
    the partial unique index is checked per statement."""
    for row in versions:
        if row.is_active:
            row.is_active = False
    await db.flush()
    number = (versions[0].version if versions else 0) + 1
    db.add(
        LabelLayout(
            label_kind=kind,
            roll_w_mm=width,
            roll_h_mm=height,
            version=number,
            items=items,
            is_active=True,
            note=note,
            created_by_name=actor.full_name,
        )
    )
    return number


async def _finish(db: AsyncSession, actor: Worker, description: str) -> None:
    db.add(
        AdminActionLog(
            admin_name=actor.full_name, action_type=JOURNAL_ACTION, description=description
        )
    )
    await db.commit()
    await refresh_label_layouts(db)
    logger.info(f"[МАКЕТИ] {actor.full_name}: {description}")


def _clean_note(note: str | None) -> str:
    text = " ".join((note or "").split())
    if len(text) > NOTE_MAX:
        raise ValidationError(f"Опис змін довший за {NOTE_MAX} символів")
    return text


async def save_layout(
    db: AsyncSession,
    actor: Worker,
    kind: str,
    width: int,
    height: int,
    raw_items: Any,
    note: str | None,
    over_version: int,
) -> dict[str, Any]:
    """Save the draft as the next version and print it from the next label on."""
    _assert_kind(kind)
    items = clean_items(kind, raw_items)
    validate_layout(kind, items, width, height)
    text = _clean_note(note)

    await _lock_key(db, kind, width, height)
    versions = await _versions(db, kind, width, height)
    newest = versions[0].version if versions else 0
    if over_version != newest:
        if versions:
            raise await _stale(db, actor, versions[0])
        raise ConflictError(
            "Збережених версій цього макета вже немає. Ваші зміни не записано - "
            "відкрийте макет заново",
            code="stale_version",
        )
    active = next((row for row in versions if row.is_active), None)
    if active is not None and list(active.items) == items:
        raise ValidationError(
            f"Макет такий самий, як чинна версія {active.version} - зберігати нічого"
        )

    number = await _insert_active(db, actor, kind, width, height, items, text, versions)
    label = _kind_label(kind)
    description = f"Зберіг макет «{label}» {width} × {height}: версія {number}"
    if text:
        description += f". {text}"
    await _finish(db, actor, description)
    return await layout_detail(db, kind, width, height)


async def restore_layout(
    db: AsyncSession, actor: Worker, kind: str, width: int, height: int, version: int
) -> dict[str, Any]:
    """Bring an old version back as the newest -- or, for 0, hand the roll back to the code."""
    _assert_kind(kind)
    await _lock_key(db, kind, width, height)
    versions = await _versions(db, kind, width, height)
    active = next((row for row in versions if row.is_active), None)
    label = _kind_label(kind)

    if version == 0:
        if active is None:
            raise ValidationError("Цей макет і так друкується як у коді")
        active.is_active = False
        await _finish(
            db,
            actor,
            f"Повернув макет «{label}» {width} × {height} як у коді "
            f"(версія {active.version} більше не друкується)",
        )
        return await layout_detail(db, kind, width, height)

    source = next((row for row in versions if row.version == version), None)
    if source is None:
        raise NotFoundError(f"Версії {version} цього макета немає")
    if source.is_active:
        raise ValidationError(f"Версія {version} і так друкується")
    items = clean_items(kind, list(source.items))
    validate_layout(kind, items, width, height)
    number = await _insert_active(
        db, actor, kind, width, height, items, f"Повернуто версію {version}", versions
    )
    await _finish(
        db,
        actor,
        f"Повернув макет «{label}» {width} × {height} до версії {version} (тепер версія {number})",
    )
    return await layout_detail(db, kind, width, height)


async def test_print_layout(
    db: AsyncSession,
    actor: Worker,
    kind: str,
    width: int,
    height: int,
    raw_items: Any,
    printer_code: str,
) -> dict[str, str]:
    """One label of the draft, with the sample values, on a machine holding that roll."""
    _assert_kind(kind)
    items = clean_items(kind, raw_items)
    validate_layout(kind, items, width, height)
    try:
        printer = printer_for(printer_code)
    except KeyError as exc:
        raise NotFoundError("Такого принтера немає") from exc
    if (printer.width_mm, printer.height_mm) != (width, height):
        raise ValidationError(
            f"На принтері «{printer.label_uk}» рулон {printer.width_mm} × {printer.height_mm}, "
            f"а макет - для {width} × {height}"
        )

    probe = await printer_service.refuse_unless_ready(db, printer)
    filled = fill_layout(kind, items, sample_data(kind), roll=(printer.width_mm, printer.height_mm))
    # The envelope each kind's real job uses: the battery sticker's `^I8`, the
    # unit label without the trailing blank (`ezpl_items`).
    extra = "^I8\r\n" if kind == BATTERY_SMALL_KIND else ""
    job = ezpl_items([filled], printer, extra=extra, trailer=kind != UNIT_QR_KIND)
    label = _kind_label(kind)
    await printer_service.print_and_wait(printer, job, f"Пробний макет: {label}", kind, probe)
    await _finish(
        db,
        actor,
        f"Надрукував пробну наклейку макета «{label}» {width} × {height} на «{printer.label_uk}»",
    )
    return {"state": probe["state"], "device": probe["device"]}
