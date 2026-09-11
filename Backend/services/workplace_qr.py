"""The sheet of table QRs a foreman prints, laminates and cuts («З-2», 11.09.2026).

Each table in the shop carries one code: `<base_url>/w/<code>`, read by a
worker's phone camera to bind that worker to that table. The code only names a
table — authorization is the worker's own cookie plus the factory LAN — so the
sheet is not a secret and can be reprinted at will.

One A4 page at 300 dpi, a grid of equal cells, each holding the symbol with its
quiet zone, the table's Ukrainian name under it and the code under that (the
code is what a foreman reads out when a phone will not scan). Thin grey lines
between cells are the cut lines. The grid is the largest of three that holds
every table on one sheet, with a 10 mm page margin:

- up to 12 tables: 3 x 4 cells of 63 x 69 mm, the symbol up to 47 mm;
- up to 20 tables: 4 x 5 cells of 47 x 55 mm, the symbol up to 36 mm;
- up to 35 tables: 5 x 7 cells of 37 x 39 mm, the symbol up to 24 mm.

(The symbol's size includes its quiet zone and is rounded down to whole
pixels per module, so a longer URL — a higher QR version — comes out a little
smaller in the same cell.)

A 24 mm symbol is still read by a phone at arm's length; past 35 tables the
sheet refuses rather than printing codes too small to trust. Each cell leaves
4 mm of paper round what it carries, so a laminated card cut on the grey line
keeps a border and a pouch's seal does not reach the symbol.

No text on a card is smaller than 2 mm (`TEXT_MIN_PX`). A table's name runs
to 80 characters, which no cell holds on one line at that size, so a long
name wraps to two lines and past that is cut with an ellipsis; the code under
it, 16 characters at most, always fits one line. Nothing is ever drawn past
the cell's padding, so a long name cannot reach the neighbouring card.
"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

from services.label_render import mono_font, qr_image, qr_matrix

DPI = 300
A4_MM = (210, 297)
PAGE_MARGIN_MM = 10
CELL_PADDING_MM = 4

# Grids tried in order, the first that holds every table wins: bigger cells
# scan from further away and are easier to cut, so a small shop gets them.
GRIDS = ((3, 4), (4, 5), (5, 7))

# The share of a cell's height under the symbol that the two text lines get.
TEXT_BAND = 0.23

# The quiet zone a camera needs round the symbol, in modules — the full four
# the QR standard asks for, because a laminated card is read at an angle and
# under shop lighting, not flat under a scanner.
QUIET_MODULES = 4

CUT_LINE_GREY = 170

# The smallest text a card carries: 24 px is 2 mm at 300 dpi, what a foreman
# still reads off a laminated card lying on a table. A name that would need
# smaller type wraps to a second line instead (`fit_text`).
TEXT_MIN_PX = 24
ELLIPSIS = "…"

_PROBE = ImageDraw.Draw(Image.new("L", (1, 1)))


def _px(mm: float) -> int:
    return round(mm * DPI / 25.4)


def page_size() -> tuple[int, int]:
    """A4 in pixels at 300 dpi: 2480 x 3508."""
    return _px(A4_MM[0]), _px(A4_MM[1])


def grid_for(count: int) -> tuple[int, int]:
    """(columns, rows) of the grid that holds `count` tables on one sheet."""
    for columns, rows in GRIDS:
        if count <= columns * rows:
            return columns, rows
    largest = GRIDS[-1][0] * GRIDS[-1][1]
    raise ValueError(f"{count} tables do not fit one A4 sheet; at most {largest}")


def sheet_cells(count: int) -> list[tuple[int, int, int, int]]:
    """The pixel box (left, top, right, bottom) of every cell, row by row."""
    columns, rows = grid_for(count)
    width, height = page_size()
    margin = _px(PAGE_MARGIN_MM)
    cell_w = (width - 2 * margin) // columns
    cell_h = (height - 2 * margin) // rows
    boxes = []
    for index in range(count):
        row, column = divmod(index, columns)
        left = margin + column * cell_w
        top = margin + row * cell_h
        boxes.append((left, top, left + cell_w, top + cell_h))
    return boxes


def _width(text: str, font: ImageFont.FreeTypeFont) -> float:
    return _PROBE.textlength(text, font=font)


def line_height(font: ImageFont.FreeTypeFont) -> int:
    """The pixels one line of `font` takes, ascender to descender."""
    ascent, descent = font.getmetrics()
    return ascent + descent


def _break_at_space(text: str, font: ImageFont.FreeTypeFont, room: int) -> tuple[str, str] | None:
    """`text` split once at a space, the first part as long as fits `room`."""
    words = text.split()
    for cut in range(len(words) - 1, 0, -1):
        first = " ".join(words[:cut])
        if _width(first, font) <= room:
            return first, " ".join(words[cut:])
    return None


def _clipped(text: str, font: ImageFont.FreeTypeFont, room: int) -> str:
    """`text` as it is if it fits `room`, else cut short with an ellipsis."""
    if _width(text, font) <= room:
        return text
    while text and _width(text + ELLIPSIS, font) > room:
        text = text[:-1]
    return text.rstrip() + ELLIPSIS


def fit_text(
    text: str, bold: bool, size: int, room: int
) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    """The font and the lines `text` is drawn in, `room` pixels wide.

    Never smaller than `TEXT_MIN_PX` and never more than two lines:

    - one line, at the largest size from `size` down that fits;
    - if one line would need less than the floor, two lines broken at a space,
      as large as fits while the pair is no taller than the one line it
      replaces — so wrapping costs the symbol nothing wherever it can;
    - at the floor the pair may be taller (the caller grows the text band);
    - a name that does not fit two lines even at the floor is broken where the
      first line ends and its second line cut with an ellipsis. The code
      under it is what identifies the table, so the name may lose its tail
      but never its legibility.
    """
    top = max(size, TEXT_MIN_PX)
    sizes = [*range(top, TEXT_MIN_PX, -2), TEXT_MIN_PX]
    for candidate in sizes:
        font = mono_font(bold, candidate)
        if _width(text, font) <= room:
            return font, [text]

    slot = line_height(mono_font(bold, top))
    for candidate in sizes:
        font = mono_font(bold, candidate)
        parts = _break_at_space(text, font, room)
        if parts is None or _width(parts[1], font) > room:
            continue
        if 2 * line_height(font) <= slot or candidate == TEXT_MIN_PX:
            return font, list(parts)

    font = mono_font(bold, TEXT_MIN_PX)
    parts = _break_at_space(text, font, room)
    if parts is None:
        # One word wider than the cell: break it where the line ends.
        end = len(text)
        while end > 1 and _width(text[:end], font) > room:
            end -= 1
        parts = (text[:end], text[end:].lstrip())
    return font, [parts[0], _clipped(parts[1], font, room)]


def _centred(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, centre_x: int, top: int
) -> None:
    width = draw.textlength(text, font=font)
    draw.text((centre_x - width / 2, top), text, font=font, fill=0)


def render_qr_sheet(workplaces: list[tuple[str, str]], base_url: str) -> bytes:
    """The PNG of one A4 sheet: a QR of `base_url/w/<code>` per (code, label) pair.

    Tables are laid out in the order given, row by row — the caller's
    `display_order` is the order they are cut and handed out in. An empty list
    is an empty sheet; more than 35 raises `ValueError`.
    """
    width, height = page_size()
    page = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(page)
    padding = _px(CELL_PADDING_MM)
    root = base_url.rstrip("/")

    for (code, label), (left, top, right, bottom) in zip(
        workplaces, sheet_cells(len(workplaces)), strict=True
    ):
        # Cut lines on all four sides: neighbouring cells share an edge, and
        # drawing it twice costs nothing while a missing outer edge costs a
        # crooked card.
        draw.rectangle((left, top, right, bottom), outline=CUT_LINE_GREY, width=2)

        inner_w = right - left - 2 * padding
        inner_h = bottom - top - 2 * padding
        # The text is fitted before the symbol is sized: a name that needs two
        # lines at the floor grows the band under the symbol, and the symbol
        # takes what is left. Every other name leaves the band as it was.
        base_band = round(inner_h * TEXT_BAND)
        air = round(base_band * 0.08)
        label_font, label_lines = fit_text(label, True, round(base_band * 0.45), inner_w)
        code_font, code_lines = fit_text(code, False, round(base_band * 0.3), inner_w)
        label_step = line_height(label_font)
        code_step = line_height(code_font)
        code_offset = max(round(base_band * 0.6), air + len(label_lines) * label_step)
        band = max(base_band, code_offset + len(code_lines) * code_step + air // 2)
        room = min(inner_w, inner_h - band)

        url = f"{root}/w/{code}"
        modules = len(qr_matrix(url, QUIET_MODULES))
        module = max(room // modules, 1)
        symbol = qr_image(url, module, QUIET_MODULES)
        centre_x = (left + right) // 2
        symbol_top = top + padding + (inner_h - band - symbol.height) // 2
        page.paste(symbol.convert("L"), (centre_x - symbol.width // 2, symbol_top))

        text_top = top + padding + inner_h - band
        for index, line in enumerate(label_lines):
            _centred(draw, line, label_font, centre_x, text_top + air + index * label_step)
        for index, line in enumerate(code_lines):
            _centred(draw, line, code_font, centre_x, text_top + code_offset + index * code_step)

    buffer = io.BytesIO()
    page.save(buffer, format="PNG", dpi=(DPI, DPI), optimize=True)
    return buffer.getvalue()
