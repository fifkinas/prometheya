"""Reading a catalogue spreadsheet onto the battery cards («Ж-3»).

The plant keeps its catalogue in Excel and has done for years. This module
reads such a book and says, row by row, what it would do to the cards — and
then, on a second request with the same file, does it. Nothing here guesses:
every column it recognises is named in `ALIASES` below, every column it does
not recognise is reported and ignored, and a value it cannot read is a refusal
naming the row.

Four rules shape the whole file, and each one is a decision that can be argued
with rather than an implementation detail:

1. **An empty cell never erases anything.** The card PUT is a full replace —
   an omitted field there means «clear it» — and a spreadsheet is the opposite
   kind of document: a column left blank on row 40 means the person filling it
   in had nothing to add, not that the stored value is wrong. An update here
   overlays the cells the file actually names onto the card as it stands.
2. **The merged card is validated by the card's own payload model.** Not by a
   second copy of its rules living here. `validate` is handed in by the route
   precisely so that this module cannot drift away from what the editing modal
   accepts — and so that a weight arriving without a unit is one row's error
   rather than an `IntegrityError` that takes the whole transaction down.
3. **The importer never invents a directory row.** A cell code the catalogue
   names and `battery_cells` does not is reported in `unresolved_cells` and
   the card is created with its constructor unfilled. Creating the cell would
   mean inventing its chemistry, capacity and manufacturer from an article
   string, and every one of those is a number somebody would later read off a
   card believing a person had put it there.
4. **A bad row does not stop the file.** One weight typed «1,95 кг брутто» in
   a book of two thousand articles must not cost the other 1,999 their import.
   Error rows are listed and skipped; everything else is written in one
   transaction.

The reference book this was measured against —
«Справочник аккумуляторов "ПРОМЕТЕЯ"», sheet «Ассортимент» — has three
properties that a naive reader gets wrong, and all three are handled below: the header is TWO rows (a
descriptive line above a short one, and «Емкость (mA)» exists only in the
upper), column A is empty, and values carry their units and a decimal comma
(«7,5 см», «10см», «12AWG»).
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.battery_article import compose, resolve
from core.errors import ValidationError
from core.norms import Task
from database.models import AdminActionLog, BatteryCell, BatteryConfig, WeightUnit, Worker
from services import battery_norms
from services.director_batteries import _apply_article

# The two norms a catalogue file carries, and the task each one is («КЯ-18»).
NORM_TASK: dict[str, Task] = {"norm": "soldering", "norm_weld": "welding"}

# A spreadsheet nobody has to scroll to understand. Two thousand rows is past
# every catalogue the plant has ever had (the reference book holds nineteen
# articles), and the ceiling exists so that a file pasted together by accident
# — a whole year's shipping log, say — is refused in a sentence rather than
# read for a minute and a half inside a request.
MAX_ROWS = 2000
# What a workbook may inflate to: far above the largest catalogue the plant has
# (a book of `MAX_ROWS` rows is a megabyte or two of XML) and far below the
# container's memory. Deflate tops out near 1000:1, spreadsheets near 20:1.
MAX_INFLATED_BYTES = 50 * 1024 * 1024
MAX_INFLATE_RATIO = 100
WORKBOOK_TOO_BIG = "Файл завеликий після розпакування"
# How far down the sheet to look for the header before giving up on it.
HEADER_SEARCH_DEPTH = 10
# «Опції» is several columns joined; the card's own column stops at 200.
OPTIONS_MAX = 200

# Given a whole card as a dictionary, raise `ValueError` with the Ukrainian
# sentence a director would have seen in the editing modal. The route supplies
# it from `BatteryConfigPayload` — see rule 2 in the module docstring.
CardValidator = Callable[[dict[str, Any]], None]


# Refusing the whole file is `ValidationError` and nothing bespoke: one handler
# in `main.py` turns a DomainError into a 422 carrying its Ukrainian sentence,
# and a private exception class here would have to be translated by hand in the
# route to say exactly the same thing. The `code` is for the panel, which shows
# a file-level refusal where the preview table would have gone rather than as a
# toast over an empty screen.
#
# Row-level problems are never this: they land in the report as an `error`
# action so the other rows still import. This is for a file that has no article
# column at all, or too many rows to read — faults where there is nothing to
# show a person except the refusal.
REFUSED = "workbook_refused"

NOT_A_WORKBOOK = (
    "Файл не є книгою Excel (.xlsx). Збережіть його як «Книга Excel (.xlsx)» — не .xls і не .csv"
)
NO_ARTICLE_COLUMN = (
    "У жодному аркуші немає колонки «Артикул». Перевірте, що заголовок таблиці "
    "стоїть у перших десяти рядках і що колонка з артикулами названа «Артикул»"
)


# --------------------------------------------------------------------------
# Reading a header
# --------------------------------------------------------------------------

# What a header says in brackets is a note to the person filling the column in
# — the unit, the supplier, the year — and never the name of the column. The
# reference book heads one column «Емкость (mA)» and the next book will head it
# «Ємність (мАг)»; dropping the bracket AND what is inside it is what makes
# those one key instead of two rows in the alias table that will never be
# complete. The unit itself is read off the CELL, where the plant actually
# writes it («1,95 кг»), so nothing is lost by discarding it here.
_BRACKETED = re.compile(r"[(\[][^)\]]*[)\]]")
# Punctuation the plant's own headers disagree about between books.
_STRIP = re.compile(r"[()\[\],.;:/\\«»\"'’-]+")
# The non-breaking space Excel leaves behind when a number was pasted from the
# web, which otherwise makes «1 500» unreadable as a number.
_SPACES = {" ": " ", " ": " "}


def normalise_header(raw: object) -> str:
    """One header cell, reduced to the form `ALIASES` is keyed on.

    Lowercased, `ё` folded onto `е` (the plant types both), anything in
    brackets removed with the brackets, remaining punctuation dropped, runs of
    whitespace collapsed. Deliberately NOT transliterated between Russian and
    Ukrainian: «Провод» and «Провід» are different strings and both are listed,
    because a transliteration table good enough to fold them would also fold
    words that must stay apart.
    """
    if raw is None:
        return ""
    text = str(raw).replace("ё", "е").replace("Ё", "Е").lower()
    text = _BRACKETED.sub(" ", text)
    text = _STRIP.sub(" ", text)
    return " ".join(text.split())


# Every column the importer understands, keyed by the canonical field it fills.
# Russian first because that is what the plant's books are written in, Ukrainian
# beside it because the next book will be, English last for a file exported by
# a tool. A spelling missing from this table is not an error — it lands in
# `unknown_columns` and the report shows it to the person who chose the file.
ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("артикул", "article", "sku"),
    "display_name": ("наименование", "найменування", "назва", "название", "name"),
    "modification": ("модификация", "модифікація", "modification"),
    "options": ("опции", "опції", "options"),
    "geometry": ("геометрия", "геометрія", "расположение", "розташування", "geometry"),
    "cell_layout": ("компоновка", "компонування", "layout"),
    "video_url": ("видео тесты", "відео тести", "видео", "відео", "video"),
    "norm": ("норма", "норма пайки", "норма паяння", "норма сборки", "норма збирання"),
    "norm_weld": ("норма сварки", "норма зварювання"),
    "weight": ("вес", "вага", "вес нетто", "вага нетто", "weight"),
    "weight_gross": ("вес брутто", "вага брутто", "брутто"),
    "weight_box": ("вес коробки", "вага коробки", "вес короба", "вага короба"),
    "units_per_box": (
        "кол во в коробке",
        "количество в коробке",
        "кількість у коробці",
        "штук у коробці",
    ),
    "is_active": ("активна", "активен", "активный", "active"),
    "wire_length_mm": ("длина провода", "довжина проводу", "длина силового провода"),
    "balancer_length_mm": ("длина балансира", "довжина балансира"),
    "weld_strip": ("лента для сварки", "стрічка для зварювання", "лента", "стрічка"),
    # Read and compared, never written. Each one is a fact about the CELL that
    # `battery_cells` already stores, and the report warns when the book and
    # the directory disagree — see `_cross_checks`.
    "configuration": ("конфигурация", "конфігурація"),
    "chemistry": ("химия", "хімія", "chemistry"),
    "cell": ("элементы", "елементи", "ячейки", "cells"),
    "capacity_mah": ("емкость", "ємність", "capacity"),
    "current_a": ("токоотдача", "струм", "струмовіддача"),
    "cells_count": ("кол во элементов", "количество элементов", "кількість елементів"),
}

# The columns that are understood, deliberately not written, and reported as
# such — so that «my connector column did nothing» is answered on the screen
# instead of in a support conversation.
IGNORED: dict[str, tuple[str, ...]] = {
    "Комплектація — редагується в картці, а не у файлі": (
        "коннектор",
        "конектор",
        "балансир",
        "провод",
        "провід",
        "калибр",
        "калібр",
    ),
    "Це той самий артикул": ("спецификация", "специфікація"),
    "Довідник елементів — заповнюється у вкладці «Елементи»": ("datasheet", "даташит"),
}

# What a field is called on screen, for the «поле: старе → нове» lines of the
# report. Ukrainian because a director reads it.
FIELD_LABELS: dict[str, str] = {
    "display_name": "Найменування",
    "modification": "Модифікація",
    "options": "Опції",
    "geometry": "Геометрія",
    "cell_layout": "Компонування",
    "video_url": "Відео",
    "norm": "Норма паяння",
    "norm_weld": "Норма зварювання",
    "weight": "Вага",
    "weight_gross": "Вага брутто",
    "weight_box": "Вага коробки",
    "weight_unit": "Одиниця ваги",
    "units_per_box": "У коробці",
    "is_active": "Активна",
    "wire_length_mm": "Довжина силового проводу, мм",
    "balancer_length_mm": "Довжина балансира, мм",
    "weld_strip": "Стрічка для зварювання",
}

# Fields the importer writes. The cross-check-only keys of `ALIASES` are
# deliberately absent, which is what makes «read but not written» a property of
# this one tuple rather than a rule spread over the merge below.
WRITABLE = tuple(FIELD_LABELS)


@dataclass
class Column:
    """One spreadsheet column and what it turned out to be."""

    index: int  # 0-based, as openpyxl hands rows over
    letter: str
    header: str
    field: str | None
    ignored_reason: str | None = None


@dataclass
class Sheet:
    """The sheet the reader settled on, and how it is laid out."""

    title: str
    header_row: int
    columns: list[Column]
    rows: list[tuple[int, dict[str, Any]]]  # (1-based row number, field -> raw cell)


def _column_letter(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA.

    Written out rather than imported from openpyxl so that everything above
    the reader itself stays testable without a workbook.
    """
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


_NUMBERED_OPTION = re.compile(r"(опция|опції|опция|опція)\s*\d+")


def _classify(header: str) -> tuple[str | None, str | None]:
    """A normalised header, mapped to a field or to the reason it is skipped."""
    if not header:
        return None, None
    for field_name, spellings in ALIASES.items():
        if header in spellings:
            return field_name, None
    for reason, spellings in IGNORED.items():
        if any(header.startswith(spelling) for spelling in spellings):
            return None, reason
    # «Опция 1»..«Опция 4» sit beside «Опции» in the reference book and hold
    # the same kind of note, so they are read as more of the same field rather
    # than as four unknown columns.
    if _NUMBERED_OPTION.fullmatch(header):
        return "options", None
    return None, None


def _cell(grid: list[list[Any]], row: int, column: int) -> Any:
    """One cell of the header block, or None where the sheet is ragged."""
    if 0 <= row < len(grid) and 0 <= column < len(grid[row]):
        return grid[row][column]
    return None


def _header_of(grid: list[list[Any]], header_row: int, column: int) -> tuple[str, str]:
    """This column's header as (normalised, as written).

    The reference book writes «Емкость (mA)» on the row ABOVE the short header
    and leaves the short cell empty, so a reader that looks at one row loses
    six columns without noticing. Looking up one row when the cell is blank
    recovers them and costs nothing when the header is a single row.
    """
    own = _cell(grid, header_row - 1, column)
    if normalise_header(own):
        return normalise_header(own), str(own).strip()
    above = _cell(grid, header_row - 2, column)
    if normalise_header(above):
        return normalise_header(above), str(above).strip()
    return "", ""


def _refuse_a_bomb(book: zipfile.ZipFile) -> None:
    """Refuse a zip that inflates past the ceiling, before openpyxl inflates it (F16).

    The route caps the compressed body at 10 MB, and ten megabytes of a repeated
    shared string deflate to gigabytes held in memory inside `load_workbook`,
    long before `MAX_ROWS` is asked. The sizes come from the central directory,
    and `zipfile` never yields a member past the size it declares, so a lying
    header buys nothing.
    """
    members = book.infolist()
    inflated = sum(member.file_size for member in members)
    deflated = sum(member.compress_size for member in members)
    if inflated > MAX_INFLATED_BYTES or inflated > MAX_INFLATE_RATIO * max(deflated, 1):
        raise ValidationError(WORKBOOK_TOO_BIG, code=REFUSED)


def read_sheet(raw: bytes) -> Sheet:
    """Find the article column, and read every row under it.

    Synchronous and the slow half of the whole feature: openpyxl parses XML and
    the caller runs it through `asyncio.to_thread` (invariant 21). Raises
    `ValidationError` when the book is not a workbook, has no article column
    anywhere, or holds more rows than `MAX_ROWS`.
    """
    if not zipfile.is_zipfile(io.BytesIO(raw)):
        raise ValidationError(NOT_A_WORKBOOK, code=REFUSED)
    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        # An .xlsx is a zip with this member; a .docx and a .zip of photographs
        # are also zips, and openpyxl's own error for them is a Python
        # traceback about a missing part.
        if "xl/workbook.xml" not in book.namelist():
            raise ValidationError(NOT_A_WORKBOOK, code=REFUSED)
        _refuse_a_bomb(book)

    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        for worksheet in workbook.worksheets:
            grid = [
                list(row)
                for row in worksheet.iter_rows(max_row=HEADER_SEARCH_DEPTH, values_only=True)
            ]
            header_row = _find_header_row(grid)
            if header_row is not None:
                return _read_from(worksheet, grid, header_row)
    finally:
        workbook.close()

    raise ValidationError(NO_ARTICLE_COLUMN, code=REFUSED)


def _find_header_row(grid: list[list[Any]]) -> int | None:
    """The 1-based row holding a cell that names the article column.

    The LAST such row inside the search depth, not the first, and that is what
    makes the two-row header work in both directions. The reference book writes
    the descriptive line above the short one, and a book that writes «Артикул»
    on both would otherwise pick the descriptive row and read the short header
    as its first article. Taking the last is never worse: a single-row header
    has exactly one match either way.
    """
    found: int | None = None
    for number, row in enumerate(grid, start=1):
        for cell in row:
            if normalise_header(cell) in ALIASES["name"]:
                found = number
                break
    return found


def _read_from(worksheet: Any, grid: list[list[Any]], header_row: int) -> Sheet:
    width = max((len(row) for row in grid), default=0)
    columns: list[Column] = []
    seen: set[str] = set()
    for index in range(width):
        normalised, written = _header_of(grid, header_row, index)
        field_name, reason = _classify(normalised)
        # A second column claiming a field the sheet already has is left
        # unmapped rather than silently overriding the first. «Опції» is the
        # exception: several of those are joined below.
        if field_name and field_name != "options" and field_name in seen:
            field_name, reason = None, "Колонка з такою назвою вже є ліворуч"
        if field_name:
            seen.add(field_name)
        columns.append(
            Column(
                index=index,
                letter=_column_letter(index),
                header=written,
                field=field_name,
                ignored_reason=reason,
            )
        )

    rows: list[tuple[int, dict[str, Any]]] = []
    for number, values in enumerate(worksheet.iter_rows(values_only=True), start=1):
        if number <= header_row:
            continue
        if all(value is None or str(value).strip() == "" for value in values):
            continue
        cells: dict[str, Any] = {}
        options: list[str] = []
        for column in columns:
            if column.field is None or column.index >= len(values):
                continue
            value = values[column.index]
            if column.field == "options":
                text = _text(value)
                if text:
                    options.append(text)
                continue
            cells[column.field] = value
        if options:
            cells["options"] = "; ".join(options)
        rows.append((number, cells))
        if len(rows) > MAX_ROWS:
            raise ValidationError(
                f"У файлі більше рядків, ніж імпортер читає за раз ({MAX_ROWS}). "
                "Розділіть файл на кілька і завантажте по черзі"
            )

    return Sheet(title=worksheet.title, header_row=header_row, columns=columns, rows=rows)


# --------------------------------------------------------------------------
# Reading a value
# --------------------------------------------------------------------------


def _text(value: object) -> str:
    """A cell as a trimmed string; a float that is whole loses its «.0».

    openpyxl hands back `18.0` for a cell Excel shows as «18», and «18.0»
    written into a card is a number no director typed.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "так" if value else "ні"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value).strip()
    for odd, plain in _SPACES.items():
        text = text.replace(odd, plain)
    return text


_LEADING_NUMBER = re.compile(r"\s*(\d+(?:[.,]\d+)?)")


def whole_number(value: object) -> int | None:
    """A count: «18», 18.0, «18 шт.». None when the cell is empty.

    A fraction is refused rather than truncated. The plant's own workbook has
    a «Время на ячейку» column reading 0,019, and a reader that answered 0 for
    it would write a norm of zero into a card and call the file imported.
    """
    text = _text(value)
    if not text:
        return None
    found = _LEADING_NUMBER.match(text.replace(" ", ""))
    if not found:
        raise ValueError(f"«{text}» — тут має бути ціле число")
    amount = float(found.group(1).replace(",", "."))
    if amount != int(amount):
        raise ValueError(f"«{text}» — тут має бути ціле число, без дробової частини")
    return int(amount)


def _number(value: object) -> float | None:
    """A cell read as a plain number, ignoring whatever unit follows it.

    Only the cross-checks use this, and they read columns the card never
    stores, so a cell they cannot parse is not a row error — it is a check that
    does not run. Returning None rather than raising is what keeps a cell
    reading «Токоотдача: смотри даташит» from failing an import of the
    seventeen columns beside it.
    """
    text = _text(value)
    if not text:
        return None
    found = _LEADING_NUMBER.match(text.replace(" ", ""))
    if not found:
        return None
    return float(found.group(1).replace(",", "."))


def _close(measured: float, expected: float) -> bool:
    """Within half a percent, which is rounding rather than disagreement.

    The workbook rounds: a 4 850 mA·h cell at 3P is written «14500», not
    «14550». Comparing exactly would put a warning on the majority of correct
    rows, and a report full of those is one nobody reads.
    """
    return abs(measured - expected) <= max(abs(expected) * 0.005, 0.5)


def _figure(value: float) -> str:
    """A number in a sentence: «135», not «135.0»."""
    return f"{value:g}"


def length_in_mm(value: object) -> int | None:
    """«7,5 см» → 75, «120 мм» → 120, «10см» → 100, «1,2 м» → 1200, «15» → 150.

    A bare number is READ AS CENTIMETRES, and that is a decision worth stating
    out loud: every length in the plant's catalogue that carries a unit carries
    «см», and a lead 15 mm long does not leave the case. The alternative —
    refusing a unitless number — would refuse the column the day somebody
    formats it as a number in Excel, which is the likeliest single edit anybody
    will ever make to that file.
    """
    text = _text(value).lower()
    if not text:
        return None
    found = _LEADING_NUMBER.match(text)
    if not found:
        raise ValueError(f"«{text}» — довжина починається з числа, наприклад «7,5 см»")
    amount = float(found.group(1).replace(",", "."))
    unit = text[found.end() :].strip()
    # Longest prefix first: «мм» has to be read before «м», or every
    # millimetre in the file becomes a metre.
    if unit.startswith(("мм", "mm")):
        millimetres = amount
    elif unit.startswith(("см", "cm")) or not unit:
        millimetres = amount * 10
    elif unit.startswith(("м", "m")):
        millimetres = amount * 1000
    else:
        raise ValueError(f"«{unit}» — невідома одиниця довжини; пишіть «мм», «см» або «м»")
    rounded = round(millimetres)
    if rounded <= 0:
        raise ValueError(f"«{text}» — довжина має бути більшою за нуль")
    return rounded


def weight_and_unit(value: object) -> tuple[str | None, str | None]:
    """«1,95 кг» → («1,95», «кг»). The number keeps its comma, as the card does."""
    text = _text(value)
    if not text:
        return None, None
    found = re.match(r"\s*(\d+(?:[.,]\d{1,3})?)\s*(.*)$", text)
    if not found:
        raise ValueError(f"«{text}» — вага починається з числа, наприклад «1,95 кг»")
    number = found.group(1).replace(".", ",")
    unit = found.group(2).strip() or None
    return number, unit


def flag(value: object) -> bool | None:
    """«так» / «ні» / «yes» / «no» / 1 / 0 → a boolean, or None when empty."""
    text = _text(value).lower()
    if not text:
        return None
    if text in {"так", "да", "yes", "y", "1", "true", "+", "активна", "активен"}:
        return True
    if text in {"ні", "нет", "no", "n", "0", "false", "-", "неактивна", "неактивен"}:
        return False
    raise ValueError(f"«{text}» — тут пишеться «так» або «ні»")


# --------------------------------------------------------------------------
# One row, against one card
# --------------------------------------------------------------------------


@dataclass
class Change:
    field: str
    label_uk: str
    old: object
    new: object


@dataclass
class RowPlan:
    row: int
    article: str
    action: str  # create | update | skip | error
    changes: list[Change] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    # The values to write, keyed by column name. Empty for skip and error.
    values: dict[str, Any] = field(default_factory=dict)

    @property
    def writes_norm(self) -> bool:
        """Whether `apply` would reach `set_norm` for this row («БХ-2c»).

        A create writes every norm it carries (a missing soldering norm is
        planned as 1, so every create does); an update writes only a norm
        whose number moved. Skips and errors write nothing.
        """
        if self.action == "create":
            return any(self.values.get(name) is not None for name in NORM_TASK)
        if self.action == "update":
            return any(change.field in NORM_TASK for change in self.changes)
        return False


def _card_values(card: BatteryConfig | None) -> dict[str, Any]:
    # «КЯ-18»: today -- the file is compared with the norms in force now, which
    # the columns cache; a changed one is written as a row from today in `apply`.
    if card is None:
        return {}
    return {name: getattr(card, name) for name in WRITABLE}


_PLAIN_TEXT_FIELDS = (
    "display_name",
    "modification",
    "geometry",
    "cell_layout",
    "weld_strip",
    "video_url",
)


def _decode_row(cells: dict[str, Any], units: set[str]) -> tuple[dict[str, Any], list[str]]:
    """The cells this file named, turned into card values. Raises on a bad one."""
    values: dict[str, Any] = {}
    warnings: list[str] = []

    for name in _PLAIN_TEXT_FIELDS:
        if name in cells:
            text = _text(cells[name])
            if text:
                values[name] = text

    if "options" in cells:
        text = _text(cells["options"])
        if len(text) > OPTIONS_MAX:
            # Truncated rather than refused: the numbered option columns are
            # notes a director wrote for himself, and losing the tail of one is
            # a smaller loss than refusing the row that carries the article's
            # weight and norms. The warning is what makes it visible.
            warnings.append(
                f"опції довші за {OPTIONS_MAX} символів — записано початок, решту обрізано"
            )
            text = text[:OPTIONS_MAX].rstrip()
        if text:
            values["options"] = text

    for name in ("norm", "norm_weld", "units_per_box"):
        if name in cells:
            number = whole_number(cells[name])
            if number is not None:
                values[name] = number

    for name in ("wire_length_mm", "balancer_length_mm"):
        if name in cells:
            millimetres = length_in_mm(cells[name])
            if millimetres is not None:
                values[name] = millimetres

    for name in ("weight", "weight_gross", "weight_box"):
        if name in cells:
            written, unit = weight_and_unit(cells[name])
            if written is not None:
                values[name] = written
            if unit:
                if unit not in units:
                    raise ValueError(
                        f"одиниці ваги «{unit}» немає в довіднику — додайте її в картці "
                        "батареї або виправте комірку"
                    )
                values["weight_unit"] = unit

    if "is_active" in cells:
        state = flag(cells["is_active"])
        if state is not None:
            values["is_active"] = state

    return values, warnings


def _cross_checks(cells: dict[str, Any], article: str, cell: BatteryCell | None) -> list[str]:
    """Compare the book's derived columns against the directory. Warnings only.

    Every one of these is a number the sheet states and the database can work
    out for itself, so a disagreement means one of the two is wrong — and the
    importer is not the thing that gets to decide which. It says so and writes
    neither.
    """
    notes: list[str] = []
    parts = resolve(article)

    if parts is not None:
        if "configuration" in cells:
            stated = _text(cells["configuration"]).upper().replace(" ", "")
            expected = f"{parts.cells_series}S{parts.cells_parallel}P"
            if stated and stated != expected:
                notes.append(f"конфігурація «{stated}» не збігається з артикулом ({expected})")

        if "cell" in cells:
            spelled = _text(cells["cell"]).upper().replace(" ", "")
            expected_cell = f"{parts.form_factor}-{parts.cell_code}"
            if spelled and spelled != expected_cell:
                notes.append(f"елемент «{spelled}» не збігається з артикулом ({expected_cell})")

        if "cells_count" in cells:
            count = _number(cells["cells_count"])
            expected_count = parts.cells_series * parts.cells_parallel
            if count is not None and round(count) != expected_count:
                notes.append(
                    f"кількість елементів {_figure(count)} не збігається з артикулом "
                    f"({expected_count})"
                )

    if cell is None or parts is None:
        return notes

    if "chemistry" in cells and cell.chemistry:
        stated = _text(cells["chemistry"])
        if stated and stated.lower() != cell.chemistry.lower():
            notes.append(f"хімія «{stated}» не збігається з довідником елемента ({cell.chemistry})")

    if "capacity_mah" in cells and cell.capacity_mah:
        capacity = _number(cells["capacity_mah"])
        expected_capacity = cell.capacity_mah * parts.cells_parallel
        if capacity is not None and not _close(capacity, expected_capacity):
            notes.append(
                f"ємність {_figure(capacity)} мА·год не збігається з довідником "
                f"({expected_capacity} = {cell.capacity_mah} × {parts.cells_parallel})"
            )

    if "current_a" in cells and cell.max_discharge_ma:
        current = _number(cells["current_a"])
        # The directory stores a cell's discharge in MILLIAMPS and the workbook
        # writes the pack's in AMPS («135 А» beside a 45 A cell at 3P), so the
        # comparison converts. Without this the check fires on every correct row
        # in the file, which is worse than not checking at all: a warning nobody
        # can act on is a warning everybody learns to scroll past.
        expected_current = cell.max_discharge_ma * parts.cells_parallel / 1000
        if current is not None and not _close(current, expected_current):
            notes.append(
                f"струмовіддача {_figure(current)} А не збігається з довідником "
                f"({_figure(expected_current)} = {cell.max_discharge_ma / 1000:g} А × "
                f"{parts.cells_parallel})"
            )

    return notes


def plan_row(
    number: int,
    cells: dict[str, Any],
    card: BatteryConfig | None,
    units: set[str],
    cell: BatteryCell | None,
    validate: CardValidator,
) -> RowPlan:
    """What this row would do to this card. Pure — it writes nothing."""
    article = _text(cells.get("name"))
    if not article:
        return RowPlan(row=number, article="", action="error", error="Порожній артикул")

    parts = resolve(article)
    canonical = compose(parts) if parts else article

    try:
        values, warnings = _decode_row(cells, units)
    except ValueError as bad:
        return RowPlan(row=number, article=canonical, action="error", error=str(bad))

    # The form factor the article spells against the one the directory holds
    # for that cell. `_apply_article` refuses this pair at write time, and a
    # refusal that only appears on apply is a preview that lied.
    if parts and cell is not None and cell.form_factor != parts.form_factor:
        return RowPlan(
            row=number,
            article=canonical,
            action="error",
            error=(
                f"елемент «{parts.cell_code}» у довіднику має форм-фактор "
                f"{cell.form_factor}, а артикул каже {parts.form_factor}"
            ),
        )

    warnings.extend(_cross_checks(cells, canonical, cell))

    current = _card_values(card)
    if card is None and "norm" not in values:
        values["norm"] = 1
        warnings.append("норму паяння не задано — записано 1")

    merged = {**current, **values, "name": canonical}

    # Said here rather than left to the payload model, and this is the one place
    # worth the duplication. The card's own sentence is
    # «Разом із вагою виберіть одиницю виміру» — true in the modal, where a
    # selector sits beside the number, and useless in front of a spreadsheet,
    # where there is nothing to select. The repair a person can actually carry out is to type the unit
    # into the cell, so that is what the sentence says. The stored unit counts:
    # a card already reading «кг» takes a bare «2,10» without a word.
    if any(
        merged.get(name) for name in ("weight", "weight_gross", "weight_box")
    ) and not merged.get("weight_unit"):
        return RowPlan(
            row=number,
            article=canonical,
            action="error",
            error="вага без одиниці виміру — напишіть її в комірці, наприклад «1,95 кг»",
        )

    # And everything else is judged by the whole card as it would stand after
    # the import, through the same model the editing modal posts — so a value
    # this file cannot store is one row's error here instead of an
    # IntegrityError at COMMIT that rolls back every other row.
    try:
        validate(merged)
    except ValueError as bad:
        return RowPlan(row=number, article=canonical, action="error", error=str(bad))

    changes = [
        Change(field=name, label_uk=FIELD_LABELS[name], old=current.get(name), new=value)
        for name, value in values.items()
        if card is None or current.get(name) != value
    ]

    if card is None:
        return RowPlan(
            row=number,
            article=canonical,
            action="create",
            changes=changes,
            warnings=warnings,
            values=values,
        )

    if not changes:
        return RowPlan(row=number, article=canonical, action="skip", warnings=warnings)

    return RowPlan(
        row=number,
        article=canonical,
        action="update",
        changes=changes,
        warnings=warnings,
        values=values,
    )


# --------------------------------------------------------------------------
# The whole file
# --------------------------------------------------------------------------


def _totals(plans: Iterable[RowPlan]) -> dict[str, int]:
    counts = {"create": 0, "update": 0, "skip": 0, "error": 0}
    for plan in plans:
        counts[plan.action] += 1
    return counts


def _report(sheet: Sheet, plans: Sequence[RowPlan], unresolved: Iterable[str]) -> dict:
    return {
        "sheet": sheet.title,
        "header_row": sheet.header_row,
        "columns": [
            {
                "column": column.letter,
                "header": column.header,
                "field": column.field,
                "label_uk": FIELD_LABELS.get(column.field or ""),
                "ignored_reason": column.ignored_reason,
            }
            for column in sheet.columns
            if column.header
        ],
        "rows": [
            {
                "row": plan.row,
                "article": plan.article,
                "action": plan.action,
                "changes": [
                    {
                        "field": change.field,
                        "label_uk": change.label_uk,
                        "old": change.old,
                        "new": change.new,
                    }
                    for change in plan.changes
                ],
                "warnings": plan.warnings,
                "error": plan.error,
            }
            for plan in plans
        ],
        "totals": _totals(plans),
        "unknown_columns": [
            column.header
            for column in sheet.columns
            if column.header and column.field is None and column.ignored_reason is None
        ],
        "ignored_columns": [
            {"header": column.header, "reason": column.ignored_reason}
            for column in sheet.columns
            if column.ignored_reason
        ],
        "unresolved_cells": sorted(set(unresolved)),
    }


async def _plan(
    db: AsyncSession, sheet: Sheet, validate: CardValidator
) -> tuple[list[RowPlan], list[str], dict[str, BatteryConfig]]:
    articles: list[str] = []
    for _number, cells in sheet.rows:
        text = _text(cells.get("name"))
        parts = resolve(text)
        articles.append(compose(parts) if parts else text)

    found = await db.execute(select(BatteryConfig).where(BatteryConfig.name.in_(articles)))
    cards = {card.name: card for card in found.scalars().all()}

    # Active units only, which is exactly what the card's own selector offers.
    # A retired unit still satisfies the foreign key, so accepting one here
    # would let a spreadsheet put a unit back on a sticker months after the
    # plant stopped using it — through a path with no dropdown to notice it in.
    unit_rows = await db.execute(select(WeightUnit.code).where(WeightUnit.is_active.isnot(False)))
    units = set(unit_rows.scalars().all())

    cell_rows = await db.execute(select(BatteryCell))
    cells_by_code = {row.code: row for row in cell_rows.scalars().all()}

    plans: list[RowPlan] = []
    unresolved: list[str] = []
    # Which row already claimed each article. A file that names one article
    # twice is a file somebody built by pasting two lists together, and the
    # second row is refused rather than merged: merging would let the lower row
    # silently win on every column the upper one also filled, and the person
    # who pasted it would never learn that half their edits were discarded.
    # Decided here rather than in `apply`, so that the preview says the same
    # thing — and because two creates of one name would otherwise reach the
    # database as a unique violation that costs the whole file its import.
    claimed: dict[str, int] = {}
    for (number, values), article in zip(sheet.rows, articles, strict=True):
        if article and article in claimed:
            plans.append(
                RowPlan(
                    row=number,
                    article=article,
                    action="error",
                    error=f"цей артикул уже є в рядку {claimed[article]} — "
                    "залиште один рядок на артикул",
                )
            )
            continue
        parts = resolve(article)
        directory_cell = cells_by_code.get(parts.cell_code) if parts else None
        if parts and directory_cell is None:
            unresolved.append(parts.cell_code)
        plan = plan_row(number, values, cards.get(article), units, directory_cell, validate)
        if plan.action != "error":
            claimed[article] = number
        plans.append(plan)
    return plans, unresolved, cards


def _assert_may_write_norms(plans: Sequence[RowPlan], actor: Worker) -> None:
    """«БХ-2c»: a file that writes a norm asks for the pay rules, as a refused file.

    The same refusal for the preview and for `apply`, raised before anything
    is written and marked `REFUSED`, so the panel draws no table and offers no
    «Застосувати». A file that moves no norm imports as before.
    """
    if any(plan.writes_norm for plan in plans):
        battery_norms.assert_may_set(actor, code=REFUSED)


async def preview(db: AsyncSession, sheet: Sheet, actor: Worker, validate: CardValidator) -> dict:
    """What this file would do, without doing any of it."""
    plans, unresolved, _cards = await _plan(db, sheet, validate)
    _assert_may_write_norms(plans, actor)
    return _report(sheet, plans, unresolved)


async def apply(
    db: AsyncSession,
    sheet: Sheet,
    filename: str,
    director: Worker,
    validate: CardValidator,
) -> dict:
    """Write every row that is not an error, in one transaction.

    Planned again from the file rather than trusting a report the browser sends
    back: between the preview and this call somebody may have created one of
    these cards by hand, and a create replayed against it would be a unique
    violation that takes the whole file down.
    """
    plans, unresolved, cards = await _plan(db, sheet, validate)
    _assert_may_write_norms(plans, director)

    # «КЯ-18»: a norm the file sets is a dated row under the importer's name,
    # written through `battery_norms.set_norm` with the column beside it, from
    # `set_norm`'s default -- the floor of the record for a task's first row
    # (every norm of a created card), today after it («КЯ-18c»). A norm the
    # file repeats unchanged writes nothing.
    norm_rows = 0
    for plan in plans:
        if plan.action == "create":
            card = BatteryConfig(name=plan.article)
            for name, value in plan.values.items():
                setattr(card, name, value)
            # The parts are derived from the name by the same helper the card
            # editor uses, so an imported card and a typed one are the same
            # kind of row — and `ck_battery_configs_article_parts` refuses
            # anything else.
            await _apply_article(card, plan.article, db)
            db.add(card)
            await db.flush()
            for name, task in NORM_TASK.items():
                if plan.values.get(name) is not None:
                    await battery_norms.set_norm(db, card, task, plan.values[name], None, director)
                    norm_rows += 1
        elif plan.action == "update":
            card = cards[plan.article]
            moved = {change.field for change in plan.changes}
            for name, value in plan.values.items():
                if name in NORM_TASK:
                    if name in moved:
                        await battery_norms.set_norm(
                            db, card, NORM_TASK[name], value, None, director
                        )
                        norm_rows += 1
                    continue
                setattr(card, name, value)

    totals = _totals(plans)
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Імпорт",
            description=(
                f"Імпортував каталог батарей з «{filename}»: створено {totals['create']}, "
                f"оновлено {totals['update']}, без змін {totals['skip']}, "
                f"з помилками {totals['error']}; записів норм: {norm_rows}"
            ),
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return _report(sheet, plans, unresolved)
