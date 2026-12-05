"""The drawn sticker («НЛ-1a»): the server draws the spec sticker, the printer burns the picture.

The bench (18–19.11.2026) showed what the resident fonts do to a sticker laid
out by a fixed cell: uneven side margins, a ragged value column, an article
running into the edge. The owner took proof 2 of the drawn look. These tests
hold that look to its numbers on the plant's three rolls, for sample cards
chosen to push it — a short one, a long one, capitals and digits only, and
Ukrainian with «Щ» and «Ї» — and hold the bytes to the envelope the printers
already take.
"""

import hashlib
import io
import itertools

import pytest
from fastapi import HTTPException
from PIL import Image, ImageChops, ImageDraw

from core import printer_registry as registry
from core.printer_registry import PrinterRecord, ezpl_setup
from services import printer_service
from services.label_draw import (
    BOLD_FONT_FILE,
    BOLD_FONT_SHA256,
    FONT_FILE,
    FONT_SHA256,
    GUTTER_SHARE,
    MARGIN,
    MIN_ONE_LINE_TITLE,
    SIZE_LADDER,
    StickerContent,
    draw_spec,
    draw_sticker,
    face,
    one_line_title_sentence,
    overflow_sentence,
    picture_job,
    spec_picture_job,
    title_splits,
)
from services.label_render import (
    EZPL_TRAILER,
    LabelOverflowError,
    LabelRow,
    TitleSetting,
    TitleSettingError,
    mono_rows,
    qr_matrix,
)

# The plant's rolls: the spec machine, the batteries machine, the people machine.
ROLLS = {"58x40": (58, 40), "65x20": (65, 20), "30x20": (30, 20)}

CARDS = {
    "short": ("АКБ-1", [("Напруга", "12 В")]),
    "long": (
        "PRO-6S3P-21700-EVE50E-01 (стрлк)",
        [
            ("Напруга", "21,6 В"),
            ("Ємність", "15 А·год"),
            ("Вага", "1,95 кг"),
            ("Дата виробництва", "11.2026"),
        ],
    ),
    "capitals": ("PRO-16S10P-21700-EVE50E-WWWW", [("НАПРУГА", "59,2 В"), ("ЄМНІСТЬ", "500 А")]),
    "ukrainian": (
        "Щука Ї-200 Ґанок",
        [("Щільність", "Їжак у ґрунті"), ("Вага", "3 кг"), ("Ємність", "Щ ї №·’")],
    ),
}


def printer(roll: str, invert: bool = False) -> PrinterRecord:
    width, height = ROLLS[roll]
    return PrinterRecord(
        "spec",
        "Великі наклейки",
        "254607F6",
        "MOCK",
        width,
        height,
        3,
        12,
        4,
        graphic_invert=invert,
        print_mode="picture",
    )


def rows_of(pairs: list[tuple[str, str]]) -> list[LabelRow]:
    return [LabelRow(caption, value) for caption, value in pairs]


def ink_box(image: Image.Image) -> tuple[int, int, int, int]:
    box = ImageChops.invert(image.convert("L")).getbbox()
    assert box is not None, "the sticker carries no ink"
    return box


def drawn_or_refused(card: str, roll: str):
    title, pairs = CARDS[card]
    try:
        return draw_spec(title, rows_of(pairs), printer(roll))
    except LabelOverflowError:
        return None


CASES = list(itertools.product(CARDS, ROLLS))


def test_the_font_is_the_file_the_look_was_approved_in():
    # A different file draws different dots on the roll; the pin turns that
    # into this failure instead of a quiet change at the plant.
    assert hashlib.sha256(FONT_FILE.read_bytes()).hexdigest() == FONT_SHA256
    assert hashlib.sha256(BOLD_FONT_FILE.read_bytes()).hexdigest() == BOLD_FONT_SHA256
    assert BOLD_FONT_FILE.parent == FONT_FILE.parent
    assert (FONT_FILE.parent / "OFL.txt").is_file(), "the licence ships beside the font"


def test_the_look_is_bench_proof_two():
    # The owner took the paper of proof 2 (18.11.2026): a bold title over
    # regular rows of one narrow width, the gutter and the line gap each half
    # the size, 1,4 gaps after the title.
    drawn = draw_spec(*_long(), printer("58x40"))
    layout = drawn.layout
    assert GUTTER_SHARE == 0.5
    assert layout.gap == round(layout.size * 0.5)
    title = next(line for line in layout.lines if line.role == "title")
    first_row = next(line for line in layout.lines if line.role == "caption")
    assert first_row.baseline - title.baseline == layout.cap_height + round(layout.gap * 1.4)
    # The title is drawn in the bold cut: redrawing it in the regular cut
    # leaves ink on the sticker that the regular letters do not cover.
    alone = Image.new("1", drawn.image.size, 1)
    draw = ImageDraw.Draw(alone)
    draw.fontmode = "1"
    draw.text(
        (title.x, title.baseline),
        title.text,
        font=face(layout.size, bold=True),
        fill=0,
        anchor="ls",
    )
    band = (0, 0, drawn.image.width, first_row.baseline - layout.cap_height - 1)
    assert ImageChops.difference(alone.crop(band), drawn.image.crop(band)).getbbox() is None
    regular = face(layout.size)
    bold = face(layout.size, bold=True)
    assert bold.getlength(title.text) > regular.getlength(title.text)


def test_every_sample_card_fits_the_spec_roll():
    # The spec machine's 58 x 40 is what this sticker is for: nothing refused there.
    for card in CARDS:
        assert drawn_or_refused(card, "58x40") is not None, card


@pytest.mark.parametrize(("card", "roll"), CASES)
def test_the_ink_keeps_two_millimetres_from_every_edge(card, roll):
    drawn = drawn_or_refused(card, roll)
    if drawn is None:
        pytest.skip("refused on this roll: the refusal is tested on its own")
    width, height = drawn.image.size
    left, top, right, bottom = ink_box(drawn.image)
    assert left >= MARGIN and top >= MARGIN
    assert width - right >= MARGIN and height - bottom >= MARGIN


@pytest.mark.parametrize(("card", "roll"), CASES)
def test_the_block_stands_in_the_middle_both_ways(card, roll):
    drawn = drawn_or_refused(card, roll)
    if drawn is None:
        pytest.skip("refused on this roll")
    width, height = drawn.image.size
    left, _, right, _ = ink_box(drawn.image)
    # Across by the ink, within a dot.
    assert abs(left - (width - right)) <= 1
    # Down by the cap-to-baseline box the layout records, within a dot.
    _, box_top, _, box_bottom = drawn.layout.block
    assert abs(box_top - (height - box_bottom)) <= 1


@pytest.mark.parametrize(("card", "roll"), CASES)
def test_every_value_starts_at_one_x(card, roll):
    drawn = drawn_or_refused(card, roll)
    if drawn is None:
        pytest.skip("refused on this roll")
    values = [line for line in drawn.layout.lines if line.role == "value"]
    captions = [line for line in drawn.layout.lines if line.role == "caption"]
    assert values and {line.x for line in values} == {drawn.layout.value_x}
    assert len({line.x for line in captions}) == 1, "captions flush left"
    assert all(line.text.endswith(":") for line in captions)


@pytest.mark.parametrize(("card", "roll"), CASES)
def test_neighbouring_lines_never_touch(card, roll):
    drawn = drawn_or_refused(card, roll)
    if drawn is None:
        pytest.skip("refused on this roll")
    image = drawn.image
    baselines = sorted({line.baseline for line in drawn.layout.lines})
    # The ink of each line, cut halfway between baselines would merge them, so
    # measure each line's own band from the text drawn on it.
    bands = []
    for baseline in baselines:
        texts = [line for line in drawn.layout.lines if line.baseline == baseline]
        alone = Image.new("1", image.size, 1)
        draw = ImageDraw.Draw(alone)
        draw.fontmode = "1"
        for line in texts:
            draw.text(
                (line.x, line.baseline),
                line.text,
                font=face(drawn.layout.size, bold=line.role == "title"),
                fill=0,
                anchor="ls",
            )
        _, top, _, bottom = ink_box(alone)
        bands.append((top, bottom))
    for (_, above_bottom), (below_top, _) in itertools.pairwise(bands):
        assert below_top - above_bottom >= 2


def test_one_size_and_the_gap_is_half_of_it():
    drawn = draw_spec(*_long(), printer("58x40"))
    layout = drawn.layout
    assert layout.size in SIZE_LADDER
    assert layout.gap == round(layout.size * 0.5)
    pitches = {
        b - a
        for a, b in itertools.pairwise(
            sorted({line.baseline for line in layout.lines if line.role != "title"})
        )
    }
    assert pitches == {layout.cap_height + layout.gap}


def _long():
    title, pairs = CARDS["long"]
    return title, rows_of(pairs)


def test_the_plant_article_stays_on_one_line_on_its_own_roll():
    drawn = draw_spec(*_long(), printer("58x40"))
    titles = [line.text for line in drawn.layout.lines if line.role == "title"]
    assert titles == ["PRO-6S3P-21700-EVE50E-01 (стрлк)"]
    assert drawn.layout.size >= MIN_ONE_LINE_TITLE


def test_an_article_that_does_not_fit_a_line_at_the_floor_is_refused_never_broken():
    # «НЛ-1b» correction round: the article is one token. On 30 × 20 this one
    # used to come out as «PRO-16S10P-» / «21700-EVE50E-WWWW»; now it is refused
    # (the spec sticker's 422; every other kind prints by the text path, N3).
    title, pairs = CARDS["capitals"]
    with pytest.raises(LabelOverflowError):
        draw_spec(title, rows_of(pairs), printer("30x20"))


def test_what_follows_the_article_wraps_at_a_space_and_the_article_stays_whole():
    title = "PRO-6S3P-21700-EVE50E-01 (стрлк) для дрона-розвідника, посилена"
    drawn = draw_spec(title, [LabelRow("Напруга", "21,6 В")], printer("65x20"))
    titles = [line.text for line in drawn.layout.lines if line.role == "title"]
    assert len(titles) == 2
    assert titles[0].split(" ")[0] == "PRO-6S3P-21700-EVE50E-01"
    assert " ".join(titles) == title


def test_the_cards_break_is_kept():
    drawn = draw_spec("Акумулятор PRO 48 В", [], printer("58x40"), TitleSetting(break_after=2))
    titles = [line.text for line in drawn.layout.lines if line.role == "title"]
    assert titles == ["Акумулятор PRO", "48 В"]


def test_a_smaller_font_on_the_card_means_one_line_down_to_the_floor():
    title, pairs = CARDS["capitals"]
    # The same card that breaks in two when automatic is refused on one line:
    # the card asked for one line, and the look never cuts a line. The refusal
    # names the setting on the card, because that is where the repair is.
    with pytest.raises(TitleSettingError) as refused:
        draw_spec(title, rows_of(pairs), printer("30x20"), TitleSetting(font="C"))
    assert str(refused.value) == (
        f"Артикул «{title}» не вміщується в один рядок: у картці виробу в «Артикул на "
        "наклейці» оберіть «Автоматично» або перенесення на другий рядок — або оберіть "
        "більшу наклейку"
    )
    assert str(refused.value) == one_line_title_sentence(title)
    drawn = draw_spec(title, rows_of(pairs), printer("58x40"), TitleSetting(font="C"))
    assert [line.text for line in drawn.layout.lines if line.role == "title"] == [title]


def test_a_sticker_that_cannot_fit_is_refused_by_name_and_not_cut():
    with pytest.raises(LabelOverflowError) as refused:
        draw_spec("ДУЖЕДОВГАНАЗВАБЕЗЖОДНОГОПРОБІЛУЧИДЕФІСА", [], printer("30x20"))
    assert str(refused.value) == overflow_sentence("ДУЖЕДОВГАНАЗВАБЕЗЖОДНОГОПРОБІЛУЧИДЕФІСА")
    assert "скоротіть його або оберіть більшу наклейку" in str(refused.value)


def test_the_break_points_are_spaces_after_the_article_never_a_hyphen():
    assert title_splits("PRO-6S3P 01 для-дрона") == [
        ("PRO-6S3P", "01 для-дрона"),
        ("PRO-6S3P 01", "для-дрона"),
    ]
    assert title_splits("PRO-6S3P-21700") == []
    assert title_splits("АКБ") == []


def test_a_qr_stands_on_whole_dots_inside_its_quiet_zone_and_reads_back():
    data = "0000002808"
    drawn = draw_sticker(StickerContent("№ 2808", (), qr=data), 464, 320)
    box = drawn.layout.qr
    assert box is not None and box.module >= 4
    matrix = qr_matrix(data)
    assert box.side == len(matrix) * box.module
    image = drawn.image
    # Read back module by module from the centre of each cell.
    half = box.module // 2
    read = [
        [
            image.getpixel((box.x + col * box.module + half, box.y + row * box.module + half)) == 0
            for col in range(len(matrix))
        ]
        for row in range(len(matrix))
    ]
    assert read == matrix
    # Four modules of white round it, text included.
    quiet = 4 * box.module
    zone = image.crop(
        (box.x - quiet, box.y - quiet, box.x + box.side + quiet, box.y + box.side + quiet)
    )
    symbol = image.crop((box.x, box.y, box.x + box.side, box.y + box.side))
    blank = Image.new("1", zone.size, 1)
    blank.paste(symbol, (quiet, quiet))
    assert ImageChops.difference(zone.convert("L"), blank.convert("L")).getbbox() is None


def test_identical_stickers_are_drawn_once():
    first = draw_spec(*_long(), printer("58x40"))
    again = draw_spec(*_long(), printer("58x40"))
    assert first is again


def test_the_job_is_the_envelope_one_picture_and_the_trailer():
    spec = printer("58x40")
    drawn = draw_spec(*_long(), spec)
    job = picture_job(drawn.image, spec, copies=1)
    setup = ezpl_setup(spec, copies=1).encode("ascii")
    header = b"Q0,0,58,320\r"
    assert job.startswith(setup + b"^L\r\n" + header)
    assert job.endswith(b"\r\nE\r\n" + EZPL_TRAILER)
    # The envelope plus ceil(w / 8) x h bytes of picture, and nothing else.
    framing = len(setup) + len(b"^L\r\n") + len(header) + len(b"\r\nE\r\n") + len(EZPL_TRAILER)
    assert len(job) == framing + (464 + 7) // 8 * 320


def test_copies_are_a_count_and_the_trailer_feeds_once():
    spec = printer("58x40")
    job = spec_picture_job(*_long(), spec, copies=5)
    assert job.startswith(ezpl_setup(spec, copies=5).encode("ascii"))
    assert job.count(b"Q0,0,") == 1, "one picture, not five"
    assert job.endswith(b"E\r\n^P1\r\n" + EZPL_TRAILER)


def test_a_set_bit_is_ink_unless_the_card_says_otherwise():
    straight = printer("58x40")
    drawn = draw_spec(*_long(), straight)
    raw, _ = mono_rows(drawn.image, set_bit_is_black=True)
    plain = picture_job(drawn.image, straight)
    inverted = picture_job(drawn.image, printer("58x40", invert=True))
    assert raw in plain and raw not in inverted


# The head of the job for a 10 x 10 mm card, byte for byte, up to the picture.
TINY_HEAD = (
    b"^G1\r\n^Q10,2,0\r\n^W10\r\n^H10\r\n^P1\r\n^S3\r\n^XSET,CODEPAGE,16\r\n^AD\r\n"
    b"^L\r\nQ0,0,10,80\r"
)
# The picture rows of `test_a_tiny_golden_job`. Recomputed only on purpose:
# a new font file, a new size ladder, or a change to how a line is placed.
GOLDEN_TINY_SHA256 = "4362f4f1096dcfc46903079701a0083e70813da4583ea1e3a9b71f6f3283682f"


def test_a_tiny_golden_job():
    # A 10 x 10 mm sticker that holds «1»: every byte of the job pinned, so a
    # change to the envelope, the packing or the drawing is a diff to read.
    tiny = PrinterRecord("t", "Т", "S", "MOCK", 10, 10, 2, 10, 3, print_mode="picture")
    job = picture_job(draw_sticker(StickerContent("1"), 80, 80).image, tiny)
    assert job.startswith(TINY_HEAD)
    raw = job[len(TINY_HEAD) : len(TINY_HEAD) + 10 * 80]
    assert job[len(TINY_HEAD) + 10 * 80 :] == b"\r\nE\r\n" + EZPL_TRAILER
    assert hashlib.sha256(raw).hexdigest() == GOLDEN_TINY_SHA256


# ---------------------------------------------------------------------------
# The print path and the preview, switched by `printers.print_mode`


class _CollectingQueue:
    def __init__(self) -> None:
        self.jobs: list[dict] = []

    async def put(self, job: dict) -> None:
        self.jobs.append(job)
        pending = job.get("result")
        if pending is not None:
            pending.set_result(True)


def _picture_spec(monkeypatch, roll: str = "58x40") -> None:
    monkeypatch.setitem(registry._printers, "spec", printer(roll))


@pytest.mark.asyncio
async def test_the_spec_job_is_a_picture_when_the_printer_is_switched(monkeypatch):
    _picture_spec(monkeypatch)
    job = await printer_service._render_job(*_long(), registry.printer_for("spec"), 3)
    assert b"Q0,0,58,320\r" in job and b"AD," not in job.split(b"^L\r\n")[1]
    assert job.startswith(ezpl_setup(registry.printer_for("spec"), copies=3).encode("ascii"))


@pytest.mark.asyncio
async def test_the_spec_job_stays_text_by_default():
    spec = registry.printer_for("spec")
    assert spec.print_mode == "text"
    job = await printer_service._render_job(*_long(), spec, 1)
    assert b"Q0,0," not in job and b"AD," in job


@pytest.mark.asyncio
async def test_an_overflowing_picture_is_a_422_with_the_sentence(monkeypatch):
    _picture_spec(monkeypatch, "30x20")
    with pytest.raises(HTTPException) as refused:
        await printer_service._render_job(
            "ДУЖЕДОВГАНАЗВАБЕЗЖОДНОГОПРОБІЛУЧИДЕФІСА", [], registry.printer_for("spec"), 1
        )
    assert refused.value.status_code == 422
    assert "Не вміщується рядок" in refused.value.detail


def test_the_preview_is_exact_only_for_a_drawn_sticker(monkeypatch):
    assert printer_service.preview_is_exact("battery_spec") is False
    _picture_spec(monkeypatch)
    assert printer_service.preview_is_exact("battery_spec") is True
    assert printer_service.preview_is_exact("box") is False
    assert printer_service.preview_is_exact("people") is False


@pytest.mark.asyncio
async def test_the_picture_preview_is_the_drawn_sticker(db, monkeypatch):
    from api.routers.print import LabelPreviewRequest

    _picture_spec(monkeypatch)
    title, pairs = CARDS["long"]
    request = LabelPreviewRequest(
        kind="battery_spec",
        title=title,
        lines=[{"label": caption, "value": value} for caption, value in pairs],
    )
    png = await printer_service.render_label_preview(db, request)
    with Image.open(io.BytesIO(png)) as shown:
        picture = shown.convert("1").resize((464, 320), Image.Resampling.NEAREST)
    drawn = draw_spec(title, rows_of(pairs), registry.printer_for("spec")).image
    assert ImageChops.difference(picture.convert("L"), drawn.convert("L")).getbbox() is None


@pytest.mark.asyncio
async def test_the_picture_test_print_is_one_drawn_sticker(monkeypatch):
    queue = _CollectingQueue()
    monkeypatch.setattr(printer_service, "print_queue", queue)
    monkeypatch.setattr(
        printer_service,
        "probe_printer",
        lambda *_: {"state": printer_service.PROBE_SERIAL, "device": "/dev/godex_x"},
    )

    await printer_service.queue_test_print(None, "spec", picture=True)

    [job] = queue.jobs
    assert job["ezpl"].count(b"Q0,0,") == 1 and job["ezpl"].endswith(EZPL_TRAILER)
    assert "малюнком" in job["title"]


@pytest.mark.asyncio
async def test_the_picture_test_print_fits_the_narrowest_roll(monkeypatch):
    queue = _CollectingQueue()
    monkeypatch.setattr(printer_service, "print_queue", queue)
    monkeypatch.setattr(
        printer_service,
        "probe_printer",
        lambda *_: {"state": printer_service.PROBE_SERIAL, "device": "/dev/godex_people"},
    )
    await printer_service.queue_test_print(None, "people", picture=True)
    [job] = queue.jobs
    assert b"Q0,0,30,160\r" in job["ezpl"]


@pytest.mark.asyncio
async def test_one_test_at_a_time():
    with pytest.raises(HTTPException) as refused:
        await printer_service.queue_test_print(None, "spec", ruler=True, picture=True)
    assert refused.value.status_code == 422


@pytest.mark.asyncio
async def test_the_preview_route_says_whether_the_picture_is_the_sticker(
    client, db, make_worker, auth_cookie, monkeypatch
):
    boss = await make_worker(role="super_admin")
    body = {"kind": "battery_spec", "title": "АКБ-1", "lines": [{"label": "Вага", "value": "3"}]}

    approximate = await client.post("/api/v1/print/preview", json=body, headers=auth_cookie(boss))
    assert approximate.status_code == 200
    assert approximate.headers["X-Label-Exact"] == "0"

    _picture_spec(monkeypatch)
    exact = await client.post("/api/v1/print/preview", json=body, headers=auth_cookie(boss))
    assert exact.status_code == 200
    assert exact.headers["X-Label-Exact"] == "1"
