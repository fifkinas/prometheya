"""The estimate on every screen that offers a print («НЛ-3a», «НЛ-3b», plan P-176 D2/D3).

On «Шрифт принтера» the printer sets the name in its own resident face, whose
letters are not one width: the layout fits the name by the cell, and a name of
capitals can run past the edge with nothing refused. The estimate adds up the
measured advances of face D (C and B scaled down) plus five per cent and asks
whether the name may leave the roll. What would go wrong without each rule:

- the long name the plant actually cut («PRO-3S4P-21700-EVE50PL-01») would
  print without a word, and the owner would find it on the battery;
- a short name, or one that measures inside, would carry a warning nobody can
  act on, and the warning would stop being read;
- a printer on «Малюнок (рівні поля)», measured exactly by the server, would
  be warned about an estimate that is not its engine;
- the estimate would refuse a print -- it may not: it warns, the button prints;
- the card's lines and the printers page would disagree with the print.
"""

import uuid

import pytest

from core.printer_registry import BUILTIN_PRINTERS, PrinterRecord
from database.models import BatteryConfig, BatteryLabelLine, LabelKind, Workplace
from services import printer_admin_service, printer_service
from services.label_render import (
    FIT_WARNING,
    LabelRow,
    TextItem,
    estimated_text_dots,
    title_may_overflow,
)

SPEC = BUILTIN_PRINTERS["spec"]  # 58 x 40, «Шрифт принтера»
SMALL = BUILTIN_PRINTERS["batteries"]  # 65 x 20
LONG = "PRO-3S4P-21700-EVE50PL-01"
MIDDLE = "PRO-3S6P-21700-50S-01"
SHORT = "PRO-01"
ROWS = [LabelRow("Напруга", "11,1 В"), LabelRow("Ємність", "15 А·год")]


def replace(printer: PrinterRecord, **over) -> PrinterRecord:
    """The same card with some fields changed (`PrinterRecord` has slots, not a dataclass)."""
    fields = {name: getattr(printer, name) for name in PrinterRecord.__slots__}
    return PrinterRecord(**{**fields, **over})


def picture(printer: PrinterRecord) -> PrinterRecord:
    return replace(printer, print_mode="picture")


# ── The estimate itself ──────────────────────────────────────────────────────


def test_the_estimate_is_the_measured_advances_plus_five_per_cent():
    # P 22 + R 22 + O 22 + "-" 12 + 0 17 + 1 17 = 112; 112 * 1.05 = 117.6 -> 118.
    assert estimated_text_dots("PRO-01", "D", 1) == 118
    assert estimated_text_dots("PRO-01", "D", 2) == 236
    # Cyrillic capitals 20, lowercase 15, a space 9: (20 + 15 + 9 + 20) * 1.05 -> 68.
    assert estimated_text_dots("Ба Б", "D", 1) == 68


def test_the_estimate_grows_with_the_name():
    name = ""
    last = 0
    for char in LONG:
        name += char
        dots = estimated_text_dots(name, "D", 1)
        assert dots >= last, name
        last = dots


def test_c_and_b_are_narrower_than_d():
    for name in (LONG, MIDDLE, SHORT, "АКБ-10S3P-01"):
        d = estimated_text_dots(name, "D", 1)
        assert estimated_text_dots(name, "C", 1) < d
        assert estimated_text_dots(name, "B", 1) < estimated_text_dots(name, "C", 1)


def test_another_face_is_counted_by_its_cell():
    assert estimated_text_dots("AB", "G", 1) == 2 * 38


def test_only_the_name_is_asked_about():
    body = [TextItem("D", 0, 100, 1, "W" * 40)]
    assert not title_may_overflow(body, SPEC)
    assert title_may_overflow([TextItem("D", 0, 10, 1, "W" * 40, True, "title")], SPEC)


# ── The sentence, where a print is offered ───────────────────────────────────


def test_the_long_article_warns_on_the_58x40_roll_with_the_one_sentence():
    warning = printer_service.name_fit_warning("battery_spec", LONG, SPEC, rows=ROWS)
    assert warning == FIT_WARNING.format(w=58, h=40)
    assert warning.startswith("Назва може не влізти на наклейку 58×40")
    assert printer_service.name_fit_warning("unit_qr", LONG, SPEC) == warning


def test_the_middle_article_measures_inside_and_is_not_warned():
    # 367 measured dots, 386 with the margin, against 432 printable: it fits.
    assert estimated_text_dots(MIDDLE, "D", 1) == 386
    assert printer_service.name_fit_warning("battery_spec", MIDDLE, SPEC, rows=ROWS) is None
    assert printer_service.name_fit_warning("unit_qr", MIDDLE, SPEC) is None


def test_a_short_name_is_not_warned_on_any_sticker():
    for kind, printer in (
        ("battery_spec", SPEC),
        ("unit_qr", SPEC),
        ("battery_small", SMALL),
        ("box", SMALL),
    ):
        assert printer_service.name_fit_warning(kind, SHORT, printer, rows=ROWS) is None, kind


def test_a_spec_with_no_lines_sets_the_name_large_and_the_estimate_says_so():
    # No characteristic rows: the name is set at the largest size the cell
    # allows (x4 here), and at that size the real letters run past the edge.
    items = printer_service.name_items("battery_spec", SHORT, SPEC)
    assert [item.mult for item in items if item.role == "title"] == [4]
    assert printer_service.name_fit_warning("battery_spec", SHORT, SPEC) is not None


def test_a_picture_mode_printer_is_never_warned():
    drawn = picture(SPEC)
    assert printer_service.name_fit_warning("battery_spec", LONG, drawn, rows=ROWS) is None
    assert printer_service.name_fit_line("battery_spec", LONG, drawn)[0] in ("one", "two")


def test_the_estimate_never_refuses_a_name_the_builders_take():
    # The long name is laid out (no LabelOverflowError) -- the warning is all it gets.
    assert printer_service.name_items("battery_spec", LONG, SPEC, rows=ROWS)
    assert printer_service.name_fit_warning("battery_spec", LONG, SPEC, rows=ROWS)


def test_an_empty_name_says_nothing():
    assert printer_service.name_fit_warning("battery_spec", "  ", SPEC) is None


# ── The card's lines («НЛ-3b») ───────────────────────────────────────────────


def test_the_card_line_names_the_roll_and_the_lines_or_the_estimate():
    assert printer_service.name_fit_line("battery_spec", MIDDLE, SPEC) == (
        "one",
        "58×40 — в один рядок",
    )
    state, line = printer_service.name_fit_line("battery_spec", LONG, SPEC)
    assert state == "warn"
    assert line.startswith("Приблизно: Назва може не влізти")


def test_a_refusal_of_the_engine_is_its_own_sentence():
    narrow = replace(SPEC, width_mm=20)
    state, line = printer_service.name_fit_line("battery_spec", LONG, narrow)
    assert state == "refused"
    assert line


def test_title_fit_report_carries_the_line_per_sticker():
    report = printer_service.title_fit_report(LONG)
    fits = {label["kind"]: (label["fit_state"], label["fit"]) for label in report["labels"]}
    assert set(fits) == {"battery_spec", "unit_qr", "battery_small", "box"}
    assert fits["battery_spec"][0] == "warn"
    assert fits["battery_small"] == ("one", "65×20 — в один рядок")


# ── The print lists ──────────────────────────────────────────────────────────


async def a_card(db, name: str) -> BatteryConfig:
    card = BatteryConfig(name=name, norm=1)
    db.add(card)
    await db.flush()
    for position, row in enumerate(ROWS):
        db.add(
            BatteryLabelLine(
                battery_id=card.id, position=position, label=row.label, value=row.value
            )
        )
    await db.flush()
    return card


@pytest.mark.db
async def test_the_print_forms_list_carries_a_warning_per_sticker(db):
    long = await a_card(db, LONG)
    short = await a_card(db, f"P-{uuid.uuid4().hex[:3].upper()}")
    rows = {row["id"]: row for row in await printer_service.list_printable_batteries(db)}
    assert rows[long.id]["fit_warnings"]["battery_spec"] == FIT_WARNING.format(w=58, h=40)
    assert rows[short.id]["fit_warnings"] == {
        "battery_spec": None,
        "battery_small": None,
        "box": None,
    }


@pytest.mark.db
async def test_the_station_and_the_phone_lists_carry_the_unit_label_warning(db):
    from services import production_service

    long = await a_card(db, LONG)
    short = await a_card(db, f"P-{uuid.uuid4().hex[:3].upper()}")
    long.is_active = True
    short.is_active = True
    await db.flush()
    rows = {row["id"]: row for row in await production_service.station_batteries(db)}
    assert rows[str(long.id)]["fit_warning"] == FIT_WARNING.format(w=58, h=40)
    assert rows[str(short.id)]["fit_warning"] is None


@pytest.mark.db
async def test_the_printers_page_names_the_cards_that_may_not_fit(db):
    long = await a_card(db, LONG)
    short = await a_card(db, f"P-{uuid.uuid4().hex[:3].upper()}")
    found = await printer_admin_service.name_fit_by_printer(db)
    spec_ids = {entry["id"] for entry in found["spec"]}
    assert long.id in spec_ids and short.id not in spec_ids
    # Both 65 x 20 stickers take the long name in one line.
    assert long.id not in {entry["id"] for entry in found.get("batteries", [])}


@pytest.mark.db
async def test_a_table_printer_is_asked_about_the_unit_label(db):
    from sqlalchemy import select

    from database.models import Printer

    spec_row = (await db.execute(select(Printer).where(Printer.code == "spec"))).scalar_one()
    kinds = (await db.execute(select(LabelKind))).scalars().all()
    assert any(kind.printer_code == "spec" for kind in kinds)
    table = Workplace(
        code=f"f_{uuid.uuid4().hex[:8]}",
        station_kind="assembly",
        label_uk="Збирання оцінки",
        printer_id=spec_row.id,
    )
    db.add(table)
    long = await a_card(db, LONG)
    found = await printer_admin_service.name_fit_by_printer(db)
    assert long.id in {entry["id"] for entry in found["spec"]}
