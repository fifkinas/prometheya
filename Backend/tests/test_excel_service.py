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

from services.excel_service import (
    _generate_excel_response,
    generate_shift_report_buffer,
)

RUSSIAN_ONLY_LETTERS = re.compile(r"[ЁёЫыЭэЪъ]")


def _sheet_names(buffer: io.BytesIO) -> list[str]:
    with zipfile.ZipFile(buffer) as zf:
        workbook_xml = zf.read("xl/workbook.xml").decode("utf-8")
    return re.findall(r'<sheet[^>]*name="([^"]+)"', workbook_xml)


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
