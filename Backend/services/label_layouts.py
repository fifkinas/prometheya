"""A label as a template of fields: what the editor saves and the print path fills («П-9»).

The owner, 19.09.2026, asked for the QR alone by default, the other fields
switched on at will and dragged a little up or down with the mouse:
«оно всё должно в точности так и печататься».
Three kinds take part -- the unit label and both battery stickers (the owner's
pick, 10.10.2026); the worker sticker, the badge and the big spec label keep
the code's layout.

**A template, never literal strings.** A saved layout is a list of
`{kind, field, x, y, ...}`: `field` names what fills the element -- the serial,
the date, the article, a line the person typed -- because the serial changes on
every pack. `fill_layout` turns the template and one job's values into the same
`TextItem` / `QrItem` list the code's builders return, and `ezpl_items` and
`render_items` both take that list: the bytes and the picture stay one
description, which is the owner's «в точности».

**Measured at the widest value.** `validate_layout` boxes every field at the
longest value its data can carry -- the 27-character article, the ten digits,
«Кількість: 10000» -- never at the sample on the screen: a layout that fits
«PRO-6S3P» and not the longest name the card allows runs off the roll the day a
longer card arrives (the «Р-3» photo of 20.09.2026). Text stays out of the QR's
quiet zone; a quiet zone that runs past the label's edge is a warning, not a
refusal, because the code's own compact layout on 65 x 20 does exactly that.

**Nothing saved, nothing changed.** `items_for` falls back to the code's builder
whenever no version is active for the kind on that roll, so every pinned byte
of the four older paths stays where it was.

Pure: no session, no queue. The routes' side is `label_layout_admin`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, TypeGuard

from core.battery_article import SPEC_TITLE_MAX
from core.errors import ValidationError
from core.label_layout_registry import active_layout
from core.plural import plural
from core.printer_registry import UNIT_QR_KIND, PrinterRecord
from core.serials import SERIAL_RE
from services import label_render
from services.label_render import (
    AUTO_TITLE,
    DOTS_PER_MM,
    EZPL_CELLS,
    LINE_PITCH,
    MARGIN_MM,
    MAX_MULTIPLIER,
    QR_MAX_MUL,
    QR_MIN_MUL,
    QR_QUIET_MODULES,
    UNIT_QR_BITMAP,
    UNIT_QR_MODES,
    LabelItem,
    LabelOverflowError,
    QrItem,
    TextItem,
    TitleSettingError,
    ezpl_field,
    fit_title,
    qr_matrix,
    unit_qr_mode,
)

BATTERY_SMALL_KIND = "battery_small"
BOX_KIND = "box"
EDITABLE_KINDS = (UNIT_QR_KIND, BATTERY_SMALL_KIND, BOX_KIND)

# Font G's cell is a reconstruction (`label_render.EZPL_CELLS`), so a layout in G
# would be measured against a guess. Until somebody holds a caliper to a printed
# worker sticker the editor offers D alone. The list itself lives in
# `label_render.MEASURED_FONTS` since «Ж-1f» and is read from there at call
# time; this name is the editor's view of it at import, kept for the routes
# that list it. C and B carry only an upper bound on their cell («Ж-1g») --
# enough to fit a card's article on one line, not to place text at an exact
# position -- so a layout knows neither of them.
MEASURED_FONTS = label_render.MEASURED_FONTS
KNOWN_FONTS = tuple(font for font in EZPL_CELLS if font not in label_render.BOUNDED_FONTS)

# A line the person types beside the fields, the owner's
# «добавлять помимо QR-кода что-то ещё».
# Forty characters is wider than any roll in the plant holds in font D, so the
# fit rule, not this number, is what decides on a real roll.
FREE_FIELD = "free"
FREE_MAX = 40
FREE_COUNT_MAX = 2
MAX_ITEMS = 12

QR_FIELD = "qr"

# The widest values the data allows, character by character.
# The card's name is the article. Since «Ж-1e» it is any text up to `NAME_MAX`
# (48) and prints on two lines when one does not hold it (`fill_layout`), so
# its box is measured at the house article's 27 — the one-line width every
# card the plant had before «Ж-1e» prints at — and the rest is the second
# line's business: the warning in `validate_layout` and `fill_layout`.
NAME_WIDEST = SPEC_TITLE_MAX
# The fields a card's name lands in, one per kind. Two lines at the 27 the
# box is held to are 54 characters, more than `NAME_MAX`, so a layout the
# rule below accepts can always carry the longest name a card may have.
TITLE_FIELDS = ("article", "name")
# «DD.MM.YYYY» on the unit label.
UNIT_DATE_WIDEST = len("00.00.0000")
# «Дата виробництва: MM.YYYY» on both battery stickers.
DATE_PREFIX = "Дата виробництва: "
BATTERY_DATE_WIDEST = len(DATE_PREFIX) + len("00.0000")
# «Вага: {number} {unit}». `ck_battery_configs_weight` bounds the decimals at
# three and not the whole part; four whole digits is ten tonnes, past anything
# this shop makes. The unit is `weight_units.code`, twelve characters at most.
WEIGHT_PREFIX = "Вага: "
WEIGHT_WIDEST = len(WEIGHT_PREFIX) + len("9999,999") + 1 + 12
# «Кількість: {n}», with `units_per_box` capped at 10000 by the print routes.
UNITS_PREFIX = "Кількість: "
UNITS_WIDEST = len(UNITS_PREFIX) + len("10000")


@dataclass(frozen=True)
class FieldSpec:
    """One field of a kind: its name in the template, its caption, its widest value."""

    name: str
    caption: str
    widest: int
    optional: bool = True


FIELDS: dict[str, tuple[FieldSpec, ...]] = {
    UNIT_QR_KIND: (
        FieldSpec(QR_FIELD, "QR-код", 0, optional=False),
        FieldSpec("serial", "Серійний номер", 10),
        FieldSpec("date", "Дата", UNIT_DATE_WIDEST),
        FieldSpec("article", "Артикул", NAME_WIDEST),
        FieldSpec(FREE_FIELD, "Вільний рядок", FREE_MAX),
    ),
    BATTERY_SMALL_KIND: (
        FieldSpec("name", "Назва", NAME_WIDEST),
        FieldSpec("weight", "Вага", WEIGHT_WIDEST),
        FieldSpec("date", "Дата виробництва", BATTERY_DATE_WIDEST),
        FieldSpec(FREE_FIELD, "Вільний рядок", FREE_MAX),
    ),
    BOX_KIND: (
        FieldSpec("name", "Назва", NAME_WIDEST),
        FieldSpec("units", "Кількість", UNITS_WIDEST),
        FieldSpec("date", "Дата виробництва", BATTERY_DATE_WIDEST),
        FieldSpec(FREE_FIELD, "Вільний рядок", FREE_MAX),
    ),
}

# Where a refusal says the thing is, in the locative its sentences need.
KIND_PLACE = {
    UNIT_QR_KIND: "етикетці виробу",
    BATTERY_SMALL_KIND: "наклейці батареї",
    BOX_KIND: "наклейці на коробку",
}


def field_spec(kind: str, name: str) -> FieldSpec:
    for spec in FIELDS[kind]:
        if spec.name == name:
            return spec
    raise KeyError(name)


@lru_cache(maxsize=1)
def unit_qr_modules() -> int:
    """Modules a side of the unit label's symbol: ten digits are always version 1, 21."""
    return len(qr_matrix("0000000000"))


# ==========================================
# cleaning what the editor sent
# ==========================================


def _whole(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def clean_items(kind: str, raw: Any) -> list[dict[str, Any]]:
    """The template in its canonical shape, or one sentence saying what is wrong.

    Canonical is what is stored: only the keys an element of its kind has, in
    one order, so two saves of the same drawing compare equal.
    """
    if kind not in FIELDS:
        raise ValidationError("Цей вид наклейки не редагується в макетах")
    if not isinstance(raw, list):
        raise ValidationError("Макет має бути списком полів")
    if len(raw) > MAX_ITEMS:
        raise ValidationError(f"У макеті забагато полів: {len(raw)}, можна до {MAX_ITEMS}")

    names = {spec.name for spec in FIELDS[kind]}
    place = KIND_PLACE[kind]
    seen: set[str] = set()
    free_lines = 0
    cleaned: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or item.get("kind") not in ("qr", "text"):
            raise ValidationError("Невідомий елемент макета — відкрийте макет заново")
        field = item.get("field")
        if not isinstance(field, str) or field not in names:
            raise ValidationError(f"Поля «{field}» на {place} немає")
        spec = field_spec(kind, field)
        if (item["kind"] == "qr") != (field == QR_FIELD):
            raise ValidationError(f"Поле «{spec.caption}» не може бути цим елементом")
        if field == FREE_FIELD:
            free_lines += 1
            if free_lines > FREE_COUNT_MAX:
                raise ValidationError(f"Вільних рядків можна не більше {FREE_COUNT_MAX}")
        elif field in seen:
            raise ValidationError(f"Поле «{spec.caption}» у макеті двічі")
        seen.add(field)

        x, y = item.get("x"), item.get("y")
        if not _whole(x) or not _whole(y) or x < 0 or y < 0:
            raise ValidationError(f"Положення поля «{spec.caption}» — цілі точки від нуля")

        if field == QR_FIELD:
            mul = item.get("mul")
            if not _whole(mul) or not QR_MIN_MUL <= mul <= QR_MAX_MUL:
                raise ValidationError(f"Модуль QR-коду — від {QR_MIN_MUL} до {QR_MAX_MUL} точок")
            cleaned.append({"kind": "qr", "field": QR_FIELD, "x": x, "y": y, "mul": mul})
            continue

        font = item.get("font", "D")
        if font not in KNOWN_FONTS:
            raise ValidationError(f"Шрифт поля «{spec.caption}» — D або G")
        if font not in label_render.MEASURED_FONTS:
            raise ValidationError(f"Розмір шрифту {font} ще не виміряно — оберіть D")
        mult = item.get("mult", 1)
        if not _whole(mult) or not 1 <= mult <= MAX_MULTIPLIER:
            raise ValidationError(f"Розмір поля «{spec.caption}» — від 1 до {MAX_MULTIPLIER}")
        bold = item.get("bold", False)
        if not isinstance(bold, bool):
            raise ValidationError(f"Жирність поля «{spec.caption}» — так або ні")
        element: dict[str, Any] = {
            "kind": "text",
            "field": field,
            "x": x,
            "y": y,
            "font": font,
            "mult": mult,
            "bold": bold,
        }
        if field == FREE_FIELD:
            text = item.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValidationError("Вільний рядок порожній — впишіть текст або вимкніть рядок")
            if "\r" in text or "\n" in text:
                raise ValidationError("Вільний рядок — один рядок, без переносу")
            if len(text.strip()) > FREE_MAX:
                raise ValidationError(f"Вільний рядок довший за {FREE_MAX} символів")
            element["text"] = text.strip()
        cleaned.append(element)

    if kind == UNIT_QR_KIND and QR_FIELD not in seen:
        raise ValidationError(
            "На етикетці виробу має бути QR-код: за ним виріб читають усі станції після цієї"
        )
    return cleaned


# ==========================================
# the rules of the roll
# ==========================================

Box = tuple[int, int, int, int]  # x0, y0, x1, y1 -- half-open, in dots


def _overlaps(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _chars(n: int) -> str:
    return plural(n, "символ", "символи", "символів")


def _mm(dots: int) -> str:
    """Dots as millimetres the way a person reads them: «4», «2,5»."""
    value = dots / DOTS_PER_MM
    return f"{value:g}".replace(".", ",")


@dataclass(frozen=True)
class _Placed:
    caption: str
    chars: int
    box: Box
    cell: tuple[int, int]
    widest: bool


def _text_boxes(kind: str, items: Sequence[dict[str, Any]], right: int) -> list[_Placed]:
    """Each text element's box at the widest value it will carry on one line.

    A name field («Ж-1e») is measured at the 27 characters of the house article
    or at the room to the roll's right edge `right`, whichever is less: a
    longer name is not refused by its count any more, it goes on a second line
    (`fill_layout`), and how much one line holds is what the warning says.
    """
    placed = []
    for item in items:
        if item["kind"] != "text":
            continue
        spec = field_spec(kind, item["field"])
        free = item["field"] == FREE_FIELD
        chars = len(item["text"]) if free else spec.widest
        cell_w, cell_h = EZPL_CELLS[item["font"]]
        if item["field"] in TITLE_FIELDS:
            chars = min(chars, max(0, (right - item["x"]) // (cell_w * item["mult"])))
        width, height = chars * cell_w * item["mult"], cell_h * item["mult"]
        placed.append(
            _Placed(
                caption=spec.caption,
                chars=chars,
                box=(item["x"], item["y"], item["x"] + width, item["y"] + height),
                cell=(cell_w * item["mult"], height),
                widest=not free,
            )
        )
    return placed


def _no_room_beside(text: _Placed, quiet: Box, area: Box) -> bool:
    """True when this line, at its smallest, fits on no side of the QR on this roll."""
    width, height = text.chars * EZPL_CELLS["D"][0], EZPL_CELLS["D"][1]
    area_w, area_h = area[2] - area[0], area[3] - area[1]
    return not (
        (area[2] - quiet[2] >= width and area_h >= height)
        or (quiet[0] - area[0] >= width and area_h >= height)
        or (area[3] - quiet[3] >= height and area_w >= width)
        or (quiet[1] - area[1] >= height and area_w >= width)
    )


def validate_layout(
    kind: str, items: Sequence[dict[str, Any]], width_mm: int, height_mm: int
) -> list[str]:
    """Refuse a template that cannot print right on this roll; return the warnings.

    `items` is `clean_items`' output. The first failure wins and is one
    sentence naming the field and the repair.
    """
    label_w, label_h = width_mm * DOTS_PER_MM, height_mm * DOTS_PER_MM
    margin = MARGIN_MM * DOTS_PER_MM
    area: Box = (margin, margin, label_w - margin, label_h - margin)
    roll = f"{width_mm} × {height_mm}"
    warnings: list[str] = []

    quiet: Box | None = None
    quiet_dots = 0
    for item in items:
        if item["kind"] != "qr":
            continue
        if kind != UNIT_QR_KIND:
            raise ValidationError(f"На {KIND_PLACE[kind]} QR-коду немає")
        side = unit_qr_modules() * item["mul"]
        ink: Box = (item["x"], item["y"], item["x"] + side, item["y"] + side)
        if ink[0] < area[0] or ink[1] < area[1] or ink[2] > area[2] or ink[3] > area[3]:
            raise ValidationError(
                f"QR-код виходить за край рулону {roll} — посуньте його або зменшіть модуль"
            )
        quiet_dots = QR_QUIET_MODULES * item["mul"]
        quiet = (
            ink[0] - quiet_dots,
            ink[1] - quiet_dots,
            ink[2] + quiet_dots,
            ink[3] + quiet_dots,
        )
        if quiet[0] < 0 or quiet[1] < 0 or quiet[2] > label_w or quiet[3] > label_h:
            warnings.append(
                f"До краю наклейки менше ніж {QR_QUIET_MODULES} модулі тихої зони — "
                "сканер може читати гірше"
            )

    texts = _text_boxes(kind, items, area[2])
    title_items = [
        item for item in items if item["kind"] == "text" and item["field"] in TITLE_FIELDS
    ]
    for item in title_items:
        caption = field_spec(kind, item["field"]).caption
        cell_w, cell_h = EZPL_CELLS[item["font"]]
        room = max(0, (area[2] - item["x"]) // (cell_w * item["mult"]))
        second_y = item["y"] + round(cell_h * item["mult"] * LINE_PITCH)
        below: Box = (
            item["x"],
            second_y,
            item["x"] + room * cell_w * item["mult"],
            second_y + cell_h * item["mult"],
        )
        others = [text.box for text in texts if text.caption != caption] + (
            [quiet] if quiet is not None else []
        )
        if below[3] > area[3] or any(_overlaps(below, box) for box in others):
            warnings.append(
                f"«{caption}»: до {room} {_chars(room)} — 1 рядок. Довша назва друкується "
                "у два рядки, а під цим полем другому рядку місця немає — така назва не "
                "надрукується, поки поле не посунути вище або не звільнити рядок під ним"
            )

    for text in texts:
        x0, y0, x1, y1 = text.box
        span = f"{text.chars} {_chars(text.chars)}"
        if text.widest:
            span = f"до {span}"
        tail = ""
        if quiet is not None and _no_room_beside(text, quiet, area):
            tail = (
                f" На рулоні {roll} поруч із QR-кодом місця немає — приберіть поле "
                "або оберіть ширший рулон."
            )
        if x0 < area[0] or y0 < area[1]:
            raise ValidationError(
                f"Рядок «{text.caption}» заходить на край рулону {roll}, де принтер не друкує — "
                f"відсуньте його на {_mm(margin)} мм від краю"
            )
        if x1 > area[2]:
            fits = max(0, (area[2] - x0) // text.cell[0])
            raise ValidationError(
                f"Рядок «{text.caption}» ({span}) не вміщається на рулоні {roll}: "
                f"входить {fits} {_chars(fits)}. Посуньте його ліворуч або зменшіть розмір."
                f"{tail}"
            )
        if y1 > area[3]:
            raise ValidationError(
                f"Рядок «{text.caption}» не вміщається на рулоні {roll} по висоті — "
                f"посуньте його вище або зменшіть розмір.{tail}"
            )
        if quiet is not None and _overlaps(text.box, quiet):
            raise ValidationError(
                f"Рядок «{text.caption}» заходить у тиху зону QR-коду — відсуньте його "
                f"на {_mm(quiet_dots)} мм від коду.{tail}"
            )

    for index, first in enumerate(texts):
        for second in texts[index + 1 :]:
            if _overlaps(first.box, second.box):
                raise ValidationError(
                    f"Рядки «{first.caption}» і «{second.caption}» накладаються — розсуньте їх"
                )
    return warnings


# ==========================================
# filling the template
# ==========================================


def field_values(kind: str, data: dict[str, Any]) -> dict[str, str | None]:
    """What every field of this kind prints for one job, as the code's builders word it.

    None drops the element, as the builders drop a line: a card with no weight
    prints no «Вага». An article of any length is a value since «Ж-1e»;
    `fill_layout` puts a long one on two lines.
    """
    if kind == UNIT_QR_KIND:
        heading = ezpl_field(str(data.get("article") or ""))
        return {
            # «З-12»: the human line is the short form; the QR item keeps the ten digits.
            "serial": label_render.unit_serial_line(str(data["serial"])),
            "date": ezpl_field(str(data.get("date") or "")) or None,
            "article": heading or None,
        }
    date_line = f"{DATE_PREFIX}{ezpl_field(str(data.get('date') or ''))}"
    if kind == BATTERY_SMALL_KIND:
        weight = ezpl_field(str(data.get("weight") or ""))
        unit = ezpl_field(str(data.get("unit") or "")) or "кг"
        return {
            "name": ezpl_field(str(data.get("name") or "")) or None,
            "weight": f"{WEIGHT_PREFIX}{weight} {unit}" if weight else None,
            "date": date_line,
        }
    if kind == BOX_KIND:
        return {
            "name": ezpl_field(str(data.get("name") or "")) or None,
            "units": f"{UNITS_PREFIX}{data['units']}",
            "date": date_line,
        }
    raise KeyError(kind)


def fill_layout(
    kind: str,
    items: Sequence[dict[str, Any]],
    data: dict[str, Any],
    mode: str | None = None,
    input_mode: str | None = None,
    roll: tuple[int, int] | None = None,
) -> list[LabelItem]:
    """The template with one job's values, as the placed items the head and the screen take.

    `mode` and `input_mode` are the unit label's, as `unit_qr_items` takes them:
    None everywhere but the diagnostic, so `UNIT_QR_RENDER` decides at render time.

    `roll` is the (width, height) in mm of the roll it prints on. With it, a
    name longer than its field holds on one line goes on two («Ж-1e»,
    `title_lines`), the second one title line step under the first; a second
    line that would leave the roll or land on another element is refused here,
    in a sentence the print form shows. Without it, as before «Ж-1e», the name
    is one line.

    `data["title_setting"]` is the card's own article setting («Ж-1f»), the
    `label_render.TitleSetting` the builders take; absent is «Автоматично».
    The title goes through `fit_title` at the room its field has, in the
    field's face and size, so a layout follows the same order as the code's
    stickers. A setting that does not fit refuses the job here — except on the
    unit label, which falls back to the automatic fit and drops the article
    only when that fails too.
    """
    setting = data.get("title_setting") or AUTO_TITLE
    values = field_values(kind, data)
    placed: list[LabelItem] = []
    continued: list[TextItem] = []
    for item in items:
        if item["kind"] == "qr":
            serial = str(data["serial"])
            if not SERIAL_RE.fullmatch(serial):
                raise ValueError(f"not a unit serial: {serial!r}")
            chosen = unit_qr_mode() if mode is None else mode
            if chosen not in UNIT_QR_MODES:
                raise ValueError(f"unknown unit QR mode: {chosen!r}")
            placed.append(
                QrItem(
                    item["x"], item["y"], item["mul"], serial, chosen == UNIT_QR_BITMAP, input_mode
                )
            )
            continue
        if item["field"] == FREE_FIELD:
            text = ezpl_field(str(item.get("text") or ""))
        else:
            text = values.get(item["field"]) or ""
        if not text:
            continue
        if item["field"] not in TITLE_FIELDS:
            placed.append(
                TextItem(item["font"], item["x"], item["y"], item["mult"], text, item["bold"])
            )
            continue
        font = item["font"]
        cell_w = EZPL_CELLS[font][0]
        lines: tuple[str, ...] = (text,)
        if roll is not None:
            room_dots = roll[0] * DOTS_PER_MM - item["x"]
            room = room_dots // (cell_w * item["mult"])
            roll_name = f"{roll[0]}×{roll[1]}"
            try:
                fit = fit_title(text, room_dots, setting, roll_name, item["mult"], font)
            except TitleSettingError:
                if kind != UNIT_QR_KIND:
                    raise
                fit = fit_title(text, room_dots, AUTO_TITLE, roll_name, item["mult"], font)
            split = fit[1] if fit is not None else None
            if fit is not None:
                font = fit[0]
            if split is None and kind == UNIT_QR_KIND:
                # The unit builder's rule: the serial identifies the pack, the
                # article is a courtesy, so one that cannot fit is left off.
                continue
            if split is None:
                raise LabelOverflowError(
                    f"Назва «{text}» не вміщається на наклейку {roll[0]} x {roll[1]} мм "
                    f"навіть у два рядки: {len(text)} символів, а входить {2 * max(room, 0)}. "
                    "Скоротіть назву в картці батареї або змініть макет."
                )
            lines = split
        cell_h = EZPL_CELLS[font][1]
        args = (font, item["x"], item["y"], item["mult"], lines[0], item["bold"])
        placed.append(TextItem(*args, role="title"))
        if len(lines) > 1:
            cont = TextItem(
                font,
                item["x"],
                item["y"] + round(cell_h * item["mult"] * LINE_PITCH),
                item["mult"],
                lines[1],
                item["bold"],
                role="title-cont",
            )
            placed.append(cont)
            continued.append(cont)
    if roll is not None:
        for cont in continued:
            if not _crowded(cont, placed, roll):
                continue
            if kind == UNIT_QR_KIND:
                placed = [
                    other
                    for other in placed
                    if not (isinstance(other, TextItem) and other.role in ("title", "title-cont"))
                ]
                continue
            raise LabelOverflowError(
                f"Назва друкується у два рядки, а другому рядку «{cont.text}» на макеті "
                "немає місця. Скоротіть назву в картці батареї або посуньте поле назви вище: "
                "«Принтери» → «Макети наклейок»."
            )
    return placed


def _ink(item: LabelItem) -> tuple[int, int, int, int]:
    """Where an element puts ink, in dots: a text's cells, a QR's modules."""
    if isinstance(item, QrItem):
        side = unit_qr_modules() * item.mul
        return (item.x, item.y, item.x + side, item.y + side)
    cell_w, cell_h = EZPL_CELLS.get(item.font, EZPL_CELLS["D"])
    return (
        item.x,
        item.y,
        item.x + len(item.text) * cell_w * item.mult,
        item.y + cell_h * item.mult,
    )


def _crowded(cont: TextItem, placed: Sequence[LabelItem], roll: tuple[int, int]) -> bool:
    """A name's second line leaves the roll or lands on another element."""
    box = _ink(cont)
    return box[3] > roll[1] * DOTS_PER_MM or any(
        other is not cont and _overlaps(box, _ink(other))
        for other in placed
        if not (isinstance(other, TextItem) and other.role == "title")
    )


def template_of(
    kind: str, built: Sequence[LabelItem], data: dict[str, Any]
) -> list[dict[str, Any]]:
    """The code's own layout read back as a template, for «Як у коді» and the editor's start.

    Every string the builder placed is matched to the field whose value it is
    for the same `data`; `fill_layout(template_of(...), data)` is the builder's
    own list again, which is what the tests hold this to.
    """
    by_text = {text: name for name, text in field_values(kind, data).items() if text}
    title_field = "article" if kind == UNIT_QR_KIND else "name"
    template: list[dict[str, Any]] = []
    for item in built:
        if isinstance(item, QrItem):
            template.append(
                {"kind": "qr", "field": QR_FIELD, "x": item.x, "y": item.y, "mul": item.mul}
            )
            continue
        if item.role == "title-cont":
            # A name's second line is the name's own field, not one of its own.
            continue
        template.append(
            {
                "kind": "text",
                "field": title_field if item.role == "title" else by_text[item.text],
                "x": item.x,
                "y": item.y,
                "font": item.font,
                "mult": item.mult,
                "bold": item.bold,
            }
        )
    return template


def items_for(
    kind: str,
    printer: PrinterRecord,
    data: dict[str, Any],
    fallback: Callable[[], Sequence[LabelItem]],
    mode: str | None = None,
    input_mode: str | None = None,
) -> list[LabelItem]:
    """The saved layout for this kind on this printer's roll, or the code's builder.

    The one seam every job-level print path goes through. No active version is
    the normal state of a fresh plant: the builder runs and prints the bytes it
    always printed.
    """
    layout = active_layout(kind, printer.width_mm, printer.height_mm)
    if layout is None:
        return list(fallback())
    return fill_layout(
        kind, layout.items, data, mode, input_mode, (printer.width_mm, printer.height_mm)
    )
