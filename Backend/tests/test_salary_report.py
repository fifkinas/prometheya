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
from sqlalchemy import select

from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance, SalaryReportRun, Shift
from services.director_service import generate_salary_report, list_salary_runs

pytestmark = pytest.mark.db


def _sheet_numbers(buffer: io.BytesIO) -> list[str]:
    with zipfile.ZipFile(buffer) as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    return re.findall(r"<v>([^<]+)</v>", sheet_xml)


def _sheet_texts(buffer: io.BytesIO) -> str:
    """Every string cell of the workbook — xlsxwriter pools them here."""
    with zipfile.ZipFile(buffer) as zf:
        return zf.read("xl/sharedStrings.xml").decode("utf-8")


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


async def test_the_rate_comes_from_the_dictionary_not_the_label(db, make_worker):
    """
    «Стажер зварник» contains «зварник», yet is paid the LOW rate.

    The old rule was a substring match on the translated label, so any post
    whose NAME merely mentioned the trade was paid the high rate — the exact
    bug the trainee posts exposed. The rate now follows the dictionary's
    is_high_rate flag, seeded high for solder/weld posts and low for trainees.
    """
    foreman = await make_worker("sub_admin")
    trainee = await make_worker("worker", specialization="Стажер зварник", full_name="Стажер Тест")
    senior = await make_worker("worker", specialization="senior_welder", full_name="Старший Тест")

    target_date = today_kyiv() - timedelta(days=1)
    shift = Shift(foreman_id=foreman.id, date=target_date, status="closed", submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    db.add_all(
        [
            Attendance(
                shift_id=shift.id, worker_id=trainee.id, is_present=True, hours=1, minutes=0
            ),
            Attendance(shift_id=shift.id, worker_id=senior.id, is_present=True, hours=2, minutes=0),
        ]
    )
    await db.flush()

    buffer = await generate_salary_report(
        db, target_date, target_date, rate_high=Decimal("200"), rate_low=Decimal("100")
    )

    numbers = _sheet_numbers(buffer)
    # The trainee's 1 h at the LOW rate: pay 100. Were the trainee wrongly
    # priced high, the sheet would carry 200 twice and no 100 at all.
    assert "100" in numbers, f"стажер має отримати звичайну ставку, аркуш: {numbers}"
    # The senior welder's 2 h at the HIGH rate: pay 400 proves the dictionary
    # still prices real welders high after the substring rule was removed.
    assert "400" in numbers, f"старший зварник має отримати високу ставку, аркуш: {numbers}"


# --------------------------------------------------------------------------
# What the workbook was priced with (audit 26.08.2026, H-2)
#
# Three numbers decide every figure on the sheet and none of them was written
# down: the two rates live in the director's browser, and the high-rate set is
# read off the dictionary at the moment the button is pressed. Two copies of
# one period could disagree with nothing on either sheet to say why. The fix
# is a record, in two places: a stamp printed on the sheet itself, and a
# `salary_report_runs` row the panel lists back.
# --------------------------------------------------------------------------


async def _one_paid_day(db, make_worker, hours: int = 2):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", specialization="solderer", full_name="Ставковий Тест")
    target_date = today_kyiv() - timedelta(days=1)
    shift = Shift(foreman_id=foreman.id, date=target_date, status="closed", submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    db.add(
        Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=hours, minutes=0)
    )
    await db.flush()
    return target_date


async def test_the_sheet_says_what_it_was_priced_with(db, make_worker):
    """The stamp: rates, the high-rate posts, when and by whom. Without it two
    printouts of one period are indistinguishable while their numbers differ."""
    target_date = await _one_paid_day(db, make_worker)
    director = await make_worker("super_admin", full_name="Керівник Кирило")

    buffer = await generate_salary_report(
        db,
        target_date,
        target_date,
        rate_high=Decimal("180"),
        rate_low=Decimal("150"),
        generated_by=director,
    )

    texts = _sheet_texts(buffer)
    # «Ж-1d»: a hard space before the sign, as every screen writes a sum.
    assert "Ставки: висока 180\u00a0₴/год, звичайна 150\u00a0₴/год." in texts
    assert "Висока ставка діє для посад:" in texts
    assert "Керівник Кирило" in texts


async def test_every_run_leaves_a_row_the_panel_can_list(db, make_worker):
    """The record: the modal shows «за якими ставками рахували минулого разу»,
    and this row is the only place that answer exists."""
    target_date = await _one_paid_day(db, make_worker)
    director = await make_worker("super_admin", full_name="Керівник Кирило")

    await generate_salary_report(
        db,
        target_date,
        target_date,
        rate_high=Decimal("180"),
        rate_low=Decimal("150"),
        generated_by=director,
    )

    run = (await db.execute(select(SalaryReportRun))).scalars().one()
    assert run.period_start == target_date and run.period_end == target_date
    assert (run.rate_high, run.rate_low) == (Decimal("180.00"), Decimal("150.00"))
    assert run.generated_by_name == "Керівник Кирило"
    # Codes, not labels: the dictionary's own answer, rename-proof.
    assert "senior_welder" in run.high_rate_codes
    assert run.row_count == 1

    listed = await list_salary_runs(db)
    assert listed[0]["generated_by"] == "Керівник Кирило"
    assert "senior_welder" in listed[0]["high_rate_codes"]


async def test_a_report_that_failed_to_build_is_not_recorded_as_issued(db, make_worker):
    """No shifts, no workbook — and no run row pretending there was one."""
    with pytest.raises(ValueError):
        await generate_salary_report(
            db,
            today_kyiv() - timedelta(days=3),
            today_kyiv() - timedelta(days=3),
            rate_high=Decimal("180"),
            rate_low=Decimal("150"),
        )

    assert (await db.execute(select(SalaryReportRun))).scalars().first() is None


async def test_a_promotion_is_not_retroactive(db, make_worker):
    """Priced per day, at the post stamped on each mark.

    The post used to come from the most recent record in the period, so
    somebody promoted on the 15th was paid the new rate for the first fourteen
    days too. Here: one hour priced as «Стажер» (low), then two hours priced
    as «Старший зварник» (high). One hour at 100 plus two at 200 is 500 — not
    600, which is what the live post alone would say, the person being a
    senior welder now.
    """
    foreman = await make_worker("sub_admin")
    # The live row says the NEW post — the promotion already happened.
    worker = await make_worker(
        "worker", specialization="senior_welder", full_name="Підвищений Тест"
    )

    day_one = today_kyiv() - timedelta(days=2)
    day_two = today_kyiv() - timedelta(days=1)
    shift1 = Shift(foreman_id=foreman.id, date=day_one, status="closed", submitted_at=now_kyiv())
    shift2 = Shift(foreman_id=foreman.id, date=day_two, status="closed", submitted_at=now_kyiv())
    db.add_all([shift1, shift2])
    await db.flush()
    db.add_all(
        [
            # The stamp each write path now leaves: the post held THAT day.
            Attendance(
                shift_id=shift1.id,
                worker_id=worker.id,
                is_present=True,
                hours=1,
                minutes=0,
                spec_code="trainee",
            ),
            Attendance(
                shift_id=shift2.id,
                worker_id=worker.id,
                is_present=True,
                hours=2,
                minutes=0,
                spec_code="senior_welder",
            ),
        ]
    )
    await db.flush()

    buffer = await generate_salary_report(
        db, day_one, day_two, rate_high=Decimal("200"), rate_low=Decimal("100")
    )

    numbers = _sheet_numbers(buffer)
    assert "500" in numbers, f"день стажером — 100, два дні зварником — 400, аркуш: {numbers}"
    assert "600" not in numbers, "підвищення не має переоцінювати відпрацьовані дні"
    texts = _sheet_texts(buffer)
    # One row per person — a second row under one name is a double payment —
    # with the change written into the cells that already exist.
    assert "Стажер → Старший зварник" in texts
    assert "100 → 200" in texts


async def test_a_mark_without_a_stamp_prices_at_the_live_post(db, make_worker):
    """Rows older than the stamp column fall back to workers.specialization —
    exactly the old behaviour, so history does not move by itself."""
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", specialization="senior_welder", full_name="Давній Тест")
    target_date = today_kyiv() - timedelta(days=1)
    shift = Shift(foreman_id=foreman.id, date=target_date, status="closed", submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=worker.id,
            is_present=True,
            hours=1,
            minutes=0,
            spec_code=None,
        )
    )
    await db.flush()

    buffer = await generate_salary_report(
        db, target_date, target_date, rate_high=Decimal("200"), rate_low=Decimal("100")
    )

    assert "200" in _sheet_numbers(buffer), "без штампа — жива посада, як і раніше"
