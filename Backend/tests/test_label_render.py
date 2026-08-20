"""The big labels, drawn rather than spelled.

Everything here is a pure function of a printer card and some text, so none of
it needs a database. That is the point of drawing them: the picture that goes to
the head is producible, inspectable and comparable, which the old approach --
interpolating strings into a command stream and hoping -- never was.

What is deliberately NOT asserted: that a Godex reads a set bit as black, and
that `^P12` yields twelve labels. Neither can be established without the
machine. The first is a column on the printer card and the tests below only
prove the flag flips the wire; the second is one visible, cheap failure on a
first test print.
"""

import re

import pytest
from PIL import Image

from core.printer_registry import PrinterRecord
from services.label_render import (
    DOTS_PER_MM,
    MARGIN_MM,
    LabelOverflowError,
    LabelRow,
    ezpl_graphic,
    label_png,
    render_label,
    rows_from_pairs,
)

SPEC = PrinterRecord("spec", "Великі наклейки", "254607F6", "MOCK", 58, 40, 3, 12, 4)
SPEC_INVERTED = PrinterRecord(
    "spec", "Великі наклейки", "254607F6", "MOCK", 58, 40, 3, 12, 4, graphic_invert=True
)

# The five items off the plant's own labels, as the card editor will offer them.
FIVE = [
    LabelRow("Конфігурація", "6S3P"),
    LabelRow("Ємність", "15 Ah"),
    LabelRow("Напруга", "22,2 В"),
    LabelRow("Струмовіддача", "45 А"),
    LabelRow("Елементи", "EVE 50E"),
]


def ink_box(image: Image.Image) -> tuple[int, int, int, int] | None:
    """Where the black actually is. Mode «1» stores white as 1, so invert first."""
    return image.point(lambda value: 255 - value * 255).getbbox()


def test_a_label_is_exactly_the_roll_it_will_be_printed_on():
    image = render_label("PRO-6S3P", FIVE, SPEC)

    # 58 x 40 mm at 203 dpi, the roll the owner measured. Not «about right»:
    # a bitmap one dot wider than the head silently loses its last column.
    assert image.size == (58 * DOTS_PER_MM, 40 * DOTS_PER_MM)


def test_adding_a_line_shrinks_every_line_instead_of_running_off_the_roll():
    # «Чтобы при добавлении пункта весь текст уменьшался до одного размера.»
    three = render_label("PRO-6S3P", FIVE[:3], SPEC)
    five = render_label("PRO-6S3P", FIVE, SPEC)

    assert five.info["font_size"] < three.info["font_size"]


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5])
def test_the_ink_never_reaches_the_edge_of_the_roll(count):
    image = render_label("PRO-6S3P", FIVE[:count], SPEC)
    box = ink_box(image)
    assert box is not None, "a label with nothing on it is a bug, not an empty page"

    margin = MARGIN_MM * DOTS_PER_MM
    left, top, right, bottom = box
    assert left >= margin and top >= margin
    assert right <= image.width - margin and bottom <= image.height - margin


def test_an_empty_value_takes_its_whole_line_off_the_label():
    # The owner's «автоматически»: a filled field prints, an empty one makes the
    # row disappear, and there is no second setting to keep in step with it.
    with_blank = rows_from_pairs([("Конфігурація", "6S3P"), ("Елементи", ""), ("Ємність", "15 Ah")])
    assert [row.label for row in with_blank] == ["Конфігурація", "Ємність"]

    drawn = render_label("PRO-6S3P", with_blank, SPEC)
    without = render_label(
        "PRO-6S3P", [LabelRow("Конфігурація", "6S3P"), LabelRow("Ємність", "15 Ah")], SPEC
    )
    assert drawn.tobytes() == without.tobytes(), "a blank line must not reserve space either"


def test_a_value_nobody_could_fit_is_refused_rather_than_printed_illegibly():
    huge = [LabelRow("Ємність", "15 Ah " * 400)]
    with pytest.raises(LabelOverflowError) as excinfo:
        render_label("PRO-6S3P", huge, SPEC)

    # The message goes to whoever pressed print, who can shorten the value.
    assert "наклейку" in str(excinfo.value)


def test_the_setup_block_still_comes_from_the_printer_card():
    job = ezpl_graphic(render_label("PRO-6S3P", FIVE, SPEC), SPEC)

    assert b"^W58\r\n" in job
    assert b"^Q40,3,0\r\n" in job
    assert b"^H12\r\n" in job and b"^S4\r\n" in job


def test_the_graphic_command_carries_one_byte_per_eight_dots():
    image = render_label("PRO-6S3P", FIVE, SPEC)
    job = ezpl_graphic(image, SPEC)

    header = re.search(rb"GW0,0,(\d+),(\d+),", job)
    assert header is not None, "the bitmap has to announce its own shape"
    bytes_per_row, rows = int(header.group(1)), int(header.group(2))

    assert bytes_per_row == 58, "58 mm at 8 dots/mm packs to exactly 58 bytes a row"
    assert rows == image.height
    payload = job[header.end() : header.end() + bytes_per_row * rows]
    assert len(payload) == bytes_per_row * rows
    assert job[header.end() + len(payload) :] == b"\r\nE\r\n"


def test_the_bitmap_that_goes_out_is_the_label_that_was_drawn():
    image = render_label("PRO-6S3P", FIVE, SPEC)
    job = ezpl_graphic(image, SPEC)

    header = re.search(rb"GW0,0,(\d+),(\d+),", job)
    assert header is not None
    payload = job[header.end() : header.end() + int(header.group(1)) * int(header.group(2))]

    # The card says a set bit is black, so the wire carries the complement of
    # Pillow's packing. Undo that and the original label must come back.
    returned = Image.frombytes("1", image.size, bytes(byte ^ 0xFF for byte in payload))
    assert returned.tobytes() == image.tobytes()


def test_the_printer_card_decides_which_bit_is_black():
    image = render_label("PRO-6S3P", FIVE, SPEC)
    normal = ezpl_graphic(image, SPEC)
    flipped = ezpl_graphic(image, SPEC_INVERTED)

    assert len(normal) == len(flipped)
    header = re.search(rb"GW0,0,(\d+),(\d+),", normal)
    assert header is not None
    span = slice(header.end(), header.end() + int(header.group(1)) * int(header.group(2)))
    assert normal[span] == bytes(byte ^ 0xFF for byte in flipped[span])


def test_twelve_box_labels_are_one_bitmap_and_a_count():
    # Eleven boxes of nine and one of one, from the owner's example of 100 at 9
    # to a box. Sending the bitmap twelve times is a quarter of a megabyte down
    # a USB line for a job the printer can repeat itself.
    image = render_label("PRO-6S3P", [LabelRow("Кількість", "9")], SPEC)
    job = ezpl_graphic(image, SPEC, copies=12)

    assert b"^P12\r\n" in job
    assert job.count(b"GW0,0,") == 1


def test_asking_for_no_labels_at_all_is_a_mistake_worth_raising():
    with pytest.raises(ValueError):
        ezpl_graphic(render_label("PRO-6S3P", FIVE, SPEC), SPEC, copies=0)


def test_the_preview_shows_the_same_dots_the_head_will_burn():
    image = render_label("PRO-6S3P", FIVE, SPEC)
    png = label_png(image, scale=3)

    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from io import BytesIO

    shown = Image.open(BytesIO(png))
    assert shown.size == (image.width * 3, image.height * 3)
