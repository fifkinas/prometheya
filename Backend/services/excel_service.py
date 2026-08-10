import asyncio
import io
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import xlsxwriter
from fastapi.responses import StreamingResponse

from core.timeutils import content_disposition, today_kyiv

KYIV_TZ = ZoneInfo("Europe/Kyiv")


def _generate_excel_response(df, base_filename) -> tuple[io.BytesIO, str]:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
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


# =================================================================
# 1. COMBINED REPORT (ATTENDANCE + OUTPUT) -> GOES TO TELEGRAM AND THE PRINTER
# =================================================================
def generate_shift_report_buffer(att_data, log_data, target_date=None):
    if not target_date:
        # today_kyiv() rather than date.today(): the container may start with a different
        # TZ, and then after 22:00 the report was dated tomorrow.
        target_date = today_kyiv()

    date_str = target_date.strftime("%d.%m.%Y")

    ROLE_PRIORITY = {
        "Директор": 1,
        "Керівник": 2,
        "Керівник зміни": 3,
        "Бригадир": 4,
        "Груп лідер": 5,
        "Продукт інженер": 6,
        "Індастріал інженер": 7,
        "Старший пайщик": 8,
        "Старший сварщик": 9,
        "Пайщик": 10,
        "Сварщик": 11,
        "Оператор позиції комплектування": 12,
        "Препаратор": 13,
        "Фідер": 14,
        "Упаковщик": 15,
        "Різноробочий": 16,
        "Стажер": 17,
        "Студент": 18,
    }

    # Attendance sorting
    att_data.sort(
        key=lambda x: (ROLE_PRIORITY.get(x.get("Спеціалізація", ""), 99), x.get("Працівник", ""))
    )

    df_att = pd.DataFrame(att_data)
    df_log = pd.DataFrame(log_data)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        if not df_att.empty:
            df_att.to_excel(writer, sheet_name="Явка", index=False, startrow=1)
        if not df_log.empty:
            df_log.to_excel(writer, sheet_name="Виробіток", index=False, startrow=1)

        workbook = writer.book
        header_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "fg_color": "#FFC000",
                "border": 1,
            }
        )
        title_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "font_size": 14,
                "bg_color": "#D9E1F2",
                "border": 1,
            }
        )
        cell_center = workbook.add_format({"align": "center", "valign": "vcenter", "border": 1})
        cell_left = workbook.add_format({"align": "left", "valign": "vcenter", "border": 1})

        # --- "ЯВКА" SHEET ---
        if not df_att.empty:
            ws_att = writer.sheets["Явка"]
            format_yes = workbook.add_format(
                {
                    "align": "center",
                    "valign": "vcenter",
                    "border": 1,
                    "font_color": "#006100",
                    "bg_color": "#C6EFCE",
                    "bold": True,
                }
            )
            format_no = workbook.add_format(
                {
                    "align": "center",
                    "valign": "vcenter",
                    "border": 1,
                    "font_color": "#9C0006",
                    "bg_color": "#FFC7CE",
                    "bold": True,
                }
            )

            # 🔥 NEW: soft colours for the different absence reasons
            format_sick = workbook.add_format(
                {
                    "align": "center",
                    "valign": "vcenter",
                    "border": 1,
                    "font_color": "#1E3A8A",
                    "bg_color": "#DBEAFE",
                    "bold": True,
                }
            )  # Soft blue
            format_vacation = workbook.add_format(
                {
                    "align": "center",
                    "valign": "vcenter",
                    "border": 1,
                    "font_color": "#064E3B",
                    "bg_color": "#D1FAE5",
                    "bold": True,
                }
            )  # Soft green
            format_personal = workbook.add_format(
                {
                    "align": "center",
                    "valign": "vcenter",
                    "border": 1,
                    "font_color": "#78350F",
                    "bg_color": "#FEF3C7",
                    "bold": True,
                }
            )  # Soft yellow
            format_truancy = workbook.add_format(
                {
                    "align": "center",
                    "valign": "vcenter",
                    "border": 1,
                    "font_color": "#7F1D1D",
                    "bg_color": "#FEE2E2",
                    "bold": True,
                }
            )  # Soft red

            # Soft yellow format for non-standard hours
            format_warn_time = workbook.add_format(
                {
                    "align": "center",
                    "valign": "vcenter",
                    "border": 1,
                    "font_color": "#9C6500",
                    "bg_color": "#FFF2CC",
                    "bold": True,
                }
            )

            max_col_idx = len(df_att.columns) - 1
            last_col_letter = xlsxwriter.utility.xl_col_to_name(max_col_idx)
            ws_att.merge_range(f"A1:{last_col_letter}1", f"ЯВКА ЗА {date_str}", title_format)

            ws_att.set_column("A:A", 35, cell_left)
            ws_att.set_column(f"B:{last_col_letter}", 20, cell_center)

            for col_num, value in enumerate(df_att.columns.values):
                ws_att.write(1, col_num, value, header_format)

            last_row_idx = len(att_data) + 2

            # 🔥 COLOUR HIGHLIGHTING
            ws_att.conditional_format(
                f"C3:C{last_row_idx}",
                {"type": "cell", "criteria": "==", "value": '"Так"', "format": format_yes},
            )
            ws_att.conditional_format(
                f"C3:C{last_row_idx}",
                {"type": "cell", "criteria": "==", "value": '"Лікарняний"', "format": format_sick},
            )
            ws_att.conditional_format(
                f"C3:C{last_row_idx}",
                {
                    "type": "cell",
                    "criteria": "==",
                    "value": '"Відпустка"',
                    "format": format_vacation,
                },
            )
            ws_att.conditional_format(
                f"C3:C{last_row_idx}",
                {
                    "type": "cell",
                    "criteria": "==",
                    "value": '"Відгул / За свій рахунок"',
                    "format": format_personal,
                },
            )
            ws_att.conditional_format(
                f"C3:C{last_row_idx}",
                {"type": "cell", "criteria": "==", "value": '"Прогул"', "format": format_truancy},
            )
            # Fallback for a plain "Ні"
            ws_att.conditional_format(
                f"C3:C{last_row_idx}",
                {"type": "cell", "criteria": "==", "value": '"Ні"', "format": format_no},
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

            # ==========================================
            # 🔥 RESTORED TOTALS BLOCK
            # ==========================================
            spec_counts = {}
            for row in att_data:
                # Count only those marked "Так" (i.e. present)
                if row.get("Явка") == "Так":
                    sp = row.get("Спеціалізація", "")
                    spec_counts[sp] = spec_counts.get(sp, 0) + 1

            sorted_spec_counts = sorted(
                spec_counts.items(), key=lambda item: ROLE_PRIORITY.get(item[0], 99)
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

            ws_att.print_area(0, 0, current_row - 1, max_col_idx)

            # Page setup
            ws_att.set_paper(1)  # Letter (1)
            ws_att.set_margins(left=0.25, right=0.25, top=0.25, bottom=0.25)
            ws_att.center_horizontally()
            ws_att.center_vertically()
            ws_att.fit_to_pages(1, 1)

        # --- "ВИРОБІТОК" SHEET ---
        if not df_log.empty:
            ws_log = writer.sheets["Виробіток"]
            max_col_idx_log = len(df_log.columns) - 1
            last_col_letter_log = xlsxwriter.utility.xl_col_to_name(max_col_idx_log)
            ws_log.merge_range(
                f"A1:{last_col_letter_log}1", f"ВИРОБІТОК ЗА {date_str}", title_format
            )

            ws_log.set_column("A:B", 30, cell_left)
            ws_log.set_column(f"C:{last_col_letter_log}", 18, cell_center)

            for col_num, value in enumerate(df_log.columns.values):
                ws_log.write(1, col_num, value, header_format)

            ws_log.print_area(0, 0, len(log_data) + 1, max_col_idx_log)

            ws_log.set_paper(1)
            ws_log.set_margins(left=0.25, right=0.25, top=0.25, bottom=0.25)
            ws_log.center_horizontally()
            ws_log.center_vertically()
            ws_log.fit_to_pages(1, 1)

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
    workbook = xlsxwriter.Workbook(output, {"in_memory": True})
    worksheet = workbook.add_worksheet("Виробництво")

    # --- APPLE/TESLA COLOUR SCHEME ---
    COLOR_HEAD_BG = "#1E293B"
    COLOR_HEAD_FG = "#FFFFFF"
    COLOR_ZEBRA_1 = "#F8FAFC"
    COLOR_ZEBRA_2 = "#FFFFFF"
    COLOR_NORM_BG = "#DCFCE7"
    COLOR_NORM_FG = "#166534"
    COLOR_DEF_BG = "#FEE2E2"
    COLOR_DEF_FG = "#991B1B"
    COLOR_BORDER = "#E2E8F0"

    # --- FORMATS ---
    head_format = workbook.add_format(
        {
            "bold": True,
            "align": "center",
            "valign": "vcenter",
            "fg_color": COLOR_HEAD_BG,
            "font_color": COLOR_HEAD_FG,
            "border": 1,
            "border_color": COLOR_BORDER,
            "font_size": 11,
        }
    )
    title_format = workbook.add_format(
        {
            "bold": True,
            "align": "left",
            "valign": "vcenter",
            "font_size": 14,
            "font_color": "#1E293B",
        }
    )

    z_center_1 = workbook.add_format(
        {
            "align": "center",
            "valign": "vcenter",
            "bg_color": COLOR_ZEBRA_1,
            "border": 1,
            "border_color": COLOR_BORDER,
        }
    )
    z_center_2 = workbook.add_format(
        {
            "align": "center",
            "valign": "vcenter",
            "bg_color": COLOR_ZEBRA_2,
            "border": 1,
            "border_color": COLOR_BORDER,
        }
    )

    z_left_1 = workbook.add_format(
        {
            "align": "left",
            "valign": "vcenter",
            "bg_color": COLOR_ZEBRA_1,
            "border": 1,
            "border_color": COLOR_BORDER,
        }
    )
    z_left_2 = workbook.add_format(
        {
            "align": "left",
            "valign": "vcenter",
            "bg_color": COLOR_ZEBRA_2,
            "border": 1,
            "border_color": COLOR_BORDER,
        }
    )

    norm_format = workbook.add_format(
        {
            "bold": True,
            "align": "center",
            "valign": "vcenter",
            "bg_color": COLOR_NORM_BG,
            "font_color": COLOR_NORM_FG,
            "border": 1,
            "border_color": COLOR_BORDER,
        }
    )
    def_format = workbook.add_format(
        {
            "bold": True,
            "align": "center",
            "valign": "vcenter",
            "bg_color": COLOR_DEF_BG,
            "font_color": COLOR_DEF_FG,
            "border": 1,
            "border_color": COLOR_BORDER,
        }
    )

    # --- HEADER ---
    worksheet.merge_range(
        "A1:G1", f"ЗВІТ ВИРОБНИЦТВА | Бригадир: {foreman_name} | Дата: {date_str}", title_format
    )
    worksheet.set_row(0, 35)

    headers = [
        "ID",
        "Ім'я працівника",
        "Виріб (Батарея)",
        "Етап",
        "Фаза дня",
        "Кількість",
        "Статус",
    ]
    for col_idx, h in enumerate(headers):
        worksheet.write(2, col_idx, h, head_format)
        worksheet.set_row(2, 25)

    # Column widths
    col_widths = {0: 6, 1: 35, 2: 30, 3: 15, 4: 15, 5: 12, 6: 15}
    for col, width in col_widths.items():
        worksheet.set_column(col, col, width)

    # --- DATA ---
    phases_map = {"MORNING": "Ранок", "AFTERNOON": "День", "EVENING": "Вечір"}

    row_idx = 3
    for i, log in enumerate(log_data, 1):
        worker_name = log.get("Працівник", log.get("worker_name", "Невідомо"))
        battery = log.get("Батарея", log.get("battery_name", "Невідомо"))
        task_type = log.get("Тип роботи", log.get("task_type", ""))
        phase_raw = log.get("Фаза", log.get("time_period", "MORNING"))
        phase = phases_map.get(phase_raw, phase_raw)
        amount = log.get("Кількість", log.get("amount", 0))
        is_defect = log.get("Брак", log.get("is_defect", False))

        status_text = "БРАК" if is_defect else "НОРМА"

        z_c = z_center_1 if i % 2 != 0 else z_center_2
        z_l = z_left_1 if i % 2 != 0 else z_left_2
        stat_fmt = def_format if is_defect else norm_format

        worksheet.write(row_idx, 0, f"#{i}", z_c)
        worksheet.write(row_idx, 1, worker_name, z_l)
        worksheet.write(row_idx, 2, battery, z_l)
        worksheet.write(row_idx, 3, task_type, z_c)
        worksheet.write(row_idx, 4, phase, z_c)
        worksheet.write(row_idx, 5, f"{amount} шт.", z_c)
        worksheet.write(row_idx, 6, status_text, stat_fmt)

        worksheet.set_row(row_idx, 22)
        row_idx += 1

    worksheet.print_area(0, 0, row_idx - 1, 6)

    worksheet.set_paper(1)
    worksheet.set_margins(left=0.25, right=0.25, top=0.25, bottom=0.25)
    worksheet.center_horizontally()
    worksheet.center_vertically()
    worksheet.fit_to_pages(1, 1)

    workbook.close()
    output.seek(0)
    return output
