import asyncio
import io
import pandas as pd
from fastapi.responses import StreamingResponse
from datetime import datetime
from zoneinfo import ZoneInfo
import xlsxwriter.utility

KYIV_TZ = ZoneInfo("Europe/Kyiv")

def _generate_excel_response(df, base_filename) -> tuple[io.BytesIO, str]:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        df.to_excel(writer, index=False, sheet_name='Отчет')
    output.seek(0)
    timestamp = datetime.now(KYIV_TZ).strftime("%Y-%m-%d_%H-%M")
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

def generate_shift_report_buffer(att_data, log_data, target_date=None):
    if not target_date:
        from datetime import date
        target_date = date.today()

    date_str = target_date.strftime('%d.%m.%Y')

    ROLE_PRIORITY = {
        'Директор': 1, 'Керівник': 2, 'Керівник зміни': 3, 'Бригадир': 4,
        'Груп лідер': 5, 'Продукт інженер': 6, 'Індастріал інженер': 7,
        'Старший пайщик': 8, 'Старший сварщик': 9, 'Пайщик': 10,
        'Сварщик': 11, 'Оператор позиції комплектування': 12, 'Препаратор': 13,
        'Фідер': 14, 'Упаковщик': 15, 'Різноробочий': 16, 'Стажер': 17, 'Студент': 18
    }

    # Сортировка по приоритету и алфавиту
    att_data.sort(key=lambda x: (ROLE_PRIORITY.get(x.get('Спеціалізація', ''), 99), x.get('Працівник', '')))

    df_att = pd.DataFrame(att_data)
    df_log = pd.DataFrame(log_data)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        # Запись листов
        if not df_att.empty:
            df_att.to_excel(writer, sheet_name='Явка', index=False, startrow=1)
        if not df_log.empty:
            df_log.to_excel(writer, sheet_name='Виробіток', index=False)

        workbook = writer.book

        # === НАСТРОЙКА ЛИСТА "ЯВКА" ===
        if not df_att.empty:
            worksheet_att = writer.sheets['Явка']

            # Стили
            header_format = workbook.add_format({'bold': True, 'align': 'center', 'valign': 'vcenter', 'fg_color': '#FFC000', 'border': 1})
            title_format = workbook.add_format({'bold': True, 'align': 'center', 'valign': 'vcenter', 'font_size': 14, 'bg_color': '#D9E1F2', 'border': 1})
            cell_center = workbook.add_format({'align': 'center', 'valign': 'vcenter', 'border': 1})
            cell_left = workbook.add_format({'align': 'left', 'valign': 'vcenter', 'border': 1})

            format_yes = workbook.add_format({'align': 'center', 'valign': 'vcenter', 'border': 1, 'font_color': '#006100', 'bg_color': '#C6EFCE', 'bold': True})
            format_no = workbook.add_format({'align': 'center', 'valign': 'vcenter', 'border': 1, 'font_color': '#9C0006', 'bg_color': '#FFC7CE', 'bold': True})

            # Динамически вычисляем количество колонок
            max_col_idx = len(df_att.columns) - 1
            last_col_letter = xlsxwriter.utility.xl_col_to_name(max_col_idx)

            # Растягиваем заголовок на все доступные колонки
            worksheet_att.merge_range(f'A1:{last_col_letter}1', f"ЯВКА ЗА {date_str}", title_format)

            # Установка ширины колонок
            worksheet_att.set_column('A:A', 35, cell_left)
            worksheet_att.set_column(f'B:{last_col_letter}', 20, cell_center)

            # Переписываем стили для заголовков (строка 2 в Excel, индекс 1 в XlsxWriter)
            for col_num, value in enumerate(df_att.columns.values):
                worksheet_att.write(1, col_num, value, header_format)

            # 🔥 ФИКС ОГРОМНОГО КОЛИЧЕСТВА ПУСТЫХ СТРАНИЦ
            # Применяем зеленое/красное форматирование ТОЛЬКО к заполненным строкам (а не до C1000)
            data_count = len(att_data)
            last_row_idx = data_count + 2

            worksheet_att.conditional_format(f'C3:C{last_row_idx}', {'type': 'cell', 'criteria': '==', 'value': '"Так"', 'format': format_yes})
            worksheet_att.conditional_format(f'C3:C{last_row_idx}', {'type': 'cell', 'criteria': '==', 'value': '"Ні"', 'format': format_no})

            # Подсчет статистики для ПІДСУМОК
            spec_counts = {}
            for row in att_data:
                if row.get('Явка') == 'Так':
                    sp = row.get('Спеціалізація', '')
                    spec_counts[sp] = spec_counts.get(sp, 0) + 1

            sorted_spec_counts = sorted(spec_counts.items(), key=lambda item: ROLE_PRIORITY.get(item[0], 99))

            # Пишем "ПІДСУМОК" под таблицей с отступом
            current_row = data_count + 4
            worksheet_att.merge_range(f'A{current_row}:B{current_row}', "ПІДСУМОК (Присутні на заводі):", header_format)
            current_row += 1

            for sp, count in sorted_spec_counts:
                worksheet_att.write(current_row - 1, 0, sp, cell_left)
                worksheet_att.write(current_row - 1, 1, f"{count} чол.", cell_center)
                current_row += 1

            # 🔥 ИДЕАЛЬНАЯ ПЕЧАТЬ
            # 1. Задаем точную область печати: от A1 до последней колонки и последней строки итога
            worksheet_att.print_area(0, 0, current_row - 1, max_col_idx)

            # 2. Ужимаем ширину до 1 страницы (длина будет растягиваться на сколько нужно, без пустых листов)
            worksheet_att.fit_to_pages(1, 0)

    output.seek(0)
    return output