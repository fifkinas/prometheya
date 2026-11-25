"""The drawn sticker («НЛ-1a», 25.11.2026): the server draws it, the printer burns the picture.

Why it exists. The Godex resident fonts are proportional, and `label_render`
lays every sticker out by a fixed character cell. On the bench («НЛ-0»,
18.11.2026) that showed as uneven side margins, a ragged value column and a
24-character article running into the right edge. A picture has none of those
problems: every glyph is measured here, at the dot, before anything is sent.

What is drawn — bench proof 2 of 18.11.2026, the one the owner took
(«Пробу 2 берем», 19.11.2026, plan block P-160):

- one narrow width for every line: the title in its bold cut, the rows in its
  regular cut, both at the same size;
- one size per sticker, the largest step of `SIZE_LADDER` at which everything
  fits; nothing is ever cut — a sticker that cannot fit is refused with the
  sentence `overflow_sentence` builds, and nothing is printed;
- the gap between lines is half the type size, the title is followed by 1,4
  gaps;
- captions and values in two columns, every value starting at one x, the
  gutter half the size;
- at least 2 mm (16 dots) of white on every side, and the block centred both
  ways: across by its ink, down by the box from the cap top of the first line
  to the baseline of the last;
- a QR (when there is one) on whole dots with four modules of white round it.

The font is PT Sans Narrow, Regular and Bold, vendored under
`assets/label_fonts/` with their licence and pinned by `FONT_SHA256` and
`BOLD_FONT_SHA256` (a test reads the files), so every build draws the same
dots. Liberation Sans Narrow, Arial Narrow's metric twin and the first choice,
failed the 1-bit check: at 20 and 22 px FreeType gave one line stems of one
and two dots side by side. Both PT cuts pass it at every size of the ladder. `docs/printing.md` «The drawn
sticker» has the rest.

The bytes are today's envelope with one `Q` picture in it (`picture_job`). The
switch between this and the resident fonts is `printers.print_mode`; nothing
here runs for a printer still on `text`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from core.printer_registry import PrinterRecord, ezpl_setup
from services.label_render import (
    AUTO_TITLE,
    DOTS_PER_MM,
    EZPL_TRAILER,
    MARGIN_MM,
    QR_MAX_MUL,
    QR_MIN_MUL,
    QR_QUIET_MODULES,
    LabelOverflowError,
    LabelRow,
    TitleSetting,
    TitleSettingError,
    _graphic_command,
    qr_matrix,
    setting_lines,
)

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "label_fonts"
FONT_FILE = FONT_DIR / "PT_Sans-Narrow-Web-Regular.ttf"  # the rows
BOLD_FONT_FILE = FONT_DIR / "PT_Sans-Narrow-Web-Bold.ttf"  # the title
# The files' sha256. A different file draws different dots; the pin makes that a
# failing test instead of a silent change on the roll.
FONT_SHA256 = "4102edda03059163771869d258df54ac8563c408fa6e9ef75b2ddc85eabea6f4"
BOLD_FONT_SHA256 = "e69d83bcf5bd647892b4e2b22f5098dabd55c989413513197722fc156fb9f00e"

# Pixel sizes, largest first. 18 px is the floor: a capital of ≈ 1,6 mm.
SIZE_LADDER = (64, 56, 48, 40, 36, 32, 30, 28, 26, 24, 22, 20, 18)
# An automatic title stays on one line unless that line would put the whole
# sticker below this size; then it may break in two (rule 4 of «The look»).
MIN_ONE_LINE_TITLE = 22
GAP_SHARE = 0.5  # the gap between lines, as a share of the type size (proof 2)
GUTTER_SHARE = 0.5  # between the caption column and the value column (proof 2)
TITLE_GAP = 1.4  # the title is followed by this many gaps
MARGIN = MARGIN_MM * DOTS_PER_MM  # 16 dots of white on every side, at least
# The letter whose height is «the cap height»: the vertical box the block is
# centred by runs from its top on the first line to the last line's baseline.
CAP_LETTER = "Н"

OVERFLOW_TEMPLATE = "Не вміщується рядок «{line}»: скоротіть його або оберіть більшу наклейку"
# The card asked for its article on one line and one line does not fit at the
# floor: the repair is on the card, and the sentence names where.
ONE_LINE_TITLE_TEMPLATE = (
    "Артикул «{title}» не вміщується в один рядок: у картці виробу в «Артикул на наклейці» "
    "оберіть «Автоматично» або перенесення на другий рядок — або оберіть більшу наклейку"
)


def overflow_sentence(line: str) -> str:
    """The refusal a person at the print form reads, naming the line that does not fit."""
    return OVERFLOW_TEMPLATE.format(line=line)


def one_line_title_sentence(title: str) -> str:
    """The refusal when the card's «one line» setting is what cannot fit."""
    return ONE_LINE_TITLE_TEMPLATE.format(title=title)


@dataclass(frozen=True)
class StickerContent:
    """What a sticker says, with no coordinates in it.

    `rows` are (caption, value) pairs as the card stores them — the colon is the
    layout's. `setting` is the card's «Ж-1g» article choice. `qr` is the data of
    a code drawn left of the text, or None.
    """

    title: str
    rows: tuple[tuple[str, str], ...] = ()
    setting: TitleSetting = AUTO_TITLE
    qr: str | None = None


@dataclass(frozen=True)
class DrawnLine:
    """One string as drawn: its left x and its baseline, in dots from the top-left."""

    text: str
    x: int
    baseline: int
    role: str  # "title", "caption" or "value"


@dataclass(frozen=True)
class QrBox:
    """Where the code stands: top-left corner, side in dots, dots per module."""

    x: int
    y: int
    side: int
    module: int


@dataclass(frozen=True)
class DrawnLayout:
    """Everything the tests and the preview need to read back off a drawn sticker.

    `block` is (left, top, right, bottom): left and right by the text's ink,
    top at the cap top of the first line and bottom at the last baseline — the
    box the sticker is centred by. `value_x` is None when there are no rows.
    """

    size: int
    width: int
    height: int
    lines: tuple[DrawnLine, ...]
    block: tuple[int, int, int, int]
    value_x: int | None
    cap_height: int
    gap: int
    qr: QrBox | None


@dataclass(frozen=True)
class DrawnSticker:
    """The picture and how it was laid out. Shared by the cache: never draw on `image`."""

    image: Image.Image
    layout: DrawnLayout


@lru_cache(maxsize=2 * len(SIZE_LADDER))
def face(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """The vendored cut at `size` px: Bold for the title, Regular for the rows.

    The basic layout engine, not raqm: Cyrillic needs no shaping, and raqm is a
    system library the image may or may not carry — the same file must give
    the same advances wherever it runs.
    """
    path = BOLD_FONT_FILE if bold else FONT_FILE
    return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.BASIC)


def _line_face(size: int, role: str) -> ImageFont.FreeTypeFont:
    return face(size, bold=role == "title")


def _ink(font: ImageFont.FreeTypeFont, text: str) -> tuple[int, int, int, int]:
    """The ink box of `text` drawn at the origin on its baseline, in 1-bit mode.

    Read off the very mask `ImageDraw.text` pastes, not `getbbox`: the font's
    box is the outline's, and at 64 px a hinted 1-bit glyph lands up to three
    dots inside it — enough to put a centred block off centre. Empty for a
    string with no ink.
    """
    mask, (offset_x, offset_y) = font.getmask2(text, mode="1", anchor="ls")
    box = mask.getbbox()
    if box is None:
        return 0, 0, 0, 0
    left, top, right, bottom = box
    return offset_x + left, offset_y + top, offset_x + right, offset_y + bottom


def _cap_height(font: ImageFont.FreeTypeFont) -> int:
    return -_ink(font, CAP_LETTER)[1]


def title_splits(title: str) -> list[tuple[str, str]]:
    """Every way the article may break in two: after a hyphen (kept on line one) or at a space."""
    splits: list[tuple[str, str]] = []
    for index, char in enumerate(title):
        if char == "-" and 0 < index < len(title) - 1:
            first, second = title[: index + 1].rstrip(), title[index + 1 :].strip()
        elif char == " ":
            first, second = title[:index].rstrip(), title[index + 1 :].strip()
        else:
            continue
        if first and second and (first, second) not in splits:
            splits.append((first, second))
    return splits


@dataclass(frozen=True)
class _Plan:
    """A layout at one size, relative to the block's own origin, before it is centred."""

    size: int
    lines: tuple[DrawnLine, ...]  # x from the block's left, baseline from its cap top
    ink: tuple[int, int, int, int]  # the text's ink box in the same frame
    text_height: int  # cap top of the first line to the last baseline
    value_x: int | None
    cap_height: int
    gap: int


def _plan_text(title_lines: tuple[str, ...], rows: tuple[tuple[str, str], ...], size: int) -> _Plan:
    font = face(size)
    cap_h = _cap_height(font)
    gap = round(size * GAP_SHARE)
    pitch = cap_h + gap
    captions = [f"{caption}:" for caption, _ in rows]
    value_x = None
    if rows:
        value_x = math.ceil(max(font.getlength(c, mode="1") for c in captions)) + round(
            size * GUTTER_SHARE
        )
    lines: list[DrawnLine] = []
    baseline = cap_h
    for index, text in enumerate(title_lines):
        if index:
            baseline += pitch
        lines.append(DrawnLine(text, 0, baseline, "title"))
    for index, (caption, (_, value)) in enumerate(zip(captions, rows, strict=True)):
        if lines:
            baseline += cap_h + (round(gap * TITLE_GAP) if index == 0 and title_lines else gap)
        lines.append(DrawnLine(caption, 0, baseline, "caption"))
        lines.append(DrawnLine(value, value_x or 0, baseline, "value"))
    boxes = []
    for line in lines:
        left, top, right, bottom = _ink(_line_face(size, line.role), line.text)
        if right > left:  # a blank string has no ink and takes no room
            boxes.append(
                (line.x + left, line.baseline + top, line.x + right, line.baseline + bottom)
            )
    ink = (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )
    return _Plan(size, tuple(lines), ink, baseline, value_x, cap_h, gap)


def _qr_module(data: str, height: int) -> tuple[list[list[bool]], int] | None:
    """The largest whole-dot module whose code and quiet zone stand in the roll's height."""
    matrix = qr_matrix(data)
    for module in range(QR_MAX_MUL, QR_MIN_MUL - 1, -1):
        quiet = max(QR_QUIET_MODULES * module, MARGIN)
        if len(matrix) * module + 2 * quiet <= height:
            return matrix, module
    return None


def _place(
    plan: _Plan, width: int, height: int, qr: tuple[list[list[bool]], int] | None
) -> tuple[int, int, QrBox | None] | None:
    """The block's origin on the sticker, or None if its ink would come within the margin.

    Across: the text's ink (and the code with its quiet zone, when there is one)
    centred, so the white left of the ink equals the white right of it within a
    dot. Down: the cap-to-baseline box centred the same way; the ink above and
    below it (accents, descenders) is then held to the margin too.
    """
    left, top, right, bottom = plan.ink
    text_w = right - left
    qr_box = None
    if qr is not None:
        matrix, module = qr
        side = len(matrix) * module
        quiet = max(QR_QUIET_MODULES * module, MARGIN)
        total_w = side + quiet + text_w
        if total_w + 2 * quiet > width:
            return None
        qr_x = round((width - total_w) / 2)
        if qr_x < quiet:
            return None
        qr_y = round((height - side) / 2)
        qr_box = QrBox(qr_x, qr_y, side, module)
        x0 = qr_x + side + quiet - left
    else:
        x0 = round((width - text_w) / 2) - left
    y0 = round((height - plan.text_height) / 2)
    if x0 + left < MARGIN or width - (x0 + right) < MARGIN:
        return None
    if y0 + top < MARGIN or height - (y0 + bottom) < MARGIN:
        return None
    return x0, y0, qr_box


def _too_wide_line(
    title_lines: tuple[str, ...], rows: tuple[tuple[str, str], ...], width: int, height: int
) -> str:
    """The line the refusal names: the widest at the floor size, or the last when height runs out."""
    plan = _plan_text(title_lines, rows, SIZE_LADDER[-1])
    room = width - 2 * MARGIN
    widest, widest_w = "", -1
    by_baseline: dict[int, list[DrawnLine]] = {}
    for line in plan.lines:
        by_baseline.setdefault(line.baseline, []).append(line)
    for group in by_baseline.values():
        last = group[-1]
        _, _, right, _ = _ink(_line_face(plan.size, last.role), last.text)
        need = (
            last.x
            + right
            - min(line.x + _ink(_line_face(plan.size, line.role), line.text)[0] for line in group)
        )
        if need > widest_w:
            widest, widest_w = " ".join(line.text for line in group), need
    if widest_w > room:
        return widest
    rows_text = [" ".join(line.text for line in group) for group in by_baseline.values()]
    return rows_text[-1] if rows_text else ""


def _search(
    title_lines: tuple[str, ...],
    rows: tuple[tuple[str, str], ...],
    width: int,
    height: int,
    qr: tuple[list[list[bool]], int] | None,
    floor: int = SIZE_LADDER[-1],
) -> tuple[_Plan, tuple[int, int, QrBox | None]] | None:
    for size in SIZE_LADDER:
        if size < floor:
            break
        plan = _plan_text(title_lines, rows, size)
        placed = _place(plan, width, height, qr)
        if placed is not None:
            return plan, placed
    return None


def _render(
    plan: _Plan,
    placed: tuple[int, int, QrBox | None],
    qr: tuple[list[list[bool]], int] | None,
    width: int,
    height: int,
) -> DrawnSticker:
    x0, y0, qr_box = placed
    image = Image.new("1", (width, height), 1)
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"
    lines = tuple(
        DrawnLine(line.text, x0 + line.x, y0 + line.baseline, line.role) for line in plan.lines
    )
    for line in lines:
        font = _line_face(plan.size, line.role)
        draw.text((line.x, line.baseline), line.text, font=font, fill=0, anchor="ls")
    if qr is not None and qr_box is not None:
        matrix, module = qr
        for row_index, row in enumerate(matrix):
            for col_index, dark in enumerate(row):
                if dark:
                    x = qr_box.x + col_index * module
                    y = qr_box.y + row_index * module
                    draw.rectangle((x, y, x + module - 1, y + module - 1), fill=0)
    left, _, right, _ = plan.ink
    layout = DrawnLayout(
        size=plan.size,
        width=width,
        height=height,
        lines=lines,
        block=(x0 + left, y0, x0 + right, y0 + plan.text_height),
        value_x=None if plan.value_x is None else x0 + plan.value_x,
        cap_height=plan.cap_height,
        gap=plan.gap,
        qr=qr_box,
    )
    return DrawnSticker(image, layout)


@lru_cache(maxsize=128)
def draw_sticker(content: StickerContent, width: int, height: int) -> DrawnSticker:
    """Draw `content` on a `width` × `height` dot sticker, or raise `LabelOverflowError`.

    The article, in the «Ж-1g» order the card's setting is stored in:

    1. The card breaks it after N words → those two lines.
    2. The card asks for «Дрібніший шрифт» → one line, down to the 18 px floor.
       There is only one width here, so «smaller» means the size ladder; when
       that one line is what does not fit, the refusal names the card's
       setting (`one_line_title_sentence`) — an explicit choice on the card is
       never silently overridden by a split.
    3. Automatic → one line, unless that would put the sticker below
       `MIN_ONE_LINE_TITLE`; then every break at a hyphen or a space is tried
       and the larger size wins (one line on a tie).

    Cached: the same card on the same roll is drawn once, however many times
    it is printed or previewed.
    """
    title = " ".join(content.title.split())
    rows = tuple((c.strip(), v.strip()) for c, v in content.rows)
    qr = None
    if content.qr is not None:
        qr = _qr_module(content.qr, height)
        if qr is None:
            raise LabelOverflowError(overflow_sentence(content.qr))
    forced = setting_lines(title, content.setting)
    if forced is not None:
        candidates = [forced[1]]
        one_line_floor = SIZE_LADDER[-1]
    else:
        candidates = [(title,)]
        one_line_floor = MIN_ONE_LINE_TITLE
    best = _search(candidates[0], rows, width, height, qr)
    if forced is None and (best is None or best[0].size < one_line_floor):
        for first, second in title_splits(title):
            split = _search((first, second), rows, width, height, qr)
            if split is not None and (best is None or split[0].size > best[0].size):
                best = split
    if best is None:
        culprit = _too_wide_line(candidates[0], rows, width, height)
        if forced is not None and candidates[0] == (title,) and culprit == title:
            raise TitleSettingError(one_line_title_sentence(title))
        raise LabelOverflowError(overflow_sentence(culprit))
    plan, placed = best
    return _render(plan, placed, qr, width, height)


def roll_dots(printer: PrinterRecord) -> tuple[int, int]:
    """The sticker's size in dots, from the printer card's roll."""
    return printer.width_mm * DOTS_PER_MM, printer.height_mm * DOTS_PER_MM


def spec_content(name: str, rows: list[LabelRow], setting: TitleSetting) -> StickerContent:
    """The spec sticker's content: the article and the card's «підпис: значення» rows."""
    return StickerContent(name, tuple((row.label, row.value) for row in rows), setting)


def draw_spec(
    name: str, rows: list[LabelRow], printer: PrinterRecord, setting: TitleSetting = AUTO_TITLE
) -> DrawnSticker:
    """The spec sticker drawn for this printer's roll."""
    return draw_sticker(spec_content(name, rows, setting), *roll_dots(printer))


def picture_job(
    image: Image.Image, printer: PrinterRecord, copies: int = 1, trailer: bool = True
) -> bytes:
    """A complete job: the card's setup, one `Q` picture, `^P{copies}`, the kind's trailer.

    Identical copies are one picture and a count, not the picture `copies`
    times: ≈ 18,5 KB a sticker on a 58 × 40 roll is nothing over USB, but
    there is no reason to send it twice. The trailer (`EZPL_TRAILER`, one
    near-blank label the spec kind has always ended with) is set back to one
    copy first, so a run of ten feeds one blank, not ten.
    """
    if copies < 1:
        raise ValueError("copies must be at least 1")
    job = bytearray(ezpl_setup(printer, copies=copies).encode("ascii"))
    job.extend(b"^L\r\n")
    job.extend(_graphic_command(image, 0, 0, printer))
    job.extend(b"E\r\n")
    if trailer:
        if copies > 1:
            job.extend(b"^P1\r\n")
        job.extend(EZPL_TRAILER)
    return bytes(job)


def spec_picture_job(
    name: str,
    rows: list[LabelRow],
    printer: PrinterRecord,
    copies: int = 1,
    setting: TitleSetting = AUTO_TITLE,
) -> bytes:
    """The spec sticker in picture mode, ready for the queue. Raises `LabelOverflowError`."""
    return picture_job(draw_spec(name, rows, printer, setting).image, printer, copies)
