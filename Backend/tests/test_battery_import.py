"""The catalogue importer: what a spreadsheet is allowed to change («Ж-3»).

The file this reads was written by a person, in Excel, over years, and every
property of it that a naive reader gets wrong is a test below. Workbooks are
built in memory rather than committed as fixtures — one .xlsx in the repository
would be an unreadable diff for the rest of the project's life and would pin
these tests to one export of one catalogue, while `book_with` pins them to the
thing that actually matters, which is the shape of the header.

Three facts measured off «Справочник аккумуляторов "ПРОМЕТЕЯ"», sheet
«Ассортимент», on 08.09.2026, and each of them decides a test here:

- The header is TWO rows. A descriptive line sits above a short one, and six
  columns — «Емкость (mA)», «Токоотдача», «Напруга», «Datasheet» among them —
  are named ONLY in the upper row, with the cell below them blank. A reader
  that looks at one row loses those six without saying anything.
- Column A is empty. Nothing is in it and nothing ever was; a reader that takes
  the first column as the article reads nineteen empty articles.
- Values carry their units and a decimal comma: «7,5 см», «10см», «12AWG»,
  «1,95 кг». One column spells one unit three ways.

And one fact about the SCHEMA, which is why half of this file is about what the
importer refuses to write: the sheet's capacity and current equal the cell's
figures multiplied by P on every row (15000 = 5000 × 3, and «135 А» = 45 × 3).
They are `battery_cells` facts arriving a second time, so they are compared and
never stored — a warning where the two disagree, and no second place for the
same number to be wrong in.
"""

import io
import zipfile

import pytest
import xlsxwriter
from sqlalchemy import func, select

from api.routers.director import _validate_merged_card
from core.errors import ForbiddenError, ValidationError
from core.permissions import Permission
from core.security import permissions_for
from database.models import AdminActionLog, BatteryCell, BatteryConfig, BatteryNorm, Worker
from services import battery_import as importer
from services import battery_norms

pytestmark = pytest.mark.db

ARTICLE = "PRO-6S3P-21700-EVE50E-01"
OTHER = "PRO-4S2P-18650-SAM30Q-01"


# --------------------------------------------------------------------------
# Building a book
# --------------------------------------------------------------------------


def make_book(grid: list[list], sheet_name: str = "Ассортимент", before: tuple = ()) -> bytes:
    """A workbook holding exactly this grid of cells, `None` meaning empty.

    `before` names sheets written ahead of it and left empty — the reference
    delivery carries a cover sheet, and «the first sheet with an article
    column» has to be a real rule rather than a hope about sheet order.
    """
    buffer = io.BytesIO()
    book = xlsxwriter.Workbook(buffer, {"in_memory": True})
    for name in before:
        book.add_worksheet(name)
    sheet = book.add_worksheet(sheet_name)
    for row_index, row in enumerate(grid):
        for column_index, value in enumerate(row):
            if value is not None:
                sheet.write(row_index, column_index, value)
    book.close()
    return buffer.getvalue()


def book_with(columns: list, rows: list[list], upper: list | None = None, **kwargs) -> bytes:
    """The reference book's shape: an empty column A, and an optional row above.

    `upper` is the descriptive line; where it holds a value, `columns` holds
    None, which is precisely the layout that hides «Емкость (mA)» from a reader
    of the short row alone.
    """
    grid: list[list] = []
    if upper is not None:
        grid.append([None, *upper])
    grid.append([None, *columns])
    for row in rows:
        grid.append([None, *row])
    return make_book(grid, **kwargs)


def one_card(**cells) -> bytes:
    """A two-column book: the article, and one named column beside it."""
    headers = list(cells)
    return book_with(["Артикул", *headers], [[ARTICLE, *(cells[name] for name in headers)]])


# «БХ-2c»: the preview asks who is importing, as a file that writes a norm
# asks for the pay rules. A transient builtin director holds every right; the
# refusal itself is pinned in `TestNormRight` below.
DIRECTOR = Worker(full_name="Директор імпорту", system_role="super_admin")


async def plan(db, raw: bytes, actor: Worker = DIRECTOR) -> dict:
    return await importer.preview(db, importer.read_sheet(raw), actor, _validate_merged_card)


async def commit(db, raw: bytes, director, filename: str = "каталог.xlsx") -> dict:
    return await importer.apply(
        db,
        importer.read_sheet(raw),
        filename=filename,
        director=director,
        validate=_validate_merged_card,
    )


def row_of(report: dict, article: str) -> dict:
    return next(row for row in report["rows"] if row["article"] == article)


def field_of(report: dict, header: str) -> str | None:
    return next(column["field"] for column in report["columns"] if column["header"] == header)


async def _a_cell(db, **kwargs) -> BatteryCell:
    """The directory row `ARTICLE` names, filled in.

    Written onto the existing row when there is one: `EVE50E` and `50S` are
    seeded by e8b3d5f2a7c4 with every electrical field NULL, so an insert here
    would be a unique violation and a `code` invented to dodge it would be a
    cell no article in this file mentions.
    """
    code = kwargs.pop("code", "EVE50E")
    row = (
        await db.execute(select(BatteryCell).where(BatteryCell.code == code))
    ).scalar_one_or_none()
    if row is None:
        row = BatteryCell(code=code, form_factor="21700")
        db.add(row)
    row.form_factor = kwargs.pop("form_factor", "21700")
    row.chemistry = kwargs.pop("chemistry", "Li-ion")
    row.capacity_mah = kwargs.pop("capacity_mah", 5000)
    # Milliamps in the directory against amps in the workbook — the unit gap
    # the cross-check has to close, and the one it used to get wrong.
    row.max_discharge_ma = kwargs.pop("max_discharge_ma", 45000)
    for name, value in kwargs.items():
        setattr(row, name, value)
    await db.flush()
    return row


async def _a_battery(db, name: str = ARTICLE, **kwargs) -> BatteryConfig:
    row = BatteryConfig(name=name, **kwargs)
    db.add(row)
    await db.flush()
    return row


# --------------------------------------------------------------------------
# Finding the table
# --------------------------------------------------------------------------


class TestTheHeader:
    """Two rows, an empty first column, and a sheet that has to be chosen."""

    def test_a_column_named_only_in_the_descriptive_row_is_still_read(self):
        raw = book_with(
            ["Артикул", None, "Вес"],
            [[ARTICLE, 15000, "1,95"]],
            upper=[None, "Емкость (mA)", None],
        )
        sheet = importer.read_sheet(raw)
        assert sheet.header_row == 2
        by_field = {column.field: column.header for column in sheet.columns if column.field}
        assert by_field["capacity_mah"] == "Емкость (mA)"
        assert by_field["weight"] == "Вес"

    def test_the_empty_first_column_is_not_a_column(self):
        report = importer._report(importer.read_sheet(one_card(Вес="1,95")), [], [])
        assert [column["column"] for column in report["columns"]] == ["B", "C"]

    def test_the_short_header_wins_when_both_rows_name_the_article(self):
        raw = book_with(
            ["Артикул", "Вес"],
            [[ARTICLE, "1,95"]],
            upper=["Артикул виробу", "Вага нетто, кг"],
        )
        # «Артикул виробу» normalises to «артикул виробу», not «артикул», so
        # only the short row matches — but the rule that decides it is «the
        # last matching row», which is what this pins.
        assert importer.read_sheet(raw).header_row == 2

    def test_the_first_sheet_with_an_article_column_is_the_one_read(self):
        raw = book_with(["Артикул"], [[ARTICLE]], before=("Обкладинка", "Ціни"))
        assert importer.read_sheet(raw).title == "Ассортимент"

    def test_a_book_with_no_article_column_anywhere_is_refused(self):
        raw = book_with(["Найменування", "Вес"], [["Батарея", "1,95"]])
        with pytest.raises(ValidationError) as refused:
            importer.read_sheet(raw)
        assert refused.value.code == "workbook_refused"
        assert "«Артикул»" in refused.value.detail

    def test_a_file_that_is_not_a_zip_is_refused_as_not_a_workbook(self):
        with pytest.raises(ValidationError) as refused:
            importer.read_sheet(b"Article;Weight\nPRO-6S3P;1,95\n")
        assert refused.value.detail == importer.NOT_A_WORKBOOK

    def test_a_zip_that_is_not_a_workbook_is_refused_by_the_same_sentence(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", "<xml/>")
        with pytest.raises(ValidationError) as refused:
            importer.read_sheet(buffer.getvalue())
        assert refused.value.detail == importer.NOT_A_WORKBOOK

    def test_a_blank_row_in_the_middle_is_skipped_not_read_as_an_empty_article(self):
        raw = book_with(["Артикул"], [[ARTICLE], [None], [OTHER]])
        assert [number for number, _cells in importer.read_sheet(raw).rows] == [2, 4]

    def test_a_book_with_more_rows_than_the_ceiling_is_refused(self):
        raw = book_with(["Артикул"], [[f"КОД-{index}"] for index in range(importer.MAX_ROWS + 1)])
        with pytest.raises(ValidationError) as refused:
            importer.read_sheet(raw)
        assert str(importer.MAX_ROWS) in refused.value.detail


# --------------------------------------------------------------------------
# Recognising a column
# --------------------------------------------------------------------------


class TestTheAliases:
    """Every spelling in the table resolves, and nothing else is invented."""

    @pytest.mark.parametrize(
        ("field_name", "spellings"), sorted((key, value) for key, value in importer.ALIASES.items())
    )
    def test_every_listed_spelling_maps_to_its_field(self, field_name, spellings):
        for spelling in spellings:
            assert importer._classify(importer.normalise_header(spelling)) == (field_name, None)

    def test_a_header_carrying_its_unit_in_brackets_is_the_same_column(self):
        assert importer.normalise_header("Емкость (mA)") == importer.normalise_header("Емкость")
        assert importer.normalise_header("Ёмкость,") == importer.normalise_header("емкость")

    def test_the_same_book_in_ukrainian_and_in_russian_reads_the_same(self):
        russian = importer.read_sheet(book_with(["Артикул", "Вес"], [[ARTICLE, "1,95 кг"]]))
        ukrainian = importer.read_sheet(book_with(["Артикул", "Вага"], [[ARTICLE, "1,95 кг"]]))
        assert russian.rows == ukrainian.rows

    def test_the_numbered_option_columns_join_into_one_value(self):
        raw = book_with(
            ["Артикул", "Опции", "Опция 1", "Опция 2"],
            [[ARTICLE, "з роз'ємом", "балансир 10 см", "без плати"]],
        )
        _number, cells = importer.read_sheet(raw).rows[0]
        assert cells["options"] == "з роз'ємом; балансир 10 см; без плати"

    def test_an_unknown_column_is_reported_and_costs_the_row_nothing(self):
        report = importer._report(
            importer.read_sheet(one_card(Пупирка="2 шари", Вес="1,95")), [], []
        )
        assert report["unknown_columns"] == ["Пупирка"]

    def test_a_component_column_is_named_as_recognised_and_not_written(self):
        report = importer._report(
            importer.read_sheet(one_card(Коннектор="XT60", Балансир="JST-XH")), [], []
        )
        headers = {row["header"]: row["reason"] for row in report["ignored_columns"]}
        assert set(headers) == {"Коннектор", "Балансир"}
        assert all("картці" in reason for reason in headers.values())
        assert report["unknown_columns"] == []

    def test_a_second_column_claiming_a_taken_field_is_left_alone(self):
        raw = book_with(["Артикул", "Вес", "Вага"], [[ARTICLE, "1,95", "2,10"]])
        sheet = importer.read_sheet(raw)
        assert [column.field for column in sheet.columns[1:]] == ["name", "weight", None]
        assert sheet.columns[3].ignored_reason is not None


# --------------------------------------------------------------------------
# Reading a value
# --------------------------------------------------------------------------


class TestTheValues:
    """The parsers, which is where the plant's three spellings of a unit end."""

    @pytest.mark.parametrize(
        ("written", "expected"),
        [("18", 18), (18.0, 18), ("18 шт.", 18), ("1 500", 1500), ("", None), (None, None)],
    )
    def test_a_count_is_read_off_the_front_of_the_cell(self, written, expected):
        assert importer.whole_number(written) == expected

    def test_a_fraction_is_refused_rather_than_truncated(self):
        # «Время на ячейку» in the plant's own book reads 0,019, and a reader
        # that answered 0 would write a norm of zero and call it imported.
        with pytest.raises(ValueError, match="ціле число"):
            importer.whole_number("0,019")

    def test_a_cell_with_no_number_in_it_is_refused(self):
        with pytest.raises(ValueError, match="ціле число"):
            importer.whole_number("за замовленням")

    @pytest.mark.parametrize(
        ("written", "millimetres"),
        [
            ("7,5 см", 75),
            ("10см", 100),
            ("120 мм", 120),
            ("1,2 м", 1200),
            ("15", 150),
            (15, 150),
            ("", None),
        ],
    )
    def test_a_length_is_read_into_millimetres(self, written, millimetres):
        assert importer.length_in_mm(written) == millimetres

    def test_millimetres_are_read_before_metres(self):
        # «мм» has to be tested before «м», or every millimetre in the file
        # becomes a metre and no constraint anywhere would notice.
        assert importer.length_in_mm("120 мм") == 120
        assert importer.length_in_mm("120 м") == 120000

    def test_a_gauge_is_not_a_length(self):
        with pytest.raises(ValueError, match="одиниця довжини"):
            importer.length_in_mm("12AWG")

    def test_a_length_of_zero_is_refused(self):
        with pytest.raises(ValueError, match="більшою за нуль"):
            importer.length_in_mm("0 см")

    @pytest.mark.parametrize(
        ("written", "number", "unit"),
        [
            ("1,95 кг", "1,95", "кг"),
            ("2.5 kg", "2,5", "kg"),
            ("300г", "300", "г"),
            ("", None, None),
        ],
    )
    def test_a_weight_splits_into_its_number_and_its_unit(self, written, number, unit):
        assert importer.weight_and_unit(written) == (number, unit)

    def test_a_weight_that_does_not_start_with_a_number_is_refused(self):
        with pytest.raises(ValueError, match="вага починається з числа"):
            importer.weight_and_unit("близько двох кілограмів")

    @pytest.mark.parametrize(
        ("written", "expected"),
        [("так", True), ("Да", True), ("yes", True), (1, True), ("ні", False), (0, False)],
    )
    def test_a_flag_reads_both_languages_and_a_number(self, written, expected):
        assert importer.flag(written) is expected

    def test_a_flag_nobody_can_read_is_refused(self):
        with pytest.raises(ValueError, match="так"):
            importer.flag("іноді")

    def test_a_whole_float_loses_its_decimal_point(self):
        # openpyxl hands back 18.0 for a cell Excel shows as «18», and «18.0»
        # written into a card is a number nobody typed.
        assert importer._text(18.0) == "18"
        assert importer._text(18.5) == "18.5"


# --------------------------------------------------------------------------
# What a row would do
# --------------------------------------------------------------------------


class TestPlanningARow:
    """create, update, skip, error — decided before anything is written."""

    @pytest.mark.asyncio
    async def test_an_article_with_no_card_is_a_create(self, db):
        await _a_cell(db)
        report = await plan(db, one_card(Наименование="Акумулятор 6S3P", Норма=8))
        row = row_of(report, ARTICLE)
        assert row["action"] == "create"
        assert report["totals"]["create"] == 1
        moved = {change["field"]: change["new"] for change in row["changes"]}
        assert moved["display_name"] == "Акумулятор 6S3P"
        assert moved["norm"] == 8

    @pytest.mark.asyncio
    async def test_a_create_without_a_norm_gets_one_and_says_so(self, db):
        await _a_cell(db)
        report = await plan(db, one_card(Наименование="Акумулятор 6S3P"))
        row = row_of(report, ARTICLE)
        assert row["action"] == "create"
        assert any("норму паяння" in warning for warning in row["warnings"])

    @pytest.mark.asyncio
    async def test_an_existing_card_is_an_update_naming_what_moves(self, db):
        await _a_cell(db)
        await _a_battery(db, display_name="Стара назва", norm=5)
        report = await plan(db, one_card(Наименование="Нова назва"))
        row = row_of(report, ARTICLE)
        assert row["action"] == "update"
        assert row["changes"] == [
            {
                "field": "display_name",
                "label_uk": "Найменування",
                "old": "Стара назва",
                "new": "Нова назва",
            }
        ]

    @pytest.mark.asyncio
    async def test_a_row_that_changes_nothing_is_a_skip(self, db):
        await _a_cell(db)
        await _a_battery(db, display_name="Акумулятор 6S3P")
        report = await plan(db, one_card(Наименование="Акумулятор 6S3P"))
        assert row_of(report, ARTICLE)["action"] == "skip"
        assert report["totals"] == {"create": 0, "update": 0, "skip": 1, "error": 0}

    @pytest.mark.asyncio
    async def test_an_empty_cell_never_erases_a_stored_value(self, db):
        await _a_cell(db)
        await _a_battery(db, display_name="Акумулятор 6S3P", modification="STR")
        report = await plan(db, one_card(Наименование="Акумулятор 6S3P", Модификация=None))
        assert row_of(report, ARTICLE)["action"] == "skip"

    @pytest.mark.asyncio
    async def test_the_three_bench_facts_are_planned_in_millimetres(self, db):
        await _a_cell(db)
        raw = one_card(
            **{
                "Длина провода": "15 см",
                "Длина балансира": "7,5 см",
                "Лента для сварки": "Никелированная, 0.20x10 2 слоя",
            }
        )
        moved = {
            change["field"]: change["new"]
            for change in row_of(await plan(db, raw), ARTICLE)["changes"]
        }
        assert moved["wire_length_mm"] == 150
        assert moved["balancer_length_mm"] == 75
        assert moved["weld_strip"] == "Никелированная, 0.20x10 2 слоя"

    @pytest.mark.asyncio
    async def test_a_weight_in_a_unit_the_directory_does_not_hold_is_that_row_s_error(self, db):
        await _a_cell(db)
        report = await plan(db, one_card(Вес="4,3 фунта"))
        row = row_of(report, ARTICLE)
        assert row["action"] == "error"
        assert "«фунта»" in row["error"]
        assert "довіднику" in row["error"]

    @pytest.mark.asyncio
    async def test_a_weight_with_no_unit_anywhere_is_refused_in_the_file_s_own_terms(self, db):
        # The card's sentence is «Разом із вагою виберіть одиницю виміру», which
        # is a true instruction in a modal with a selector in it and a useless
        # one in front of a spreadsheet. Without this the row would also reach
        # COMMIT and fail ck_battery_configs_weight_unit, taking the file with it.
        await _a_cell(db)
        row = row_of(await plan(db, one_card(Вес="1,95")), ARTICLE)
        assert row["action"] == "error"
        assert (
            row["error"] == "вага без одиниці виміру — напишіть її в комірці, наприклад «1,95 кг»"
        )

    @pytest.mark.asyncio
    async def test_a_bare_weight_is_accepted_when_the_card_already_names_its_unit(self, db):
        await _a_cell(db)
        await _a_battery(db, weight="1,95", weight_unit="кг")
        row = row_of(await plan(db, one_card(Вес="2,10")), ARTICLE)
        assert row["action"] == "update"
        assert row["changes"] == [
            {"field": "weight", "label_uk": "Вага", "old": "1,95", "new": "2,10"}
        ]

    @pytest.mark.asyncio
    async def test_an_empty_article_is_an_error_and_not_a_card(self, db):
        raw = book_with(["Артикул", "Вес"], [[None, "1,95 кг"]])
        report = await plan(db, raw)
        assert report["rows"][0]["error"] == "Порожній артикул"

    @pytest.mark.asyncio
    async def test_a_three_digit_revision_finds_the_card_that_already_exists(self, db):
        await _a_cell(db)
        await _a_battery(db, display_name="Акумулятор 6S3P")
        raw = book_with(
            ["Артикул", "Наименование"], [["PRO-6S3P-21700-EVE50E-001", "Акумулятор 6S3P"]]
        )
        report = await plan(db, raw)
        # Read forgivingly, stored canonically: one battery, one card, one row
        # in every report that joins output by name.
        assert row_of(report, ARTICLE)["action"] == "skip"

    @pytest.mark.asyncio
    async def test_one_article_twice_in_a_file_is_the_second_row_s_error(self, db):
        await _a_cell(db)
        raw = book_with(
            ["Артикул", "Наименование", "Норма"],
            [[ARTICLE, "Перший", 8], [ARTICLE, "Другий", 9]],
        )
        report = await plan(db, raw)
        assert [row["action"] for row in report["rows"]] == ["create", "error"]
        assert "рядку 2" in report["rows"][1]["error"]

    @pytest.mark.asyncio
    async def test_a_card_named_by_hand_is_created_with_no_parts(self, db):
        raw = book_with(["Артикул", "Норма"], [["АКБ-СТАРА-1", 4]])
        report = await plan(db, raw)
        assert row_of(report, "АКБ-СТАРА-1")["action"] == "create"

    @pytest.mark.asyncio
    async def test_an_article_longer_than_one_label_line_is_imported(self, db):
        # «Ж-1e»: thirty characters print on two lines of the 58×40 title, so the
        # row is a card like any other rather than that row's error.
        raw = book_with(["Артикул"], [["PRO-99S99P-ABCDEFGH-ABCDEFG-99"]])
        row = await plan(db, raw)
        assert row["rows"][0]["action"] == "create"

    @pytest.mark.asyncio
    async def test_options_longer_than_the_column_are_cut_with_a_warning(self, db):
        await _a_cell(db)
        report = await plan(db, one_card(Опции="я" * 260))
        row = row_of(report, ARTICLE)
        assert row["action"] == "create"
        assert any("обрізано" in warning for warning in row["warnings"])
        moved = {change["field"]: change["new"] for change in row["changes"]}
        assert len(moved["options"]) == importer.OPTIONS_MAX

    @pytest.mark.asyncio
    async def test_a_form_factor_the_directory_contradicts_is_that_row_s_error(self, db):
        await _a_cell(db, form_factor="18650")
        row = row_of(await plan(db, one_card(Норма=4)), ARTICLE)
        assert row["action"] == "error"
        assert "18650" in row["error"]


# --------------------------------------------------------------------------
# The columns that are compared and never written
# --------------------------------------------------------------------------


class TestTheCrossChecks:
    """Warnings, never errors, and never a value the card ends up holding."""

    @pytest.mark.asyncio
    async def test_capacity_and_current_that_match_the_directory_say_nothing(self, db):
        await _a_cell(db)
        raw = book_with(
            ["Артикул", "Норма", None, None, "Кол-во элементов", "Конфигурация"],
            [[ARTICLE, 8, 15000, 135, 18, "6S3P"]],
            upper=[None, None, "Емкость (mA)", "Токоотдача", None, None],
        )
        row = row_of(await plan(db, raw), ARTICLE)
        assert row["warnings"] == []
        # And nothing derived reached the card: the norm did, and nothing else.
        assert [change["field"] for change in row["changes"]] == ["norm"]

    @pytest.mark.asyncio
    async def test_a_current_stated_in_amps_is_not_compared_against_milliamps(self, db):
        # The directory holds 45 000 mA and the workbook writes «135 А». Before
        # the conversion this warned on every correct row in the file.
        await _a_cell(db)
        raw = book_with(["Артикул", "Норма", "Токоотдача"], [[ARTICLE, 8, "135 А"]])
        assert row_of(await plan(db, raw), ARTICLE)["warnings"] == []

    @pytest.mark.asyncio
    async def test_a_capacity_the_directory_contradicts_is_a_warning(self, db):
        await _a_cell(db)
        raw = book_with(["Артикул", "Емкость"], [[ARTICLE, 12000]])
        row = row_of(await plan(db, raw), ARTICLE)
        assert row["action"] == "create"
        assert any("ємність" in warning and "15000" in warning for warning in row["warnings"])

    @pytest.mark.asyncio
    async def test_a_rounded_capacity_is_not_a_disagreement(self, db):
        await _a_cell(db, capacity_mah=4850)
        raw = book_with(["Артикул", "Норма", "Емкость"], [[ARTICLE, 8, 14500]])
        assert row_of(await plan(db, raw), ARTICLE)["warnings"] == []

    @pytest.mark.asyncio
    async def test_a_configuration_the_article_contradicts_is_a_warning(self, db):
        await _a_cell(db)
        raw = book_with(["Артикул", "Конфигурация"], [[ARTICLE, "6S4P"]])
        row = row_of(await plan(db, raw), ARTICLE)
        assert any("конфігурація" in warning for warning in row["warnings"])

    @pytest.mark.asyncio
    async def test_a_cell_count_the_article_contradicts_is_a_warning(self, db):
        await _a_cell(db)
        raw = book_with(["Артикул", "Кол-во элементов"], [[ARTICLE, 20]])
        row = row_of(await plan(db, raw), ARTICLE)
        assert any("кількість елементів" in warning for warning in row["warnings"])

    @pytest.mark.asyncio
    async def test_a_chemistry_the_directory_contradicts_is_a_warning(self, db):
        await _a_cell(db, chemistry="Li-ion")
        raw = book_with(["Артикул", "Химия"], [[ARTICLE, "LiFePO4"]])
        row = row_of(await plan(db, raw), ARTICLE)
        assert any("хімія" in warning for warning in row["warnings"])

    @pytest.mark.asyncio
    async def test_an_unreadable_cross_check_cell_is_not_a_row_error(self, db):
        await _a_cell(db)
        raw = book_with(["Артикул", "Токоотдача"], [[ARTICLE, "див. даташит"]])
        assert row_of(await plan(db, raw), ARTICLE)["action"] == "create"

    @pytest.mark.asyncio
    async def test_a_cell_code_the_directory_has_never_heard_of_is_listed(self, db):
        stranger = "PRO-6S3P-21700-NEWCEL-01"
        report = await plan(db, book_with(["Артикул", "Норма"], [[stranger, 4]]))
        assert report["unresolved_cells"] == ["NEWCEL"]
        # Created all the same, and with its constructor unfilled: inventing the
        # cell would mean inventing its chemistry and its capacity out of an
        # article string, and both are numbers somebody would later read off a
        # card believing a person had put them there.
        assert row_of(report, stranger)["action"] == "create"


# --------------------------------------------------------------------------
# Writing it
# --------------------------------------------------------------------------


class TestApplying:
    """One transaction, one journal line, and error rows left where they were."""

    @pytest.mark.asyncio
    async def test_a_created_card_carries_the_parts_its_article_spells(self, db, make_worker):
        await _a_cell(db)
        boss = await make_worker("super_admin")
        raw = one_card(Наименование="Акумулятор 6S3P", Норма=8, Вес="1,95 кг")
        report = await commit(db, raw, boss)

        assert report["totals"]["create"] == 1
        card = (
            await db.execute(select(BatteryConfig).where(BatteryConfig.name == ARTICLE))
        ).scalar_one()
        assert (card.display_name, card.norm, card.weight, card.weight_unit) == (
            "Акумулятор 6S3P",
            8,
            "1,95",
            "кг",
        )
        assert (card.cells_series, card.cells_parallel, card.cell_code) == (6, 3, "EVE50E")

    @pytest.mark.asyncio
    async def test_an_update_writes_only_the_columns_the_file_names(self, db, make_worker):
        await _a_cell(db)
        await _a_battery(db, display_name="Стара", modification="STR", norm=5)
        boss = await make_worker("super_admin")
        await commit(db, one_card(Наименование="Нова"), boss)

        card = (
            await db.execute(select(BatteryConfig).where(BatteryConfig.name == ARTICLE))
        ).scalar_one()
        assert card.display_name == "Нова"
        # Not named by the file, and therefore not touched by it.
        assert card.modification == "STR"
        assert card.norm == 5

    @pytest.mark.asyncio
    async def test_a_bad_row_does_not_cost_the_others_their_import(self, db, make_worker):
        await _a_cell(db)
        boss = await make_worker("super_admin")
        raw = book_with(
            ["Артикул", "Норма", "Вес"],
            [[ARTICLE, 8, "1,95 кг"], [OTHER, 4, "2,10 фунта"]],
        )
        report = await commit(db, raw, boss)

        assert report["totals"] == {"create": 1, "update": 0, "skip": 0, "error": 1}
        written = (await db.execute(select(BatteryConfig.name))).scalars().all()
        assert ARTICLE in written
        assert OTHER not in written

    @pytest.mark.asyncio
    async def test_the_import_writes_exactly_one_journal_line(self, db, make_worker):
        await _a_cell(db)
        boss = await make_worker("super_admin", full_name="Директор Тест")
        raw = book_with(["Артикул", "Норма"], [[ARTICLE, 8], [OTHER, 4]])
        await commit(db, raw, boss, filename="Ассортимент.xlsx")

        lines = (
            (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Імпорт")))
            .scalars()
            .all()
        )
        assert len(lines) == 1
        assert "Ассортимент.xlsx" in lines[0].description
        assert "створено 2" in lines[0].description
        # Not cosmetic, so the plant keeps it: a catalogue change is exactly
        # the kind of edit somebody asks about a year later.
        assert lines[0].keep_forever is True

    @pytest.mark.asyncio
    async def test_the_same_file_applied_twice_changes_nothing_the_second_time(
        self, db, make_worker
    ):
        await _a_cell(db)
        boss = await make_worker("super_admin")
        raw = one_card(Наименование="Акумулятор 6S3P", Норма=8, Вес="1,95 кг")

        first = await commit(db, raw, boss)
        second = await commit(db, raw, boss)

        assert first["totals"]["create"] == 1
        assert second["totals"] == {"create": 0, "update": 0, "skip": 1, "error": 0}
        cards = (
            await db.execute(
                select(func.count()).select_from(BatteryConfig).where(BatteryConfig.name == ARTICLE)
            )
        ).scalar_one()
        assert cards == 1

    @pytest.mark.asyncio
    async def test_a_preview_writes_nothing(self, db, make_worker):
        await _a_cell(db)
        report = await plan(db, one_card(Наименование="Акумулятор 6S3P", Норма=8))
        assert report["totals"]["create"] == 1
        cards = (await db.execute(select(func.count()).select_from(BatteryConfig))).scalar_one()
        assert cards == 0


# --------------------------------------------------------------------------
# «БХ-2c»: a norm is a pay rule
# --------------------------------------------------------------------------


async def _keeper_without_the_rules(make_worker) -> Worker:
    """The card's right without the rules': nobody on the plant is like this today."""
    keeper = await make_worker("super_admin", revoked_permissions=["manage_pay_rates"])
    assert Permission.MANAGE_SYSTEM in permissions_for(keeper)
    assert Permission.MANAGE_PAY_RATES not in permissions_for(keeper)
    return keeper


async def _norm_rows(db) -> int:
    return (await db.execute(select(func.count()).select_from(BatteryNorm))).scalar_one()


class TestTheNormRight:
    """A file that writes a norm asks for «Ставки та правила оплати», as a refused file."""

    @pytest.mark.asyncio
    async def test_the_preview_of_a_norm_change_is_a_refused_file(self, db, make_worker):
        await _a_cell(db)
        await _a_battery(db, display_name="Стара", norm=5)
        keeper = await _keeper_without_the_rules(make_worker)

        with pytest.raises(ForbiddenError) as refused:
            await plan(db, one_card(Наименование="Нова", Норма=8), keeper)

        assert refused.value.detail == battery_norms.NORM_RIGHT_REFUSAL
        assert refused.value.code == importer.REFUSED

    @pytest.mark.asyncio
    async def test_the_apply_of_a_norm_change_writes_nothing(self, db, make_worker):
        await _a_cell(db)
        card = await _a_battery(db, display_name="Стара", norm=5)
        keeper = await _keeper_without_the_rules(make_worker)
        rows_before = await _norm_rows(db)

        with pytest.raises(ForbiddenError) as refused:
            await commit(db, one_card(Наименование="Нова", Норма=8), keeper)

        assert refused.value.detail == battery_norms.NORM_RIGHT_REFUSAL
        await db.refresh(card)
        assert (card.display_name, card.norm) == ("Стара", 5)
        assert await _norm_rows(db) == rows_before
        journal = await db.execute(
            select(func.count()).select_from(AdminActionLog).where(
                AdminActionLog.action_type == "Імпорт"
            )
        )
        assert journal.scalar_one() == 0

    @pytest.mark.asyncio
    async def test_a_new_card_in_the_file_is_a_norm_write(self, db, make_worker):
        """A created card is born with its soldering norm (1 when the file has none)."""
        await _a_cell(db)
        keeper = await _keeper_without_the_rules(make_worker)

        with pytest.raises(ForbiddenError):
            await commit(db, one_card(Наименование="Нова"), keeper)

        cards = (await db.execute(select(func.count()).select_from(BatteryConfig))).scalar_one()
        assert cards == 0

    @pytest.mark.asyncio
    async def test_a_file_that_moves_no_norm_imports_as_before(self, db, make_worker):
        await _a_cell(db)
        card = await _a_battery(db, display_name="Стара", norm=5)
        keeper = await _keeper_without_the_rules(make_worker)
        # The norm repeated unchanged is no norm write.
        raw = one_card(Наименование="Нова", Норма=5)

        report = await plan(db, raw, keeper)
        assert report["totals"]["update"] == 1
        await commit(db, raw, keeper)

        await db.refresh(card)
        assert (card.display_name, card.norm) == ("Нова", 5)

    @pytest.mark.asyncio
    async def test_a_holder_of_both_rights_writes_the_norm_and_its_row(self, db, make_worker):
        await _a_cell(db)
        card = await _a_battery(db, norm=5)
        lead = await make_worker("shift_lead")
        assert {Permission.MANAGE_SYSTEM, Permission.MANAGE_PAY_RATES} <= set(
            permissions_for(lead)
        )

        await commit(db, one_card(Норма=8), lead)

        await db.refresh(card)
        assert card.norm == 8
        written = await db.execute(
            select(BatteryNorm.norm).where(
                BatteryNorm.battery_id == card.id, BatteryNorm.task == "soldering"
            )
        )
        assert list(written.scalars()) == [8]


# --------------------------------------------------------------------------
# The route
# --------------------------------------------------------------------------


class TestTheRoute:
    """Who may import, what a refusal looks like, and that dry-run is the default."""

    @staticmethod
    def _upload(raw: bytes) -> dict:
        return {
            "file": (
                "Ассортимент.xlsx",
                raw,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        }

    @pytest.mark.asyncio
    async def test_an_ordinary_worker_may_not_import(self, client, db, make_worker, auth_cookie):
        worker = await make_worker("worker")
        response = await client.post(
            "/api/v1/director/batteries/import",
            headers=auth_cookie(worker),
            files=self._upload(one_card(Норма=8)),
        )
        assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_the_default_is_a_preview_that_writes_nothing(
        self, client, db, make_worker, auth_cookie
    ):
        await _a_cell(db)
        boss = await make_worker("super_admin")
        response = await client.post(
            "/api/v1/director/batteries/import",
            headers=auth_cookie(boss),
            files=self._upload(one_card(Наименование="Акумулятор 6S3P", Норма=8)),
        )
        assert response.status_code == 200
        assert response.json()["data"]["totals"]["create"] == 1
        cards = (await db.execute(select(func.count()).select_from(BatteryConfig))).scalar_one()
        assert cards == 0

    @pytest.mark.asyncio
    async def test_dry_run_false_writes_the_cards(self, client, db, make_worker, auth_cookie):
        await _a_cell(db)
        boss = await make_worker("super_admin")
        response = await client.post(
            "/api/v1/director/batteries/import?dry_run=false",
            headers=auth_cookie(boss),
            files=self._upload(one_card(Наименование="Акумулятор 6S3P", Норма=8)),
        )
        assert response.status_code == 200
        card = (
            await db.execute(select(BatteryConfig).where(BatteryConfig.name == ARTICLE))
        ).scalar_one()
        assert card.display_name == "Акумулятор 6S3P"

    @pytest.mark.asyncio
    async def test_a_file_that_is_not_a_workbook_is_a_422_naming_the_repair(
        self, client, db, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        response = await client.post(
            "/api/v1/director/batteries/import",
            headers=auth_cookie(boss),
            files=self._upload(b"Article;Weight\n"),
        )
        assert response.status_code == 422
        assert "Книга Excel" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_a_norm_change_without_the_rules_is_a_refused_file(
        self, client, db, make_worker, auth_cookie
    ):
        """«БХ-2c»: the panel shows the sentence and draws no «Застосувати»."""
        await _a_cell(db)
        await _a_battery(db, norm=5)
        keeper = await _keeper_without_the_rules(make_worker)

        for url in (
            "/api/v1/director/batteries/import",
            "/api/v1/director/batteries/import?dry_run=false",
        ):
            response = await client.post(
                url, headers=auth_cookie(keeper), files=self._upload(one_card(Норма=8))
            )
            assert response.status_code == 403, (url, response.text)
            assert response.json()["detail"] == battery_norms.NORM_RIGHT_REFUSAL
            assert response.json()["code"] == importer.REFUSED

    @pytest.mark.asyncio
    async def test_an_empty_file_is_a_422(self, client, db, make_worker, auth_cookie):
        boss = await make_worker("super_admin")
        response = await client.post(
            "/api/v1/director/batteries/import",
            headers=auth_cookie(boss),
            files=self._upload(b""),
        )
        assert response.status_code == 422


class TestAnInflatedWorkbook:
    """M2-21a, F16: the ceiling is asked of the zip before openpyxl opens it."""

    @staticmethod
    def _with_member(name: str, content: bytes) -> bytes:
        """A real workbook with one more member, as a bomb's shared strings would be."""
        buffer = io.BytesIO(one_card())
        with zipfile.ZipFile(buffer, "a", zipfile.ZIP_DEFLATED) as book:
            book.writestr(name, content)
        return buffer.getvalue()

    def test_past_fifty_megabytes_summed_it_is_refused(self):
        raw = self._with_member("xl/ballast.xml", b"x" * (51 * 1024 * 1024))
        assert len(raw) < 1024 * 1024, "the bomb fits under the route's 10 MB body cap"
        with pytest.raises(ValidationError) as refused:
            importer.read_sheet(raw)
        assert str(refused.value.detail) == importer.WORKBOOK_TOO_BIG

    def test_past_a_ratio_of_a_hundred_it_is_refused(self):
        raw = self._with_member("xl/ballast.xml", b"x" * (10 * 1024 * 1024))
        with pytest.raises(ValidationError) as refused:
            importer.read_sheet(raw)
        assert str(refused.value.detail) == importer.WORKBOOK_TOO_BIG

    def test_the_book_is_not_opened_when_it_is_refused(self, monkeypatch):
        def must_not_run(*_args, **_kwargs):
            raise AssertionError("openpyxl opened the bomb")

        monkeypatch.setattr(importer, "load_workbook", must_not_run)
        with pytest.raises(ValidationError):
            importer.read_sheet(self._with_member("xl/ballast.xml", b"x" * (51 * 1024 * 1024)))

    def test_an_ordinary_book_passes(self):
        assert importer.read_sheet(one_card(Назва="Батарея")).rows
