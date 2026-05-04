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

    headers = {
        'Content-Disposition': f'attachment; filename="{final_filename}"'
    }

    return StreamingResponse(
        output,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers=headers
    )

