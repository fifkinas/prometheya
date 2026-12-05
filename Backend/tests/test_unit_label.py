"""The unit label: a QR of the bare serial, laid out for the roll it goes to («З-2»).

Nothing here needs a printer or a database. The bytes are the assertion: the
native job must carry the ten digits in the `W` command and nothing else in it,
the bitmap job must carry the same modules as a `Q` picture while the text
stays spelled, and the layout must come from the card the `unit_qr` kind
resolves to — the spec roll gets the full label, the battery roll the compact
one and the badge roll the tight one, without anybody choosing.
"""

import re
from datetime import date

import pytest
from fastapi import HTTPException

import core.printer_registry as registry
import services.printer_service as ps
from core.printer_registry import (
    BUILTIN_LABEL_KINDS,
    BUILTIN_PRINTERS,
    LabelKindRecord,
    PrinterRecord,
    ezpl_setup,
)
from core.serials import mint_serial, serial_is_wellformed
from database.models import BatteryConfig
from services.label_render import (
    CELL_H,
    CELL_W,
    DOTS_PER_MM,
    MARGIN_MM,
    QR_EC,
    QR_INPUT_MODES_TRIED,
    QR_INPUT_NUMERIC,
    QR_MASK,
    QR_MODE,
    QR_QUIET_MODULES,
    QR_TYPE,
    UNIT_QR_BITMAP,
    UNIT_QR_NATIVE,
    LabelOverflowError,
    LabelRow,
    QrItem,
    TextItem,
    ezpl_items,
    qr_matrix,
    unit_qr_items,
    unit_serial_line,
)
from services.printer_service import (
    PROBE_SERIAL,
    TEST_UNIT_SERIAL,
    _build_label_job,
    _build_test_print,
    box_items,
    build_unit_qr_job,
    generate_battery_ezpl_command,
    generate_ezpl_command,
    label_kind_for_job,
    printer_for_job,
    queue_test_print,
    render_unit_qr_job,
)
from services.unit_labels import queue_unit_labels

SERIAL = mint_serial(1)
# «З-12»: the line a person reads is the short form; the symbol keeps SERIAL.
LINE = "№ 18"
ARTICLE = "PRO-6S3P-21700-EVE50E-01"
DAY = "11.09.2026"
SPEC = BUILTIN_PRINTERS["spec"]
SMALL = BUILTIN_PRINTERS["batteries"]
BADGE = BUILTIN_PRINTERS["people"]  # 30x20, the roll the owner chose for the unit label
CRLF = b"\r\n"
TRAILER = b"^L\r\nAD,1,1,1,1,0,0, \r\nE\r\n"


def _native_qr(job: bytes, input_mode: str = QR_MODE) -> list[re.Match]:
    head = f"{input_mode},{QR_TYPE},{QR_EC},{QR_MASK},".encode("ascii")
    pattern = rb"W(\d+),(\d+)," + re.escape(head) + rb"(\d+),(\d+),0\r\n([^\r\n]*)\r\n"
    return list(re.finditer(pattern, job))


def _text_rows(job: bytes) -> list[str]:
    return [
        line
        for line in job.decode("cp1251", errors="strict").split("\r\n")
        if line.startswith("AD,")
    ]


def _inside(items, printer: PrinterRecord) -> None:
    margin = MARGIN_MM * DOTS_PER_MM
    right = printer.width_mm * DOTS_PER_MM - margin
    bottom = printer.height_mm * DOTS_PER_MM - margin
    for item in items:
        if isinstance(item, QrItem):
            side = len(qr_matrix(item.data)) * item.mul
            width = height = side
        else:
            width = len(item.text) * CELL_W * item.mult
            height = CELL_H * item.mult
        assert item.x >= margin and item.y >= margin, item
        assert item.x + width <= right and item.y + height <= bottom, item


def test_the_native_label_carries_the_bare_serial_in_the_qr_command():
    job = build_unit_qr_job(SERIAL, ARTICLE, DAY, SPEC, UNIT_QR_NATIVE)

    [qr] = _native_qr(job)
    # The bare ten digits, and the length field agreeing with them: a wedge
    # scanner types exactly what the symbol holds into the station's input.
    assert qr.group(5) == SERIAL.encode("ascii")
    assert int(qr.group(4)) == 10
    rows = _text_rows(job)
    assert any(row.endswith("," + LINE) for row in rows)
    assert not any(row.endswith("," + SERIAL) for row in rows)
    assert any(row.endswith("," + ARTICLE) for row in rows)
    assert any(row.endswith("," + DAY) for row in rows)
    assert not re.search(Q_HEADER, job)


def test_the_payload_is_sent_in_the_numeric_data_mode():
    # Ten ASCII digits, always: numeric is the one data mode whose framing of
    # them is not in question, so production labels use it.
    assert QR_MODE == QR_INPUT_NUMERIC
    assert QR_INPUT_MODES_TRIED[0] == QR_MODE
    assert _native_qr(build_unit_qr_job(SERIAL, ARTICLE, DAY, SPEC, UNIT_QR_NATIVE), QR_MODE)


def test_the_unit_label_rides_the_proven_envelope_without_its_trailing_label():
    """«М-15», 19.09.2026: the setup block stays, the trailing label goes.

    That trailer is a whole `^L…E` block, so the printer draws it and feeds
    it. With one job per serial it is one blank label per printed one, which
    is what a run of five put on the floor on 19.09.2026 — printed, blank,
    printed, blank. The four older kinds keep theirs
    (`test_the_older_kinds_keep_the_trailing_label`).
    """
    job = build_unit_qr_job(SERIAL, ARTICLE, DAY, SPEC, UNIT_QR_NATIVE)

    assert job.startswith(ezpl_setup(SPEC).encode("ascii"))
    assert not job.endswith(TRAILER)
    assert TRAILER not in job
    assert job.count(b"^L\r\n") == 1
    assert job.endswith(b"E\r\n")


def test_the_older_kinds_keep_the_trailing_label():
    """The four kinds that have always carried it are byte-pinned on the plant.

    Nothing in the repository says what the trailer was for — the run that
    «deviated from the envelope and printed nothing» was the `GW` bitmap of
    21.08.2026 — so it comes off the label that measured the cost, and off
    nothing else until a machine is watched without it.
    """
    badge, _ = generate_ezpl_command("021", "solderer", 2, printer=BADGE)
    battery = generate_battery_ezpl_command(ARTICLE, "12,5", DAY, 1, SMALL, "кг")
    box = ezpl_items([box_items(ARTICLE, 9, "09.2026")] * 2, SMALL)
    spec = _build_label_job("Заголовок", [LabelRow("Поле", "Значення")], SPEC, 1)

    for kind, job in (
        ("people", badge),
        ("battery_small", battery),
        ("box", box),
        ("battery_spec", spec),
    ):
        assert job.endswith(TRAILER), (kind, job[-40:])


# The picture command since «Ж-1g»: the GoDEX EZPL manual's `Q`, four numbers
# and a CR alone before the raw rows (`label_render._graphic_command`).
Q_HEADER = rb"\r\nQ(\d+),(\d+),(\d+),(\d+)\r"


def _q(job: bytes) -> tuple[int, int, int, int, bytes]:
    match = re.search(Q_HEADER, job)
    assert match, "no Q command in a bitmap job"
    x, y, per_row, height = (int(group) for group in match.groups())
    raw = job[match.end() : match.end() + per_row * height]
    assert job[match.end() + per_row * height :].startswith(b"\r\n")
    assert raw[0] != 0x0A, "an LF first could be read as the end of the command line"
    return x, y, per_row, height, raw


@pytest.mark.parametrize(("printer", "mul"), [(SPEC, 8), (SMALL, 6)])
def test_the_bitmap_label_draws_the_same_modules_and_keeps_the_text_spelled(printer, mul):
    job = build_unit_qr_job(SERIAL, ARTICLE, DAY, printer, UNIT_QR_BITMAP)

    assert not _native_qr(job)
    _x, _y, per_row, height, raw = _q(job)
    matrix = qr_matrix(SERIAL)
    side = len(matrix) * mul
    assert height == side
    assert per_row == (side + 7) // 8

    # Module by module: a set bit is ink on a card with graphic_invert off.
    def ink(row: int, column: int) -> bool:
        return bool(raw[row * per_row + column // 8] & (0x80 >> (column % 8)))

    for r, cells in enumerate(matrix):
        for c, dark in enumerate(cells):
            assert ink(r * mul + mul // 2, c * mul + mul // 2) == dark, (r, c)
    # The padding past the symbol's right edge is paper, not a black stripe
    # (126 dots on the battery roll leave two bits over in every row).
    for row in range(height):
        for column in range(side, per_row * 8):
            assert not ink(row, column), (row, column)

    # The serial a person reads is still an `A` command, whichever way the
    # symbol went.
    assert b"," + LINE.encode("cp1251") + b"\r\n" in job


def test_the_render_mode_is_read_from_the_environment_at_render_time(monkeypatch):
    monkeypatch.setenv("UNIT_QR_RENDER", "bitmap")
    assert re.search(Q_HEADER, build_unit_qr_job(SERIAL, ARTICLE, DAY, SPEC))

    monkeypatch.setenv("UNIT_QR_RENDER", "native")
    assert _native_qr(build_unit_qr_job(SERIAL, ARTICLE, DAY, SPEC))

    monkeypatch.delenv("UNIT_QR_RENDER")
    assert _native_qr(build_unit_qr_job(SERIAL, ARTICLE, DAY, SPEC)), "native is the default"

    # A typo prints natively rather than stopping every unit label in the plant.
    monkeypatch.setenv("UNIT_QR_RENDER", "bitmapp")
    assert _native_qr(build_unit_qr_job(SERIAL, ARTICLE, DAY, SPEC))


def test_the_layout_switches_with_the_roll():
    full = unit_qr_items(SERIAL, ARTICLE, DAY, SPEC, UNIT_QR_NATIVE)
    compact = unit_qr_items(SERIAL, ARTICLE, DAY, SMALL, UNIT_QR_NATIVE)

    # 58x40: the symbol, the serial and the date beside it, the article under it.
    assert [type(item) for item in full] == [QrItem, TextItem, TextItem, TextItem]
    assert [item.text for item in full[1:]] == [LINE, DAY, ARTICLE]
    # 65x20: the symbol and the serial, nothing else — «З-0»'s third option.
    assert [type(item) for item in compact] == [QrItem, TextItem]
    assert compact[1].text == LINE
    # The symbol never shrinks to make room for text: the battery roll's height
    # gives it 6 dots a module, and a line under it would have cost two of them.
    assert full[0].mul == 8
    assert compact[0].mul == 6
    _inside(full, SPEC)
    _inside(compact, SMALL)


def test_the_badge_roll_prints_the_symbol_alone():
    """«М-16», 19.09.2026: on 30x20 the unit label is the symbol and nothing else.

    The owner chose the badge roll for the unit label, then asked for the
    digits off it. Dropping them buys the symbol no dots: a multiplier of 6
    puts 126 dots of ink into 160 of label height and leaves 17 on each side,
    2.8 modules against the four a scanner is promised, so the ladder still
    stops at 5. What the change costs is named in `unit_qr_items` — a scuffed
    code cannot be read into «Ввести серійний номер вручну», and the serial
    is then found in the run's list, on the station or in `label_runs`.
    """
    items = unit_qr_items(SERIAL, ARTICLE, DAY, BADGE, UNIT_QR_NATIVE)

    assert [type(item) for item in items] == [QrItem]
    # 0.625 mm modules — a 13.1 mm symbol, above the 0.5 mm floor `QR_MIN_MUL`
    # names as the smallest a handheld wedge scanner reads reliably.
    assert items[0].mul == 5
    _inside(items, BADGE)

    # The quiet zone is what the digits were traded against, so it is pinned:
    # four clear modules on every side, counted against the whole label — the
    # label's own margin is quiet zone too.
    side = len(qr_matrix(SERIAL)) * items[0].mul
    quiet = QR_QUIET_MODULES * items[0].mul
    assert items[0].x >= quiet
    assert items[0].y >= quiet
    assert items[0].x + side + quiet <= BADGE.width_mm * DOTS_PER_MM
    assert items[0].y + side + quiet <= BADGE.height_mm * DOTS_PER_MM


def test_a_roll_too_small_for_the_symbol_is_refused():
    """26 x 14 mm is under the floor, and the sentence is the one on the station."""
    tiny = PrinterRecord("tiny", "Тестовий рулон", "MOCKTINY", "MOCK", 26, 14, 2, 12, 4)

    with pytest.raises(LabelOverflowError) as refusal:
        unit_qr_items(SERIAL, ARTICLE, DAY, tiny, UNIT_QR_NATIVE)

    assert "Наклейка занадто мала для друку" in str(refusal.value)


def test_the_bigger_rolls_cannot_move_because_of_the_badge_roll():
    """The tight layout is reached only after the other two are impossible.

    These are the bytes three Godex printed before «М-14» and must print after
    it: the tier is an `else` branch of a refusal, not a new candidate the
    58 x 40 and 65 x 20 layouts now have to win against.
    """
    full = unit_qr_items(SERIAL, ARTICLE, DAY, SPEC, UNIT_QR_NATIVE)
    compact = unit_qr_items(SERIAL, ARTICLE, DAY, SMALL, UNIT_QR_NATIVE)

    assert [(i.x, i.y, getattr(i, "mul", None), getattr(i, "mult", None)) for i in full] == [
        (40, 48, 8, None),
        (240, 105, None, 1),
        (240, 135, None, 1),
        (40, 248, None, 1),
    ]
    assert [(i.x, i.y, getattr(i, "mul", None), getattr(i, "mult", None)) for i in compact] == [
        (25, 17, 6, None),
        (175, 56, None, 2),
    ]


def test_no_text_sits_on_the_symbol():
    for printer in (SPEC, SMALL, BADGE):
        items = unit_qr_items(SERIAL, ARTICLE, DAY, printer, UNIT_QR_NATIVE)
        qr = items[0]
        side = len(qr_matrix(SERIAL)) * qr.mul
        for item in items[1:]:
            beside = item.x >= qr.x + side
            below = item.y >= qr.y + side
            assert beside or below, item


def test_an_article_past_one_line_goes_on_two_under_the_symbol():
    """«Ж-1e»: the owner's 32-character article prints, broken at its space."""
    starlink = "PRO-6S3P-21700-EVE50E-01 (стрлк)"

    items = unit_qr_items(SERIAL, starlink, DAY, SPEC, UNIT_QR_NATIVE)
    texts = [item.text for item in items if isinstance(item, TextItem)]

    assert texts == [LINE, DAY, "PRO-6S3P-21700-EVE50E-01", "(стрлк)"]
    first, second = items[-2], items[-1]
    assert (first.x, first.mult) == (second.x, second.mult) == (first.x, 1)
    assert second.y - first.y == 30
    # The roll decides the symbol's size, never the article.
    assert items[0].mul == unit_qr_items(SERIAL, ARTICLE, DAY, SPEC, UNIT_QR_NATIVE)[0].mul
    _inside(items, SPEC)


def test_an_article_two_lines_cannot_hold_is_left_off_rather_than_run_off_the_edge():
    # 58 x 40 holds 27 a line; 55 characters with no space is past two of them.
    items = unit_qr_items(SERIAL, "X" * 55, DAY, SPEC, UNIT_QR_NATIVE)
    texts = [item.text for item in items if isinstance(item, TextItem)]

    assert texts == [LINE, DAY]
    _inside(items, SPEC)


@pytest.mark.asyncio
async def test_a_roll_too_small_for_the_symbol_is_refused_in_the_house_sentence():
    # Under about 26.5 x 14.5 mm even the tight layout has no room at the
    # 0.5 mm module floor. 30x20 used to be refused here and prints since
    # «М-14»; this is the roll below it, and there is no fourth layout.
    tiny = PrinterRecord("tiny", "Малий рулон", "", "MOCK", 26, 14, 2, 12, 5)

    with pytest.raises(LabelOverflowError):
        unit_qr_items(SERIAL, ARTICLE, DAY, tiny, UNIT_QR_NATIVE)
    with pytest.raises(HTTPException) as raised:
        await render_unit_qr_job(SERIAL, ARTICLE, DAY, tiny)

    assert raised.value.status_code == 422
    assert raised.value.detail == (
        "Наклейка занадто мала для друку. Перевірте розміри в картці принтера."
    )


def test_a_serial_that_could_carry_commands_is_refused():
    with pytest.raises(ValueError):
        unit_qr_items("0000000018\r\n^H20", ARTICLE, DAY, SPEC, UNIT_QR_NATIVE)
    with pytest.raises(ValueError):
        unit_qr_items(SERIAL, ARTICLE, DAY, SPEC, "vector")


def test_the_unit_kind_ships_on_the_spec_roll():
    kind = BUILTIN_LABEL_KINDS["unit_qr"]

    assert (kind.label_uk, kind.printer_code, kind.position) == ("Етикетка виробу", "spec", 5)
    assert registry.printer_for_kind("unit_qr").code == "spec"


class _CollectingQueue:
    def __init__(self) -> None:
        self.jobs: list[dict] = []

    async def put(self, job: dict) -> None:
        self.jobs.append(job)
        pending = job.get("result")
        if pending is not None:
            pending.set_result(True)


def _battery() -> BatteryConfig:
    return BatteryConfig(name=ARTICLE, norm=1)


@pytest.mark.asyncio
async def test_queue_unit_labels_queues_one_job_per_serial_to_the_printer_the_kind_names(
    monkeypatch,
):
    queue = _CollectingQueue()
    monkeypatch.setattr(ps, "print_queue", queue)
    # The «З-0» third option, as the assignment screen would record it.
    registry._label_kinds["unit_qr"] = LabelKindRecord("unit_qr", "Етикетка виробу", "batteries", 5)
    serials = [mint_serial(n) for n in (7, 8, 9)]

    run = await queue_unit_labels(None, serials, _battery(), date(2026, 9, 11))

    assert run.printer_label == SMALL.label_uk
    # A server printer never acks, so nothing claims to have measured it.
    assert run.printed is None and run.unprinted == []
    assert [job["title"] for job in queue.jobs] == serials
    for job, serial in zip(queue.jobs, serials, strict=True):
        assert label_kind_for_job(job) == "unit_qr"
        assert printer_for_job(job).code == "batteries"
        # Laid out for the roll it is going to, not for the spec default.
        assert job["ezpl"].startswith(ezpl_setup(SMALL).encode("ascii"))
        [qr] = _native_qr(job["ezpl"])
        assert qr.group(5) == serial.encode("ascii")


@pytest.mark.asyncio
async def test_queue_unit_labels_defaults_to_the_spec_roll_with_the_full_label(monkeypatch):
    queue = _CollectingQueue()
    monkeypatch.setattr(ps, "print_queue", queue)

    run = await queue_unit_labels(None, [SERIAL], _battery(), date(2026, 9, 11))

    assert run.printer_label == SPEC.label_uk
    [job] = queue.jobs
    assert printer_for_job(job).code == "spec"
    rows = _text_rows(job["ezpl"])
    assert any(row.endswith("," + ARTICLE) for row in rows)
    assert any(row.endswith(",11.09.2026") for row in rows)


@pytest.mark.asyncio
async def test_a_switched_off_printer_refuses_before_anything_is_queued(monkeypatch):
    queue = _CollectingQueue()
    monkeypatch.setattr(ps, "print_queue", queue)
    registry._printers["spec"] = PrinterRecord(
        "spec", "Великі наклейки", "254607F6", "MOCK", 58, 40, 3, 12, 4, is_active=False
    )

    with pytest.raises(HTTPException) as raised:
        await queue_unit_labels(None, [SERIAL], _battery(), date(2026, 9, 11))

    assert raised.value.status_code == 409
    assert raised.value.detail == "Принтер «Великі наклейки» вимкнений у налаштуваннях картки"
    assert queue.jobs == []


@pytest.mark.asyncio
async def test_a_missing_device_refuses_before_anything_is_queued(monkeypatch):
    queue = _CollectingQueue()
    monkeypatch.setattr(ps, "print_queue", queue)
    registry._printers["spec"] = PrinterRecord(
        "spec", "Великі наклейки", "000000", "/dev/godex_spec_not_here", 58, 40, 3, 12, 4
    )

    with pytest.raises(HTTPException) as raised:
        await queue_unit_labels(None, [SERIAL], _battery(), date(2026, 9, 11))

    assert raised.value.status_code == 503
    assert "udev" in raised.value.detail
    assert queue.jobs == []


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [UNIT_QR_NATIVE, UNIT_QR_BITMAP])
async def test_the_printer_day_prints_one_unit_label_per_mode_on_the_chosen_machine(
    monkeypatch, mode
):
    queue = _CollectingQueue()
    monkeypatch.setattr(ps, "print_queue", queue)
    monkeypatch.setattr(
        ps, "probe_printer", lambda *_: {"state": PROBE_SERIAL, "device": "/dev/godex_x"}
    )

    answer = await queue_test_print(None, "batteries", unit_qr_mode=mode)

    assert answer == {"state": PROBE_SERIAL, "device": "/dev/godex_x"}
    [job] = queue.jobs
    # Addressed to the machine, not to the kind: the battery printer is tested
    # while `unit_qr` still points at the spec one.
    assert printer_for_job(job).code == "batteries"
    ezpl = job["ezpl"]
    assert ezpl.startswith(ezpl_setup(SMALL).encode("ascii"))
    # «М-15»: the diagnostic is the production job's twin, so it feeds no
    # blank label either.
    assert TRAILER not in ezpl
    assert b"," + TEST_UNIT_SERIAL.encode("ascii") + b"\r\n" in ezpl
    if mode == UNIT_QR_NATIVE:
        # One label per candidate data mode, in the tried order, all in one
        # job: a blank label in one mode is not the verdict.
        assert ezpl.count(b"^L\r\n") == len(QR_INPUT_MODES_TRIED)
        commands = re.findall(rb"W\d+,\d+,(\d),", ezpl)
        assert [c.decode() for c in commands] == list(QR_INPUT_MODES_TRIED)
        for input_mode in QR_INPUT_MODES_TRIED:
            [qr] = _native_qr(ezpl, input_mode)
            assert qr.group(5) == TEST_UNIT_SERIAL.encode("ascii")
    else:
        assert ezpl.count(b"^L\r\n") == 1
        assert not re.search(rb"W\d+,\d+,\d,", ezpl)
        assert re.search(Q_HEADER, ezpl)


@pytest.mark.asyncio
async def test_each_native_test_label_names_its_data_mode_where_the_roll_has_room(monkeypatch):
    queue = _CollectingQueue()
    monkeypatch.setattr(ps, "print_queue", queue)
    monkeypatch.setattr(
        ps, "probe_printer", lambda *_: {"state": PROBE_SERIAL, "device": "/dev/godex_x"}
    )

    await queue_test_print(None, "spec", unit_qr_mode=UNIT_QR_NATIVE)

    [job] = queue.jobs
    rows = _text_rows(job["ezpl"])
    for input_mode in QR_INPUT_MODES_TRIED:
        assert any(row.endswith(f",Тест QR: ТЕКСТ, режим {input_mode}") for row in rows)


@pytest.mark.asyncio
async def test_the_diagnostic_runs_on_the_badge_roll_but_cannot_name_its_modes(monkeypatch):
    """«М-16»: on 30x20 the three native labels are the symbol and nothing else.

    The diagnostic prints what the production job prints, and on the badge roll
    that is the symbol alone — so the mode caption the spec roll carries is not
    there, and the reading on the station machine is by counting labels and
    scanning them, never by reading which one says «режим N».
    """
    queue = _CollectingQueue()
    monkeypatch.setattr(ps, "print_queue", queue)
    monkeypatch.setattr(
        ps, "probe_printer", lambda *_: {"state": PROBE_SERIAL, "device": "/dev/godex_x"}
    )

    await queue_test_print(None, "people", unit_qr_mode=UNIT_QR_NATIVE)

    [job] = queue.jobs
    ezpl = job["ezpl"]
    assert printer_for_job(job).code == "people"
    assert ezpl.count(b"^L" + CRLF) == len(QR_INPUT_MODES_TRIED)
    assert TRAILER not in ezpl
    assert _text_rows(ezpl) == []
    commands = re.findall(rb"W\d+,\d+,(\d),", ezpl)
    assert [c.decode() for c in commands] == list(QR_INPUT_MODES_TRIED)


@pytest.mark.asyncio
async def test_the_ordinary_test_print_is_still_the_text_and_bitmap_pair(monkeypatch):
    queue = _CollectingQueue()
    monkeypatch.setattr(ps, "print_queue", queue)
    monkeypatch.setattr(
        ps, "probe_printer", lambda *_: {"state": PROBE_SERIAL, "device": "/dev/godex_x"}
    )

    await queue_test_print(None, "spec")

    [job] = queue.jobs
    assert job["ezpl"] == _build_test_print(SPEC, LabelRow("Пристрій", "/dev/godex_x"))


def test_the_diagnostic_serial_scans_but_is_never_minted():
    assert serial_is_wellformed(TEST_UNIT_SERIAL)
    with pytest.raises(ValueError):
        mint_serial(0)
    assert mint_serial(1) != TEST_UNIT_SERIAL


@pytest.mark.db
@pytest.mark.asyncio
async def test_the_panel_route_hands_the_mode_to_the_printer_day(
    client, make_worker, auth_cookie, monkeypatch
):
    seen: dict[str, tuple[str, str | None]] = {}

    async def fake_test_print(
        _db,
        code: str,
        unit_qr_mode: str | None = None,
        ruler: bool = False,
        actor=None,
        picture: bool = False,
        kind: str | None = None,
    ) -> dict:
        seen["call"] = (code, unit_qr_mode)
        return {"data": {}}

    monkeypatch.setattr(ps, "queue_test_print", fake_test_print)
    director = await make_worker("super_admin")

    res = await client.post(
        "/api/v1/admin/printers/spec/test?unit_qr_mode=bitmap", headers=auth_cookie(director)
    )
    assert res.status_code == 200, res.text
    assert seen["call"] == ("spec", "bitmap")

    unknown = await client.post(
        "/api/v1/admin/printers/spec/test?unit_qr_mode=laser", headers=auth_cookie(director)
    )
    assert unknown.status_code == 422


def test_the_human_line_is_the_short_number_in_the_room_ten_digits_had():
    """«З-12» («В-52 ★ a»): «№ 2808» beside the symbol, which keeps the ten digits.

    The column is still sized for ten characters, so the symbol's module size
    and the line's multiplier are what the printer days measured; the diagnostic
    label's ten zeros, which have no short form, print whole.
    """
    assert unit_serial_line("0000002808") == "№ 2808"
    assert unit_serial_line(SERIAL) == LINE
    assert unit_serial_line(TEST_UNIT_SERIAL) == TEST_UNIT_SERIAL
    # A body past 99 999 999 leaves no room for «№ » inside ten characters.
    assert unit_serial_line(mint_serial(999_999_999)) == mint_serial(999_999_999)
    assert unit_serial_line(mint_serial(9_999_999)) == "№ " + mint_serial(9_999_999).lstrip("0")

    for printer in (SPEC, SMALL):
        items = unit_qr_items("0000002808", ARTICLE, DAY, printer, UNIT_QR_NATIVE)
        before = unit_qr_items(SERIAL, ARTICLE, DAY, printer, UNIT_QR_NATIVE)
        qr = items[0]
        assert isinstance(qr, QrItem) and qr.data == "0000002808"
        line = items[1]
        assert isinstance(line, TextItem) and line.text == "№ 2808"
        # Same place and size as a ten-digit line: the layout did not move.
        assert (line.x, line.y, line.mult) == (before[1].x, before[1].y, before[1].mult)
        _inside(items, printer)
    # The head's code page carries «№».
    assert "№ 2808".encode("cp1251") == b"\xb9 2808"
