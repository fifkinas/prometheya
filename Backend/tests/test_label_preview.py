"""The two stickers nobody could look at before pressing print.

Previews existed for the two big labels from the day they were drawn, because
they were drawn: `render_label` produced the picture and `ezpl_text_label`
produced the bytes from one `plan_label`. The worker sticker and the small
battery sticker had no preview for a duller reason than anyone deciding they
did not need one — they were format strings, and a format string is not a
layout anything can read back.

The owner asked for both on 22.08.2026:
«нужно добавить превью и когда печатаешь людям наклейки».
So both generators now describe their label as placed strings, and the same
description feeds the bytes and the picture. What these tests hold is that the two cannot drift: the coordinates in
the PNG are the coordinates in the command stream, the roll is the right roll,
and nothing on this path reaches a printer.
"""

import io

import pytest
from PIL import Image
from pydantic import ValidationError

from api.routers.print import LabelPreviewRequest
from core.printer_registry import printer_for_kind
from database.models import BatteryConfig
from services import printer_service
from services.label_render import label_png, render_items


@pytest.fixture
def quiet_queue():
    """A preview draws. If anything reaches this queue, it printed instead."""
    yield
    while not printer_service.print_queue.empty():
        printer_service.print_queue.get_nowait()


def png_size(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "PNG"
        return image.size


def ink_columns(image: Image.Image) -> list[int]:
    """Which columns of the label have anything burnt on them."""
    black = image.convert("L").point(lambda v: 255 if v < 128 else 0)
    return [x for x in range(image.width) if black.crop((x, 0, x + 1, image.height)).getbbox()]


async def make_battery(db, name="PRO-6S3P", weight=None, weight_unit="кг"):
    battery = BatteryConfig(
        name=name,
        norm=10,
        weight=weight,
        # The unit travels with the number: ck_battery_configs_weight_unit
        # refuses one without the other.
        weight_unit=weight_unit if weight else None,
        is_active=True,
    )
    db.add(battery)
    await db.flush()
    return battery


# ---------------------------------------------------------------------------
# The worker sticker


@pytest.mark.asyncio
async def test_the_worker_sticker_is_drawn_at_the_size_of_its_own_roll(db, quiet_queue):
    png = await printer_service.render_label_preview(
        db, LabelPreviewRequest(kind="people", worker_code="007", role="welder")
    )

    # 30 x 20 mm at 8 dots/mm, scaled 3x by `label_png` so the operator sees the
    # dots rather than a smoothed picture of them.
    assert png_size(png) == (240 * 3, 160 * 3)
    assert printer_service.print_queue.empty(), "a preview prints nothing"


@pytest.mark.asyncio
async def test_a_trainees_number_is_padded_by_the_server_not_by_the_form(db, quiet_queue):
    """«21» on screen is «Ст_021» on the label, and that rule lives in one place.

    The form has its own copy for the sentence above the picture; the picture
    must not be a second one, or the two will disagree the day the padding
    changes.
    """
    by_number = await printer_service.render_label_preview(
        db, LabelPreviewRequest(kind="people", trainee_number=21)
    )
    by_code = await printer_service.render_label_preview(
        db, LabelPreviewRequest(kind="people", worker_code="021", role="trainee")
    )

    assert by_number == by_code


@pytest.mark.asyncio
async def test_the_role_decides_the_prefix_the_preview_shows(db, quiet_queue):
    # «Св_007» and «П_007» are different labels, and choosing the wrong role is
    # the mistake this picture exists to catch.
    welder = await printer_service.render_label_preview(
        db, LabelPreviewRequest(kind="people", worker_code="007", role="welder")
    )
    solderer = await printer_service.render_label_preview(
        db, LabelPreviewRequest(kind="people", worker_code="007", role="solderer")
    )

    assert welder != solderer


@pytest.mark.asyncio
async def test_the_picture_is_the_first_sticker_of_the_run(db, quiet_queue):
    # A run of forty differs only in the counter, so the preview draws the first
    # one — and «Почати з №» typed wrong is what turns forty stickers into scrap.
    first = await printer_service.render_label_preview(
        db, LabelPreviewRequest(kind="people", worker_code="007", start_from=1)
    )
    seventh = await printer_service.render_label_preview(
        db, LabelPreviewRequest(kind="people", worker_code="007", start_from=7)
    )

    assert first != seventh


def test_the_drawn_sticker_and_the_printed_one_are_one_description():
    """The whole point of the refactor, asserted rather than assumed.

    `worker_label_items` is what `generate_ezpl_command` turns into commands and
    what the preview turns into pixels. If the coordinates in one were ever
    edited without the other, this is where it shows.
    """
    final_text, specific_x = printer_service.worker_label_text("007", "welder")
    items = printer_service.worker_label_items(final_text, specific_x, 5)

    text = printer_service.generate_ezpl_command("007", "welder", amount=1, start_from=5)[0].decode(
        "cp1251"
    )

    for item in items:
        assert f"A{item.font},{item.x},{item.y},{item.mult},{item.mult},0,0,{item.text}" in text


# ---------------------------------------------------------------------------
# The small battery sticker


@pytest.mark.asyncio
async def test_the_small_battery_sticker_is_drawn_on_the_long_roll(db, quiet_queue):
    battery = await make_battery(db, weight="1,32")

    png = await printer_service.render_label_preview(
        db, LabelPreviewRequest(kind="battery_small", battery_id=battery.id, date_str="08.2026")
    )

    assert png_size(png) == (520 * 3, 160 * 3)
    assert printer_service.print_queue.empty()


@pytest.mark.asyncio
async def test_an_empty_weight_shows_two_rows_rather_than_a_row_of_dashes(db, quiet_queue):
    """The card decides the layout, and the preview is where that is visible.

    A card with no weight prints the name and the date on two rows at 30 and 85
    instead of three at 20/60/100. Nothing on the print form says so; the
    picture does.
    """
    with_weight = printer_service.battery_small_items("PRO-6S3P", "1,32", "08.2026")
    without = printer_service.battery_small_items("PRO-6S3P", None, "08.2026")

    assert [item.y for item in with_weight] == [20, 60, 100]
    assert [item.y for item in without] == [30, 85]
    assert not any("Вага" in item.text for item in without)


@pytest.mark.asyncio
async def test_the_preview_reads_the_weight_off_the_card(db, quiet_queue):
    """The picture is the card, byte for byte, and not merely close to it.

    Comparing two cards would only prove two pictures differ. Comparing the
    drawn PNG against the one those three values make proves where the weight
    on screen came from — the card, and not a default sitting in the preview.
    """
    battery = await make_battery(db, name="PRO-ВАГА", weight="1,32")

    drawn = await printer_service.render_label_preview(
        db, LabelPreviewRequest(kind="battery_small", battery_id=battery.id, date_str="08.2026")
    )
    expected = label_png(
        render_items(
            printer_service.battery_small_items("PRO-ВАГА", "1,32", "08.2026"),
            printer_for_kind("battery_small"),
        ),
        3,
    )

    assert drawn == expected


def test_a_name_too_long_for_the_roll_is_visibly_cut_off():
    """The oldest silent fault on this label, now visible before it is printed.

    The rows start at x=40 and font `D` is 16 dots wide, so a thirty-character
    name ends at exactly 520 — the edge of the roll. Longer than that and the
    head simply stops; there is no error, no refusal, and nothing to see until
    somebody picks a sticker off the machine. This label has no `plan_label` to
    shrink it and giving it one would change what the plant prints, so the
    honest fix is that the picture shows the clipping.
    """
    printer = printer_for_kind("battery_small")
    edge = printer.width_mm * 8

    fits = render_items(printer_service.battery_small_items("П" * 20, None, "08.2026"), printer)
    over = render_items(printer_service.battery_small_items("П" * 40, None, "08.2026"), printer)

    # On a label whose name fits, the widest line is not the name: it is the
    # fixed «Дата виробництва: 08.2026», 25 characters from x=40, ending at 438
    # with 80 dots of roll to spare. Forty characters of name would need 680 of
    # the 520 there are, so the last ten do not exist — and what the picture
    # shows is ink running into the edge rather than stopping short of it.
    assert max(ink_columns(fits)) < edge - 60
    assert max(ink_columns(over)) >= edge - 2, "it runs into the edge"


@pytest.mark.asyncio
async def test_a_battery_that_is_gone_is_a_404_rather_than_a_blank_picture(db, quiet_queue):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        await printer_service.render_label_preview(
            db, LabelPreviewRequest(kind="battery_small", battery_id=999999)
        )

    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# The box sticker, which rides the same roll


@pytest.mark.asyncio
async def test_the_box_preview_is_the_box_label(db, quiet_queue):
    """Byte for byte, and on the long roll, not the big square one.

    The box label was drawn by `plan_label` until 22.08.2026 and its preview
    came out with a double-height name over one collapsed row — a layout
    nobody asked for. It is fixed coordinates now, the twin of the small
    battery sticker, and this is what stops the screen and the paper parting
    company again.
    """
    battery = await make_battery(db, name="PRO-6S3P")

    drawn = await printer_service.render_label_preview(
        db,
        LabelPreviewRequest(kind="box", battery_id=battery.id, units_per_box=9, date_str="08.2026"),
    )
    expected = label_png(
        render_items(printer_service.box_items("PRO-6S3P", 9, "08.2026"), printer_for_kind("box")),
        3,
    )

    assert drawn == expected
    assert png_size(drawn) == (520 * 3, 160 * 3)
    assert printer_service.print_queue.empty()


# ---------------------------------------------------------------------------
# What the request will not accept


def test_a_worker_preview_with_nobody_in_it_is_refused_by_the_schema():
    # 422 rather than a picture of «_», and rather than a 500 further down.
    with pytest.raises(ValidationError):
        LabelPreviewRequest(kind="people")


def test_a_small_battery_preview_needs_a_battery():
    with pytest.raises(ValidationError):
        LabelPreviewRequest(kind="battery_small")


def test_a_newline_in_a_worker_code_is_refused_where_the_bytes_are_built():
    # EZPL is a line protocol and this is the one preview field that reaches a
    # command builder rather than a battery card.
    with pytest.raises(ValidationError):
        LabelPreviewRequest(kind="people", worker_code="007\r\n^Q100,3,0")


def test_the_big_labels_still_ask_for_what_they_always_asked_for():
    with pytest.raises(ValidationError):
        LabelPreviewRequest(kind="box")
    assert LabelPreviewRequest(kind="box", battery_id=1).battery_id == 1
