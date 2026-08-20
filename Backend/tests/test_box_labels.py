"""An order of batteries becomes a stack of box labels.

The arithmetic is one line and the tests are still worth writing, because the
label is believed: a box marked «Кількість: 9» holding one battery is a shortage
discovered by a customer rather than by the person who packed it.

The owner's own example, twice on 19.08.2026: 100 batteries at 9 to a box is
eleven boxes of nine and one box of one — twelve labels. «Там нуберация не надо»
was the other half of that instruction, so none of them carries a number.
"""

import pytest
from fastapi import HTTPException

from core.boxes import BoxRun, box_runs, total_labels
from database.models import BatteryConfig, BatteryLabelLine
from services import printer_service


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
    def __init__(self, kind, battery_id, include_positions=None, units_per_box=None, date_str=""):
        self.kind = kind
        self.battery_id = battery_id
        self.include_positions = include_positions
        self.units_per_box = units_per_box
        self.date_str = date_str


async def make_battery(db, name="PRO-6S3P", units_per_box=9, lines=()):
    battery = BatteryConfig(name=name, norm=10, units_per_box=units_per_box)
    db.add(battery)
    await db.flush()
    for position, (label, value) in enumerate(lines, start=1):
        db.add(BatteryLabelLine(battery_id=battery.id, position=position, label=label, value=value))
    await db.flush()
    return battery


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
    assert len(jobs) == 2, "identical labels ride one bitmap and a copy count"
    assert b"^P11\r\n" in jobs[0]["ezpl"]
    assert b"^P1\r\n" in jobs[1]["ezpl"]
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
    assert b"^P3\r\n" in jobs[0]["ezpl"]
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
