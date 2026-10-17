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
from database.models import (
    Attendance,
    PayRate,
    PayRateAmount,
    PayrollSettings,
    SalaryReportRun,
    Shift,
)
from services import pay_rates
from services.director_service import generate_salary_report, list_salary_runs

pytestmark = pytest.mark.db


async def prices(db, high, low) -> None:
    """Every amount of the two seeded rates set to `high` / `low` («Щ»): the
    workbook reads the list, so a test that wants round numbers sets the list."""
    for label, amount in (("Висока", high), ("Звичайна", low)):
        rate_id = (
            await db.execute(select(PayRate.id).where(PayRate.label_uk == label))
        ).scalar_one()
        rows = (
            (await db.execute(select(PayRateAmount).where(PayRateAmount.rate_id == rate_id)))
            .scalars()
            .all()
        )
        for row in rows:
            row.amount = Decimal(amount)
    await db.flush()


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

    await prices(db, Decimal("5.35"), Decimal("5.35"))
    buffer = await generate_salary_report(db, target_date, target_date)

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

    await prices(db, Decimal("200"), Decimal("100"))
    buffer = await generate_salary_report(db, target_date, target_date)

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

    await prices(db, Decimal("180"), Decimal("150"))
    buffer = await generate_salary_report(
        db,
        target_date,
        target_date,
        generated_by=director,
    )

    texts = _sheet_texts(buffer)
    # «Ж-1d»: a hard space before the sign, as every screen writes a sum.
    # «Щ»: each rate named with its amount and the posts on it.
    assert "Ставки: Висока 180\u00a0₴/год (" in texts
    # «типова» after the name, not among the posts (the browser look, 17.10.2026).
    assert "Звичайна (типова) 150\u00a0₴/год (" in texts
    assert ", типова)" not in texts
    assert "Керівник Кирило" in texts


async def test_every_run_leaves_a_row_the_panel_can_list(db, make_worker):
    """The record: the modal shows «за якими ставками рахували минулого разу»,
    and this row is the only place that answer exists."""
    target_date = await _one_paid_day(db, make_worker)
    director = await make_worker("super_admin", full_name="Керівник Кирило")

    await prices(db, Decimal("180"), Decimal("150"))
    await generate_salary_report(
        db,
        target_date,
        target_date,
        generated_by=director,
    )

    run = (await db.execute(select(SalaryReportRun))).scalars().one()
    assert run.period_start == target_date and run.period_end == target_date
    # «Щ»: no pair on a new run — the note says what the sheet was priced with.
    assert (run.rate_high, run.rate_low) == (None, None)
    assert run.pricing_note.startswith("Ставки: Висока 180\u00a0₴/год (")
    assert run.generated_by_name == "Керівник Кирило"
    assert run.row_count == 1

    listed = await list_salary_runs(db)
    assert listed[0]["generated_by"] == "Керівник Кирило"
    assert listed[0]["pricing_note"] == run.pricing_note


async def test_a_report_that_failed_to_build_is_not_recorded_as_issued(db, make_worker):
    """No shifts, no workbook — and no run row pretending there was one."""
    with pytest.raises(ValueError):
        await prices(db, Decimal("180"), Decimal("150"))
        await generate_salary_report(
            db,
            today_kyiv() - timedelta(days=3),
            today_kyiv() - timedelta(days=3),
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

    await prices(db, Decimal("200"), Decimal("100"))
    buffer = await generate_salary_report(db, day_one, day_two)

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

    await prices(db, Decimal("200"), Decimal("100"))
    buffer = await generate_salary_report(db, target_date, target_date)

    assert "200" in _sheet_numbers(buffer), "без штампа — жива посада, як і раніше"


async def _worked(db, foreman, worker, day, hours: int) -> None:
    shift = Shift(foreman_id=foreman.id, date=day, status="closed", submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=worker.id,
            is_present=True,
            hours=hours,
            minutes=0,
            spec_code=worker.specialization,
        )
    )
    await db.flush()


async def _raise_from(db, label: str, amount: int, day) -> None:
    """The seeded amounts moved a month back, then a new amount from `day`."""
    rate_id = (await db.execute(select(PayRate.id).where(PayRate.label_uk == label))).scalar_one()
    for row in (
        (await db.execute(select(PayRateAmount).where(PayRateAmount.rate_id == rate_id)))
        .scalars()
        .all()
    ):
        row.valid_from = day - timedelta(days=30)
    await db.flush()
    db.add(PayRateAmount(rate_id=rate_id, amount=Decimal(amount), valid_from=day))
    await db.flush()


async def test_a_raise_inside_the_period_prices_each_day_at_its_own_amount(db, make_worker):
    """«Щ», decision 8: a raise from a date mid-period — «150 → 180» in the
    cell, and the exact sum of the days in «Зароблено»."""
    await prices(db, Decimal("150"), Decimal("150"))
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", specialization="solderer", full_name="Підвищення Тест")
    day_one = today_kyiv() - timedelta(days=3)
    day_two = today_kyiv() - timedelta(days=1)
    await _worked(db, foreman, worker, day_one, 1)
    await _worked(db, foreman, worker, day_two, 1)
    await _raise_from(db, "Висока", 180, day_two)

    buffer = await generate_salary_report(db, day_one, day_two)

    assert "150 → 180" in _sheet_texts(buffer)
    assert "330" in _sheet_numbers(buffer)


async def test_a_personal_rate_inside_the_period_is_named_in_the_cell(db, make_worker):
    await prices(db, Decimal("180"), Decimal("150"))
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", specialization="solderer", full_name="Особистий Тест")
    day_one = today_kyiv() - timedelta(days=3)
    day_two = today_kyiv() - timedelta(days=1)
    await _worked(db, foreman, worker, day_one, 1)
    await _worked(db, foreman, worker, day_two, 1)
    await pay_rates.set_personal(db, worker.id, Decimal(200), day_two, None, director)
    await db.flush()

    buffer = await generate_salary_report(db, day_one, day_two, director)

    texts = _sheet_texts(buffer)
    assert "180 → 200 (особиста)" in texts
    assert "особисті ставки: 1 особа" in texts
    assert "380" in _sheet_numbers(buffer)
    run = (await db.execute(select(SalaryReportRun))).scalars().one()
    assert run.pricing_note.endswith("особисті ставки: 1 особа.")


async def test_the_default_rate_prices_a_day_with_no_post(db, make_worker):
    """No stamp and no live post: the default rate."""
    await prices(db, Decimal("180"), Decimal("150"))
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", specialization=None, full_name="Без Посади")
    day = today_kyiv() - timedelta(days=1)
    await _worked(db, foreman, worker, day, 2)
    settings = await db.get(PayrollSettings, 1)
    label = (
        await db.execute(select(PayRate.label_uk).where(PayRate.id == settings.default_pay_rate_id))
    ).scalar_one()
    assert label == "Звичайна"

    buffer = await generate_salary_report(db, day, day)

    assert "300" in _sheet_numbers(buffer)
