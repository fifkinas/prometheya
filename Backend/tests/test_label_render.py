"""The big labels, spelled as commands and drawn for the screen.

Everything here is a pure function of a printer card and some text, so none of
it needs a database.

The file used to say the opposite: that these labels are drawn rather than
spelled, and that whether a Godex renders a bitmap could not be established
without the machine. On 21.08.2026 the plant ran the first real batch of box
labels and every one came out blank while the two `AD`-driven machines printed
correctly the same afternoon. So the assertions below hold the shape that has
worked for years — `^P1`, one `^L…E` per label, the trailing near-empty label
both old generators end with — and the bitmap is asserted only where it still
lives, in the diagnostic test print. That bitmap was sent as EPL2's `GW`; since
«Ж-1g» it is the GoDEX EZPL manual's `Q`.
"""

import re

import pytest
from PIL import Image

from core.printer_registry import PrinterRecord
from services.label_render import (
    CELL_H,
    CELL_W,
    DOTS_PER_MM,
    FIXED_LABEL_REPAIR,
    LINE_PITCH,
    MARGIN_MM,
    MAX_LINE_PITCH,
    LabelOverflowError,
    LabelRow,
    TextItem,
    assert_items_fit,
    ezpl_graphic,
    ezpl_text_label,
    label_png,
    plan_label,
    render_label,
    rows_from_pairs,
    to_cp1251,
)

SPEC = PrinterRecord("spec", "Великі наклейки", "254607F6", "MOCK", 58, 40, 3, 12, 4)
# The two other rolls the plant owns, for the fixed-coordinate guard below: the
# 65 mm one the small sticker and the box label were laid out for, and the 30 mm
# badge roll that the same bytes silently overran.
BATTERIES = PrinterRecord("batteries", "Батареї", "254607F5", "MOCK", 65, 20, 3, 12, 4)
PEOPLE = PrinterRecord("people", "Працівники", "254607F4", "MOCK", 30, 20, 2, 12, 4)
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

ONE = [LabelRow("Кількість", "9")]

# The box label as the plant actually prints it. Its longest row is four
# characters wider than the model name above it, which is what made the title's
# old centring visible.
BOX = [LabelRow("Кількість", "9"), LabelRow("Дата виробництва", "08.2026")]
MODEL = "PRO-3S6P-21700-50S-01"

# The trailing label both `generate_ezpl_command` and
# `generate_battery_ezpl_command` end with. Copied, not invented.
FLUSH = b"^L\r\nAD,1,1,1,1,0,0, \r\nE\r\n"


def ink_box(image: Image.Image) -> tuple[int, int, int, int] | None:
    """Where the black actually is. Mode «1» stores white as 1, so invert first."""
    return image.point(lambda value: 255 - value * 255).getbbox()


# ---------------------------------------------------------------------------
# What goes down the wire
# ---------------------------------------------------------------------------


def test_the_job_has_the_shape_the_working_machines_have_always_taken():
    job = ezpl_text_label("PRO-6S3P", FIVE, SPEC)

    # `^P1` with the block repeated per label, never `^P{n}` with one block:
    # the run that asked the printer to repeat a label for itself is the run
    # that printed nothing.
    assert b"^P1\r\n" in job
    assert job.endswith(FLUSH)
    assert job.count(b"^L\r\n") == 2  # the label, and the flush behind it


@pytest.mark.parametrize("copies", [1, 2, 12])
def test_every_copy_is_its_own_block(copies):
    job = ezpl_text_label("PRO-6S3P", ONE, SPEC, copies=copies)

    # One `^L…E` per label plus the flush. Eleven boxes of nine and one of one
    # is the owner's example of a hundred units at nine to a box.
    assert job.count(b"^L\r\n") == copies + 1
    assert job.count(b"^P") == 1


def test_the_setup_block_still_comes_from_the_printer_card():
    job = ezpl_text_label("PRO-6S3P", FIVE, SPEC)

    assert b"^W58\r\n" in job
    assert b"^Q40,3,0\r\n" in job
    assert b"^H12\r\n" in job and b"^S4\r\n" in job


def test_the_words_go_out_in_the_code_page_the_setup_block_selects():
    job = ezpl_text_label("PRO-6S3P", [LabelRow("Ємність", "15 Ah")], SPEC)

    # `^XSET,CODEPAGE,16` is cp1251, so «Ємність» has to be there as cp1251
    # bytes and not as UTF-8 — which is what the two working generators send.
    assert b"^XSET,CODEPAGE,16\r\n" in job
    assert "Ємність".encode("cp1251") in job
    assert "Ємність".encode() not in job


def test_a_character_the_code_page_lacks_does_not_take_the_run_down():
    # A battery name is a card field somebody types. cp1251 covers Ukrainian
    # and most of the punctuation a phone keyboard produces, but not the
    # non-breaking hyphen it offers instead of a plain one — and an encoder
    # that raises here kills a hundred box labels inside the print worker.
    assert to_cp1251("Тягова\u201148") == "Тягова-48".encode("cp1251")

    # Whatever has no plain equivalent becomes a question mark, which is a
    # smaller failure than a run that dies.
    assert to_cp1251("Тягова\U0001f50b") == "Тягова?".encode("cp1251")
    assert to_cp1251("Тягова\U0001f50b-48") in ezpl_text_label("Тягова\U0001f50b-48", ONE, SPEC)


def test_a_newline_in_a_card_field_cannot_start_a_command():
    job = ezpl_text_label("PRO\r\n^Q40,9,0", [LabelRow("Ємність", "15\nAh")], SPEC)

    # EZPL is a line protocol: a newline inside a value would end the `AD`
    # command and start whatever came after it. The card's own CHECK forbids
    # one; this is the guard where the bytes are actually built.
    assert b"PRO\r\n" not in job
    assert to_cp1251("PRO  ^Q40,9,0") in job
    assert b"^L\r\n" + to_cp1251("^Q40,9,0") not in job


def test_asking_for_no_labels_at_all_is_a_mistake_worth_raising():
    with pytest.raises(ValueError):
        ezpl_text_label("PRO-6S3P", FIVE, SPEC, copies=0)


# ---------------------------------------------------------------------------
# The layout, which the wire and the preview share
# ---------------------------------------------------------------------------


def test_adding_lines_shrinks_every_line_to_one_size():
    # «Чтобы при добавлении пункта весь текст уменьшался до одного размера.»
    one = plan_label("PRO-6S3P", ONE, SPEC)
    five = plan_label("PRO-6S3P", FIVE, SPEC)

    assert five.body_mult < one.body_mult
    assert five.title_mult < one.title_mult

    # One size for the body, whatever the longest row costs everybody else:
    # every row command after the title carries the same multiplier.
    job = ezpl_text_label("PRO-6S3P", FIVE, SPEC)
    marks = re.findall(rb"AD,\d+,\d+,(\d+),\d+,0,0,", job)
    assert set(marks[1:-1]) == {str(five.body_mult).encode()}


def test_the_title_is_the_thing_read_from_across_the_room():
    plan = plan_label("PRO-6S3P", FIVE, SPEC)

    assert plan.title_mult > plan.body_mult


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5])
def test_nothing_is_placed_where_the_head_cannot_burn_it(count):
    plan = plan_label("PRO-6S3P", FIVE[:count], SPEC)
    margin = MARGIN_MM * DOTS_PER_MM
    width = SPEC.width_mm * DOTS_PER_MM
    height = SPEC.height_mm * DOTS_PER_MM

    assert plan.title_x >= margin and plan.title_y >= margin
    assert plan.title_x + len(plan.title) * CELL_W * plan.title_mult <= width - margin
    longest = max(len(line) for line in plan.lines)
    assert plan.body_x + longest * CELL_W * plan.body_mult <= width - margin
    last = plan.body_y + (len(plan.lines) - 1) * plan.line_pitch
    assert last + plan.line_pitch <= height - margin


def test_the_ink_on_the_preview_stays_off_the_edge_too():
    box = ink_box(render_label("PRO-6S3P", FIVE, SPEC))
    assert box is not None, "a label with nothing on it is a bug, not an empty page"

    margin = MARGIN_MM * DOTS_PER_MM
    left, top, right, bottom = box
    assert left >= margin and top >= margin
    assert right <= SPEC.width_mm * DOTS_PER_MM - margin
    assert bottom <= SPEC.height_mm * DOTS_PER_MM - margin


def test_the_title_starts_in_the_same_column_as_the_rows():
    plan = plan_label(MODEL, BOX, SPEC)

    assert plan.title_x == plan.body_x

    # And in the bytes, not only in the plan: every command but the flush label
    # at the end of the job carries the same x.
    job = ezpl_text_label(MODEL, BOX, SPEC)
    columns = re.findall(rb"AD,(\d+),\d+,\d+,\d+,0,0,", job)
    assert len(columns) == len(BOX) + 2  # title, two rows, and the flush
    assert len(set(columns[:-1])) == 1


def test_a_label_the_text_does_not_fill_is_spread_down_it():
    # The size is settled by the width of the longest row, so a short label had
    # nowhere to grow and sat as a third of a 40 mm roll with white above and
    # below it. Vertical is the only room there is.
    plan = plan_label(MODEL, BOX, SPEC)
    cell = CELL_H * plan.body_mult

    assert plan.line_pitch > round(cell * LINE_PITCH)
    assert plan.line_pitch <= round(cell * MAX_LINE_PITCH)


def test_the_block_sits_in_the_middle_when_the_roll_has_room_to_spare():
    plan = plan_label(MODEL, BOX, SPEC)
    margin = MARGIN_MM * DOTS_PER_MM
    height = SPEC.height_mm * DOTS_PER_MM

    last = plan.body_y + (len(plan.lines) - 1) * plan.line_pitch
    above = plan.title_y - margin
    below = (height - margin) - (last + CELL_H * plan.body_mult)

    # One dot of slop is integer division, not a layout that leans.
    assert abs(above - below) <= 1


def test_a_full_label_is_held_back_by_its_bottom_rather_than_centred_past_it():
    # Five rows use the whole roll and there is nothing left to centre into. The
    # last row still keeps a whole step under it, because the preview draws in a
    # face matched to the cell's width and taller than the cell.
    plan = plan_label("PRO-6S3P", FIVE, SPEC)
    margin = MARGIN_MM * DOTS_PER_MM
    height = SPEC.height_mm * DOTS_PER_MM

    last = plan.body_y + (len(plan.lines) - 1) * plan.line_pitch
    assert last + plan.line_pitch <= height - margin


def test_the_values_all_start_in_the_same_column():
    # Free in a fixed-width font, and the reason a row is one command rather
    # than two: pad the captions and every value lines up by itself.
    plan = plan_label("PRO-6S3P", FIVE, SPEC)

    separators = [re.match(r"^.*?:\s+", line) for line in plan.lines]
    assert all(separators)
    assert len({match.end() for match in separators if match}) == 1


def test_an_empty_value_takes_its_whole_line_off_the_label():
    # The owner's «автоматически»: a filled field prints, an empty one makes the
    # row disappear, and there is no second setting to keep in step with it.
    with_blank = rows_from_pairs([("Конфігурація", "6S3P"), ("Елементи", ""), ("Ємність", "15 Ah")])
    assert [row.label for row in with_blank] == ["Конфігурація", "Ємність"]

    drawn = ezpl_text_label("PRO-6S3P", with_blank, SPEC)
    without = ezpl_text_label(
        "PRO-6S3P", [LabelRow("Конфігурація", "6S3P"), LabelRow("Ємність", "15 Ah")], SPEC
    )
    assert drawn == without, "a blank line must not reserve space either"


def test_a_value_nobody_could_fit_is_refused_rather_than_printed_illegibly():
    huge = [LabelRow("Ємність", "15 Ah " * 400)]
    with pytest.raises(LabelOverflowError) as excinfo:
        ezpl_text_label("PRO-6S3P", huge, SPEC)

    # The message goes to whoever pressed print, who can shorten the value.
    assert "наклейку" in str(excinfo.value)


# ---------------------------------------------------------------------------
# The preview, and the bitmap that is now only a diagnostic
# ---------------------------------------------------------------------------


def test_a_preview_is_exactly_the_roll_it_will_be_printed_on():
    image = render_label("PRO-6S3P", FIVE, SPEC)

    # 58 x 40 mm at 203 dpi, the roll the owner measured.
    assert image.size == (58 * DOTS_PER_MM, 40 * DOTS_PER_MM)


def test_the_preview_shows_the_same_dots_the_head_will_burn():
    image = render_label("PRO-6S3P", FIVE, SPEC)
    png = label_png(image, scale=3)

    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from io import BytesIO

    shown = Image.open(BytesIO(png))
    assert shown.size == (image.width * 3, image.height * 3)


def test_the_diagnostic_bitmap_goes_out_in_the_proven_envelope():
    job = ezpl_graphic(render_label("PRO-6S3P", FIVE, SPEC), SPEC)

    # Whatever else was wrong with the blank run, the envelope will not be:
    # one label, `^P1`, and the flush both working generators end with.
    assert b"^P1\r\n" in job
    assert job.endswith(FLUSH)
    assert len(re.findall(Q_HEADER, job)) == 1
    assert b"\r\nGW" not in job


# The `Q` command line as `_graphic_command` spells it: after the previous
# command's CRLF, four numbers, and a CR alone before the raw rows.
Q_HEADER = rb"\r\nQ(\d+),(\d+),(\d+),(\d+)\r"


def test_the_picture_is_the_manuals_q_with_a_cr_alone_before_the_rows():
    """«Ж-1g»: `Q{x},{y},{bytes_per_row},{height}` + CR, the rows, then CRLF.

    The GoDEX EZPL manual's form (its example is `Q40,10,2,8` and sixteen
    bytes). No LF before the rows: one there could be read as the first data
    byte, so the first byte of the payload must not be `0x0A` either.
    """
    image = render_label("PRO-6S3P", FIVE, SPEC)
    job = ezpl_graphic(image, SPEC)

    header = re.search(Q_HEADER, job)
    assert header is not None
    x, y, bytes_per_row, rows = (int(group) for group in header.groups())
    assert (x, y) == (0, 0)
    assert job[header.start() + 2 : header.end()] == f"Q0,0,{bytes_per_row},{rows}\r".encode()
    end = header.end() + bytes_per_row * rows
    assert job[end : end + 2] == b"\r\n", "the payload is exactly rows x bytes, then CRLF"
    assert job[header.end()] != 0x0A


def test_the_graphic_command_carries_one_byte_per_eight_dots():
    image = render_label("PRO-6S3P", FIVE, SPEC)
    job = ezpl_graphic(image, SPEC)

    header = re.search(Q_HEADER, job)
    assert header is not None, "the bitmap has to announce its own shape"
    bytes_per_row, rows = int(header.group(3)), int(header.group(4))

    assert bytes_per_row == 58, "58 mm at 8 dots/mm packs to exactly 58 bytes a row"
    assert rows == image.height
    payload = job[header.end() : header.end() + bytes_per_row * rows]

    # The card says a set bit is black, so the wire carries the complement of
    # Pillow's packing. Undo that and the original label must come back.
    returned = Image.frombytes("1", image.size, bytes(byte ^ 0xFF for byte in payload))
    assert returned.tobytes() == image.tobytes()


def test_the_printer_card_decides_which_bit_is_black():
    image = render_label("PRO-6S3P", FIVE, SPEC)
    normal = ezpl_graphic(image, SPEC)
    flipped = ezpl_graphic(image, SPEC_INVERTED)

    assert len(normal) == len(flipped)
    header = re.search(Q_HEADER, normal)
    assert header is not None
    span = slice(header.end(), header.end() + int(header.group(3)) * int(header.group(4)))
    assert normal[span] == bytes(byte ^ 0xFF for byte in flipped[span])


# ---------------------------------------------------------------------------
# The fixed-coordinate labels and the roll they were written for («Р-3»)
# ---------------------------------------------------------------------------
#
# `plan_label` searches for a size and refuses when none fits. The small battery
# sticker and the box label do not search: their coordinates are the plant's own
# GoLabel positions, written for 65 x 20, and nothing in them ever read the
# printer's width. The owner photographed the result on 20.09.2026 — an article
# running off the edge of the paper, with no refusal anywhere. The guard is pure,
# so it is tested here over hand-built items; the two builders that feed it are
# tested where they live.


def fits_the_width(text: str, printer: PrinterRecord, mult: int = 1) -> bool:
    """Whether `text` at x=0 stays on `printer`, by the card's own arithmetic."""
    return len(text) * CELL_W * mult <= printer.width_mm * DOTS_PER_MM


def test_ink_that_stays_on_the_roll_is_not_refused():
    text = "PRO-3S4P-21700-EVE50PL-C01"
    assert fits_the_width(text, BATTERIES)

    items = [TextItem(font="D", x=0, y=0, mult=1, text=text)]
    assert assert_items_fit(items, BATTERIES, FIXED_LABEL_REPAIR) is None


def test_the_same_ink_on_a_narrower_roll_is_refused_before_the_paper():
    """The guard is the printer, not the name: identical bytes, two rolls."""
    text = "PRO-3S4P-21700-EVE50PL-C01"
    assert not fits_the_width(text, PEOPLE)
    items = [TextItem(font="D", x=0, y=0, mult=1, text=text)]

    with pytest.raises(LabelOverflowError) as refusal:
        assert_items_fit(items, PEOPLE, FIXED_LABEL_REPAIR)

    said = str(refusal.value)
    assert text in said, "the person has to see which line"
    assert "30 x 20" in said and "Працівники" in said, "and which machine refused"
    assert "26 символів" in said and "входить 15" in said, "by how much, in characters"
    assert "Скоротіть назву" in said and "Принтери" in said, "both repairs, in one sentence"


def test_an_item_pushed_right_is_measured_from_where_it_starts():
    """x is not decoration: the box label's second line begins mid-roll."""
    text = "12345678901234567890"
    assert fits_the_width(text, BATTERIES)
    at_zero = [TextItem(font="D", x=0, y=0, mult=1, text=text)]
    pushed = [TextItem(font="D", x=300, y=0, mult=1, text=text)]

    assert assert_items_fit(at_zero, BATTERIES, FIXED_LABEL_REPAIR) is None
    with pytest.raises(LabelOverflowError):
        assert_items_fit(pushed, BATTERIES, FIXED_LABEL_REPAIR)


def test_a_doubled_multiplier_doubles_the_width_it_needs():
    text = "PRO-6S3P-21700-EVE50E-01"
    single = [TextItem(font="D", x=0, y=0, mult=1, text=text)]
    doubled = [TextItem(font="D", x=0, y=0, mult=2, text=text)]

    assert assert_items_fit(single, BATTERIES, FIXED_LABEL_REPAIR) is None
    with pytest.raises(LabelOverflowError):
        assert_items_fit(doubled, BATTERIES, FIXED_LABEL_REPAIR)


def test_the_badge_font_is_left_alone():
    """Font G's cell is a reconstruction, so a guard on it would refuse real work.

    `EZPL_CELLS["G"]` was never measured off a printed label the way D's was, and
    the worker badges the plant prints every morning are font G. A guard built on
    a number nobody verified would start refusing them; it skips G, and the pin
    here is what keeps somebody from «fixing» that later.
    """
    wide = [TextItem(font="G", x=0, y=0, mult=1, text="Ж" * 40)]

    assert assert_items_fit(wide, PEOPLE, FIXED_LABEL_REPAIR) is None
