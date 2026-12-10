import asyncio
import io
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import xlsxwriter
from fastapi.responses import StreamingResponse
from xlsxwriter.utility import xl_col_to_name

from core.output import defect_rate
from core.timeutils import content_disposition, today_kyiv
from services.spec_order import name_sort_key

KYIV_TZ = ZoneInfo("Europe/Kyiv")

# Every table cell in every report is bordered and vertically centred; the
# builders vary only colour, weight and alignment. One shared base instead of
# a dozen hand-copied format dicts that drifted apart over time.
_BORDERED_CELL = {"align": "center", "valign": "vcenter", "border": 1}

# Strings stay strings in every workbook this server writes («M2-20c»,
# 03.10.2026). xlsxwriter's `write()` turns a string that starts with `=` into
# a formula and one that looks like an address into a link, so a foreman's
# comment, a defect reason or a customer's order number typed as
# `=HYPERLINK("http://…","…")` would open in the director's Excel as a live
# formula. Every builder below passes these options; a report that needs a
# formula writes it with `write_formula` and says so.
SAFE_STRINGS = {"strings_to_formulas": False, "strings_to_urls": False}


def _bordered(workbook, **overrides):
    """A bordered table-cell format; overrides win over the shared base."""
    return workbook.add_format({**_BORDERED_CELL, **overrides})


def _write_header_row(worksheet, row, headers, fmt) -> None:
    for col, name in enumerate(headers):
        worksheet.write(row, col, name, fmt)


def _finish_print_layout(worksheet, last_row, last_col) -> None:
    """The one-page portrait layout all printed sheets share."""
    worksheet.print_area(0, 0, last_row, last_col)
    worksheet.set_paper(1)  # Letter
    worksheet.set_margins(left=0.25, right=0.25, top=0.25, bottom=0.25)
    worksheet.center_horizontally()
    worksheet.center_vertically()
    worksheet.fit_to_pages(1, 1)


def _generate_excel_response(df, base_filename) -> tuple[io.BytesIO, str]:
    output = io.BytesIO()
    with pd.ExcelWriter(
        output, engine="xlsxwriter", engine_kwargs={"options": SAFE_STRINGS}
    ) as writer:
        # "Звіт", not the Russian "Отчет" it shipped as: the sheet tab is
        # user-visible in three admin exports, and the policy is Ukrainian only.
        df.to_excel(writer, index=False, sheet_name="Звіт")
    output.seek(0)
    timestamp = datetime.now(KYIV_TZ).strftime("%Y-%m-%d_%H-%M")
    final_filename = f"{base_filename}_{timestamp}.xlsx"
    return output, final_filename


async def create_excel_response(df: pd.DataFrame, base_filename: str) -> StreamingResponse:
    output, final_filename = await asyncio.to_thread(_generate_excel_response, df, base_filename)
    headers = content_disposition(final_filename)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )


def _table_buffer(sheet: str, headers: list[str], rows: list[list[Any]]) -> io.BytesIO:
    """One plain sheet: a bold header row, then the rows as they are."""
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True, **SAFE_STRINGS})
    worksheet = workbook.add_worksheet(sheet)
    head = workbook.add_format({"bold": True, "bottom": 1})
    _write_header_row(worksheet, 0, headers, head)
    for r, row in enumerate(rows, start=1):
        for c, value in enumerate(row):
            worksheet.write(r, c, value)
    for c, name in enumerate(headers):
        widest = max([len(name)] + [len(str(row[c])) for row in rows if row[c] is not None])
        worksheet.set_column(c, c, min(48, widest + 2))
    worksheet.freeze_panes(1, 0)
    workbook.close()
    output.seek(0)
    return output


async def table_response(
    sheet: str, headers: list[str], rows: list[list[Any]], base_filename: str
) -> StreamingResponse:
    """A one-sheet workbook as a download, named by the day it was taken."""
    output = await asyncio.to_thread(_table_buffer, sheet, headers, rows)
    timestamp = datetime.now(KYIV_TZ).strftime("%Y-%m-%d_%H-%M")
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=content_disposition(f"{base_filename}_{timestamp}.xlsx"),
    )


# =================================================================
# 1. COMBINED REPORT (ATTENDANCE + OUTPUT) -> GOES TO TELEGRAM AND THE PRINTER
# =================================================================
# Frozen fallback for callers without database access (direct buffer tests).
# Every live caller passes the dictionary-driven map from
# services/spec_order.spec_priority_map instead — the director's drag-order
# of «Довідник посад» decides the sheet order, not this snapshot.
#
# Keyed by LABEL, which is why «Ж-1b» (05.09.2026) left it alone: the top bundle
# was relabelled «Керівник» → «Директор», and «Директор» has been the first key
# here since the sheet existed, so the wearer keeps the place he had. The
# «Керівник» line below now names nobody, and stays because this map is frozen
# by definition: a caller that hands in a row still labelled the old way must
# land on the old place, not at the bottom of the sheet with the free text.
# The same holds for «Паяльник» and «Старший паяльник», written «Паяльщик» and
# «Старший паяльщик» since P-192 (10.12.2026): both spellings keep the place.
_ROLE_PRIORITY_FALLBACK = {
    "Директор": 1,
    "Керівник": 2,
    "Керівник зміни": 3,
    "Бригадир": 4,
    "Груп лідер": 5,
    "Продукт інженер": 6,
    "Індастріал інженер": 7,
    "Старший паяльщик": 8,
    "Старший паяльник": 8,
    "Старший зварник": 9,
    "Паяльщик": 10,
    "Паяльник": 10,
    "Зварник": 11,
    "Оператор позиції комплектування": 12,
    "Препаратор": 13,
    "Фідер": 14,
    "Пакувальник": 15,
    "Різноробочий": 16,
    "Стажер паяльщик": 17,
    "Стажер зварник": 17,
    "Стажер": 17,
    "Студент": 18,
}


# The worker id a «Явка» row carries for the sort and nothing else: the row
# builders put it in, `generate_shift_report_buffer` leaves it out of the sheet.
ROW_WORKER_ID = "_worker_id"


def attendance_sort_key(role_priority: dict | None = None):
    """The «Явка» rows' order: «посада → прізвище → id» (invariant 28).

    One key for the one-day sheet, the 17:40 file and the period book («Ж-6»),
    so a period is the days laid end to end and not a second order. The surname
    collates through `name_sort_key`, never code points: by code point
    «Іваненко» sorts before «Андрієнко», because U+0406 («І») precedes U+0410
    («А»). The id settles two namesakes on one post, so they never swap places
    between two downloads of the same day.
    """
    ranks = role_priority if role_priority is not None else _ROLE_PRIORITY_FALLBACK

    def key(row: dict) -> tuple[int, str, int]:
        return (
            ranks.get(row.get("Спеціалізація", ""), 99),
            name_sort_key(str(row.get("Працівник", ""))),
            int(row.get(ROW_WORKER_ID) or 0),
        )

    return key


def attendance_order(rows: list[dict], role_priority: dict | None = None) -> list[dict]:
    """The rows sorted by `attendance_sort_key`, as a new list."""
    return sorted(rows, key=attendance_sort_key(role_priority))


# «Ж-9»: the note column only the by-«Оформлення» files carry.
NOTE_HEADER = "Примітка"


def generate_shift_report_buffer(
    att_data,
    log_data,
    target_date=None,
    role_priority=None,
    revision: int = 1,
    *,
    title_suffix: str | None = None,
    list_totals: list[tuple[str, str]] | None = None,
):
    """The «Явка» / «Виробіток» workbook of one day.

    The two keywords are «Ж-9»'s and additive: `title_suffix` names the list
    after the date («ЯВКА ЗА 02.11.2026 · ОФІЦІЙНІ»), `list_totals` adds bold
    lines under the per-post block. Neither is passed by the 17:40 file, Drive
    or the plain downloads, and with both absent the workbook is the one it
    was (`tests/test_attendance_by_employment.py`). A «Примітка» column, which
    only `services/employment_exports.py` puts in, takes the hours warning's
    soft yellow.
    """
    if not target_date:
        # today_kyiv() rather than date.today(): the container may start with a different
        # TZ, and then after 22:00 the report was dated tomorrow.
        target_date = today_kyiv()

    date_str = target_date.strftime("%d.%m.%Y")

    # A correction is a second sheet for the same day: it is printed and filed
    # next to the first one, and on paper nothing else tells them apart. The
    # office was meant to work from the newer figures, so the newer sheet has
    # to say so itself.
    correction_mark = "" if revision <= 1 else f" · КОРЕКЦІЯ №{revision}"

    if role_priority is None:
        role_priority = _ROLE_PRIORITY_FALLBACK

    # Attendance sorting — the shared key, which the period book uses too.
    att_data.sort(key=attendance_sort_key(role_priority))

    df_att = pd.DataFrame(
        [{k: v for k, v in row.items() if k != ROW_WORKER_ID} for row in att_data]
    )
    df_log = pd.DataFrame(log_data)

    output = io.BytesIO()
    with pd.ExcelWriter(
        output, engine="xlsxwriter", engine_kwargs={"options": SAFE_STRINGS}
    ) as writer:
        if not df_att.empty:
            df_att.to_excel(writer, sheet_name="Явка", index=False, startrow=1)
        if not df_log.empty:
            df_log.to_excel(writer, sheet_name="Виробіток", index=False, startrow=1)

        workbook = writer.book
        header_format = _bordered(workbook, bold=True, fg_color="#FFC000")
        title_format = _bordered(workbook, bold=True, font_size=14, bg_color="#D9E1F2")
        cell_center = _bordered(workbook)
        cell_left = _bordered(workbook, align="left")

        # --- "ЯВКА" SHEET ---
        if not df_att.empty:
            ws_att = writer.sheets["Явка"]

            def _status(font_color, bg_color):
                return _bordered(workbook, bold=True, font_color=font_color, bg_color=bg_color)

            # Attendance statuses in the "Явка" column, one colour each. Order
            # matters to Excel — first matching rule wins — so the plain "Ні"
            # stays last as the fallback.
            status_formats = [
                ("Так", _status("#006100", "#C6EFCE")),
                ("Лікарняний", _status("#1E3A8A", "#DBEAFE")),  # soft blue
                ("Відпустка", _status("#064E3B", "#D1FAE5")),  # soft green
                ("Відгул", _status("#78350F", "#FEF3C7")),  # soft yellow
                ("Прогул", _status("#7F1D1D", "#FEE2E2")),  # soft red
                ("Ні", _status("#9C0006", "#FFC7CE")),
            ]

            # Soft yellow for non-standard hours
            format_warn_time = _status("#9C6500", "#FFF2CC")

            max_col_idx = len(df_att.columns) - 1
            last_col_letter = xl_col_to_name(max_col_idx)
            title = f"ЯВКА ЗА {date_str}{correction_mark}"
            if title_suffix:
                title += f" · {title_suffix}"
            ws_att.merge_range(f"A1:{last_col_letter}1", title, title_format)

            ws_att.set_column("A:A", 35, cell_left)
            ws_att.set_column(f"B:{last_col_letter}", 20, cell_center)
            # The status column carries the longest strings on the sheet
            # ("Лікарняний"), and at 20 the widest of them spilled over D.
            # Re-passing cell_center is not optional: this call is also what
            # gives the column its default borders and centring, and a bare
            # width would drop both for every cell pandas writes unformatted.
            ws_att.set_column("C:C", 24, cell_center)

            _write_header_row(ws_att, 1, df_att.columns.values, header_format)

            last_row_idx = len(att_data) + 2

            # Colour highlighting per attendance status
            for status, fmt in status_formats:
                ws_att.conditional_format(
                    f"C3:C{last_row_idx}",
                    {"type": "cell", "criteria": "==", "value": f'"{status}"', "format": fmt},
                )

            # Conditional formatting for hours (yellow for deviations)
            ws_att.conditional_format(
                f"D3:D{last_row_idx}",
                {
                    "type": "formula",
                    "criteria": '=AND(D3<>"9 год", D3<>"-", D3<>"")',
                    "format": format_warn_time,
                },
            )

            # Totals block: present headcount per specialization
            spec_counts: dict[str, int] = {}
            for row in att_data:
                # Count only those marked "Так" (i.e. present)
                if row.get("Явка") == "Так":
                    sp = row.get("Спеціалізація", "")
                    spec_counts[sp] = spec_counts.get(sp, 0) + 1

            sorted_spec_counts = sorted(
                spec_counts.items(), key=lambda item: role_priority.get(item[0], 99)
            )

            current_row = last_row_idx + 2
            ws_att.merge_range(
                f"A{current_row}:B{current_row}", "ПІДСУМОК (Присутні):", header_format
            )
            current_row += 1

            for sp, count in sorted_spec_counts:
                ws_att.write(current_row - 1, 0, sp, cell_left)
                ws_att.write(current_row - 1, 1, f"{count} чол.", cell_center)
                current_row += 1

            # «Ж-9»: the formats are made only when used, so a plain file's
            # styles stay what they were.
            if NOTE_HEADER in df_att.columns:
                note_col = xl_col_to_name(list(df_att.columns).index(NOTE_HEADER))
                ws_att.set_column(f"{note_col}:{note_col}", 26, cell_center)
                ws_att.conditional_format(
                    f"{note_col}3:{note_col}{last_row_idx}",
                    {"type": "no_blanks", "format": format_warn_time},
                )
            if list_totals:
                total_left = _bordered(workbook, bold=True, align="left")
                total_center = _bordered(workbook, bold=True)
                current_row += 1
                for label, value in list_totals:
                    ws_att.write(current_row - 1, 0, label, total_left)
                    ws_att.write(current_row - 1, 1, value, total_center)
                    current_row += 1

            _finish_print_layout(ws_att, current_row - 1, max_col_idx)

        # --- "ВИРОБІТОК" SHEET ---
        if not df_log.empty:
            ws_log = writer.sheets["Виробіток"]
            max_col_idx_log = len(df_log.columns) - 1
            last_col_letter_log = xl_col_to_name(max_col_idx_log)
            ws_log.merge_range(
                f"A1:{last_col_letter_log}1",
                f"ВИРОБІТОК ЗА {date_str}{correction_mark}",
                title_format,
            )

            ws_log.set_column("A:B", 30, cell_left)
            ws_log.set_column(f"C:{last_col_letter_log}", 18, cell_center)

            _write_header_row(ws_log, 1, df_log.columns.values, header_format)

            _finish_print_layout(ws_log, len(log_data) + 1, max_col_idx_log)

    output.seek(0)
    return output


# =================================================================
# 2. CORPORATE OUTPUT REPORT -> GOES TO GOOGLE DRIVE ONLY
# =================================================================
def generate_corporate_worklog_buffer(
    log_data: list, target_date=None, foreman_name="Невідомо"
) -> io.BytesIO:
    """Produces a strict enterprise report covering production only (NO ATTENDANCE)"""
    if not target_date:
        # today_kyiv() rather than date.today(): the container may start with a different
        # TZ, and then after 22:00 the report was dated tomorrow.
        target_date = today_kyiv()
    date_str = target_date.strftime("%d.%m.%Y")

    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True, **SAFE_STRINGS})
    worksheet = workbook.add_worksheet("Виробництво")

    # --- APPLE/TESLA COLOUR SCHEME ---
    color_head_bg = "#1E293B"
    color_head_fg = "#FFFFFF"
    color_zebra_1 = "#F8FAFC"
    color_zebra_2 = "#FFFFFF"
    color_norm_bg = "#DCFCE7"
    color_norm_fg = "#166534"
    color_def_bg = "#FEE2E2"
    color_def_fg = "#991B1B"
    color_border = "#E2E8F0"

    # --- FORMATS ---
    head_format = _bordered(
        workbook,
        bold=True,
        fg_color=color_head_bg,
        font_color=color_head_fg,
        border_color=color_border,
        font_size=11,
    )
    # The report title is the one unbordered cell — it sits above the table.
    title_format = workbook.add_format(
        {
            "bold": True,
            "align": "left",
            "valign": "vcenter",
            "font_size": 14,
            "font_color": "#1E293B",
        }
    )

    z_center_1 = _bordered(workbook, bg_color=color_zebra_1, border_color=color_border)
    z_center_2 = _bordered(workbook, bg_color=color_zebra_2, border_color=color_border)
    z_left_1 = _bordered(workbook, align="left", bg_color=color_zebra_1, border_color=color_border)
    z_left_2 = _bordered(workbook, align="left", bg_color=color_zebra_2, border_color=color_border)

    norm_format = _bordered(
        workbook,
        bold=True,
        bg_color=color_norm_bg,
        font_color=color_norm_fg,
        border_color=color_border,
    )
    def_format = _bordered(
        workbook,
        bold=True,
        bg_color=color_def_bg,
        font_color=color_def_fg,
        border_color=color_border,
    )

    # --- HEADER ---
    worksheet.merge_range(
        "A1:I1", f"ЗВІТ ВИРОБНИЦТВА | Бригадир: {foreman_name} | Дата: {date_str}", title_format
    )
    worksheet.set_row(0, 35)

    # The rows arriving here are already merged per (worker, item, task) by
    # core/output.py, so a «Фаза дня» column had nothing left to say — it read
    # «Ранок» for every line of every report, because the merged dict never
    # carried a phase and the fallback was MORNING. Likewise the «Статус»
    # column, which printed «НОРМА» unconditionally for the same reason: the
    # merged dict had no defect key either. Both are replaced by the two figures
    # the merge does produce, and by the rate between them.
    #
    # The last two carry what a defect row said about itself. Both are blank
    # far more often than not — they are optional by owner decision — and that
    # is the point: a blank «Причина» beside a red «Брак» is the report telling
    # the office that nobody wrote down why, which is a thing worth seeing.
    headers = [
        "ID",
        "Ім'я працівника",
        "Виріб (Батарея)",
        "Етап",
        "Придатних",
        "Брак",
        "% браку",
        "Причина браку",
        "Етап виявлення",
    ]
    _write_header_row(worksheet, 2, headers, head_format)
    worksheet.set_row(2, 25)

    # Column widths
    col_widths = {0: 6, 1: 35, 2: 30, 3: 15, 4: 14, 5: 12, 6: 12, 7: 34, 8: 18}
    for col, width in col_widths.items():
        worksheet.set_column(col, col, width)

    row_idx = 3
    for i, log in enumerate(log_data, 1):
        worker_name = log.get("Працівник", log.get("worker_name", "Невідомо"))
        battery = log.get(
            "Виріб (Батарея)", log.get("Батарея", log.get("battery_name", "Невідомо"))
        )
        task_type = log.get("Тип роботи", log.get("task_type", ""))
        good = log.get("Придатних (шт)", log.get("good", 0))
        defect = log.get("Брак (шт)", log.get("defect", 0))
        rate = log.get("% браку", defect_rate(good, defect))
        reason = log.get("Причина браку", "")
        stage = log.get("Етап виявлення", "")

        z_c = z_center_1 if i % 2 != 0 else z_center_2
        z_l = z_left_1 if i % 2 != 0 else z_left_2
        # The row is coloured by whether it HAS defects, so a bad batch is
        # findable by eye on a printed sheet — which is how the office reads it.
        stat_fmt = def_format if defect else norm_format

        worksheet.write(row_idx, 0, f"#{i}", z_c)
        worksheet.write(row_idx, 1, worker_name, z_l)
        worksheet.write(row_idx, 2, battery, z_l)
        worksheet.write(row_idx, 3, task_type, z_c)
        worksheet.write(row_idx, 4, f"{good} шт.", z_c)
        worksheet.write(row_idx, 5, f"{defect} шт.", stat_fmt)
        worksheet.write(row_idx, 6, f"{rate}%", z_c)
        worksheet.write(row_idx, 7, reason, z_l)
        worksheet.write(row_idx, 8, stage, z_c)

        worksheet.set_row(row_idx, 22)
        row_idx += 1

    _finish_print_layout(worksheet, row_idx - 1, 8)

    workbook.close()
    output.seek(0)
    return output
