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
  fits; nothing is ever cut — a sticker that cannot fit raises
  `LabelOverflowError` with the sentence `overflow_sentence` builds;
- the gap between lines is half the type size, the title is followed by 1,4
  gaps;
- captions and values in two columns, every value starting at one x, the
  gutter half the size;
- at least 2 mm (16 dots) of white on every side, and the block centred both
  ways: across by its ink, down by the box from the cap top of the first line
  (or the code's top edge) to the baseline of the last (or the code's bottom);
- a QR (when there is one) on whole dots with four modules of white round it,
  never smaller to make room for text: the largest module whose code and
  quiet zone stand in the roll's height is tried first.

Since «НЛ-1b» (05.12.2026) every kind can be drawn, each behind its own switch
(`label_kinds.drawn`); the contents below (`small_content`, `box_content`,
`people_content`, `unit_content`, `badge_content`) carry exactly the fields
the kind's text builder prints. Whether a kind IS drawn on a printer is
`printer_service.drawn_kind`, the one rule function.

The font is PT Sans Narrow, Regular and Bold, vendored under
`assets/label_fonts/` with their licence and pinned by `FONT_SHA256` and
`BOLD_FONT_SHA256` (a test reads the files), so every build draws the same
dots. Liberation Sans Narrow, Arial Narrow's metric twin and the first choice,
failed the 1-bit check: at 20 and 22 px FreeType gave one line stems of one
and two dots side by side. Both PT cuts pass it at every size of the ladder. `docs/printing.md` «The drawn
sticker» has the rest.

The bytes are today's envelope with one `Q` picture per label in it
(`picture_job`, `pictures_job`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from core.printer_registry import PrinterRecord, ezpl_setup
from services.label_render import (
    AUTO_TITLE,
    CELL_W,
    DOTS_PER_MM,
    EZPL_TRAILER,
    MARGIN_MM,
    QR_MAX_MUL,
    QR_MIN_MUL,
    QR_QUIET_MODULES,
    UNIT_TIER_COMPACT,
    UNIT_TIER_TIGHT,
    LabelOverflowError,
    LabelRow,
    TitleSetting,
    TitleSettingError,
    _graphic_command,
    badge_name,
    ezpl_field,
    qr_matrix,
    setting_lines,
    unit_qr_tier,
    unit_serial_line,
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

# The roles a drawn line can have. «title» is the article in the bold cut;
# «article» is a title set in the regular cut (the unit label's article and the
# badge's name, which the text builders print in the plain face too);
# «caption» and «value» are the two columns of a row; «line» and «strong» are
# free lines in the regular and the bold cut (the person's counter, the unit
# label's serial and date).
BOLD_ROLES = ("title", "strong")
TITLE_LINE_ROLES = ("title", "article")

OVERFLOW_TEMPLATE = "Не вміщується рядок «{line}»: скоротіть його або оберіть більшу наклейку"
# The code itself is never named: a badge's code is a credential.
QR_OVERFLOW_SENTENCE = "Код не вміщується на цю наклейку: оберіть більшу наклейку"
# The card asked for its article on one line and one line does not fit at the
# floor: the repair is on the card, and the sentence names where.
ONE_LINE_TITLE_TEMPLATE = (
    "Артикул «{title}» не вміщується в один рядок: у картці виробу в «Артикул на наклейці» "
    "оберіть «Автоматично» або перенесення на другий рядок - або оберіть більшу наклейку"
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
    a code drawn left of the text, or None. `lines` are free lines under the
    rows, each with its cut (True: bold). `title_under` puts the title under
    the code across the block instead of beside it (the unit label's article,
    the badge's name); `title_bold` False sets it in the regular cut.
    """

    title: str
    rows: tuple[tuple[str, str], ...] = ()
    setting: TitleSetting = AUTO_TITLE
    qr: str | None = None
    lines: tuple[tuple[str, bool], ...] = ()
    title_under: bool = False
    title_bold: bool = True


@dataclass(frozen=True)
class DrawnLine:
    """One string as drawn: its left x and its baseline, in dots from the top-left."""

    text: str
    x: int
    baseline: int
    role: str  # one of the roles above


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

    `block` is (left, top, right, bottom): left and right by the ink (text and
    code), top at the cap top of the first line or the code's top edge, bottom
    at the last baseline or the code's bottom edge — the box the sticker is
    centred by. `value_x` is None when there are no rows.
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

    def title_lines(self) -> int:
        """How many lines the article took: 0, 1 or 2."""
        return sum(1 for line in self.layout.lines if line.role in TITLE_LINE_ROLES)


@lru_cache(maxsize=2 * len(SIZE_LADDER))
def face(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """The vendored cut at `size` px: Bold for the title, Regular for the rows.

    The basic layout engine, not raqm: Cyrillic needs no shaping, and raqm is a
    system library the image may or may not carry — the same file must give
    the same advances wherever it runs.
    """
    path = BOLD_FONT_FILE if bold else FONT_FILE
    return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.BASIC)


def line_face(size: int, role: str) -> ImageFont.FreeTypeFont:
    """The cut a line of `role` is drawn in."""
    return face(size, bold=role in BOLD_ROLES)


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
    """Every way the title may break in two: at a space, never inside the article.

    The article — the title up to its first space — is one unbreakable token
    (the owner's rule since «Ж-1g»; «НЛ-1b» correction round): only what
    follows it may go to the second line, and only at a space. A hyphen is
    part of the article, so «PRO-6S3P-21700-» / «EVE50E-01» can never happen;
    when the article alone does not fit a line at the floor, the sticker is
    refused and the card prints by the printer's font (N3).
    """
    splits: list[tuple[str, str]] = []
    for index, char in enumerate(title):
        if char != " ":
            continue
        first, second = title[:index].rstrip(), title[index + 1 :].strip()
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


@lru_cache(maxsize=1024)
def _plan_text(
    title_lines: tuple[str, ...],
    rows: tuple[tuple[str, str], ...],
    size: int,
    free: tuple[tuple[str, bool], ...] = (),
    title_role: str = "title",
) -> _Plan | None:
    """The text block at `size`: the title, the rows, the free lines; None when it is empty."""
    font = face(size)
    cap_h = _cap_height(font)
    gap = round(size * GAP_SHARE)
    pitch = cap_h + gap
    captions = [f"{caption}:" for caption, _ in rows]
    value_x = None
    if rows:
        # The gutter is ink to ink: from the right edge of the widest caption's
        # ink to the left edge of the leftmost value's ink is exactly 0,5 of the
        # size, on every card and every roll. Measured off the advance it came
        # out 3 to 6 dots wider, by the colon's and the digits' side bearings.
        caption_right = max(_ink(font, caption)[2] for caption in captions)
        value_lefts = [_ink(font, value)[0] for _, value in rows if _ink(font, value)[2] > 0]
        value_x = caption_right + round(size * GUTTER_SHARE) - min(value_lefts, default=0)
    lines: list[DrawnLine] = []
    baseline = cap_h
    for index, text in enumerate(title_lines):
        if index:
            baseline += pitch
        lines.append(DrawnLine(text, 0, baseline, title_role))

    def step() -> int:
        # The first line after the title is 1,4 gaps under it; every other, one gap.
        after_title = bool(title_lines) and len(lines) == len(title_lines)
        return cap_h + (round(gap * TITLE_GAP) if after_title else gap)

    for caption, (_, value) in zip(captions, rows, strict=True):
        if lines:
            baseline += step()
        lines.append(DrawnLine(caption, 0, baseline, "caption"))
        lines.append(DrawnLine(value, value_x or 0, baseline, "value"))
    for text, bold in free:
        if lines:
            baseline += step()
        lines.append(DrawnLine(text, 0, baseline, "strong" if bold else "line"))
    boxes = []
    for line in lines:
        left, top, right, bottom = _ink(line_face(size, line.role), line.text)
        if right > left:  # a blank string has no ink and takes no room
            boxes.append(
                (line.x + left, line.baseline + top, line.x + right, line.baseline + bottom)
            )
    if not boxes:
        return None
    ink = (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )
    return _Plan(size, tuple(lines), ink, baseline, value_x, cap_h, gap)


def _qr_quiet(module: int) -> int:
    return max(QR_QUIET_MODULES * module, MARGIN)


def _qr_modules(matrix: list[list[bool]], height: int) -> tuple[int, ...]:
    """Every whole-dot module whose code and quiet zone stand in the roll's height, largest first."""
    return tuple(
        module
        for module in range(QR_MAX_MUL, QR_MIN_MUL - 1, -1)
        if len(matrix) * module + 2 * _qr_quiet(module) <= height
    )


@dataclass(frozen=True)
class _Found:
    """A layout that fits, already placed on the sticker."""

    size: int
    module: int  # 0 without a code
    lines: tuple[DrawnLine, ...]
    block: tuple[int, int, int, int]
    value_x: int | None
    cap_height: int
    gap: int
    qr: QrBox | None

    @property
    def rank(self) -> tuple[int, int]:
        # The code first: text never buys room from it.
        return self.module, self.size


def _inside(box: tuple[int, int, int, int], width: int, height: int, edge: int) -> bool:
    left, top, right, bottom = box
    return left >= edge and top >= edge and width - right >= edge and height - bottom >= edge


def _shift(plan: _Plan, dx: int, dy: int) -> tuple[DrawnLine, ...]:
    return tuple(
        DrawnLine(line.text, line.x + dx, line.baseline + dy, line.role) for line in plan.lines
    )


def _shift_box(box: tuple[int, int, int, int], dx: int, dy: int) -> tuple[int, int, int, int]:
    return box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy


def _compose_text(plan: _Plan, width: int, height: int) -> _Found | None:
    """A text-only block centred on the sticker, or None if its ink comes within the margin."""
    left, top, right, bottom = plan.ink
    x0 = round((width - (right - left)) / 2) - left
    y0 = round((height - plan.text_height) / 2)
    if not _inside((x0 + left, y0 + top, x0 + right, y0 + bottom), width, height, MARGIN):
        return None
    return _Found(
        size=plan.size,
        module=0,
        lines=_shift(plan, x0, y0),
        block=(x0 + left, y0, x0 + right, y0 + plan.text_height),
        value_x=None if plan.value_x is None else x0 + plan.value_x,
        cap_height=plan.cap_height,
        gap=plan.gap,
        qr=None,
    )


def _compose_qr(
    beside: _Plan | None,
    under: _Plan | None,
    side: int,
    module: int,
    width: int,
    height: int,
    size: int,
) -> _Found | None:
    """The code with text beside it and/or under it, the whole block centred.

    In the block's frame the code stands at (0, 0). The text beside it starts
    one quiet zone right of it, its cap-to-baseline box centred on the code.
    The text under it starts one quiet zone below the code and one gap below
    the text beside it, flush with the code's left edge when there is text
    beside, centred on the code when there is none (the badge). Then the ink
    box of everything is centred across, and the box from the topmost of the
    code's top and the first cap top to the lowest of the code's bottom and the
    last baseline is centred down.
    """
    quiet = _qr_quiet(module)
    parts: list[tuple[_Plan, int, int]] = []
    ink = [(0, 0, side, side)]
    v_top, v_bottom = 0, side
    beside_bottom = None
    if beside is not None:
        bx = side + quiet - beside.ink[0]
        by = round((side - beside.text_height) / 2)
        parts.append((beside, bx, by))
        ink.append(_shift_box(beside.ink, bx, by))
        v_top, v_bottom = min(v_top, by), max(v_bottom, by + beside.text_height)
        beside_bottom = by + beside.ink[3]
    if under is not None:
        floor_y = side + quiet
        if beside_bottom is not None:
            floor_y = max(floor_y, beside_bottom + under.gap)
        uy = floor_y - under.ink[1]
        if beside is not None:
            ux = -under.ink[0]
        else:
            ux = round((side - (under.ink[2] - under.ink[0])) / 2) - under.ink[0]
        parts.append((under, ux, uy))
        ink.append(_shift_box(under.ink, ux, uy))
        v_bottom = max(v_bottom, uy + under.text_height)
    left = min(box[0] for box in ink)
    right = max(box[2] for box in ink)
    ox = round((width - (right - left)) / 2) - left
    oy = round((height - (v_bottom - v_top)) / 2) - v_top
    qr_box = QrBox(ox, oy, side, module)
    if not _inside((ox, oy, ox + side, oy + side), width, height, quiet):
        return None
    lines: list[DrawnLine] = []
    for plan, dx, dy in parts:
        if not _inside(_shift_box(plan.ink, ox + dx, oy + dy), width, height, MARGIN):
            return None
        lines.extend(_shift(plan, ox + dx, oy + dy))
    value_x = None
    if beside is not None and beside.value_x is not None:
        value_x = ox + parts[0][1] + beside.value_x
    first = parts[0][0] if parts else None
    return _Found(
        size=size,
        module=module,
        lines=tuple(lines),
        block=(ox + left, oy + v_top, ox + right, oy + v_bottom),
        value_x=value_x,
        cap_height=first.cap_height if first else 0,
        gap=first.gap if first else 0,
        qr=qr_box,
    )


@dataclass(frozen=True)
class _Text:
    """The text of a sticker after the article's lines are chosen."""

    rows: tuple[tuple[str, str], ...]
    free: tuple[tuple[str, bool], ...]
    role: str
    under: bool


def _compose(
    title_lines: tuple[str, ...],
    text: _Text,
    size: int,
    width: int,
    height: int,
    matrix: list[list[bool]] | None,
    module: int,
) -> _Found | None:
    if matrix is None:
        plan = _plan_text(title_lines, text.rows, size, text.free, text.role)
        return None if plan is None else _compose_text(plan, width, height)
    if text.under:
        beside = _plan_text((), text.rows, size, text.free, text.role)
        under = _plan_text(title_lines, (), size, (), text.role) if title_lines else None
    else:
        beside = _plan_text(title_lines, text.rows, size, text.free, text.role)
        under = None
    return _compose_qr(beside, under, len(matrix) * module, module, width, height, size)


def _search(
    title_lines: tuple[str, ...],
    text: _Text,
    width: int,
    height: int,
    matrix: list[list[bool]] | None,
    modules: tuple[int, ...],
    floor: int = SIZE_LADDER[-1],
) -> _Found | None:
    """The first layout that fits: the largest code, then the largest size."""
    for module in modules:
        for size in SIZE_LADDER:
            if size < floor:
                break
            found = _compose(title_lines, text, size, width, height, matrix, module)
            if found is not None:
                return found
    return None


def _too_wide_line(title_lines: tuple[str, ...], text: _Text, width: int) -> str:
    """The line the refusal names: the widest at the floor size, or the last when height runs out."""
    plan = _plan_text(title_lines, text.rows, SIZE_LADDER[-1], text.free, text.role)
    if plan is None:
        return ""
    room = width - 2 * MARGIN
    widest, widest_w = "", -1
    by_baseline: dict[int, list[DrawnLine]] = {}
    for line in plan.lines:
        by_baseline.setdefault(line.baseline, []).append(line)
    for group in by_baseline.values():
        last = group[-1]
        _, _, right, _ = _ink(line_face(plan.size, last.role), last.text)
        need = (
            last.x
            + right
            - min(line.x + _ink(line_face(plan.size, line.role), line.text)[0] for line in group)
        )
        if need > widest_w:
            widest, widest_w = " ".join(line.text for line in group), need
    if widest_w > room:
        return widest
    rows_text = [" ".join(line.text for line in group) for group in by_baseline.values()]
    return rows_text[-1] if rows_text else ""


def _render(
    found: _Found, matrix: list[list[bool]] | None, width: int, height: int
) -> DrawnSticker:
    image = Image.new("1", (width, height), 1)
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"
    for line in found.lines:
        font = line_face(found.size, line.role)
        draw.text((line.x, line.baseline), line.text, font=font, fill=0, anchor="ls")
    if matrix is not None and found.qr is not None:
        module = found.qr.module
        for row_index, row in enumerate(matrix):
            for col_index, dark in enumerate(row):
                if dark:
                    x = found.qr.x + col_index * module
                    y = found.qr.y + row_index * module
                    draw.rectangle((x, y, x + module - 1, y + module - 1), fill=0)
    layout = DrawnLayout(
        size=found.size,
        width=width,
        height=height,
        lines=found.lines,
        block=found.block,
        value_x=found.value_x,
        cap_height=found.cap_height,
        gap=found.gap,
        qr=found.qr,
    )
    return DrawnSticker(image, layout)


def draw_once(content: StickerContent, width: int, height: int) -> DrawnSticker:
    """Draw `content` on a `width` × `height` dot sticker, or raise `LabelOverflowError`.

    Not cached: for the stickers that are never the same twice (a unit serial)
    and for the one whose data must not outlive the job (a badge's code is a
    credential). `draw_sticker` is the cached door for everything else.

    The article, in the «Ж-1g» order the card's setting is stored in:

    1. The card breaks it after N words → those two lines.
    2. The card asks for «Дрібніший шрифт» → one line, down to the 18 px floor.
       There is only one width here, so «smaller» means the size ladder; when
       that one line is what does not fit, the refusal names the card's
       setting (`one_line_title_sentence`) — an explicit choice on the card is
       never silently overridden by a split.
    3. Automatic → one line, unless that would put the sticker below
       `MIN_ONE_LINE_TITLE`; then every break at a space after the article is
       tried (`title_splits`: the article itself never breaks) and the larger
       size wins (one line on a tie).

    With a code, the code's module ranks above the type size everywhere: a
    break that keeps a larger code wins over one line with a smaller one.
    """
    title = " ".join(content.title.split())
    text = _Text(
        rows=tuple((c.strip(), v.strip()) for c, v in content.rows),
        free=tuple((" ".join(line.split()), bold) for line, bold in content.lines),
        role="title" if content.title_bold else "article",
        under=content.title_under,
    )
    matrix: list[list[bool]] | None = None
    modules: tuple[int, ...] = (0,)
    if content.qr is not None:
        matrix = qr_matrix(content.qr)
        modules = _qr_modules(matrix, height)
        if not modules:
            raise LabelOverflowError(QR_OVERFLOW_SENTENCE)
    forced = setting_lines(title, content.setting) if title else None
    if not title:
        candidates: list[tuple[str, ...]] = [()]
        one_line_floor = SIZE_LADDER[-1]
    elif forced is not None:
        candidates = [forced[1]]
        one_line_floor = SIZE_LADDER[-1]
    else:
        candidates = [(title,)]
        one_line_floor = MIN_ONE_LINE_TITLE
    best = _search(candidates[0], text, width, height, matrix, modules)
    if title and forced is None and (best is None or best.size < one_line_floor):
        for first, second in title_splits(title):
            split = _search((first, second), text, width, height, matrix, modules)
            if split is not None and (best is None or split.rank > best.rank):
                best = split
    if best is None:
        culprit = _too_wide_line(candidates[0], text, width)
        if forced is not None and candidates[0] == (title,) and culprit == title:
            raise TitleSettingError(one_line_title_sentence(title))
        raise LabelOverflowError(overflow_sentence(culprit))
    return _render(best, matrix, width, height)


@lru_cache(maxsize=128)
def draw_sticker(content: StickerContent, width: int, height: int) -> DrawnSticker:
    """`draw_once`, cached: the same card on the same roll is drawn once, however often printed."""
    return draw_once(content, width, height)


def roll_dots(printer: PrinterRecord) -> tuple[int, int]:
    """The sticker's size in dots, from the printer card's roll."""
    return printer.width_mm * DOTS_PER_MM, printer.height_mm * DOTS_PER_MM


# ---------------------------------------------------------------------------
# What each kind says («НЛ-1b»): exactly the fields its text builder prints.


def spec_content(name: str, rows: list[LabelRow], setting: TitleSetting) -> StickerContent:
    """The spec sticker's content: the article and the card's «підпис: значення» rows."""
    return StickerContent(name, tuple((row.label, row.value) for row in rows), setting)


def small_content(
    name: str,
    weight: str | None,
    date_str: str,
    unit: str | None = None,
    setting: TitleSetting = AUTO_TITLE,
) -> StickerContent:
    """The small battery sticker: the name, «Вага» when the card has one, the date.

    The twin of `printer_service.battery_small_items`: an empty weight drops
    the row, a missing unit reads «кг».
    """
    weight_value = ezpl_field(weight or "")
    unit_value = ezpl_field(unit or "") or "кг"
    rows: list[tuple[str, str]] = []
    if weight_value:
        rows.append(("Вага", f"{weight_value} {unit_value}"))
    rows.append(("Дата виробництва", ezpl_field(date_str)))
    return StickerContent(ezpl_field(name), tuple(rows), setting)


def box_content(
    name: str, units: int, date_str: str, setting: TitleSetting = AUTO_TITLE
) -> StickerContent:
    """The box label: the name, «Кількість», the date (`printer_service.box_items`)."""
    rows = (("Кількість", str(units)), ("Дата виробництва", ezpl_field(date_str)))
    return StickerContent(ezpl_field(name), rows, setting)


def people_content(final_text: str, counter: int) -> StickerContent:
    """A person's sticker: the code line in bold and the counter under it."""
    return StickerContent(ezpl_field(final_text), lines=((str(counter), False),))


def unit_content(
    serial: str,
    article: str,
    date_text: str,
    printer: PrinterRecord,
    setting: TitleSetting = AUTO_TITLE,
) -> StickerContent:
    """The unit label, in the tier the roll decides (`unit_qr_tier`), as the text builder has it.

    tight — the code alone; compact — the code and «№ 2808» beside it; full —
    the code, «№ 2808» in bold and the date beside it, the article under it
    across the block in the regular cut.
    """
    tier = unit_qr_tier(serial, date_text, printer)
    if tier == UNIT_TIER_TIGHT:
        return StickerContent("", qr=serial)
    serial_line = (unit_serial_line(serial), True)
    if tier == UNIT_TIER_COMPACT:
        return StickerContent("", qr=serial, lines=(serial_line,))
    free: tuple[tuple[str, bool], ...] = (serial_line,)
    date_line = ezpl_field(date_text)
    if date_line:
        free += ((date_line, False),)
    return StickerContent(
        ezpl_field(article),
        setting=setting,
        qr=serial,
        lines=free,
        title_under=True,
        title_bold=False,
    )


def badge_content(code: str, full_name: str, printer: PrinterRecord) -> StickerContent:
    """A badge: the code and the name under it — the same short name the text builder prints."""
    if not code.isascii() or not code.isdigit():
        raise ValueError("a badge code is digits only")
    label_w = printer.width_mm * DOTS_PER_MM
    name = badge_name(full_name, (label_w - 2 * MARGIN) // CELL_W)
    return StickerContent(name, qr=code, title_under=True, title_bold=False)


def draw_spec(
    name: str, rows: list[LabelRow], printer: PrinterRecord, setting: TitleSetting = AUTO_TITLE
) -> DrawnSticker:
    """The spec sticker drawn for this printer's roll."""
    return draw_sticker(spec_content(name, rows, setting), *roll_dots(printer))


def picture_job(
    image: Image.Image,
    printer: PrinterRecord,
    copies: int = 1,
    trailer: bool = True,
    extra: str = "",
) -> bytes:
    """A complete job: the card's setup, one `Q` picture, `^P{copies}`, the kind's trailer.

    Identical copies are one picture and a count, not the picture `copies`
    times: ≈ 18,5 KB a sticker on a 58 × 40 roll is nothing over USB, but
    there is no reason to send it twice. The trailer (`EZPL_TRAILER`, one
    near-blank label the older kinds have always ended with) is set back to one
    copy first, so a run of ten feeds one blank, not ten. `extra` is the
    setup's own (`^I8` for the small battery sticker, as its text job sends).
    """
    if copies < 1:
        raise ValueError("copies must be at least 1")
    job = bytearray(ezpl_setup(printer, copies=copies, extra=extra).encode("ascii"))
    job.extend(b"^L\r\n")
    job.extend(_graphic_command(image, 0, 0, printer))
    job.extend(b"E\r\n")
    if trailer:
        if copies > 1:
            job.extend(b"^P1\r\n")
        job.extend(EZPL_TRAILER)
    return bytes(job)


def pictures_job(
    images: Sequence[Image.Image], printer: PrinterRecord, trailer: bool = True, extra: str = ""
) -> bytes:
    """Several different stickers as one job: one `^L … E` picture block each, then the trailer.

    For the person's stickers, which differ in their counter: the text job
    sends one block per label the same way (`ezpl_items`).
    """
    job = bytearray(ezpl_setup(printer, extra=extra).encode("ascii"))
    for image in images:
        job.extend(b"^L\r\n")
        job.extend(_graphic_command(image, 0, 0, printer))
        job.extend(b"E\r\n")
    if trailer:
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
