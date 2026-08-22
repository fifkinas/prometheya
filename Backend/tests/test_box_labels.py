"""An order of batteries becomes a stack of box labels.

The arithmetic is one line and the tests are still worth writing, because the
label is believed: a box marked «У коробці: 9 шт» holding one battery is a
shortage discovered by a customer rather than by the person who packed it.

The owner's own example, twice on 19.08.2026: 100 batteries at 9 to a box is
eleven boxes of nine and one box of one — twelve labels. «Там нуберация не надо»
was the other half of that instruction, so none of them carries a number.
"""

import pytest
from fastapi import HTTPException

from core.boxes import BoxRun, box_runs, total_labels
from core.printer_registry import printer_for_kind
from database.models import BatteryConfig, BatteryLabelLine
from services import printer_service
from services.label_render import LabelOverflowError, LabelRow, plan_label


@pytest.fixture
def drain_queue():
    """Take everything off the print queue and hand it to the test.

    The queue is a module-level object, so a job left on it by one test is a
    job the next one finds. Draining again on the way out keeps that from
    happening even when an assertion fails half way through.
    """

    def _drain():
        jobs = []
        while not printer_service.print_queue.empty():
            jobs.append(printer_service.print_queue.get_nowait())
        return jobs

    yield _drain
    _drain()


class SmallRequest:
    def __init__(self, battery_id, date_str="08.2026", amount=1):
        self.battery_id = battery_id
        self.date_str = date_str
        self.amount = amount


class SpecRequest:
    def __init__(self, battery_id, amount=1, include_positions=None):
        self.battery_id = battery_id
        self.amount = amount
        self.include_positions = include_positions


class BoxRequest:
    def __init__(self, battery_id, units_per_box, total_units=None, boxes=None, date_str=""):
        self.battery_id = battery_id
        self.units_per_box = units_per_box
        self.total_units = total_units
        self.boxes = boxes
        self.date_str = date_str


class PreviewRequest:
    def __init__(
        self,
        kind,
        battery_id=None,
        include_positions=None,
        units_per_box=None,
        date_str="",
        title="",
        lines=None,
    ):
        self.kind = kind
        self.battery_id = battery_id
        self.include_positions = include_positions
        self.units_per_box = units_per_box
        self.date_str = date_str
        self.title = title
        self.lines = lines


async def make_battery(db, name="PRO-6S3P", units_per_box=9, lines=(), weight=None, is_active=True):
    battery = BatteryConfig(
        name=name, norm=10, units_per_box=units_per_box, weight=weight, is_active=is_active
    )
    db.add(battery)
    await db.flush()
    for position, (label, value) in enumerate(lines, start=1):
        db.add(BatteryLabelLine(battery_id=battery.id, position=position, label=label, value=value))
    await db.flush()
    return battery


PNG_MAGIC = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])

FIVE_LINES = (
    ("Конфігурація", "6S3P"),
    ("Ємність", "15 Ah"),
    ("Напруга", "22,2 В"),
    ("Струмовіддача", "45 А"),
    ("Елементи", "EVE 50E"),
)


# --- the arithmetic -------------------------------------------------------


def test_the_owners_own_example_comes_out_as_eleven_and_one():
    runs = box_runs(100, 9)

    assert runs == [BoxRun(units=9, labels=11), BoxRun(units=1, labels=1)]
    assert total_labels(runs) == 12


def test_an_order_that_divides_evenly_has_no_remainder_label():
    runs = box_runs(99, 9)

    assert runs == [BoxRun(units=9, labels=11)]
    assert total_labels(runs) == 11


def test_an_order_smaller_than_a_box_still_gets_a_label_that_tells_the_truth():
    runs = box_runs(5, 9)

    assert runs == [BoxRun(units=5, labels=1)]


def test_one_battery_is_one_box_of_one():
    assert box_runs(1, 9) == [BoxRun(units=1, labels=1)]


@pytest.mark.parametrize("total,per_box", [(0, 9), (-1, 9), (10, 0), (10, -3)])
def test_arithmetic_that_cannot_mean_anything_is_refused(total, per_box):
    with pytest.raises(ValueError):
        box_runs(total, per_box)


# --- the jobs -------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_hundred_batteries_queue_two_runs_not_twelve_bitmaps(db, make_worker, drain_queue):
    director = await make_worker(role="director")
    battery = await make_battery(db)

    result = await printer_service.submit_box_print_job(
        db, BoxRequest(battery.id, units_per_box=9, total_units=100, date_str="08.2026"), director
    )

    assert result["labels"] == 12
    assert result["runs"] == [{"units": 9, "labels": 11}, {"units": 1, "labels": 1}]

    jobs = drain_queue()
    assert len(jobs) == 2, "identical labels ride one run, not one job each"
    # One `^L…E` block per label plus the trailing flush the two working
    # generators end with -- the shape that prints, rather than `^P11` and one
    # block, which is the shape that came off the roll blank on 21.08.2026.
    assert jobs[0]["ezpl"].count(b"^L\r\n") == 11 + 1
    assert jobs[1]["ezpl"].count(b"^L\r\n") == 1 + 1
    assert all(b"^P1\r\n" in job["ezpl"] for job in jobs)
    assert all(job["label_kind"] == "box" for job in jobs)


@pytest.mark.asyncio
async def test_the_plain_mode_prints_the_number_of_boxes_it_was_asked_for(
    db, make_worker, drain_queue
):
    director = await make_worker(role="director")
    battery = await make_battery(db)

    result = await printer_service.submit_box_print_job(
        db, BoxRequest(battery.id, units_per_box=9, boxes=4), director
    )

    assert result["labels"] == 4
    assert result["runs"] == [{"units": 9, "labels": 4}]
    assert len(drain_queue()) == 1


@pytest.mark.asyncio
async def test_an_empty_date_becomes_this_month_rather_than_nothing(db, make_worker, drain_queue):
    # «Авто, но можно изменить»: the month is right almost every time, and
    # retyping it for every run is how a wrong one reaches a pallet.
    director = await make_worker(role="director")
    battery = await make_battery(db)

    result = await printer_service.submit_box_print_job(
        db, BoxRequest(battery.id, units_per_box=9, boxes=1), director
    )
    drain_queue()

    assert result["date_str"] == printer_service.default_production_month()
    assert len(result["date_str"]) == 7, "«08.2026», the month and the year"


@pytest.mark.asyncio
async def test_the_spec_label_prints_every_line_the_card_has_filled_in(
    db, make_worker, drain_queue
):
    director = await make_worker(role="director")
    battery = await make_battery(db, lines=FIVE_LINES)

    name = await printer_service.submit_battery_spec_print_job(
        db, SpecRequest(battery.id, amount=3), director
    )

    assert name == "PRO-6S3P"
    jobs = drain_queue()
    assert len(jobs) == 1
    assert jobs[0]["ezpl"].count(b"^L\r\n") == 3 + 1
    assert jobs[0]["label_kind"] == "battery_spec"


@pytest.mark.asyncio
async def test_leaving_a_line_off_one_run_does_not_clear_it_from_the_card(db):
    battery = await make_battery(db, lines=FIVE_LINES)

    # Position 5 is «Елементи» — printed one batch without it.
    card = await printer_service.load_battery_card(db, battery.id, include_positions=[1, 2, 3, 4])
    assert [row.label for row in card.rows] == [
        "Конфігурація",
        "Ємність",
        "Напруга",
        "Струмовіддача",
    ]

    still_there = await printer_service.load_battery_card(db, battery.id)
    assert len(still_there.rows) == 5, "the run was filtered, not the card"


@pytest.mark.asyncio
async def test_a_card_with_nothing_filled_in_refuses_rather_than_printing_a_blank(
    db, make_worker, drain_queue
):
    director = await make_worker(role="director")
    battery = await make_battery(db, lines=(("Елементи", ""),))

    with pytest.raises(HTTPException) as excinfo:
        await printer_service.submit_battery_spec_print_job(
            db, SpecRequest(battery.id, amount=1), director
        )

    assert excinfo.value.status_code == 422
    assert drain_queue() == [], "nothing reached the printer"


@pytest.mark.asyncio
async def test_printing_for_a_battery_that_is_gone_is_a_404_not_a_500(db, make_worker):
    director = await make_worker(role="director")

    with pytest.raises(HTTPException) as excinfo:
        await printer_service.submit_battery_spec_print_job(
            db, SpecRequest(999_999, amount=1), director
        )

    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_the_preview_is_a_png_and_reaches_no_printer(db, drain_queue):
    battery = await make_battery(db, lines=FIVE_LINES)

    png = await printer_service.render_label_preview(db, PreviewRequest("battery_spec", battery.id))

    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert drain_queue() == []


@pytest.mark.asyncio
async def test_the_box_preview_falls_back_to_the_number_on_the_card(db, drain_queue):
    battery = await make_battery(db, units_per_box=9)

    # Nothing typed in the form yet: the card's own answer is what is shown.
    png = await printer_service.render_label_preview(db, PreviewRequest("box", battery.id))

    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert drain_queue() == []


@pytest.mark.asyncio
async def test_the_card_editor_previews_what_it_is_showing_not_what_was_saved(db, drain_queue):
    # The whole job of that screen is arranging lines nobody has saved yet, so
    # a preview that could only draw the saved version would be useless there.
    battery = await make_battery(db, lines=FIVE_LINES)
    draft = [LabelRow("Ємність", "20 Ah"), LabelRow("Напруга", "48 В")]

    from_draft = await printer_service.render_label_preview(
        db, PreviewRequest("battery_spec", title="PRO-НОВА", lines=draft)
    )
    from_card = await printer_service.render_label_preview(
        db, PreviewRequest("battery_spec", battery_id=battery.id)
    )

    assert from_draft.startswith(PNG_MAGIC)
    assert from_draft != from_card, "the draft was drawn, not the saved card"
    assert drain_queue() == []


@pytest.mark.asyncio
async def test_a_draft_with_no_name_is_refused_rather_than_drawn_headless(db):
    with pytest.raises(HTTPException) as excinfo:
        await printer_service.render_label_preview(
            db, PreviewRequest("battery_spec", title="  ", lines=[LabelRow("Ємність", "20 Ah")])
        )

    assert excinfo.value.status_code == 422


@pytest.mark.asyncio
async def test_a_draft_that_is_only_a_name_is_drawn_rather_than_refused(db, drain_queue):
    # «Тут ничего не рисуется» (owner, 20.08.2026). A card being typed up has
    # a name before it has anything else, and that used to be a 422 — so the
    # one screen whose entire job is showing what will come out of the printer
    # showed nothing during the whole time it was being filled in.
    png = await printer_service.render_label_preview(
        db, PreviewRequest("battery_spec", title="PRO-НОВА", lines=[])
    )

    assert png.startswith(PNG_MAGIC)
    assert drain_queue() == [], "a preview reaches no printer"


@pytest.mark.asyncio
async def test_a_draft_whose_lines_have_no_values_yet_is_drawn_too(db, drain_queue):
    # An empty value means «this line does not print» — the switch from
    # 19.08.2026, unchanged. What changed is that a card in that state is no
    # longer indistinguishable from a broken screen.
    png = await printer_service.render_label_preview(
        db,
        PreviewRequest(
            "battery_spec",
            title="PRO-НОВА",
            lines=[LabelRow("Ємність", ""), LabelRow("Напруга", "")],
        ),
    )

    assert png.startswith(PNG_MAGIC)
    assert drain_queue() == []


# --- the small label, and the list all three forms read --------------------


@pytest.mark.asyncio
async def test_the_small_label_takes_its_name_and_weight_from_the_card(
    db, make_worker, drain_queue
):
    # It used to build «PRO-{тип}-21700-EVE50E-01» from a format string and pick
    # the weight with a two-branch if/elif that knew «6s3p» and «3s9p». Every
    # battery added afterwards printed «Вага: --- кг».
    director = await make_worker(role="director")
    battery = await make_battery(db, name="PRO-12S2P-21700-EVE50E-01", weight="2,40")

    name = await printer_service.submit_battery_print_job(
        db, SmallRequest(battery.id, date_str="08.2026", amount=2), director
    )

    assert name == "PRO-12S2P-21700-EVE50E-01"
    jobs = drain_queue()
    assert len(jobs) == 1
    assert jobs[0]["battery_name"] == "PRO-12S2P-21700-EVE50E-01"
    assert jobs[0]["battery_weight"] == "2,40"
    assert jobs[0]["job_type"] == "batteries", "the legacy key still names its printer"


@pytest.mark.asyncio
async def test_the_small_label_for_a_battery_that_is_gone_is_a_404(db, make_worker, drain_queue):
    director = await make_worker(role="director")

    with pytest.raises(HTTPException) as excinfo:
        await printer_service.submit_battery_print_job(db, SmallRequest(999_999), director)

    assert excinfo.value.status_code == 404
    assert drain_queue() == []


@pytest.mark.asyncio
async def test_the_print_forms_are_offered_every_card_with_what_its_labels_need(db):
    await make_battery(db, name="PRO-6S3P", weight="1,32", units_per_box=9, lines=FIVE_LINES)
    await make_battery(db, name="PRO-3S9P", weight="1,95", units_per_box=6)

    listed = await printer_service.list_printable_batteries(db)
    by_name = {row["name"]: row for row in listed}

    assert set(by_name) == {"PRO-3S9P", "PRO-6S3P"}
    assert [row["name"] for row in listed] == ["PRO-3S9P", "PRO-6S3P"], "sorted for the dropdown"
    assert by_name["PRO-6S3P"]["weight"] == "1,32"
    assert by_name["PRO-6S3P"]["units_per_box"] == 9
    assert by_name["PRO-3S9P"]["label_lines"] == []

    lines = by_name["PRO-6S3P"]["label_lines"]
    assert [line["position"] for line in lines] == [1, 2, 3, 4, 5], "positions, so a run can filter"
    assert lines[4] == {"position": 5, "label": "Елементи", "value": "EVE 50E"}


@pytest.mark.asyncio
async def test_a_retired_card_is_not_offered_for_printing(db):
    await make_battery(db, name="PRO-СТАРА", is_active=False)
    await make_battery(db, name="PRO-6S3P")

    listed = await printer_service.list_printable_batteries(db)

    assert [row["name"] for row in listed] == ["PRO-6S3P"], "a battery nobody makes is a wrong roll"


# ---------------------------------------------------------------------------
# The 65 x 20 roll
#
# «наклейки на коробку переместить на маленькие но длинные» (owner, 22.08.2026).
# The move is a row in `label_kinds`, but what actually decides whether it was a
# good idea is arithmetic: 65 x 20 mm at 203 dpi is 520 x 160 dots, and 2 mm of
# margin all round leaves 488 x 128. Wider than the 58 mm roll it came off
# (488 against 432) and far shorter (128 against 288). These tests hold the two
# ends of that: it still fits, and the name is still the thing you read first.
# ---------------------------------------------------------------------------


def test_the_box_label_fits_the_long_roll_at_all():
    plan = plan_label("PRO-6S3P", printer_service.box_rows(9, "08.2026"), printer_for_kind("box"))

    assert len(plan.lines) == 1, "two rows plus a big title do not fit 20 mm — this is why"
    assert plan.lines[0] == "У коробці: 9 шт, 08.2026"
    # Nothing may be placed where the head cannot burn it.
    printer = printer_for_kind("box")
    assert plan.title_y >= 16 and plan.body_x >= 16
    assert plan.body_y + plan.line_pitch <= printer.height_mm * 8 - 16


def test_the_model_name_is_still_twice_the_size_of_the_row():
    # The reason the two rows became one. On this roll a title at double height
    # plus two rows needs 130 of the 128 dots there are; with one row it fits
    # with a dot to spare, and the name stays readable off a pallet.
    plan = plan_label("PRO-6S3P", printer_service.box_rows(9, "08.2026"), printer_for_kind("box"))

    assert plan.title_mult == 2
    assert plan.body_mult == 1


def test_a_long_name_shrinks_itself_instead_of_refusing_to_print():
    # 24 characters at double width is 768 dots on a 488-dot label. The search
    # steps the title down rather than raising, which is the difference between
    # a smaller label and a foreman who cannot print the run at all.
    plan = plan_label(
        "PRO-6S3P-21700-EVE50E-01", printer_service.box_rows(9, "08.2026"), printer_for_kind("box")
    )

    assert plan.title_mult == 1
    assert plan.body_mult == 1


def test_a_four_digit_box_still_fits():
    # `units_per_box` is capped at 10000 by the router, and the widest row it
    # can make — «У коробці: 1000 шт, 08.2026» — is 27 characters, 432 of the
    # 488 dots there are. The margin is thin enough to be worth a test.
    plan = plan_label(
        "PRO-6S3P", printer_service.box_rows(1000, "08.2026"), printer_for_kind("box")
    )

    assert plan.body_mult == 1


def test_a_name_nobody_could_fit_is_refused_in_ukrainian():
    # 31 characters at 16 dots each is 496 on a 488-dot label. The limit on the
    # old 58 mm roll was 27, so this move made names LONGER, not shorter — but
    # there is still a limit, and hitting it must read as an instruction.
    with pytest.raises(LabelOverflowError) as exc:
        plan_label("П" * 31, printer_service.box_rows(9, "08.2026"), printer_for_kind("box"))

    assert "Скоротіть" in str(exc.value)


@pytest.mark.asyncio
async def test_the_queued_box_label_carries_the_one_row_it_was_given(db, make_worker, drain_queue):
    """What is queued is what `box_rows` said, not a second copy of the wording.

    The preview and the print read the same function; if they ever stop, the
    screen becomes a picture of what somebody thought the label said.
    """
    director = await make_worker(role="director")
    battery = await make_battery(db)

    await printer_service.submit_box_print_job(
        db, BoxRequest(battery.id, units_per_box=9, boxes=1, date_str="08.2026"), director
    )

    text = drain_queue()[0]["ezpl"].decode("cp1251")
    assert "У коробці: 9 шт, 08.2026" in text
    assert "Дата виробництва" not in text, "the caption that no longer fits is gone, not shrunk"
