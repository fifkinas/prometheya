"""«Ж-1e»: a card's name on the four stickers, at 27, 31 and 45 characters and past two lines.

The owner, 28.10.2026: the article is any text up to 48 characters, and the
label makes it fit rather than refusing it. On these Godex heads the fit is a
second line of the same font D at multiplier 1 (`label_render.title_lines`) —
not a smaller face, because a smaller face means a `GW` bitmap, and `GW` drew
on none of the plant's three machines (`docs/printing.md`, 10.10.2026).

What has to hold, label by label:

- up to one line the bytes are the bytes the plant printed before «Ж-1e»,
  pinned below by hashes taken from the code at c236e59f;
- one character past a line, 31 characters, and the owner's 32-character
  Starlink name go on
  two lines, broken at the last space that fits;
- 45 characters still fit two lines on every roll the four kinds use;
- a title two lines cannot hold is refused in a sentence naming it (spec,
  small, box) or left off (the unit label, whose serial is what matters).
"""

from __future__ import annotations

import hashlib

import pytest

from core.printer_registry import BUILTIN_PRINTERS
from services import printer_service
from services.label_render import (
    UNIT_QR_NATIVE,
    LabelOverflowError,
    TextItem,
    assert_items_fit,
    ezpl_items,
    ezpl_text_label,
    plan_label,
    rows_from_pairs,
    title_lines,
    unit_qr_items,
)
from services.printer_service import FIXED_LABEL_REPAIR, battery_small_items, box_items

SPEC = BUILTIN_PRINTERS["spec"]  # 58 x 40
BATTERIES = BUILTIN_PRINTERS["batteries"]  # 65 x 20

TWENTY_SEVEN = "PRO-99S99P-ABCDEFGH-ABCD-99"
THIRTY_ONE = "PRO-6S3P-21700-EVE50E-01 СТАРЛК"
STARLINK = "PRO-6S3P-21700-EVE50E-01 (стрлк)"
FORTY_FIVE = "PRO-6S3P-21700-EVE50E-01 ДЛЯ ЗАМОВНИКА З ДНІПРА"[:45]
NO_SPACE_55 = "X" * 55

ROWS = rows_from_pairs(
    [
        ("Ємність", "5000 мА·год"),
        ("Напруга", "21,6 В"),
        ("Вага", "1,95 кг"),
        ("Елемент", "EVE50E"),
        ("Збірка", "6S3P"),
    ]
)


def _title_texts(items) -> list[str]:
    return [item.text for item in items if isinstance(item, TextItem) and item.role]


def test_the_lengths_are_what_their_names_say():
    assert (len(TWENTY_SEVEN), len(THIRTY_ONE), len(STARLINK), len(FORTY_FIVE)) == (
        27,
        31,
        32,
        45,
    )


# ---------------------------------------------------------------------------
# The bytes of a one-line title do not move
# ---------------------------------------------------------------------------

# sha256 (first 16 hex) of the job the code at c236e59f — the dev tip «Ж-1e» was
# built on — produced for each case. Computed by loading that revision's
# `label_render.py` beside this one and running both over the same inputs; all
# fifteen agreed before these were written down.
GOLDEN = {
    ("spec", "PRO-6S3P-21700-EVE50E-01", 0): "7fc50980ef542009",
    ("spec", "PRO-6S3P-21700-EVE50E-01", 1): "fe459e888331afc0",
    ("spec", "PRO-6S3P-21700-EVE50E-01", 5): "0fd012c87cac374e",
    ("unit", "PRO-6S3P-21700-EVE50E-01", "spec"): "eba4740b6d0f7c9e",
    ("unit", "PRO-6S3P-21700-EVE50E-01", "batteries"): "35f46511f3d907d7",
    ("spec", TWENTY_SEVEN, 0): "170395e72edc6ef7",
    ("spec", TWENTY_SEVEN, 1): "5d2b8da98cb2789e",
    ("spec", TWENTY_SEVEN, 5): "ef85d53f84877793",
    ("unit", TWENTY_SEVEN, "spec"): "fc810fc64bd596cb",
    ("unit", TWENTY_SEVEN, "batteries"): "35f46511f3d907d7",
    ("spec", "Зразок", 0): "f4bf74f27c8ef7ef",
    ("spec", "Зразок", 1): "639118ec38ba003a",
    ("spec", "Зразок", 5): "b64eba0bc8263b8d",
    ("unit", "Зразок", "spec"): "5f8f38d50dd66f95",
    ("unit", "Зразок", "batteries"): "35f46511f3d907d7",
}


def _hash(job: bytes) -> str:
    return hashlib.sha256(job).hexdigest()[:16]


@pytest.mark.parametrize("case", sorted(GOLDEN, key=str), ids=str)
def test_a_title_within_one_line_prints_byte_for_byte_as_before(case):
    if case[0] == "spec":
        _, title, rows = case
        job = ezpl_text_label(title, ROWS[:rows], SPEC)
    else:
        _, title, roll = case
        printer = BUILTIN_PRINTERS[roll]
        items = unit_qr_items("0000000018", title, "11.09.2026", printer, UNIT_QR_NATIVE)
        job = ezpl_items([items], printer, trailer=False)
        # «З-12»: the serial's line now reads «№ 18»; put the ten digits back
        # and every other byte must be what it was — same place, same size.
        line = b"," + "№ 18".encode("cp1251") + b"\r\n"
        assert job.count(line) == 1
        job = job.replace(line, b",0000000018\r\n")
    assert _hash(job) == GOLDEN[case]


def test_the_small_and_box_stickers_keep_their_literal_rows_up_to_thirty():
    """The two fixed stickers: positions copied from the plant's GoLabel templates."""
    name = "X" * 30
    assert [(i.y, i.text) for i in battery_small_items(name, "1,95", "08.2026", "кг")] == [
        (20, name),
        (60, "Вага: 1,95 кг"),
        (100, "Дата виробництва: 08.2026"),
    ]
    assert [(i.y, i.text) for i in battery_small_items(name, None, "08.2026")] == [
        (30, name),
        (85, "Дата виробництва: 08.2026"),
    ]
    assert [(i.y, i.text) for i in box_items(name, 9, "08.2026")] == [
        (20, name),
        (60, "Кількість: 9"),
        (100, "Дата виробництва: 08.2026"),
    ]


# ---------------------------------------------------------------------------
# Where a long title breaks
# ---------------------------------------------------------------------------


def test_a_title_breaks_at_the_last_space_that_fits_and_cuts_only_without_one():
    assert title_lines(STARLINK, 27) == ("PRO-6S3P-21700-EVE50E-01", "(стрлк)")
    assert title_lines(TWENTY_SEVEN, 27) == (TWENTY_SEVEN,)
    assert title_lines("X" * 28, 27) == ("X" * 27, "X")
    assert title_lines(NO_SPACE_55, 27) is None


# ---------------------------------------------------------------------------
# The four labels at 31 and 45 characters
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", [THIRTY_ONE, STARLINK, FORTY_FIVE], ids=["31", "32", "45"])
def test_the_spec_label_puts_a_long_title_on_two_lines_and_keeps_its_rows(name):
    plan = plan_label(name, ROWS, SPEC)
    assert plan.title_cont, "two lines"
    assert len(plan.title) <= 27 and len(plan.title_cont) <= 27
    assert f"{plan.title} {plan.title_cont}" == name
    assert plan.title_mult == 1
    job = ezpl_text_label(name, ROWS, SPEC)
    first, second = plan.title.encode("cp1251"), plan.title_cont.encode("cp1251")
    assert first in job and second in job


def test_the_spec_label_holds_one_row_fewer_under_a_two_line_title():
    def rows_that_fit(name):
        fits = 0
        for count in range(1, 16):
            try:
                plan_label(name, [ROWS[0]] * count, SPEC)
            except LabelOverflowError:
                break
            fits = count
        return fits

    assert (rows_that_fit(TWENTY_SEVEN), rows_that_fit(STARLINK)) == (8, 7)


@pytest.mark.parametrize("name", [THIRTY_ONE, STARLINK, FORTY_FIVE], ids=["31", "32", "45"])
def test_the_unit_label_carries_a_long_article_on_two_lines(name):
    items = unit_qr_items("0000000018", name, "11.09.2026", SPEC, UNIT_QR_NATIVE)
    lines = _title_texts(items)
    assert len(lines) == 2 and " ".join(lines) == name


@pytest.mark.parametrize("name", [THIRTY_ONE, STARLINK, FORTY_FIVE], ids=["31", "32", "45"])
def test_the_small_sticker_puts_a_long_name_on_two_lines_inside_the_roll(name):
    with_weight = battery_small_items(name, "1,95", "08.2026", "кг")
    assert [i.y for i in with_weight] == [8, 38, 72, 106]
    assert " ".join(_title_texts(with_weight)) == name
    assert_items_fit(with_weight, BATTERIES, FIXED_LABEL_REPAIR)

    without = battery_small_items(name, None, "08.2026")
    assert [i.y for i in without] == [20, 50, 100]
    assert_items_fit(without, BATTERIES, FIXED_LABEL_REPAIR)


@pytest.mark.parametrize("name", [THIRTY_ONE, STARLINK, FORTY_FIVE], ids=["31", "32", "45"])
def test_the_box_label_puts_a_long_name_on_two_lines_inside_the_roll(name):
    items = box_items(name, 9, "08.2026")
    assert [i.y for i in items] == [8, 38, 72, 106]
    assert " ".join(_title_texts(items)) == name
    assert_items_fit(items, BATTERIES, FIXED_LABEL_REPAIR)


# ---------------------------------------------------------------------------
# Past two lines
# ---------------------------------------------------------------------------


def test_a_title_two_lines_cannot_hold_is_refused_on_the_spec_label_naming_it():
    with pytest.raises(LabelOverflowError) as refused:
        plan_label(NO_SPACE_55, ROWS, SPEC)
    assert f"«{NO_SPACE_55}»" in refused.value.args[0]
    assert "навіть у два рядки" in refused.value.args[0]


def test_a_title_two_lines_cannot_hold_is_refused_on_the_fixed_stickers():
    # 65 x 20 from x=40 holds 30 a line; 61 characters with no space is past two.
    for items in (battery_small_items("X" * 61, "1,95", "08.2026"), box_items("X" * 61, 9, "08")):
        with pytest.raises(LabelOverflowError):
            assert_items_fit(items, BATTERIES, FIXED_LABEL_REPAIR)


def test_an_article_two_lines_cannot_hold_is_left_off_the_unit_label():
    items = unit_qr_items("0000000018", NO_SPACE_55, "11.09.2026", SPEC, UNIT_QR_NATIVE)
    assert _title_texts(items) == []


# ---------------------------------------------------------------------------
# What the card editor is told
# ---------------------------------------------------------------------------


def test_the_report_says_one_line_for_the_house_article():
    report = printer_service.title_fit_report("PRO-6S3P-21700-EVE50E-01")
    assert report["chars"] == 24
    assert [(label["kind"], label["lines"]) for label in report["labels"]] == [
        ("battery_spec", 1),
        ("unit_qr", 1),
        ("battery_small", 1),
        ("box", 1),
    ]
    assert report["labels"][0]["note"] == (
        "Характеристики 58×40: 1 рядок, рядків характеристик уміщається 8"
    )


def test_the_report_says_two_lines_for_the_starlink_card():
    report = printer_service.title_fit_report(STARLINK)
    assert [label["lines"] for label in report["labels"]] == [2, 2, 2, 2]
    assert report["labels"][0]["rows"] == 7
    assert (
        report["labels"][2]["note"]
        == "Батарея (мала) 65×20: 2 рядки (після «PRO-6S3P-21700-EVE50E-01»)"
    )
