"""The big labels: spelled as printer commands, and drawn again for the screen.

They were drawn once and sent as a bitmap. On 21.08.2026 the plant printed the
first real run of box labels and every one of them came out blank — the roll
fed, the panel said «Готово», and nothing was on the paper. The small battery
sticker and the worker sticker, printed the same afternoon on the other two
machines, were fine.

That narrows it to one thing. Blank is not a polarity mistake: with the bits
the wrong way round a `GW` bitmap prints a solid black rectangle with white
letters in it, not a clean label. Blank means the machine never rendered the
bitmap at all and `^P` ejected the labels anyway.

So the big labels are now built the way the two working machines have been fed
for years: `ezpl_setup` from the printer card, `^P1`, one `^L…E` block per
label, internal font `D` in cp1251, and the trailing near-empty label that both
old generators end with. Nothing here is a new command.

**The font cell is measured off those two labels, not looked up.**
`generate_ezpl_command` right-aligns its counter with `230 - len*20` on a
240-dot label, and `generate_battery_ezpl_command` starts a twenty-five
character line — «Дата виробництва: 08.2026» —
at x=40 on a 520-dot label and steps its rows by 40 dots with the last glyphs
ending near 130. Sixteen dots wide by
twenty-four tall satisfies both; twenty-four wide would run that date off the
edge of a label that has printed correctly for years. Size is then the integer
multiplier the `A` command already takes, so no second font is guessed at: a
wrong cell prints the right words at the wrong size, while a wrong font letter
prints nothing at all, and this module has made that mistake once already.

`render_label` still exists and still draws the same layout — it is what the
browser preview shows, and it draws in a **monospaced** face at the cell the
printer will use, so the preview is the same grid of characters that reaches
the head. `ezpl_graphic` also still exists, and has exactly one caller left:
the diagnostic test print, which sends a text label and a bitmap label back to
back so that one press of «Тестовий друк» settles whether these machines
understand `GW` at all.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from core.printer_registry import PrinterRecord, ezpl_setup

# 203 dpi is 7.992 dots/mm, and every coordinate in the existing labels is built
# on the rounded 8. Keeping the same constant keeps old and new labels agreeing
# about where the middle of a roll is.
DOTS_PER_MM = 8

# The unprintable border every thermal head leaves, plus a little. In millimetres
# because that is how a roll is measured and how the printer card stores it.
MARGIN_MM = 2

# The internal font both working generators use, and the size of one of its
# characters at multiplier 1 — see the module docstring for how those two
# numbers were measured rather than chosen.
EZPL_FONT = "D"
CELL_W = 16
CELL_H = 24

# The `A` command's multipliers are integers. Four is as large as anything can
# usefully get on a 58 mm roll and keeps the search over a handful of steps.
MAX_MULTIPLIER = 4

# Every internal font anything in this codebase places, and one character of it
# at multiplier 1.
#
# `D` is measured off two labels that have printed for years — see above. `G` is
# NOT. There is no Godex manual in this repository, and the only evidence it
# leaves is the centring the worker sticker ships with: `generate_ezpl_command`
# puts six characters at x=7 and five at x=26 on a 240-dot label, and both
# readings come to 37.6 dots per character. Consistent, and still a
# reconstruction rather than a fact, so it is written down as one.
#
# What a wrong number here costs is bounded, and that is why it is acceptable at
# all: this table is used only to DRAW a preview. The bytes that reach the head
# carry a font letter and a multiplier, and the printer lays them out itself. A
# wrong cell shows the code a little larger or smaller on screen than it comes
# off the roll; it cannot change what is printed. One sticker held next to the
# screen settles it, and until somebody does that this is the honest number.
EZPL_CELLS: dict[str, tuple[int, int]] = {
    "D": (CELL_W, CELL_H),
    "G": (38, 57),
}

# Leading, as a share of the cell: the tightest the rows are ever set, and what
# the size search below measures a layout against.
LINE_PITCH = 1.25

# And the loosest. The size is decided by the WIDTH of the longest row -- 25
# characters of «Дата виробництва: 08.2026» is 400 of the 432 dots a 58 mm roll
# leaves, and the next multiplier up is 800 -- so a big label came out as three
# tight lines floating in the middle of a roll two thirds empty. Vertical is the
# only room left to use, and «нужно чуток по высоте растянуть» (owner,
# 21.08.2026) is where it goes. Past double the cell the rows stop reading as
# one block, which is where this stops them.
MAX_LINE_PITCH = 2.0

# The air under the title, as a share of the row step below it. 0.4 is the 12
# dots of 30 the fixed layout used before the rows could stretch.
TITLE_GAP = 0.4

# DejaVu Sans Mono for the preview: the printer's internal font is a fixed-width
# bitmap face, so a proportional preview would promise line breaks and an
# alignment the head cannot reproduce.
_FONT_FILE = "DejaVuSansMono.ttf"
_BOLD_FONT_FILE = "DejaVuSansMono-Bold.ttf"

# Debian puts fonts-dejavu-core in the first; the second is where Alpine and a
# few RPM distributions keep it, in case this ever runs outside our own image.
_FONT_DIRS = (
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/TTF"),
)

# Everything on a label is typed by somebody. cp1251 covers Ukrainian and the
# typographic punctuation a phone keyboard produces, but not «₴», not an emoji
# and not a Latin-extended letter — and an encoder that raises inside the print
# worker takes down a run of a hundred box labels over one character in a
# battery's name.
_SUBSTITUTES = {" ": " ", "‑": "-", "−": "-", "₴": "грн"}


class LabelOverflowError(ValueError):
    """The text cannot be made to fit, even at the smallest readable size.

    Carries a Ukrainian message: it reaches the person at the print form, who
    can shorten a value, and there is nothing a developer would do about it.
    """


@dataclass(frozen=True)
class LabelRow:
    """One «підпис: значення» line of a big label."""

    label: str
    value: str


def rows_from_pairs(pairs: list[tuple[str, str]]) -> list[LabelRow]:
    """Drop the lines nobody filled in.

    An empty value is the owner's «автоматически»: a field with something in it
    prints, an empty one makes the row disappear. There is no second setting to
    keep in step with this one, which is the whole point of the rule.
    """
    return [
        LabelRow(label.strip(), value.strip())
        for label, value in pairs
        if label.strip() and value.strip()
    ]


def to_cp1251(text: str) -> bytes:
    """The label's code page, with nothing left that can raise.

    `^XSET,CODEPAGE,16` in the setup block is cp1251, so this is the encoding
    the head reads. Substitutions first for the few characters that have an
    obvious plain equivalent, then `replace` for whatever is left — a question
    mark on one label is a smaller failure than a run that dies in the worker.
    """
    cleaned = "".join(_SUBSTITUTES.get(char, char) for char in text)
    return cleaned.encode("cp1251", errors="replace")


def ezpl_field(text: str) -> str:
    """Strip what would end an EZPL command early.

    A carriage return in the middle of an `AD` command is a free hand over the
    printer. The schema CHECK and the router pattern both reject one already;
    this is the line of defence that sits where the bytes are actually built.
    """
    return text.replace("\r", " ").replace("\n", " ").strip()


@dataclass(frozen=True)
class LabelPlan:
    """Where every string lands, at the size that won the search.

    Coordinates are dots from the top-left of the label, which is what the `A`
    command takes and what the preview draws into.
    """

    title: str
    lines: tuple[str, ...]
    title_mult: int
    body_mult: int
    title_x: int
    title_y: int
    body_x: int
    body_y: int
    line_pitch: int


def _body_lines(rows: list[LabelRow]) -> tuple[str, ...]:
    """«підпис:» padded to one width, then the value.

    Column alignment is free in a fixed-width font: pad the captions and every
    value starts in the same column, with one command per row instead of two.
    """
    if not rows:
        return ()
    captions = [f"{ezpl_field(row.label)}:" for row in rows]
    width = max(len(caption) for caption in captions)
    return tuple(
        f"{caption:<{width}} {ezpl_field(row.value)}"
        for caption, row in zip(captions, rows, strict=True)
    )


def _leading(
    title_height: int, count: int, body_mult: int, avail_height: int
) -> tuple[int, int] | None:
    """The row step and the air under the title, opened up to use the roll.

    Searched from the loosest setting down, so the first that fits wins. The
    size search around this one has already settled how big the characters are;
    all that is left is how far apart to set rows that are already as large as
    the width of the label allows. `None` means even the tightest setting is
    taller than the roll, which is the caller's cue to try a smaller title.
    """
    tight = round(CELL_H * body_mult * LINE_PITCH)
    for pitch in range(round(CELL_H * body_mult * MAX_LINE_PITCH), tight - 1, -1):
        gap = round(pitch * TITLE_GAP) if count else 0
        if title_height + gap + count * pitch <= avail_height:
            return pitch, gap
    return None


def plan_label(title: str, rows: list[LabelRow], printer: PrinterRecord) -> LabelPlan:
    """The largest size whose layout still fits the roll in that machine.

    Body rows share one multiplier, which is what the owner asked for:
    «чтобы при добавлении пункта весь текст уменьшался до одного размера».
    The title is allowed one step above them, which is what makes the model
    name the thing read from across the room.
    """
    width = printer.width_mm * DOTS_PER_MM
    height = printer.height_mm * DOTS_PER_MM
    margin = MARGIN_MM * DOTS_PER_MM
    avail_width = width - 2 * margin
    avail_height = height - 2 * margin
    if avail_width <= 0 or avail_height <= 0:
        raise LabelOverflowError(
            "Наклейка занадто мала для друку. Перевірте розміри в картці принтера."
        )

    heading = ezpl_field(title)
    lines = _body_lines(rows)
    longest = max((len(line) for line in lines), default=0)

    for body_mult in range(MAX_MULTIPLIER, 0, -1):
        if longest * CELL_W * body_mult > avail_width:
            continue

        for title_mult in range(min(MAX_MULTIPLIER, body_mult + 1), body_mult - 1, -1):
            title_width = len(heading) * CELL_W * title_mult
            if title_width > avail_width:
                continue
            title_height = round(CELL_H * title_mult * LINE_PITCH)

            leading = _leading(title_height, len(lines), body_mult, avail_height)
            if leading is None:
                continue
            pitch, gap = leading

            # Two heights, and they are not the same. `total` is what the layout
            # reserves, keeping a whole row step under the last line: the preview
            # draws in a face matched to the cell's WIDTH, which comes out taller
            # than the cell, and that step is the slack its descenders live in.
            # `ink` is where the black actually ends. Centring on the reservation
            # would sit the block half a step above the middle of the roll, so it
            # centres on the ink and is then held back to what the reservation
            # leaves -- which on a full label is nothing.
            total = title_height + gap + len(lines) * pitch
            ink = total - pitch + CELL_H * body_mult if lines else total

            block = max(title_width, longest * CELL_W * body_mult)
            left = margin + (avail_width - block) // 2
            top = min(margin + (avail_height - ink) // 2, margin + avail_height - total)
            return LabelPlan(
                title=heading,
                lines=lines,
                title_mult=title_mult,
                body_mult=body_mult,
                # Flush with the rows, not centred over them. The longest row is
                # usually wider than the model name, so centring started the name
                # a few millimetres to the right of every caption under it, which
                # reads as a slip rather than as a heading. The owner, 21.08.2026:
                # «почему у меня артикул по центру центруется, а не по левой стороне, как характеристики».
                title_x=left,
                title_y=top,
                body_x=left,
                body_y=top + title_height + gap,
                line_pitch=pitch,
            )

    raise LabelOverflowError(
        "Текст не вміщається на наклейку. Скоротіть значення або приберіть рядок."
    )


@dataclass(frozen=True)
class TextItem:
    """One string, where an `A` command puts it. Dots from the top-left.

    Every label this system prints is a list of these, whether the positions
    were searched by `plan_label` or written down years ago as literals. Making
    that list the thing the code passes around is what lets one description
    become both the bytes sent to the head and the picture on the screen — a
    preview built by separate code is a drawing of a label rather than the
    label, and nothing notices when the two drift apart.
    """

    font: str
    x: int
    y: int
    mult: int
    text: str
    # A hint for the preview and nothing else: the head has one weight per
    # internal font, so this cannot reach the printer. It is here because the
    # thing meant to be read across a room should look like it on screen too.
    bold: bool = False


def _text_command(item: TextItem) -> bytes:
    return (
        f"A{item.font},{item.x},{item.y},{item.mult},{item.mult},0,0,".encode("ascii")
        + to_cp1251(item.text)
        + b"\r\n"
    )


def ezpl_items(
    labels: Sequence[Sequence[TextItem]], printer: PrinterRecord, extra: str = ""
) -> bytes:
    """A complete print job: one `^L…E` block per label in `labels`.

    The envelope is copied whole from the two generators that have printed on
    these machines for years: the card's setup block with `^P1`, one `^L…E` per
    label rather than a count the printer is asked to repeat, and the trailing
    near-empty label they both end with. Byte for byte the same shape — the one
    run that deviated from it printed nothing.

    A list per label rather than one block and a copy count, because the worker
    sticker's labels are not identical: each one carries its own number.
    """
    job = bytearray(ezpl_setup(printer, extra=extra).encode("ascii"))
    for items in labels:
        job.extend(b"^L\r\n")
        for item in items:
            job.extend(_text_command(item))
        job.extend(b"E\r\n")
    job.extend(b"^L\r\nAD,1,1,1,1,0,0, \r\nE\r\n")
    return bytes(job)


def plan_items(plan: LabelPlan) -> list[TextItem]:
    """A searched layout, as the same placed strings a fixed one is made of."""
    items = [TextItem(EZPL_FONT, plan.title_x, plan.title_y, plan.title_mult, plan.title, True)]
    y = plan.body_y
    for line in plan.lines:
        items.append(TextItem(EZPL_FONT, plan.body_x, y, plan.body_mult, line))
        y += plan.line_pitch
    return items


def ezpl_text_label(
    title: str, rows: list[LabelRow], printer: PrinterRecord, copies: int = 1
) -> bytes:
    """A complete print job for one big label, repeated `copies` times."""
    if copies < 1:
        raise ValueError("copies must be at least 1")

    items = plan_items(plan_label(title, rows, printer))
    return ezpl_items([items] * copies, printer)


@lru_cache(maxsize=64)
def _mono_font(bold: bool, size: int) -> ImageFont.FreeTypeFont:
    name = _BOLD_FONT_FILE if bold else _FONT_FILE
    for directory in _FONT_DIRS:
        candidate = directory / name
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size)
    raise RuntimeError(
        f"{name} not found — the image needs fonts-dejavu-core (see Backend/Dockerfile). "
        "A missing font does not print blank, it prints boxes."
    )


_PROBE = ImageDraw.Draw(Image.new("1", (1, 1)))


@lru_cache(maxsize=64)
def _font_for_cell(bold: bool, cell_width: int) -> ImageFont.FreeTypeFont:
    """The point size whose advance is one printer character cell.

    Searched rather than derived: the advance-to-em ratio is a property of the
    font file, and a constant here would go stale the day the image ships a
    different DejaVu.
    """
    low, high = 4, cell_width * 4
    best = _mono_font(bold, low)
    while low <= high:
        middle = (low + high) // 2
        font = _mono_font(bold, middle)
        if round(_PROBE.textlength("0", font=font)) <= cell_width:
            best, low = font, middle + 1
        else:
            high = middle - 1
    return best


def render_items(items: Sequence[TextItem], printer: PrinterRecord) -> Image.Image:
    """Placed strings, as pixels, for the browser preview.

    Black on white, at the exact dot size of the roll in that machine, drawn in
    a fixed-width face at the cell the printer will use — so what the owner
    approves on screen is the character grid the head will burn, not a nicer
    drawing of it.

    A font the table does not know falls back to `D`'s cell rather than raising.
    A preview drawn at the wrong size is a small wrong; a print form that shows
    an error because somebody added a font letter is a screen that stopped
    working.
    """
    image = Image.new("1", (printer.width_mm * DOTS_PER_MM, printer.height_mm * DOTS_PER_MM), 1)
    draw = ImageDraw.Draw(image)
    for item in items:
        cell_width = EZPL_CELLS.get(item.font, (CELL_W, CELL_H))[0]
        draw.text(
            (item.x, item.y),
            item.text,
            font=_font_for_cell(item.bold, cell_width * item.mult),
            fill=0,
        )
    return image


def render_label(title: str, rows: list[LabelRow], printer: PrinterRecord) -> Image.Image:
    """The searched layout, as pixels."""
    plan = plan_label(title, rows, printer)
    image = render_items(plan_items(plan), printer)
    # Carried on the image itself: the size that won the search is the one thing
    # about a rendered label that cannot be read back off the pixels, and «the
    # text got smaller when a line was added» is what a test has to check.
    image.info["title_mult"] = plan.title_mult
    image.info["body_mult"] = plan.body_mult
    return image


def label_png(image: Image.Image, scale: int = 3) -> bytes:
    """The same bitmap, as a PNG the browser can show.

    Scaled with NEAREST on purpose: the operator should see the actual dots,
    including the ones that will look ragged on the roll, rather than a smoothed
    picture that promises more than the head can burn.
    """
    preview = image.convert("L")
    if scale > 1:
        preview = preview.resize(
            (preview.width * scale, preview.height * scale), Image.Resampling.NEAREST
        )
    buffer = io.BytesIO()
    preview.save(buffer, format="PNG")
    return buffer.getvalue()


def mono_rows(image: Image.Image, set_bit_is_black: bool) -> tuple[bytes, int]:
    """Pack the bitmap the way `GW` wants it, and say how wide a row is in bytes.

    Pillow packs mode «1» eight pixels to a byte, most significant bit first,
    with a **set bit meaning white**. Which way round the printer wants it is
    what `printers.graphic_invert` decides.
    """
    packed = image.convert("1")
    raw = packed.tobytes()
    if set_bit_is_black:
        raw = bytes(byte ^ 0xFF for byte in raw)
    return raw, (packed.width + 7) // 8


def ezpl_graphic(image: Image.Image, printer: PrinterRecord) -> bytes:
    """One bitmap label — the diagnostic half of «Тестовий друк», and nothing else.

    Real runs go through `ezpl_text_label`, because a run built this way printed
    blank on the shop floor. This is kept, in the proven envelope and at one
    copy, so that a single test print says whether the machine renders `GW` at
    all: if it does, the drawn label can come back; if it does not, this
    function and `printers.graphic_invert` go together.
    """
    raw, bytes_per_row = mono_rows(image, set_bit_is_black=not printer.graphic_invert)
    job = bytearray(ezpl_setup(printer).encode("ascii"))
    job.extend(b"^L\r\n")
    job.extend(f"GW0,0,{bytes_per_row},{image.height},".encode("ascii"))
    job.extend(raw)
    job.extend(b"\r\nE\r\n")
    job.extend(b"^L\r\nAD,1,1,1,1,0,0, \r\nE\r\n")
    return bytes(job)
