"""«НЛ-1b»: every kind of sticker on the drawing engine, each behind its own switch.

The design (plan P-160, amendment N1–N7, 05.12.2026): a kind is drawn when its
printer is on «Малюнок (рівні поля)» AND its own «Малюнком» is on AND no saved
layout is active for it. The day of the deploy changes no byte: only the spec
sticker starts switched on. A drawn sticker is never cut and never stops a
table: one that cannot fit prints by the text path. These tests hold all of
that, and hold every drawn kind to proof 2's numbers on the plant's rolls with
sample cards chosen to push it — short, long, capitals and digits, Ukrainian
with «Щ», «Ї» and an apostrophe.
"""

import hashlib
import itertools
from datetime import date

import pytest
from PIL import Image, ImageChops, ImageDraw
from sqlalchemy import select

from core import label_layout_registry as layouts
from core import printer_registry as registry
from core.errors import ValidationError
from core.printer_registry import LabelKindRecord, PrinterRecord
from database.models import AdminActionLog, BatteryConfig, LabelKind
from services import printer_admin_service, printer_service
from services.label_draw import (
    MARGIN,
    SIZE_LADDER,
    TITLE_LINE_ROLES,
    StickerContent,
    badge_content,
    box_content,
    draw_once,
    line_face,
    people_content,
    roll_dots,
    small_content,
    unit_content,
)
from services.label_render import (
    EZPL_TRAILER,
    LabelOverflowError,
    ezpl_items,
    qr_matrix,
)
from services.unit_labels import queue_unit_labels

ROLLS = {"58x40": (58, 40), "65x20": (65, 20), "30x20": (30, 20)}

# The article samples, the people codes and the badge names, one per card.
NAMES = {
    "short": "АКБ-1",
    "long": "PRO-6S3P-21700-EVE50E-01 (стрлк)",
    "capitals": "PRO-16S10P-21700-EVE50E-WWWW",
    "ukrainian": "Щука Ї-200 Ґанок п’ять",
    # The proofs' long card with a description after the article («НЛ-1b»
    # correction round: it broke at a hyphen inside the article).
    "described": "PRO-6S3P-21700-EVE50E-01 (стрлк) для дрона-розвідника, посилена",
}
CODES = {
    "short": "П_1",
    "long": "Св_1234567890123",
    "capitals": "Ст_WWWWWW",
    "ukrainian": "П_ЩЇ’Ґ",
    "described": "СКЛАДАННЯ_10024567",
}
PEOPLE = {
    "short": "Ох Ія",
    "long": "Шевченко-Квітка Тарас Петрович",
    "capitals": "WWWWWWWW WWW",
    "ukrainian": "Щербина Ї’жак Ґанна",
    "described": "Олександра Вишнепольська-Щербатенко",
}
SERIAL = "0000002808"
BADGE_DATA = "0" * 24  # one digit short of a badge: never anybody's credential


def printer(roll: str, code: str = "x") -> PrinterRecord:
    width, height = ROLLS[roll]
    return PrinterRecord(code, "Тест", "S", "MOCK", width, height, 3, 12, 4, print_mode="picture")


def content(kind: str, card: str, roll_printer: PrinterRecord) -> StickerContent:
    if kind == "battery_small":
        return small_content(NAMES[card], "1,95", "11.2026", "кг")
    if kind == "box":
        return box_content(NAMES[card], 9, "11.2026")
    if kind == "unit_qr":
        return unit_content(SERIAL, NAMES[card], "05.12.2026", roll_printer)
    if kind == "people":
        return people_content(CODES[card], 7)
    return badge_content(BADGE_DATA, PEOPLE[card], roll_printer)


KINDS = ("battery_small", "box", "unit_qr", "people", "badge")
# The roll each kind ships on in the floor map — every sample must fit there.
OWN_ROLL = {
    "battery_small": "65x20",
    "box": "65x20",
    "unit_qr": "58x40",
    "people": "30x20",
    "badge": "30x20",
}
CASES = list(itertools.product(KINDS, NAMES, ROLLS))


def drawn_or_none(kind: str, card: str, roll: str):
    roll_printer = printer(roll)
    try:
        return draw_once(content(kind, card, roll_printer), *roll_dots(roll_printer))
    except LabelOverflowError:
        return None


def ink_box(image: Image.Image) -> tuple[int, int, int, int]:
    box = ImageChops.invert(image.convert("L")).getbbox()
    assert box is not None, "the sticker carries no ink"
    return box


# ---------------------------------------------------------------------------
# The look, over every drawn kind × the sample cards × the rolls


@pytest.mark.parametrize("kind", KINDS)
def test_every_sample_fits_the_roll_its_kind_ships_on(kind):
    for card in NAMES:
        assert drawn_or_none(kind, card, OWN_ROLL[kind]) is not None, (kind, card)


@pytest.mark.parametrize(("kind", "card", "roll"), CASES)
def test_the_look_holds_on_every_roll(kind, card, roll):
    drawn = drawn_or_none(kind, card, roll)
    if drawn is None:
        pytest.skip("does not fit drawn: this card prints by the text path (N3)")
    layout = drawn.layout
    width, height = drawn.image.size
    left, top, right, bottom = ink_box(drawn.image)
    # Two millimetres of white on every side.
    assert left >= MARGIN and top >= MARGIN
    assert width - right >= MARGIN and height - bottom >= MARGIN
    # Centred across by the ink and down by the block, within a dot.
    assert abs(left - (width - right)) <= 1
    _, box_top, _, box_bottom = layout.block
    assert abs(box_top - (height - box_bottom)) <= 1
    # One size, from the ladder.
    if layout.lines:
        assert layout.size in SIZE_LADDER
    # Every value at one x, captions flush left with their colon.
    values = [line for line in layout.lines if line.role == "value"]
    captions = [line for line in layout.lines if line.role == "caption"]
    if values:
        assert {line.x for line in values} == {layout.value_x}
        assert len({line.x for line in captions}) == 1
        assert all(line.text.endswith(":") for line in captions)
    # Never cut: the title's lines put back together are the title.
    titles = [line.text for line in layout.lines if line.role in TITLE_LINE_ROLES]
    expected = content(kind, card, printer(roll)).title
    if titles:
        assert " ".join(titles) == expected


@pytest.mark.parametrize(("kind", "card", "roll"), CASES)
def test_no_line_of_a_drawn_sticker_ends_inside_an_article(kind, card, roll):
    # «НЛ-1b» correction round: the article — the title up to its first space —
    # is one token. Only what follows it may go to the next line, at a space.
    drawn = drawn_or_none(kind, card, roll)
    if drawn is None:
        pytest.skip("does not fit drawn: this card prints by the text path (N3)")
    titles = [line.text for line in drawn.layout.lines if line.role in TITLE_LINE_ROLES]
    if not titles:
        pytest.skip("no title on this sticker")
    title = content(kind, card, printer(roll)).title
    article = title.split(" ")[0]
    assert titles[0] == article or titles[0].startswith(f"{article} ")
    assert " ".join(titles) == title


def drawn_caps(drawn) -> list[int]:
    """The cap height of every text run, measured off the picture.

    Per line, over its plain capitals and digits (no mark above: «Й», «Ї»,
    «Ё», «Ґ» are left out): the height of the ink above the baseline in that
    glyph's own column of the real picture, looked for only inside the band
    the line's own ink occupies — so neither the line above nor the code can
    be counted.
    """
    size = drawn.layout.size
    image = drawn.image
    heights = []
    for line in drawn.layout.lines:
        font = line_face(size, line.role)
        mask, (_, offset_y) = font.getmask2(line.text, mode="1", anchor="ls")
        band = mask.getbbox()
        if band is None:
            continue
        band_top = line.baseline + offset_y + band[1]
        tops = []
        for index, char in enumerate(line.text):
            if not (char.isdigit() or (char.isupper() and char not in "ЙЇЁҐ")):
                continue
            x0 = line.x + int(font.getlength(line.text[:index]))
            x1 = line.x + int(font.getlength(line.text[: index + 1]))
            dark = [
                y
                for y in range(band_top, line.baseline)
                for x in range(x0, x1)
                if image.getpixel((x, y)) == 0
            ]
            if dark:
                tops.append(line.baseline - min(dark))
        if tops:
            heights.append(max(tops))
    return heights


@pytest.mark.parametrize(("kind", "card", "roll"), CASES)
def test_every_text_run_of_a_sticker_is_drawn_at_the_same_ladder_size(kind, card, roll):
    # N2: one size and one cut per sticker — the title and the rows step down
    # the ladder together. Measured off the dots, not read off the layout.
    drawn = drawn_or_none(kind, card, roll)
    if drawn is None:
        pytest.skip("does not fit drawn: this card prints by the text path (N3)")
    caps = drawn_caps(drawn)
    if len(caps) < 2:
        pytest.skip("one text run")
    assert max(caps) - min(caps) <= 1, caps
    assert drawn.layout.size in SIZE_LADDER


@pytest.mark.parametrize(("kind", "card", "roll"), CASES)
def test_the_gutter_is_half_the_chosen_size_on_every_sample(kind, card, roll):
    # Ink to ink: the widest caption's colon to the leftmost value's first dot.
    drawn = drawn_or_none(kind, card, roll)
    if drawn is None:
        pytest.skip("does not fit drawn: this card prints by the text path (N3)")
    layout = drawn.layout
    captions = [line for line in layout.lines if line.role == "caption"]
    values = [line for line in layout.lines if line.role == "value"]
    if not captions:
        pytest.skip("no rows on this sticker")

    def ink(line, edge: int) -> int:
        # The 1-bit mask the line is pasted from: `edge` 0 is its left, 2 its right.
        mask, (offset_x, _) = line_face(layout.size, line.role).getmask2(
            line.text, mode="1", anchor="ls"
        )
        return line.x + offset_x + mask.getbbox()[edge]

    gutter = min(ink(line, 0) for line in values) - max(ink(line, 2) for line in captions)
    assert gutter == round(layout.size * 0.5)


@pytest.mark.parametrize(("kind", "card", "roll"), CASES)
def test_neighbouring_lines_never_touch(kind, card, roll):
    drawn = drawn_or_none(kind, card, roll)
    if drawn is None or len({line.baseline for line in drawn.layout.lines}) < 2:
        pytest.skip("one line or none")
    bands = []
    for baseline in sorted({line.baseline for line in drawn.layout.lines}):
        alone = Image.new("1", drawn.image.size, 1)
        draw = ImageDraw.Draw(alone)
        draw.fontmode = "1"
        for line in drawn.layout.lines:
            if line.baseline == baseline:
                font = line_face(drawn.layout.size, line.role)
                draw.text((line.x, line.baseline), line.text, font=font, fill=0, anchor="ls")
        bands.append(ink_box(alone)[1:4:2])
    for (_, above_bottom), (below_top, _) in itertools.pairwise(bands):
        assert below_top - above_bottom >= 2


@pytest.mark.parametrize(
    ("kind", "card", "roll"), [c for c in CASES if c[0] in ("unit_qr", "badge")]
)
def test_the_code_stands_on_whole_dots_in_its_quiet_zone_and_reads_back(kind, card, roll):
    drawn = drawn_or_none(kind, card, roll)
    if drawn is None:
        pytest.skip("does not fit drawn")
    box = drawn.layout.qr
    data = SERIAL if kind == "unit_qr" else BADGE_DATA
    matrix = qr_matrix(data)
    assert box is not None and box.module >= 4
    assert box.side == len(matrix) * box.module
    image = drawn.image
    half = box.module // 2
    read = [
        [
            image.getpixel((box.x + col * box.module + half, box.y + row * box.module + half)) == 0
            for col in range(len(matrix))
        ]
        for row in range(len(matrix))
    ]
    assert read == matrix
    quiet = 4 * box.module
    # The quiet zone is on the sticker, not off its edge...
    assert box.x >= quiet and box.y >= quiet
    assert image.width - (box.x + box.side) >= quiet
    assert image.height - (box.y + box.side) >= quiet
    # ...and nothing but the symbol is inside it.
    zone = image.crop(
        (box.x - quiet, box.y - quiet, box.x + box.side + quiet, box.y + box.side + quiet)
    )
    symbol = image.crop((box.x, box.y, box.x + box.side, box.y + box.side))
    blank = Image.new("1", zone.size, 1)
    blank.paste(symbol, (quiet, quiet))
    assert ImageChops.difference(zone.convert("L"), blank.convert("L")).getbbox() is None


def test_each_kind_carries_exactly_the_fields_its_text_builder_prints():
    spec_roll = printer("58x40")
    full = unit_content(SERIAL, "АКБ-1", "05.12.2026", spec_roll)
    assert (full.title, full.lines) == ("АКБ-1", (("№ 2808", True), ("05.12.2026", False)))
    assert unit_content(SERIAL, "АКБ-1", "05.12.2026", printer("65x20")).lines == (
        ("№ 2808", True),
    )
    tight = unit_content(SERIAL, "АКБ-1", "05.12.2026", printer("30x20"))
    assert (tight.title, tight.lines, tight.qr) == ("", (), SERIAL)
    assert small_content("АКБ", None, "11.2026").rows == (("Дата виробництва", "11.2026"),)
    assert small_content("АКБ", "3", "11.2026", None).rows[0] == ("Вага", "3 кг")
    assert box_content("АКБ", 9, "11.2026").rows == (
        ("Кількість", "9"),
        ("Дата виробництва", "11.2026"),
    )
    assert people_content("Св_12", 4).lines == (("4", False),)
    assert badge_content(BADGE_DATA, "Шевченко Тарас Петрович", printer("30x20")).title == (
        "Шевченко Т.П."
    )


# ---------------------------------------------------------------------------
# The one rule: printer mode × the kind's switch × a saved layout


def _switch(monkeypatch, kind: str, mode: str, drawn: bool, layout: bool) -> PrinterRecord:
    kind_record = registry.BUILTIN_LABEL_KINDS[kind]
    base = registry.printer_for(kind_record.printer_code)
    fields = {name: getattr(base, name) for name in PrinterRecord.__slots__}
    card = PrinterRecord(**{**fields, "print_mode": mode})
    monkeypatch.setitem(registry._printers, card.code, card)
    monkeypatch.setitem(
        registry._label_kinds,
        kind,
        LabelKindRecord(kind, kind_record.label_uk, card.code, kind_record.position, drawn),
    )
    if layout:
        monkeypatch.setitem(
            layouts._layouts,
            (kind, card.width_mm, card.height_mm),
            layouts.LayoutRecord(1, ()),
        )
    return card


@pytest.mark.parametrize("kind", ["battery_small", "box", "unit_qr"])
@pytest.mark.parametrize("mode", ["text", "picture"])
@pytest.mark.parametrize("drawn", [False, True])
@pytest.mark.parametrize("layout", [False, True])
def test_a_kind_is_drawn_only_on_a_picture_printer_with_its_switch_and_no_saved_layout(
    monkeypatch, kind, mode, drawn, layout
):
    card = _switch(monkeypatch, kind, mode, drawn, layout)
    expected = mode == "picture" and drawn and not layout
    assert printer_service.drawn_kind(kind, card) is expected
    assert printer_service.preview_is_exact(kind) is expected


@pytest.mark.parametrize("kind", ["people", "badge", "battery_spec"])
@pytest.mark.parametrize("mode", ["text", "picture"])
@pytest.mark.parametrize("drawn", [False, True])
def test_the_kinds_with_no_layout_editor_follow_the_two_switches(monkeypatch, kind, mode, drawn):
    card = _switch(monkeypatch, kind, mode, drawn, layout=False)
    assert printer_service.drawn_kind(kind, card) is (mode == "picture" and drawn)


def test_the_floor_map_draws_only_the_spec_sticker():
    assert {k.code for k in registry.BUILTIN_LABEL_KINDS.values() if k.drawn} == {"battery_spec"}


@pytest.mark.asyncio
async def test_the_migration_switches_on_the_spec_sticker_alone(db):
    rows = dict((await db.execute(select(LabelKind.code, LabelKind.drawn))).all())
    assert rows["battery_spec"] is True
    assert {code for code, drawn in rows.items() if drawn} == {"battery_spec"}


# ---------------------------------------------------------------------------
# Deploy day changes no byte: a picture printer with the switch off prints text


def _text_and_picture(monkeypatch, kind: str) -> tuple[PrinterRecord, PrinterRecord]:
    text = registry.printer_for_kind(kind)
    picture = _switch(monkeypatch, kind, "picture", drawn=False, layout=False)
    return text, picture


def test_deploy_day_people_bytes_are_todays(monkeypatch):
    text, picture = _text_and_picture(monkeypatch, "people")
    today = printer_service.generate_ezpl_command("12", "welder", 3, 5, text)
    assert printer_service.generate_ezpl_command("12", "welder", 3, 5, picture) == today
    assert b"Q0,0," not in today[0]


def test_deploy_day_small_battery_bytes_are_todays(monkeypatch):
    text, picture = _text_and_picture(monkeypatch, "battery_small")
    args = ("PRO-6S3P-21700-EVE50E-01", "1,95", "11.2026", 4)
    today = printer_service.generate_battery_ezpl_command(*args, text, "кг")
    assert printer_service.generate_battery_ezpl_command(*args, picture, "кг") == today


def test_deploy_day_unit_bytes_are_todays(monkeypatch):
    text, picture = _text_and_picture(monkeypatch, "unit_qr")
    today = printer_service.build_unit_qr_job(SERIAL, "АКБ-1", "05.12.2026", text)
    assert printer_service.build_unit_qr_job(SERIAL, "АКБ-1", "05.12.2026", picture) == today


def test_deploy_day_badge_bytes_are_todays(monkeypatch):
    text, picture = _text_and_picture(monkeypatch, "badge")
    code = "1" * 25
    today = printer_service.badge_job(code, "Шевченко Тарас Петрович", text)
    assert printer_service.badge_job(code, "Шевченко Тарас Петрович", picture) == today
    assert today == ezpl_items(
        [printer_service.badge_items(code, "Шевченко Тарас Петрович", text)], text
    )


def test_deploy_day_box_is_not_drawn(monkeypatch):
    _, picture = _text_and_picture(monkeypatch, "box")
    assert (
        printer_service.drawn_or_none("box", picture, lambda: box_content("АКБ-1", 9, "11.2026"))
        is None
    )


# ---------------------------------------------------------------------------
# Switched on: the picture, in the envelope each kind has always used


def test_a_drawn_small_battery_run_is_one_picture_a_count_and_its_setup_line(monkeypatch):
    card = _switch(monkeypatch, "battery_small", "picture", drawn=True, layout=False)
    job = printer_service.generate_battery_ezpl_command("АКБ-1", "1,95", "11.2026", 4, card, "кг")
    assert b"^P4\r\n" in job and b"^I8\r\n" in job
    assert job.count(b"Q0,0,") == 1
    assert job.endswith(b"E\r\n^P1\r\n" + EZPL_TRAILER)


def test_drawn_people_stickers_are_one_picture_each(monkeypatch):
    card = _switch(monkeypatch, "people", "picture", drawn=True, layout=False)
    job, final_text = printer_service.generate_ezpl_command("12", "welder", 3, 5, card)
    assert final_text == "Св_12"
    assert job.count(b"Q0,0,30,160\r") == 3
    assert job.endswith(EZPL_TRAILER)


def test_a_drawn_unit_label_has_no_trailer(monkeypatch):
    card = _switch(monkeypatch, "unit_qr", "picture", drawn=True, layout=False)
    job = printer_service.build_unit_qr_job(SERIAL, "АКБ-1", "05.12.2026", card)
    assert job.count(b"Q0,0,58,320\r") == 1
    assert job.endswith(b"\r\nE\r\n") and EZPL_TRAILER not in job


def test_the_printer_day_diagnostic_stays_on_the_printers_own_qr(monkeypatch):
    card = _switch(monkeypatch, "unit_qr", "picture", drawn=True, layout=False)
    job = printer_service.build_unit_qr_job(SERIAL, "АКБ-1", "05.12.2026", card, mode="native")
    assert b"Q0,0,58" not in job


def test_a_saved_layout_wins_and_prints_by_the_printers_font(monkeypatch):
    card = _switch(monkeypatch, "unit_qr", "picture", drawn=True, layout=True)
    job = printer_service.build_unit_qr_job(SERIAL, "АКБ-1", "05.12.2026", card)
    assert b"Q0,0,58,320\r" not in job


# ---------------------------------------------------------------------------
# N3: never cut, never a stopped table

# No space, no hyphen, far past any roll: the drawn engine cannot set it.
UNFITTABLE = "Ж" * 120


class _CollectingQueue:
    def __init__(self) -> None:
        self.jobs: list[dict] = []

    async def put(self, job: dict) -> None:
        self.jobs.append(job)
        pending = job.get("result")
        if pending is not None:
            pending.set_result(True)


@pytest.mark.asyncio
async def test_a_station_unit_run_never_fails_on_typography(monkeypatch):
    card = _switch(monkeypatch, "unit_qr", "picture", drawn=True, layout=False)
    queue = _CollectingQueue()
    monkeypatch.setattr(printer_service, "print_queue", queue)
    serials = ["0000000017", "0000000025"]

    run = await queue_unit_labels(
        None, serials, BatteryConfig(name=UNFITTABLE, norm=1), date(2026, 12, 5)
    )

    assert run.unprinted == []
    assert [job["title"] for job in queue.jobs] == serials
    for job, serial in zip(queue.jobs, serials, strict=True):
        # The card too long to draw printed by the text path, as before «НЛ-1b».
        assert b"Q0,0,58,320\r" not in job["ezpl"]
        assert job["ezpl"] == ezpl_items(
            [printer_service.unit_qr_label(serial, UNFITTABLE, "05.12.2026", card)],
            card,
            trailer=False,
        )


def test_an_unfittable_drawn_card_prints_by_the_text_path_and_keeps_the_fit_sentence(monkeypatch):
    card = _switch(monkeypatch, "battery_small", "picture", drawn=True, layout=False)
    text = PrinterRecord(
        **{**{n: getattr(card, n) for n in PrinterRecord.__slots__}, "print_mode": "text"}
    )
    name = "АКБ " + "Ж" * 60
    job = printer_service.generate_battery_ezpl_command(name, None, "11.2026", 1, card)
    assert job == printer_service.generate_battery_ezpl_command(name, None, "11.2026", 1, text)
    state, line = printer_service.name_fit_line("battery_small", "Ж" * 60, card)
    assert state in ("warn", "refused")
    if state == "warn":
        assert "Назва може не влізти" in line


def test_the_spec_sticker_keeps_its_refusal(monkeypatch):
    card = _switch(monkeypatch, "battery_spec", "picture", drawn=True, layout=False)
    state, line = printer_service.name_fit_line("battery_spec", UNFITTABLE, card)
    assert state == "refused" and "Не вміщується рядок" in line


def test_a_drawn_name_reports_its_lines_on_the_panel(monkeypatch):
    card = _switch(monkeypatch, "box", "picture", drawn=True, layout=False)
    assert printer_service.name_fit_line("box", "АКБ-1", card) == ("one", "65×20 - в один рядок")
    assert printer_service.name_fit_warning("box", "АКБ-1", card) is None


# ---------------------------------------------------------------------------
# One golden job per kind: every byte pinned on the roll the kind ships on

GOLDEN = {
    "battery_small": "91b2153f9a6f6f01afe35baf3d326182081e678fe95f823b1fd259fc4f8116de",
    "box": "fe25f7cea6798f75dba412f23c3ea9f07d92ca622900041f27a54c12deb5cdf3",
    "people": "8c4da56014e13402c7229a7f5fee966df6a6a4032207f5021f163a897210399c",
    "unit_qr": "a264e0300831340e791c60966fa412fce5ac587152272fbdef23353d0f549b5b",
    "badge": "f6aa95c86de7c287175c1845e1c08d25c1b0cf056c25f042c2bfdd6d4e1ce2e8",
}


def _golden_job(monkeypatch, kind: str) -> bytes:
    card = _switch(monkeypatch, kind, "picture", drawn=True, layout=False)
    if kind == "battery_small":
        return printer_service.generate_battery_ezpl_command(
            "АКБ-1", "1,95", "11.2026", 1, card, "кг"
        )
    if kind == "box":
        drawn = printer_service.drawn_or_none(
            kind, card, lambda: box_content("АКБ-1", 9, "11.2026")
        )
        assert drawn is not None
        return printer_service.picture_job(drawn.image, card)
    if kind == "people":
        return printer_service.generate_ezpl_command("12", "welder", 1, 1, card)[0]
    if kind == "unit_qr":
        return printer_service.build_unit_qr_job(SERIAL, "АКБ-1", "05.12.2026", card)
    return printer_service.badge_job("1" * 25, "Тест Друку", card)


@pytest.mark.parametrize("kind", sorted(GOLDEN))
def test_a_golden_job_per_kind(monkeypatch, kind):
    # Recomputed only on purpose: a new font, a new ladder, a change to how a
    # line or the code is placed, or to the envelope.
    job = _golden_job(monkeypatch, kind)
    assert hashlib.sha256(job).hexdigest() == GOLDEN[kind]


# ---------------------------------------------------------------------------
# The panel's switch («Малюнком»)


@pytest.mark.asyncio
async def test_the_switch_is_refused_while_the_printer_prints_by_its_font(db, make_worker):
    director = await make_worker(role="super_admin")
    with pytest.raises(ValidationError) as refused:
        await printer_admin_service.set_label_kind_drawn(db, "box", True, director)
    assert str(refused.value) == "Спершу перемкніть принтер на «Малюнок (рівні поля)»."
    assert registry.kind_drawn("box") is False


@pytest.mark.asyncio
async def test_the_switch_is_refused_while_a_saved_layout_prints(db, make_worker, monkeypatch):
    director = await make_worker(role="super_admin")
    await _picture_printer(db, director, "batteries")
    monkeypatch.setitem(layouts._layouts, ("box", 65, 20), layouts.LayoutRecord(3, ()))
    with pytest.raises(ValidationError) as refused:
        await printer_admin_service.set_label_kind_drawn(db, "box", True, director)
    assert str(refused.value) == "Діє збережений макет - він друкується шрифтом принтера."


async def _picture_printer(db, director, code: str) -> None:
    from tests.test_printer_admin import PrinterPatch

    await printer_admin_service.update_printer(
        db, code, PrinterPatch(print_mode="picture"), director
    )


@pytest.mark.asyncio
async def test_the_switch_turns_on_and_off_and_is_journalled(db, make_worker):
    director = await make_worker(role="super_admin")
    await _picture_printer(db, director, "batteries")

    on = await printer_admin_service.set_label_kind_drawn(db, "box", True, director)
    assert on["drawn"] is True and on["layout_active"] is False
    assert registry.kind_drawn("box") is True
    assert printer_service.drawn_kind("box", registry.printer_for_kind("box")) is True

    off = await printer_admin_service.set_label_kind_drawn(db, "box", False, director)
    assert off["drawn"] is False and registry.kind_drawn("box") is False

    journal = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == director.full_name
                )
            )
        )
        .scalars()
        .all()
    )
    assert any("друкуються малюнком" in line for line in journal)
    assert any("друкуються шрифтом принтера" in line for line in journal)


@pytest.mark.asyncio
async def test_the_panel_lists_each_kinds_switch(db):
    data = await printer_admin_service.list_printers(db)
    kinds = {k["code"]: k for k in data["label_kinds"]}
    assert kinds["battery_spec"]["drawn"] is True
    assert kinds["box"]["drawn"] is False and kinds["box"]["layout_active"] is False


@pytest.mark.asyncio
async def test_the_route_needs_manage_printers_and_answers_the_reason(
    client, make_worker, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="3100021")
    refused = await client.put(
        "/api/v1/admin/label-kinds/box/drawn", json={"drawn": True}, headers=auth_cookie(boss)
    )
    assert refused.status_code == 422
    assert refused.json()["detail"] == "Спершу перемкніть принтер на «Малюнок (рівні поля)»."
    worker = await make_worker(role="sub_admin", tg_chat_id="3100022")
    forbidden = await client.put(
        "/api/v1/admin/label-kinds/box/drawn", json={"drawn": False}, headers=auth_cookie(worker)
    )
    assert forbidden.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", printer_service.PICTURE_TEST_KINDS)
async def test_a_test_print_per_kind_is_one_drawn_sticker(monkeypatch, kind):
    queue = _CollectingQueue()
    monkeypatch.setattr(printer_service, "print_queue", queue)
    monkeypatch.setattr(
        printer_service,
        "probe_printer",
        lambda *_: {"state": printer_service.PROBE_SERIAL, "device": "/dev/godex_x"},
    )
    code = registry.BUILTIN_LABEL_KINDS[kind].printer_code
    await printer_service.queue_test_print(None, code, picture=True, kind=kind)
    [job] = queue.jobs
    assert job["ezpl"].count(b"Q0,0,") == 1
    assert "малюнком" in job["title"]


@pytest.mark.asyncio
async def test_a_kind_test_needs_the_picture_test():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as refused:
        await printer_service.queue_test_print(None, "spec", kind="unit_qr")
    assert refused.value.status_code == 422


@pytest.mark.asyncio
async def test_a_drawn_kinds_preview_is_the_picture_and_says_so(monkeypatch):
    import io
    from types import SimpleNamespace

    request = SimpleNamespace(
        kind="people", worker_code="12", role="welder", trainee_number=None, start_from=3
    )
    _switch(monkeypatch, "people", "picture", drawn=True, layout=False)
    png, exact = await printer_service.render_label_preview_exact(None, request)
    assert exact is True
    with Image.open(io.BytesIO(png)) as shown:
        picture = shown.convert("1").resize((240, 160), Image.Resampling.NEAREST)
    drawn = draw_once(people_content("Св_12", 3), 240, 160).image
    assert ImageChops.difference(picture.convert("L"), drawn.convert("L")).getbbox() is None

    _switch(monkeypatch, "people", "picture", drawn=False, layout=False)
    _, exact = await printer_service.render_label_preview_exact(None, request)
    assert exact is False
