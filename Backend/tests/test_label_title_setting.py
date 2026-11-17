"""«Ж-1f» / «Ж-1g»: a battery card's own layout for its article, and the «лінійка шрифтів».

The owner, 30.10.2026, about «PRO-6S3P-21700-EVE50E-01 (стрлк)» split in two by
«Ж-1e»: the article should go on one line, with a custom setting right on the
card to shrink it or to carry a few words over to the next line.

What has to hold:

- every name the plant printed before keeps its bytes (the hashes in
  `test_label_titles.py` are untouched, and «Автоматично» is the default);
- a card's break puts its first N words on line 1 on the spec label, both
  65 x 20 stickers and the unit label;
- a break whose line is too long for a sticker that refuses is refused at
  the card's save with the count;
- «Ж-1g»: the card's narrower face is a ladder by an upper bound on each
  cell -- C (15 dots), then B (13) -- and the first face whose line fits each
  sticker wins; past B it is refused at the save with the count;
- the automatic order tries C and B only while `AUTO_NARROWER` is on;
- a letter with no cell is refused at the save and at the preview;
- the unit label still drops an article nothing can hold;
- the ruler label carries the B, C and D commands and the trailer.
"""

from __future__ import annotations

import re
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from PIL import ImageFont
from pydantic import ValidationError as PayloadRefused
from sqlalchemy.exc import IntegrityError

import core.printer_registry as registry
from api.routers.director import BatteryConfigPayload
from api.routers.print import LabelPreviewRequest
from core.errors import ValidationError
from core.printer_registry import BUILTIN_PRINTERS, PrinterRecord
from database.models import BatteryConfig
from services import director_batteries, label_render, printer_service
from services.label_layouts import BOX_KIND, fill_layout, template_of
from services.label_render import (
    AUTO_TITLE,
    EZPL_TRAILER,
    UNIT_QR_NATIVE,
    LabelOverflowError,
    TextItem,
    TitleSetting,
    TitleSettingError,
    ezpl_text_label,
    plan_items,
    plan_label,
    render_items,
    rows_from_pairs,
    unit_qr_items,
)
from services.printer_service import (
    PROBE_SERIAL,
    RULER_CYRILLIC,
    RULER_DIGITS,
    battery_small_items,
    box_items,
    ruler_items,
    title_fit_report,
    title_setting_refusal,
)

SPEC = BUILTIN_PRINTERS["spec"]  # 58 x 40
BATTERIES = BUILTIN_PRINTERS["batteries"]  # 65 x 20

STARLINK = "PRO-6S3P-21700-EVE50E-01 (стрлк)"
# Three words, so a break after the first is NOT where «Ж-1e» would split it.
THREE_WORDS = "PRO-6S3P-21700 EVE50E-01 (стрлк)"
TWENTY_SEVEN = "PRO-99S99P-ABCDEFGH-ABCD-99"

ROWS = rows_from_pairs([("Ємність", "5000 мА·год"), ("Напруга", "21,6 В")])


def _titles(items) -> list[str]:
    return [item.text for item in items if isinstance(item, TextItem) and item.role]


def _title_fonts(items) -> set[str]:
    return {item.font for item in items if isinstance(item, TextItem) and item.role}


NARROWER = TitleSetting(None, "C")


@pytest.fixture
def no_cell_for_c(monkeypatch):
    """Font C as if its bound had been withdrawn: no cell at all."""
    monkeypatch.delitem(label_render.EZPL_CELLS, "C")


def test_the_lengths_are_what_the_tests_need():
    assert (len(STARLINK), len(THREE_WORDS), len(TWENTY_SEVEN)) == (32, 32, 27)


# ---------------------------------------------------------------------------
# «Автоматично» is the label as it was
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", [TWENTY_SEVEN, "Зразок", "PRO-6S3P-21700-EVE50E-01"])
def test_automatic_is_the_default_and_moves_no_byte(name):
    assert ezpl_text_label(name, ROWS, SPEC) == ezpl_text_label(
        name, ROWS, SPEC, setting=AUTO_TITLE
    )
    assert battery_small_items(name, "1,95", "08.2026", "кг") == battery_small_items(
        name, "1,95", "08.2026", "кг", AUTO_TITLE
    )


def test_a_break_past_the_last_word_reads_as_automatic_and_the_bounded_face_stays():
    applied = label_render.effective_title(STARLINK, TitleSetting(2, "C"))
    assert applied == TitleSetting(None, "C")


def test_a_face_with_no_cell_reads_as_automatic(no_cell_for_c):
    assert label_render.effective_title(STARLINK, NARROWER) == AUTO_TITLE


# ---------------------------------------------------------------------------
# The card's break, on every sticker
# ---------------------------------------------------------------------------


def test_the_starlink_break_after_the_code_on_every_sticker():
    setting = TitleSetting(1, None)
    first, second = "PRO-6S3P-21700-EVE50E-01", "(стрлк)"

    plan = plan_label(STARLINK, ROWS, SPEC, setting)
    assert (plan.title, plan.title_cont) == (first, second)
    assert _titles(battery_small_items(STARLINK, "1,95", "08.2026", "кг", setting)) == [
        first,
        second,
    ]
    assert _titles(box_items(STARLINK, 9, "08.2026", setting)) == [first, second]
    unit = unit_qr_items("0000000018", STARLINK, "11.09.2026", SPEC, UNIT_QR_NATIVE, None, setting)
    assert _titles(unit) == [first, second]


def test_a_break_is_honoured_where_the_automatic_split_would_differ():
    setting = TitleSetting(1, None)
    # «Ж-1e» keeps as much as fits on line 1; the card asked for one word.
    assert plan_label(THREE_WORDS, ROWS, SPEC).title == "PRO-6S3P-21700 EVE50E-01"

    plan = plan_label(THREE_WORDS, ROWS, SPEC, setting)
    assert (plan.title, plan.title_cont) == ("PRO-6S3P-21700", "EVE50E-01 (стрлк)")
    assert _titles(box_items(THREE_WORDS, 9, "08.2026", setting)) == [
        "PRO-6S3P-21700",
        "EVE50E-01 (стрлк)",
    ]
    unit = unit_qr_items(
        "0000000018", THREE_WORDS, "11.09.2026", SPEC, UNIT_QR_NATIVE, None, setting
    )
    assert _titles(unit) == ["PRO-6S3P-21700", "EVE50E-01 (стрлк)"]


def test_a_saved_layout_follows_the_card_break():
    data = {"name": THREE_WORDS, "units": 9, "date": "08.2026"}
    built = template_of(BOX_KIND, box_items("Зразок", 9, "08.2026"), {**data, "name": "Зразок"})
    # The name field alone, so its second line has room under it on 65 x 20.
    template = [item for item in built if item["field"] == "name"]
    filled = fill_layout(
        BOX_KIND,
        template,
        {**data, "title_setting": TitleSetting(1, None)},
        roll=(65, 20),
    )
    assert _titles(filled) == ["PRO-6S3P-21700", "EVE50E-01 (стрлк)"]


def test_a_first_line_too_long_for_the_spec_roll_is_refused_with_the_count():
    name = "A" * 28 + " BC"
    with pytest.raises(TitleSettingError) as refused:
        plan_label(name, [], SPEC, TitleSetting(1, None))
    assert str(refused.value).startswith("Перший рядок 28 символів, на наклейці 58×40 входить 27")
    assert title_setting_refusal(name, TitleSetting(1, None)).startswith(
        "Перший рядок 28 символів, на наклейці 58×40 входить 27"
    )


def test_the_unit_label_falls_back_and_then_drops_what_nothing_holds():
    setting = TitleSetting(1, None)
    # The break's first line is 30 characters, past the 27 of the roll; the
    # automatic hard cut does not hold the rest either, so the article goes.
    name = "X" * 30 + " " + "Y" * 30
    unit = unit_qr_items("0000000018", name, "11.09.2026", SPEC, UNIT_QR_NATIVE, None, setting)
    assert _titles(unit) == []
    # And where the automatic layout would print, a bad break does not cost it.
    name = "X" * 28 + " Y"
    unit = unit_qr_items("0000000018", name, "11.09.2026", SPEC, UNIT_QR_NATIVE, None, setting)
    assert _titles(unit) == ["X" * 27, "X Y"]


# ---------------------------------------------------------------------------
# The narrower face («Ж-1g»): a ladder by an upper bound
# ---------------------------------------------------------------------------


def test_the_bounds_and_the_ladder():
    assert (label_render.EZPL_CELLS["C"], label_render.EZPL_CELLS["B"]) == ((15, 24), (13, 24))
    assert label_render.MEASURED_FONTS == ("D",)
    assert label_render.narrower_fonts() == ["C", "B"]
    assert label_render.font_ladder("C") == ["C", "B"]
    assert label_render.font_ladder("B") == ["B"]
    assert label_render.font_ladder("D") == ["D"]
    assert label_render.AUTO_NARROWER is False


@pytest.mark.parametrize(
    ("room", "roll", "length", "face"),
    [
        (432, "58×40", 28, "C"),
        (432, "58×40", 29, "B"),
        (432, "58×40", 33, "B"),
        (480, "65×20", 32, "C"),
        (480, "65×20", 33, "B"),
        (480, "65×20", 36, "B"),
    ],
)
def test_the_ladder_takes_the_widest_face_that_holds_the_line(room, roll, length, face):
    text = "X" * length
    assert label_render.fit_title(text, room, NARROWER, roll) == (face, (text,))


@pytest.mark.parametrize(
    ("room", "roll", "length", "fits"),
    [(432, "58×40", 34, 33), (480, "65×20", 37, 36)],
)
def test_past_the_last_face_the_refusal_names_it(room, roll, length, fits):
    with pytest.raises(TitleSettingError) as refused:
        label_render.fit_title("X" * length, room, NARROWER, roll)
    assert str(refused.value) == (
        f"Артикул шрифтом B — {length} символів, на наклейці {roll} входить {fits}. "
        "Оберіть перенесення на другий рядок."
    )


def test_a_card_storing_b_never_climbs_back_to_c():
    assert label_render.fit_title("X" * 28, 432, TitleSetting(None, "B"), "58×40") == (
        "B",
        ("X" * 28,),
    )


# The plant's article, chosen «Дрібніший шрифт» on its card: one line of B on
# the 58 x 40 spec roll (32 x 13 = 416 of 432 dots), at the flush-left x the
# rows start at.
STARLINK_SPEC_TITLE = b"AB,24,99,1,1,0,0," + label_render.to_cp1251(STARLINK)


def test_the_plant_article_prints_on_one_line_on_every_sticker():
    spec = ezpl_text_label(STARLINK, ROWS, SPEC, setting=NARROWER)
    commands = spec.split(b"\r\n")
    assert [line for line in commands if line.startswith((b"AB,", b"AC,"))] == [STARLINK_SPEC_TITLE]
    # No second title line: every other text command is a row in D.
    assert not any(b"(" in line for line in commands if line.startswith(b"AD,"))
    assert plan_label(STARLINK, ROWS, SPEC, NARROWER).title_cont == ""

    for items in (
        battery_small_items(STARLINK, "1,95", "08.2026", "кг", NARROWER),
        box_items(STARLINK, 9, "08.2026", NARROWER),
    ):
        assert (_titles(items), _title_fonts(items)) == ([STARLINK], {"C"})
        job = label_render.ezpl_items([items], BATTERIES)
        assert b"AC,40," in job and label_render.to_cp1251(STARLINK) in job
        label_render.assert_items_fit(items, BATTERIES, "")

    unit = unit_qr_items("0000000018", STARLINK, "11.09.2026", SPEC, UNIT_QR_NATIVE, None, NARROWER)
    assert (_titles(unit), _title_fonts(unit)) == ([STARLINK], {"B"})


def test_thirty_four_characters_with_the_choice_are_refused_at_the_save():
    name = "PRO-6S3P-21700-EVE50E-01 (стрлк)XX"
    assert len(name) == 34
    assert title_setting_refusal(name, NARROWER) == (
        "Артикул шрифтом B — 34 символів, на наклейці 58×40 входить 33. "
        "Оберіть перенесення на другий рядок."
    )


def test_automatic_stays_two_lines_of_d_while_the_switch_is_off():
    plan = plan_label(STARLINK, ROWS, SPEC)
    assert (plan.title_font, plan.title, plan.title_cont) == (
        "D",
        "PRO-6S3P-21700-EVE50E-01",
        "(стрлк)",
    )
    assert _title_fonts(battery_small_items(STARLINK, "1,95", "08.2026", "кг")) == {"D"}
    assert len(_titles(box_items(STARLINK, 9, "08.2026"))) == 2


def test_with_the_switch_on_automatic_picks_the_faces_the_card_would(monkeypatch):
    monkeypatch.setattr(label_render, "AUTO_NARROWER", True)
    plan = plan_label(STARLINK, ROWS, SPEC)
    assert plan == plan_label(STARLINK, ROWS, SPEC, NARROWER)
    assert (plan.title_font, plan.title_cont) == ("B", "")
    assert ezpl_text_label(STARLINK, ROWS, SPEC) == ezpl_text_label(
        STARLINK, ROWS, SPEC, setting=NARROWER
    )
    assert _title_fonts(battery_small_items(STARLINK, "1,95", "08.2026", "кг")) == {"C"}
    assert _title_fonts(box_items(STARLINK, 9, "08.2026")) == {"C"}
    unit = unit_qr_items("0000000018", STARLINK, "11.09.2026", SPEC, UNIT_QR_NATIVE)
    assert (_titles(unit), _title_fonts(unit)) == ([STARLINK], {"B"})
    # A name D holds keeps D: the narrower face is only for what D cannot hold.
    assert plan_label(TWENTY_SEVEN, ROWS, SPEC).title_font == "D"


def test_the_guard_refuses_a_b_line_past_the_roll():
    label_render.assert_items_fit([TextItem("B", 40, 20, 1, "X" * 36)], BATTERIES, "")
    with pytest.raises(LabelOverflowError) as refused:
        label_render.assert_items_fit([TextItem("B", 40, 20, 1, "X" * 37)], BATTERIES, "Ремонт.")
    assert "37 символів, а входить 36. Ремонт." in str(refused.value)


def test_a_letter_with_no_cell_is_refused_at_the_save(no_cell_for_c):
    assert title_setting_refusal(STARLINK, NARROWER) == (
        "Шрифт C для артикула не підтримується — оберіть «Автоматично» або перенесення "
        "на другий рядок."
    )


@pytest.mark.asyncio
async def test_a_letter_with_no_cell_is_refused_at_the_preview(no_cell_for_c):
    request = LabelPreviewRequest(kind="battery_spec", title=STARLINK, lines=[], title_font="C")
    with pytest.raises(HTTPException) as refused:
        await printer_service.render_label_preview(None, request)
    assert refused.value.status_code == 422
    assert "не підтримується" in refused.value.detail


def test_the_card_is_offered_c_and_b():
    assert printer_service.measured_title_fonts() == ["C", "B"]
    assert title_fit_report(STARLINK)["measured_fonts"] == ["C", "B"]


def test_the_preview_draws_the_bounded_face_at_its_own_cell(monkeypatch):
    asked: list[tuple[bool, int]] = []

    def fake_font(bold: bool, cell_width: int):
        asked.append((bold, cell_width))
        return ImageFont.load_default()

    monkeypatch.setattr(label_render, "_font_for_cell", fake_font)
    render_items(plan_items(plan_label(STARLINK, ROWS, SPEC, NARROWER)), SPEC)
    assert (True, 13) in asked
    assert (False, 16) in asked


def test_the_journal_says_the_choice():
    note = director_batteries._title_note(
        SimpleNamespace(label_title_break=None, label_title_font="C")
    )
    assert note == "артикул дрібнішим шрифтом в один рядок"


# ---------------------------------------------------------------------------
# What the card editor is told
# ---------------------------------------------------------------------------


def test_the_report_names_the_word_the_article_breaks_after():
    report = title_fit_report(THREE_WORDS, TitleSetting(1, None))
    assert report["labels"][2]["note"] == "Батарея (мала) 65×20: 2 рядки (після «PRO-6S3P-21700»)"
    assert report["setting"] == {"break": 1, "font": None}
    assert report["auto_split"] is True
    automatic = title_fit_report(TWENTY_SEVEN)
    assert automatic["auto_split"] is False
    assert automatic["setting"] == {"break": None, "font": None}


def test_the_report_says_the_narrower_face():
    report = title_fit_report(STARLINK, NARROWER)
    assert report["labels"][0]["note"] == (
        "Характеристики 58×40: 1 рядок дрібнішим шрифтом, рядків характеристик уміщається 8"
    )
    assert report["labels"][0]["font"] == "B"
    assert report["labels"][2]["font"] == "C"
    assert report["setting"] == {"break": None, "font": "C"}


def test_the_report_carries_the_refusal_of_a_setting():
    report = title_fit_report("A" * 28 + " BC", TitleSetting(1, None))
    spec = report["labels"][0]
    assert spec["lines"] is None and spec["by_setting"] is True


# ---------------------------------------------------------------------------
# The payload mirrors the CHECKs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [0, 8])
def test_the_payload_refuses_a_break_outside_one_to_seven(value):
    with pytest.raises(PayloadRefused) as refused:
        BatteryConfigPayload(name=STARLINK, label_title_break=value)
    assert "1–7-го слова" in str(refused.value)


def test_the_payload_refuses_a_face_that_is_not_b_or_c():
    with pytest.raises(PayloadRefused) as refused:
        BatteryConfigPayload(name=STARLINK, label_title_font="A")
    assert "B або C" in str(refused.value)


def test_every_title_constraint_has_its_sentence():
    from main import CONSTRAINT_MESSAGES

    assert "1–7-го слова" in CONSTRAINT_MESSAGES["ck_battery_configs_label_title_break"]
    assert "B або C" in CONSTRAINT_MESSAGES["ck_battery_configs_label_title_font"]


# ---------------------------------------------------------------------------
# «Лінійка шрифтів»
# ---------------------------------------------------------------------------


def test_the_ruler_carries_the_three_faces_and_the_trailer():
    job = printer_service._build_ruler_print(SPEC)
    assert b"AB," in job and b"AC," in job and b"AD," in job
    assert job.endswith(EZPL_TRAILER)
    # One label and the trailer — not the spelled + drawn pair.
    assert job.count(b"^L\r\n") == 2
    assert not re.search(rb"\r\nQ\d+,\d+,\d+,\d+\r", job)
    rows = ruler_items(SPEC)
    assert [item.text for item in rows].count(RULER_DIGITS) == 3
    assert [item.text for item in rows].count(RULER_CYRILLIC) == 3
    assert all(item.x == 16 for item in rows if item.text in (RULER_DIGITS, RULER_CYRILLIC))


def test_the_ruler_on_the_low_roll_drops_the_cyrillic_row_of_b():
    rows = ruler_items(BATTERIES)
    assert ("B", RULER_CYRILLIC) not in [(item.font, item.text) for item in rows]
    assert [item.text for item in rows].count(RULER_DIGITS) == 3
    assert max(item.y for item in rows) + 24 <= BATTERIES.height_mm * 8


class _CollectingQueue:
    def __init__(self) -> None:
        self.jobs: list[dict] = []

    async def put(self, job: dict) -> None:
        self.jobs.append(job)
        pending = job.get("result")
        if pending is not None:
            pending.set_result(True)


@pytest.mark.asyncio
async def test_the_ruler_test_print_is_one_job_on_the_chosen_machine(monkeypatch):
    queue = _CollectingQueue()
    monkeypatch.setattr(printer_service, "print_queue", queue)
    monkeypatch.setattr(
        printer_service,
        "probe_printer",
        lambda *_: {"state": PROBE_SERIAL, "device": "/dev/godex_x"},
    )

    await printer_service.queue_test_print(None, "spec", ruler=True)

    [job] = queue.jobs
    assert b"AC," in job["ezpl"] and job["ezpl"].endswith(EZPL_TRAILER)


@pytest.mark.asyncio
async def test_the_ruler_is_refused_on_a_roll_the_batteries_do_not_use(monkeypatch):
    monkeypatch.setitem(
        registry._printers,
        "badge_x",
        PrinterRecord("badge_x", "Бейджі", "000000", "MOCK", 30, 20, 3, 12, 4),
    )
    with pytest.raises(HTTPException) as refused:
        await printer_service.queue_test_print(None, "badge_x", ruler=True)
    assert refused.value.status_code == 422
    assert "58 × 40 і 65 × 20" in refused.value.detail


def test_a_label_too_low_for_the_ruler_is_refused():
    low = SimpleNamespace(width_mm=58, height_mm=12)
    with pytest.raises(LabelOverflowError):
        ruler_items(low)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# The card: the schema, the save and the route
# ---------------------------------------------------------------------------


def _unique(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:6].upper()}"


@pytest.mark.db
@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("label_title_break", 0, "ck_battery_configs_label_title_break"),
        ("label_title_break", 8, "ck_battery_configs_label_title_break"),
        ("label_title_font", "A", "ck_battery_configs_label_title_font"),
    ],
)
async def test_the_schema_refuses_a_setting_outside_its_range(db, column, value, constraint):
    db.add(BatteryConfig(name=_unique("ZH1F-CHECK-"), norm=1, **{column: value}))
    with pytest.raises(IntegrityError) as refusal:
        await db.flush()
    assert constraint in str(refusal.value)


@pytest.mark.db
async def test_the_save_keeps_a_break_and_a_narrower_face_and_refuses_what_no_face_holds(
    db, make_worker
):
    director = await make_worker(role="super_admin")
    name = _unique("ZH1F-") + " (стрлк)"

    created = await director_batteries.create_battery_config(
        db, BatteryConfigPayload(name=name, label_title_break=1), director
    )
    assert (created["label_title_break"], created["label_title_lines"]) == (1, 2)

    too_long = "T" + uuid.uuid4().hex[:27].upper() + " BC"
    with pytest.raises(ValidationError) as refused:
        await director_batteries.create_battery_config(
            db, BatteryConfigPayload(name=too_long, label_title_break=1), director
        )
    assert str(refused.value).startswith("Перший рядок 28 символів, на наклейці 58×40 входить 27")

    await director_batteries.update_battery_config(
        db,
        created["id"],
        BatteryConfigPayload(name=name, label_title_font="C"),
        director,
    )
    stored = await db.get(BatteryConfig, created["id"])
    await db.refresh(stored)
    assert (stored.label_title_font, stored.label_title_break) == ("C", None)

    past_b = "B" + uuid.uuid4().hex[:6].upper() + "-" + "X" * 26
    assert len(past_b) == 34
    with pytest.raises(ValidationError) as refused_b:
        await director_batteries.create_battery_config(
            db, BatteryConfigPayload(name=past_b, label_title_font="C"), director
        )
    assert str(refused_b.value).startswith(
        "Артикул шрифтом B — 34 символів, на наклейці 58×40 входить 33"
    )


@pytest.mark.db
async def test_the_title_fit_route_reads_the_unsaved_setting(client, make_worker, auth_cookie):
    director = await make_worker(role="super_admin")

    answer = await client.get(
        "/api/v1/director/batteries/title-fit",
        params={"name": THREE_WORDS, "break": 1},
        headers=auth_cookie(director),
    )

    assert answer.status_code == 200
    data = answer.json()["data"]
    assert data["setting"] == {"break": 1, "font": None}
    assert data["auto_split"] is True
    assert data["labels"][0]["note"].startswith(
        "Характеристики 58×40: 2 рядки (після «PRO-6S3P-21700»)"
    )
