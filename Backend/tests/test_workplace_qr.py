"""The table-QR sheet: one A4 page, a QR of `<base>/w/<code>` per table («З-2»).

The page has to be A4 at 300 dpi or the printed symbols are not the size the
module docstring promises, and every cell has to hold its own table's URL. A QR
decoder is used when one is importable; the backend image carries none, so the
fallback reads the symbol back module by module and compares it with the
matrix the same library builds for the URL — the same check, done by hand.
"""

import io
from itertools import pairwise

import pytest
from PIL import Image

from services.label_render import qr_matrix
from services.workplace_qr import (
    CELL_PADDING_MM,
    ELLIPSIS,
    PAGE_SIZE,
    TEXT_BAND,
    TEXT_MIN_PX,
    _px,
    _width,
    fit_text,
    grid_for,
    page_count,
    page_size,
    render_qr_sheet,
    sheet_cells,
)

BASE = "https://svarog.net.ua"
TABLES = [
    ("weld_1", "Стіл зварювання 1"),
    ("sold_2", "Паяння 2"),
    ("vtk", "ВТК"),
    ("asm", "Складання акумуляторних батарей"),
]


def _open(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png))


def _decoder():
    try:
        from pyzbar.pyzbar import decode  # type: ignore[import-not-found]
    except Exception:
        return None
    return lambda image: [symbol.data.decode() for symbol in decode(image)]


def _read_symbol(
    page: Image.Image, box: tuple[int, int, int, int], modules: int
) -> list[list[bool]]:
    left, top, right, bottom = box
    padding = _px(CELL_PADDING_MM)
    inner_h = bottom - top - 2 * padding
    text_top = top + padding + inner_h - round(inner_h * TEXT_BAND)
    # Inside the cut lines and above the two text lines: nothing dark is left
    # there but the symbol, and its quiet zone is white.
    zone = page.crop((left + padding, top + padding, right - padding, text_top))
    dark = zone.point(lambda value: 255 if value < 128 else 0)
    bbox = dark.getbbox()
    assert bbox, "no symbol in the cell"
    x0, y0, x1, y1 = bbox
    assert x1 - x0 == y1 - y0, "the symbol is square"
    assert (x1 - x0) % modules == 0, "whole pixels per module"
    module = (x1 - x0) // modules
    return [
        [
            zone.getpixel((x0 + c * module + module // 2, y0 + r * module + module // 2)) < 128
            for c in range(modules)
        ]
        for r in range(modules)
    ]


def test_the_sheet_is_an_a4_png_at_300_dpi():
    image = _open(render_qr_sheet(TABLES, BASE))

    assert image.format == "PNG"
    assert image.size == page_size() == (2480, 3508)
    x_dpi, y_dpi = image.info["dpi"]
    assert x_dpi == pytest.approx(300, abs=0.5)
    assert y_dpi == pytest.approx(300, abs=0.5)


def test_each_cell_carries_the_url_of_its_own_table():
    # A trailing slash on the base must not become «//w/».
    page = _open(render_qr_sheet(TABLES, BASE + "/")).convert("L")
    decode = _decoder()

    for (code, _label), box in zip(TABLES, sheet_cells(len(TABLES)), strict=True):
        url = f"{BASE}/w/{code}"
        if decode is not None:
            assert decode(page.crop(box)) == [url]
            continue
        expected = qr_matrix(url)
        assert _read_symbol(page, box, len(expected)) == expected, code


def test_the_grid_is_the_largest_that_holds_every_table():
    assert grid_for(1) == (3, 4)
    assert grid_for(12) == (3, 4)
    assert grid_for(13) == (4, 5)
    assert grid_for(20) == (4, 5)
    assert grid_for(35) == (5, 7)
    with pytest.raises(ValueError):
        grid_for(36)


def test_a_shop_bigger_than_one_sheet_is_paged_and_never_refused():
    """The renderer still holds 35; a shop past that is cut into sheets («О-3»)."""
    assert PAGE_SIZE == 35
    assert page_count(0) == 1  # an empty shop still has a sheet, an empty one
    assert page_count(1) == 1
    assert page_count(35) == 1
    assert page_count(36) == 2
    assert page_count(56) == 2
    assert page_count(70) == 2
    assert page_count(71) == 3


@pytest.mark.parametrize(("count", "cell_mm"), [(12, (63, 69)), (20, (47, 55)), (35, (37, 39))])
def test_the_cells_are_the_size_the_docstring_promises_and_stay_on_the_page(count, cell_mm):
    width, height = page_size()
    boxes = sheet_cells(count)

    for left, top, right, bottom in boxes:
        assert 0 <= left < right <= width and 0 <= top < bottom <= height
        # Whole millimetres, rounded down: what a ruler on the printed sheet says.
        assert int((right - left) * 25.4 / 300) == cell_mm[0]
        assert int((bottom - top) * 25.4 / 300) == cell_mm[1]
    # Row by row, no two cells overlapping.
    for a, b in pairwise(boxes):
        assert a[2] <= b[0] or a[3] <= b[1]


# A name at the column's 80-character limit, with spaces, and one without any.
LONGEST_NAME = ("Дільниця зварювання акумуляторних батарей номер " * 2)[:80].rstrip()
ONE_WORD_NAME = "Ж" * 80


def _inner_width(count: int) -> int:
    left, _top, right, _bottom = sheet_cells(count)[0]
    return right - left - 2 * _px(CELL_PADDING_MM)


def test_a_long_name_wraps_before_it_shrinks_below_two_millimetres():
    room = _inner_width(35)

    # Too long for one line at the floor in the smallest cell, short enough for two.
    name = "Складання акумуляторних батарей"
    font, lines = fit_text(name, True, 39, room)
    assert font.size >= TEXT_MIN_PX
    assert len(lines) == 2 and " ".join(lines) == name
    assert all(_width(line, font) <= room for line in lines)

    for name in (LONGEST_NAME, ONE_WORD_NAME):
        font, lines = fit_text(name, True, 39, room)
        assert font.size == TEXT_MIN_PX, name
        assert len(lines) == 2 and lines[1].endswith(ELLIPSIS), lines
        assert all(_width(line, font) <= room for line in lines), lines

    # A name that fits one line at full size is left exactly as it was.
    font, lines = fit_text("ВТК", True, 39, room)
    assert (font.size, lines) == (39, ["ВТК"])


@pytest.mark.parametrize("name", [LONGEST_NAME, ONE_WORD_NAME])
def test_a_long_name_never_leaves_its_cell(name):
    # The densest grid, every table carrying the longest name the column allows.
    tables = [(f"t{n:02d}", name) for n in range(35)]
    page = _open(render_qr_sheet(tables, BASE)).convert("L")
    padding = _px(CELL_PADDING_MM)

    for left, top, right, bottom in sheet_cells(len(tables)):
        # The paper between the cut line (2 px, grey) and what the cell
        # carries: anything darker than near-white there is ink that ran over.
        strips = [
            (left + 3, top + 3, left + padding, bottom - 2),
            (right - padding + 1, top + 3, right - 2, bottom - 2),
            (left + 3, top + 3, right - 2, top + padding),
            (left + 3, bottom - padding + 1, right - 2, bottom - 2),
        ]
        for strip in strips:
            assert page.crop(strip).getextrema()[0] >= 200, (left, top, strip)
        # And the name is there: the text band under the symbol carries ink.
        band = page.crop((left + padding, bottom - padding - 60, right - padding, bottom - padding))
        assert band.getextrema()[0] < 128


def test_an_empty_list_is_an_empty_sheet_and_too_many_tables_refuse():
    blank = _open(render_qr_sheet([], BASE)).convert("L")
    assert blank.getextrema() == (255, 255)

    with pytest.raises(ValueError):
        render_qr_sheet([(f"t{n}", f"Стіл {n}") for n in range(36)], BASE)
