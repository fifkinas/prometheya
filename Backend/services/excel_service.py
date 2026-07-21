import asyncio
import io
import pandas as pd
from fastapi.responses import StreamingResponse
from datetime import datetime
from zoneinfo import ZoneInfo

KYIV_TZ = ZoneInfo("Europe/Kyiv")

def _generate_excel_response(df, base_filename) -> tuple[io.BytesIO, str]:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        df.to_excel(writer, index=False, sheet_name='Отчет')
    output.seek(0)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
    final_filename = f"{base_filename}_{timestamp}.xlsx"
    return output, final_filename

async def create_excel_response(df: pd.DataFrame, base_filename: str) -> StreamingResponse:
    output, final_filename = await asyncio.to_thread(_generate_excel_response, df, base_filename)
    headers = {'Content-Disposition': f'attachment; filename="{final_filename}"'}
    return StreamingResponse(
        output,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers=headers
    )

# 🔥 НОВА ФУНКЦІЯ: Робить красивий звіт з Явкою та Виробітком (для всіх сервісів)
def generate_shift_report_buffer(att_data: list, log_data: list) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        df_att = pd.DataFrame(att_data if att_data else [{"Info": "Немає даних"}])
        df_log = pd.DataFrame(log_data if log_data else [{"Info": "Немає даних"}])

        df_att.to_excel(writer, sheet_name="Явка", index=False)
        df_log.to_excel(writer, sheet_name="Виробіток", index=False)

        workbook = writer.book
        worksheet_att = writer.sheets['Явка']
        worksheet_log = writer.sheets['Виробіток']

        # Створюємо стилі
        header_format = workbook.add_format({'bold': True, 'align': 'center', 'valign': 'vcenter', 'fg_color': '#FFC000', 'border': 1})
        cell_center = workbook.add_format({'align': 'center', 'valign': 'vcenter', 'border': 1})
        cell_left = workbook.add_format({'align': 'left', 'valign': 'vcenter', 'border': 1})
        format_yes = workbook.add_format({'bg_color': '#D4EDDA', 'border': 1, 'align': 'center', 'valign': 'vcenter'})
        format_no = workbook.add_format({'bg_color': '#F8D7DA', 'border': 1, 'align': 'center', 'valign': 'vcenter'})

        # Застосування до аркуша "Явка"
        for col_num, value in enumerate(df_att.columns.values):
            worksheet_att.write(0, col_num, value, header_format)

        worksheet_att.set_column('A:A', 35, cell_left)
        worksheet_att.set_column('B:D', 20, cell_center)

        if att_data:
            worksheet_att.conditional_format(f'C2:C{len(att_data)+1}', {'type': 'cell', 'criteria': '==', 'value': '"Так"', 'format': format_yes})
            worksheet_att.conditional_format(f'C2:C{len(att_data)+1}', {'type': 'cell', 'criteria': '==', 'value': '"Ні"', 'format': format_no})

        # Застосування до аркуша "Виробіток"
        for col_num, value in enumerate(df_log.columns.values):
            worksheet_log.write(0, col_num, value, header_format)

        worksheet_log.set_column('A:B', 30, cell_left)
        worksheet_log.set_column('C:D', 18, cell_center)

    output.seek(0)
    return output