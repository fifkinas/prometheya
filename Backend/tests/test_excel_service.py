"""
Structural checks on the Excel generators.

The sheet tab is user-visible: the bookkeeper opens these files. The generic
export shipped for months with a *Russian* sheet name ("Отчет"), which the
language policy rules out entirely — everything a user sees is Ukrainian.
The workbook is inspected as a zip (an .xlsx is one), so the test needs no
reading engine beyond the standard library.
"""

import io
import re
import zipfile

import pandas as pd
import pytest

from database.models import PrintLog
from services.admin_service import get_stats_dataframe, get_workers_dataframe
from services.excel_service import (
    _generate_excel_response,
    generate_shift_report_buffer,
)

RUSSIAN_ONLY_LETTERS = re.compile(r"[ЁёЫыЭэЪъ]")


def _sheet_names(buffer: io.BytesIO) -> list[str]:
    with zipfile.ZipFile(buffer) as zf:
        workbook_xml = zf.read("xl/workbook.xml").decode("utf-8")
    return re.findall(r'<sheet[^>]*name="([^"]+)"', workbook_xml)


def _all_text(buffer: io.BytesIO) -> str:
    """Every string the workbook actually contains, as one blob.

    An absence test has to be made against the file, not against the frame it
    was built from: «this column is not in the DataFrame» and «this telephone
    number is not in the download» are different claims, and only the second
    one is the security property. xlsx keeps its text in one shared table, so
    reading that part is the whole of it — and it needs no reader library.
    """
    with zipfile.ZipFile(buffer) as zf:
        if "xl/sharedStrings.xml" not in zf.namelist():
            return ""
        return zf.read("xl/sharedStrings.xml").decode("utf-8")


def test_generic_export_sheet_is_named_in_ukrainian():
    df = pd.DataFrame([{"Працівник": "Тест", "Кількість": 1}])

    buffer, filename = _generate_excel_response(df, "factory_logs")

    names = _sheet_names(buffer)
    assert names == ["Звіт"], f"очікували лист «Звіт», отримали {names}"
    assert filename.startswith("factory_logs_")


def test_shift_report_sheets_are_named_in_ukrainian():
    att = [
        {
            "Працівник": "Тест",
            "Спеціалізація": "Паяльщик",
            "Явка": "Так",
            "Відпрацьований час": "9 год",
        }
    ]
    logs = [
        {
            "Працівник": "Тест",
            "Виріб (Батарея)": "PRO-6S3P",
            "Тип роботи": "Паяння",
            "Кількість (шт)": 5,
        }
    ]

    buffer = generate_shift_report_buffer(att, logs)

    assert _sheet_names(buffer) == ["Явка", "Виробіток"]


def test_the_attendance_sheet_sorts_by_the_passed_priority_map():
    """The buffer must rank rows by the caller's map (the director's
    drag-order via spec_priority_map), not the frozen fallback."""
    att = [
        {"Працівник": "Анна", "Спеціалізація": "Паяльщик", "Явка": "Так"},
        {"Працівник": "Богдан", "Спеціалізація": "Зварник", "Явка": "Так"},
    ]

    # Welders dragged ABOVE solderers — the fallback says the opposite.
    buffer = generate_shift_report_buffer(att, [], role_priority={"Зварник": 1, "Паяльщик": 2})

    with zipfile.ZipFile(buffer) as zf:
        shared = zf.read("xl/sharedStrings.xml").decode("utf-8")
    assert shared.index("Богдан") < shared.index("Анна"), (
        "the sheet ignored the passed role_priority map"
    )


def test_every_attendance_status_fits_inside_its_column():
    """
    «Відгул / За свій рахунок» — 24 characters — was written into a column 20
    wide and spilled over the hours beside it on the bookkeeper's printout.

    The labels are read back out of the sheet's own conditional-formatting
    rules rather than listed here, so the check follows whatever wording the
    statuses take next instead of going stale the first time one changes.
    """
    att = [
        {
            "Працівник": "Тест",
            "Спеціалізація": "Зварник",
            "Явка": "Відгул",
            "Відпрацьований час": "-",
            "Коментарі": "",
        }
    ]

    buffer = generate_shift_report_buffer(att, [])

    with zipfile.ZipFile(buffer) as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")

    width = float(re.search(r'<col min="3" max="3" width="([\d.]+)"', sheet_xml).group(1))

    # Only the status column's block: the hours column next door is ruled by a
    # formula, not by a literal to measure.
    # xlsxwriter collapses a one-row range, so "C3:C3" is written as "C3".
    status_block = re.search(
        r'<conditionalFormatting sqref="C\d+(?::C\d+)?">(.*?)</conditionalFormatting>',
        sheet_xml,
        re.DOTALL,
    )
    statuses = re.findall(r"<formula>\"([^\"]+)\"</formula>", status_block.group(1))
    assert statuses, "the status column lost its colour rules"

    for status in statuses:
        assert len(status) <= width, (
            f"«{status}» — {len(status)} символів у колонці шириною {width}"
        )


def test_no_russian_letters_anywhere_in_the_workbook_strings():
    """Letters that exist in Russian but not Ukrainian must not appear at all."""
    df = pd.DataFrame([{"Працівник": "Тест"}])

    buffer, _ = _generate_excel_response(df, "factory_logs")

    with zipfile.ZipFile(buffer) as zf:
        for member in ("xl/workbook.xml", "xl/sharedStrings.xml"):
            if member in zf.namelist():
                assert not RUSSIAN_ONLY_LETTERS.search(zf.read(member).decode("utf-8")), (
                    f"російські літери у {member}"
                )


# ---------------------------------------------------------------------------
# The two downloads nothing had ever asked for.
#
# `/export/workers` and `/export/stats` are one line of router each, so they
# read as too small to test -- and they were the only two Excel routes no test
# had ever requested. Both build their sheet from a real query, and the stats
# one carries the fix that stopped it reading every row of print_logs into
# pandas before grouping. A download the bookkeeper takes once a month is
# exactly the kind that breaks unnoticed.
# ---------------------------------------------------------------------------


@pytest.mark.db
class TestStaffDownload:
    async def test_the_sheet_names_a_person_in_the_columns_the_bookkeeper_expects(
        self, db, make_worker
    ):
        await make_worker(
            "worker",
            full_name="Іваненко Іван",
            phone="+380501234567",
            email="ivan@example.com",
        )

        df = await get_workers_dataframe(db, office=True)

        assert list(df.columns) == [
            "Унікальний код",
            "ПІБ",
            "Email",
            "Телефон",
            "Роль в системі",
            "Спеціалізація",
        ]
        row = df[df["ПІБ"] == "Іваненко Іван"].iloc[0]
        assert row["Телефон"] == "+380501234567"
        # Codes are for the database; the sheet is read by a person.
        assert row["Роль в системі"] != "worker"

    async def test_the_foreman_s_copy_carries_no_contacts_and_the_default_is_his(
        self, db, make_worker
    ):
        """M2-19-5: the column order is the office's, minus two columns.

        Called with no `office` at all, deliberately — the default is the half
        of this that actually protects anything. Every caller that forgets the
        argument gets the sheet without contacts on it; a default the other way
        round would mean the next route to reach this function leaks the
        plant's telephone book by omission.
        """
        await make_worker(
            "worker",
            full_name="Іваненко Іван",
            phone="+380501234567",
            email="ivan@example.com",
        )

        df = await get_workers_dataframe(db)

        assert list(df.columns) == [
            "Унікальний код",
            "ПІБ",
            "Роль в системі",
            "Спеціалізація",
        ]
        # And the sheet still does its job: it names the person and their post.
        row = df[df["ПІБ"] == "Іваненко Іван"].iloc[0]
        assert row["Роль в системі"] != "worker"

    async def test_a_person_with_no_post_reads_as_a_dash_not_as_nothing(self, db, make_worker):
        await make_worker("worker", full_name="Безпосадовий Петро", specialization=None)

        df = await get_workers_dataframe(db)

        row = df[df["ПІБ"] == "Безпосадовий Петро"].iloc[0]
        assert row["Спеціалізація"] == "-"

    async def test_the_route_answers_with_a_workbook(self, client, make_worker, auth_cookie):
        director = await make_worker("super_admin")

        res = await client.get("/api/v1/admin/export/workers", headers=auth_cookie(director))

        assert res.status_code == 200, res.text
        assert _sheet_names(io.BytesIO(res.content)) == ["Звіт"]

    async def test_the_foreman_downloads_the_roster_without_the_telephone_book(
        self, client, db, make_worker, auth_cookie
    ):
        """M2-19-5, at the door rather than at the function.

        «Бригадир» holds DOWNLOAD_EXCEL, so this file was one click away from
        him — and it carried every number in the plant, including the
        director's, which no screen of his would have shown. The assertion goes
        through the workbook's own bytes because that is what leaves the
        server: a column dropped from the frame but written into the sheet by
        some other path would still be a leak.
        """
        director = await make_worker("super_admin", phone="+380509998877")
        foreman = await make_worker("sub_admin", full_name="Бригадиренко Богдан")
        await db.commit()

        his = await client.get("/api/v1/admin/export/workers", headers=auth_cookie(foreman))
        hers = await client.get("/api/v1/admin/export/workers", headers=auth_cookie(director))

        assert his.status_code == 200, his.text
        assert hers.status_code == 200, hers.text
        assert director.phone not in _all_text(io.BytesIO(his.content))
        # Not a sheet emptied of everything: the roster is still a roster, and
        # the office copy is unchanged.
        assert "Бригадиренко Богдан" in _all_text(io.BytesIO(his.content))
        assert director.phone in _all_text(io.BytesIO(hers.content))


@pytest.mark.db
class TestPrintStatsDownload:
    async def test_totals_are_added_up_per_person_and_role(self, db, make_worker):
        worker = await make_worker("worker", full_name="Коваленко Сергій")
        db.add_all(
            [
                PrintLog(worker_id=worker.id, role="solderer", amount=30),
                PrintLog(worker_id=worker.id, role="solderer", amount=12),
                PrintLog(worker_id=worker.id, role="welder", amount=5),
            ]
        )
        await db.flush()

        df = await get_stats_dataframe(db)

        mine = df[df["Співробітник"] == "Коваленко Сергій"]
        totals = dict(zip(mine["Роль"], mine["Всього надруковано (шт)"], strict=True))
        assert sorted(totals.values(), reverse=True) == [42, 5], (
            "the two solderer rows were not summed in SQL"
        )

    async def test_a_deleted_worker_keeps_their_labels_under_a_name(self, db):
        """outerjoin, not join (invariant 3): print_logs outlive the row that
        made them, and dropping those labels would understate the plant."""
        db.add(PrintLog(worker_id=None, role="solderer", amount=7))
        await db.flush()

        df = await get_stats_dataframe(db)

        orphaned = df[df["Співробітник"] == "Видалений/Невідомий"]
        assert not orphaned.empty
        assert int(orphaned["Всього надруковано (шт)"].sum()) >= 7

    async def test_an_empty_log_still_produces_the_columns(self, db):
        """A month with nothing printed must open, not raise: the bookkeeper
        gets an empty sheet with headers, which is an answer."""
        from sqlalchemy import delete

        await db.execute(delete(PrintLog))
        await db.flush()

        df = await get_stats_dataframe(db)

        assert list(df.columns) == ["Співробітник", "Роль", "Всього надруковано (шт)"]
        assert df.empty

    async def test_the_route_answers_with_a_workbook(self, client, make_worker, auth_cookie):
        director = await make_worker("super_admin")

        res = await client.get("/api/v1/admin/export/stats", headers=auth_cookie(director))

        assert res.status_code == 200, res.text
        assert _sheet_names(io.BytesIO(res.content)) == ["Звіт"]
