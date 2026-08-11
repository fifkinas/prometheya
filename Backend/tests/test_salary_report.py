"""
The salary report does money math in Decimal.

round(2.675, 2) is 2.67 in binary float — the stored value is
2.67499999999999982… — while accounting rounding (ROUND_HALF_UP) says 2.68.
On a payroll report that kopiyka is a person's pay, so the arithmetic runs in
Decimal end-to-end and converts to float only after quantizing (ledger A-9).
"""

import io
import re
import zipfile
from datetime import timedelta
from decimal import Decimal

import pytest

from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance, Shift
from services.director_service import generate_salary_report

pytestmark = pytest.mark.db


def _sheet_numbers(buffer: io.BytesIO) -> list[str]:
    with zipfile.ZipFile(buffer) as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    return re.findall(r"<v>([^<]+)</v>", sheet_xml)


async def test_half_kopiyka_rounds_up_like_an_accountant(db, make_worker):
    # 30 minutes at 5.35 ₴ per hour = 2.675 ₴. Float round() gives 2.67; the
    # accountant (and ROUND_HALF_UP) says 2.68.
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", specialization="solderer", full_name="Дріб Тест")

    target_date = today_kyiv() - timedelta(days=1)
    shift = Shift(foreman_id=foreman.id, date=target_date, status="closed", submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=0, minutes=30))
    await db.flush()

    buffer = await generate_salary_report(
        db, target_date, target_date, rate_high=Decimal("5.35"), rate_low=Decimal("5.35")
    )

    numbers = _sheet_numbers(buffer)
    assert "2.68" in numbers, f"expected the half-kopiyka to round UP, got {numbers}"
    assert "2.67" not in numbers
