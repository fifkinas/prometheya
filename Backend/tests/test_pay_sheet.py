"""One person's pay sheet and the period «Явка і виробіток» («Ж-6», 22.10.2026).

The pay sheet is the per-day answer to «скільки мені нарахували і за що», and
it is only worth anything while it agrees with the payroll workbook: the same
days, the same live rate, the totals apart by nothing but the documented
per-day rounding. The day-book is the one-day download looped over a period,
and it is only worth anything while it IS that — the days' files concatenated,
not a second merge. Both are bounded at 92 days.

Every date here is in 2019: no shift on the dev database lives there, so a
period read finds the rows this test planted and nothing else.
"""

import io
import random
import zipfile
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import unquote

import openpyxl
import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from api.routers.director import (
    PAY_SHEET_VIEW_AS_REFUSAL,
    SALARY_WORKBOOK_VIEW_AS_REFUSAL,
)
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    PaidDay,
    Payout,
    PayRate,
    PayRateAmount,
    SalaryReportRun,
    Shift,
    Worker,
    WorkerPayRate,
    WorkLog,
)
from services import pay_sheet
from services.director_service import generate_salary_report, list_salary_runs
from services.excel_service import ROW_WORKER_ID, attendance_order

pytestmark = pytest.mark.db

SHEET_URL = "/api/v1/director/export/salary/worker/{}"
DAY_BOOK_URL = "/api/v1/director/export/day-book"
ONE_DAY_URL = "/api/v1/admin/export/daily_shift"
KOP = Decimal("0.01")


async def prices(db, high, low) -> None:
    """Every amount of the two seeded rates set to `high` / `low`."""
    for label, amount in (("Висока", high), ("Звичайна", low)):
        rate_id = (
            await db.execute(select(PayRate.id).where(PayRate.label_uk == label))
        ).scalar_one()
        for row in (
            (await db.execute(select(PayRateAmount).where(PayRateAmount.rate_id == rate_id)))
            .scalars()
            .all()
        ):
            row.amount = Decimal(amount)
    await db.flush()


async def worked(db, foreman, worker, day, hours: int, minutes: int = 0, **extra) -> Shift:
    shift = Shift(foreman_id=foreman.id, date=day, status="closed", submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=worker.id,
            is_present=True,
            hours=hours,
            minutes=minutes,
            spec_code=worker.specialization,
            **extra,
        )
    )
    await db.flush()
    return shift


def workbook_amount(buffer: io.BytesIO, name: str) -> Decimal:
    """The «Зароблено, ₴» of `name`'s row in the payroll workbook."""
    ws = openpyxl.load_workbook(buffer, data_only=True).worksheets[0]
    column = None
    for row in ws.iter_rows(values_only=True):
        if column is None and "Зароблено, ₴" in row:
            column = row.index("Зароблено, ₴")
        elif column is not None and name in row:
            return Decimal(str(row[column]))
    raise AssertionError(f"{name} is not on the workbook")


def sheet_rows(content: bytes) -> list[tuple]:
    ws = openpyxl.load_workbook(io.BytesIO(content), data_only=True)[pay_sheet.SHEET]
    return [tuple(row) for row in ws.iter_rows(values_only=True)]


def day_lines(rows: list[tuple]) -> list[tuple]:
    """The sheet's per-day lines: between the header and «ВСЬОГО:»."""
    first = next(i for i, row in enumerate(rows) if row[0] == "Дата") + 1
    last = next(i for i, row in enumerate(rows) if row[0] == "ВСЬОГО:")
    return rows[first:last]


def table(ws, first_column: int) -> list[tuple]:
    """The rows under a sheet's header (row 2), up to the first empty one."""
    rows = []
    for row in ws.iter_rows(min_row=3, values_only=True):
        if row[first_column] is None:
            break
        rows.append(tuple(None if value == "" else value for value in row))
    return rows


# --- the totals ---------------------------------------------------------------


async def test_the_sheet_total_equals_the_workbook_row_up_to_per_day_rounding(db, make_worker):
    """Three periods drawn from a fixed seed, rates with kopiykas, odd minutes:
    the sheet's lines add up to its own total exactly, and the total is the
    workbook's row to within a kopiyka a line — the note under the total."""
    await prices(db, Decimal("183.37"), Decimal("151.13"))
    draw = random.Random(622)  # noqa: S311 — a fixed seed draws the periods, not a secret
    gaps: list[Decimal] = []

    for period in range(3):
        # One statement per foreman and date: each period has its own foreman.
        foreman = await make_worker("sub_admin")
        start = date(2019, 2, 1) + timedelta(days=draw.randint(0, 200))
        end = start + timedelta(days=draw.randint(10, 40))
        worker = await make_worker(
            "worker", specialization=draw.choice(["solderer", None]), full_name=f"Період {period}"
        )
        day = start
        while day <= end:
            if draw.random() < 0.6:
                await worked(
                    db, foreman, worker, day, draw.randint(1, 11), draw.choice([0, 10, 20, 35, 50])
                )
            day += timedelta(days=1)
        if period == 2:
            # A personal rate from the middle: two prices inside one period.
            db.add(
                WorkerPayRate(
                    worker_id=worker.id,
                    amount=Decimal("199.99"),
                    valid_from=start + (end - start) // 2,
                )
            )
            await db.flush()

        sheet = await pay_sheet.collect(db, worker, start, end)
        workbook = await generate_salary_report(db, start, end)

        assert sheet.lines, f"period {period} planted no day"
        assert sheet.total_amount == sum(line.amount for line in sheet.lines)
        for line in sheet.lines:
            assert line.amount == (line.hours * line.rate).quantize(KOP, rounding=ROUND_HALF_UP)
        gap = abs(sheet.total_amount - workbook_amount(workbook, worker.full_name))
        # Each line rounds by at most half a kopiyka and the workbook's one
        # rounding of the sum by less than half; both totals are whole
        # kopiykas, so the gap is at most half a kopiyka per line.
        assert gap <= KOP / 2 * len(sheet.lines), (period, gap)
        gaps.append(gap)

        rows = sheet_rows(pay_sheet.build(sheet, "Тест", now_kyiv()).getvalue())
        total = next(row for row in rows if row[0] == "ВСЬОГО:")
        assert Decimal(str(total[4])) == sheet.total_amount
        assert rows[rows.index(total) + 1][0] == pay_sheet.TOTAL_NOTE

    # Not vacuous: the seed draws at least one period where the two roundings
    # really part, which is what the note under the total is there to say.
    assert any(gaps), gaps


async def test_a_day_paid_at_another_rate_shows_both(client, db, make_worker, auth_cookie):
    """Live 180, the receipt froze 150: the line says both, the amount is the
    list's, and «Виплачено» is the receipt's date. A day not yet paid says «—»."""
    await prices(db, Decimal("180"), Decimal("150"))
    hr = await make_worker("hr")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", specialization="solderer", full_name="Ставка Двічі")
    paid_day, open_day = date(2019, 5, 6), date(2019, 5, 7)
    await worked(db, foreman, worker, paid_day, 8)
    await worked(db, foreman, worker, open_day, 4)
    payout = Payout(worker_id=worker.id, worker_name=worker.full_name, total_amount=Decimal(1200))
    db.add(payout)
    await db.flush()
    db.add(
        PaidDay(
            payout_id=payout.id,
            worker_id=worker.id,
            work_date=paid_day,
            hours=Decimal(8),
            spec_code="solderer",
            amount=Decimal(1200),
            rate_amount=Decimal(150),
            rate_label="Висока",
        )
    )
    await db.flush()

    res = await client.get(
        SHEET_URL.format(worker.id),
        params={"start_date": "2019-05-01", "end_date": "2019-05-31"},
        headers=auth_cookie(hr),
    )

    assert res.status_code == 200, res.text
    rows = sheet_rows(res.content)
    paid, unpaid = day_lines(rows)
    assert paid[0].date() == paid_day
    assert paid[3] == "180 (виплачено за 150)"
    assert paid[4] == 1440
    assert paid[5] == f"{now_kyiv():%d.%m.%Y}"
    assert unpaid[0].date() == open_day
    assert (unpaid[3], unpaid[4], unpaid[5]) == (180, 720, "—")
    total = next(row for row in rows if row[0] == "ВСЬОГО:")
    assert total[4] == 2160 and total[5] == "оплачено 1 з 2 дн."


async def test_a_personal_rate_names_itself_in_the_note(db, make_worker):
    await prices(db, Decimal("180"), Decimal("150"))
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", specialization="solderer", full_name="Особиста Примітка")
    await worked(db, foreman, worker, date(2019, 6, 3), 2)
    await worked(db, foreman, worker, date(2019, 6, 4), 2)
    db.add(
        WorkerPayRate(
            worker_id=worker.id, amount=Decimal(200), valid_from=date(2019, 6, 4), note="наставник"
        )
    )
    await db.flush()

    sheet = await pay_sheet.collect(db, worker, date(2019, 6, 1), date(2019, 6, 30))

    assert [(line.rate, line.note) for line in sheet.lines] == [
        (Decimal(180), ""),
        (Decimal(200), "Особиста ставка: наставник"),
    ]


async def test_zero_hours_and_absences_are_not_lines(db, make_worker):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="Без Годин")
    await worked(db, foreman, worker, date(2019, 7, 1), 3)
    await worked(db, foreman, worker, date(2019, 7, 2), 0)
    shift = Shift(foreman_id=foreman.id, date=date(2019, 7, 3), status="closed")
    db.add(shift)
    await db.flush()
    db.add(
        Attendance(shift_id=shift.id, worker_id=worker.id, is_present=False, absence_reason="sick")
    )
    await db.flush()

    sheet = await pay_sheet.collect(db, worker, date(2019, 7, 1), date(2019, 7, 31))

    assert [line.work_date for line in sheet.lines] == [date(2019, 7, 1)]


# --- the door, the name, the trail ---------------------------------------------


async def test_a_foreman_is_refused_the_pay_sheet_and_hr_gets_it(
    client, db, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    hr = await make_worker("hr")
    worker = await make_worker("worker", full_name="Чужа Зарплата")
    await worked(db, foreman, worker, date(2019, 8, 5), 8)
    params = {"start_date": "2019-08-01", "end_date": "2019-08-31"}

    refused = await client.get(
        SHEET_URL.format(worker.id), params=params, headers=auth_cookie(foreman)
    )
    allowed = await client.get(SHEET_URL.format(worker.id), params=params, headers=auth_cookie(hr))

    assert refused.status_code == 403, refused.text
    assert allowed.status_code == 200, allowed.text


async def test_the_file_is_named_by_the_surname_and_the_period(
    client, db, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    hr = await make_worker("hr")
    worker = await make_worker("worker", full_name="Ковальчук Олена Петрівна")
    await worked(db, foreman, worker, date(2019, 8, 5), 8)

    res = await client.get(
        SHEET_URL.format(worker.id),
        params={"start_date": "2019-08-01", "end_date": "2019-08-31"},
        headers=auth_cookie(hr),
    )

    assert res.status_code == 200, res.text
    disposition = res.headers["content-disposition"]
    assert unquote(disposition.split("filename*=UTF-8''")[1]) == (
        "Зарплата_Ковальчук_2019-08-01_2019-08-31.xlsx"
    )
    # The ASCII fallback is latin-1, or the header would not have been sent at all.
    disposition.encode("latin-1")


async def test_every_sheet_leaves_a_run_and_a_journal_line_but_not_on_the_run_list(
    client, db, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    hr = await make_worker("hr", full_name="Кадри Тест")
    worker = await make_worker("worker", full_name="Слід Відомості")
    await worked(db, foreman, worker, date(2019, 9, 2), 8)
    await worked(db, foreman, worker, date(2019, 9, 3), 6)

    res = await client.get(
        SHEET_URL.format(worker.id),
        params={"start_date": "2019-09-01", "end_date": "2019-09-30"},
        headers=auth_cookie(hr),
    )

    assert res.status_code == 200, res.text
    run = (
        await db.execute(select(SalaryReportRun).where(SalaryReportRun.worker_id == worker.id))
    ).scalar_one()
    assert (run.period_start, run.period_end) == (date(2019, 9, 1), date(2019, 9, 30))
    assert run.generated_by_name == "Кадри Тест"
    assert (run.row_count, run.total_hours) == (2, Decimal("14.00"))
    sentence = "Відомість за період для Слід Відомості: 01.09.2019–30.09.2019"
    assert run.pricing_note == f"{sentence}."
    journal = (
        await db.execute(select(AdminActionLog).where(AdminActionLog.description == sentence))
    ).scalar_one()
    assert journal.action_type == "Оплати" and journal.admin_name == "Кадри Тест"
    assert all(listed["id"] != run.id for listed in await list_salary_runs(db))


@pytest_asyncio.fixture
async def fresh_redis_connections():
    """The medicine `test_view_as.py` takes: the session and the mode live in
    Redis, and a pooled connection must not outlive this test's event loop."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def test_the_sheet_is_refused_under_view_as_and_leaves_no_trace(
    client, db, make_worker, device_cookie, fresh_redis_connections
):
    """A programmer wearing HR's screen passes `EXPORT_SALARY` as HR; the run
    row and the journal line would then name HR. Both payroll downloads refuse
    instead — the person's sheet and the all-people workbook."""
    actor = await make_worker("programmer", full_name="Петренко Петро")
    hr = await make_worker("hr", full_name="Кадри Чужі")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="Під Наглядом")
    await worked(db, foreman, worker, date(2019, 10, 1), 8)
    headers = await device_cookie(actor)
    entered = await client.post(f"/api/v1/admin/view-as/{hr.id}", headers=headers)
    assert entered.status_code == 200, entered.text
    worn = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies.get('view_as')}"}

    res = await client.get(
        SHEET_URL.format(worker.id),
        params={"start_date": "2019-10-01", "end_date": "2019-10-31"},
        headers=worn,
    )

    assert res.status_code == 403
    assert res.json()["detail"] == PAY_SHEET_VIEW_AS_REFUSAL
    runs = await db.execute(select(SalaryReportRun).where(SalaryReportRun.worker_id == worker.id))
    assert runs.scalars().all() == []
    journal = await db.execute(
        select(AdminActionLog).where(AdminActionLog.description.like("Відомість за період для%"))
    )
    assert journal.scalars().all() == []

    workbook = await client.get(
        "/api/v1/director/export/salary",
        params={"start_date": "2019-10-01", "end_date": "2019-10-31"},
        headers=worn,
    )

    assert workbook.status_code == 403
    assert workbook.json()["detail"] == SALARY_WORKBOOK_VIEW_AS_REFUSAL
    october = await db.execute(
        select(SalaryReportRun).where(SalaryReportRun.period_start == date(2019, 10, 1))
    )
    assert october.scalars().all() == []


async def test_a_deleted_persons_sheet_stays_a_persons_and_off_the_run_list(
    client, db, make_worker, auth_cookie
):
    """The key is SET NULL, so after the card is gone the run has no person —
    and must still not read as the plant's workbook on «Оплати»'s run list."""
    foreman = await make_worker("sub_admin")
    hr = await make_worker("hr")
    worker = await make_worker("worker", full_name="Пішов Після Відомості")
    await worked(db, foreman, worker, date(2019, 11, 4), 8)
    res = await client.get(
        SHEET_URL.format(worker.id),
        params={"start_date": "2019-11-01", "end_date": "2019-11-30"},
        headers=auth_cookie(hr),
    )
    assert res.status_code == 200, res.text
    run = (
        await db.execute(select(SalaryReportRun).where(SalaryReportRun.worker_id == worker.id))
    ).scalar_one()

    await db.execute(delete(Worker).where(Worker.id == worker.id))
    db.expunge(worker)
    await db.refresh(run)

    assert (run.kind, run.worker_id) == ("person", None)
    assert all(listed["id"] != run.id for listed in await list_salary_runs(db))


async def test_two_namesakes_on_one_post_keep_their_order_by_id():
    """Invariant 28 ends on the id: «посада → прізвище → id»."""
    rows = [
        {ROW_WORKER_ID: 7, "Працівник": "Іваненко Іван", "Спеціалізація": "Паяльщик"},
        {ROW_WORKER_ID: 3, "Працівник": "Іваненко Іван", "Спеціалізація": "Паяльщик"},
        {ROW_WORKER_ID: 1, "Працівник": "Андрієнко Анна", "Спеціалізація": "Паяльщик"},
    ]

    ordered = attendance_order(rows, {"Паяльщик": 1})

    assert [row[ROW_WORKER_ID] for row in ordered] == [1, 3, 7]


async def test_a_deleted_person_has_no_sheet_and_his_day_stays_in_the_day_book(
    client, db, make_worker, auth_cookie
):
    """Invariant 3: the card is gone, the day he worked is not."""
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="Звільнений Відомість")
    shift = await worked(db, foreman, worker, date(2019, 10, 7), 8)
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=5,
            time_period="MORNING",
            is_defect=False,
        )
    )
    await db.flush()
    await db.execute(delete(Worker).where(Worker.id == worker.id))
    db.expunge(worker)
    params = {"start_date": "2019-10-01", "end_date": "2019-10-31"}

    sheet = await client.get(SHEET_URL.format(worker.id), params=params, headers=auth_cookie(boss))
    book = await client.get(DAY_BOOK_URL, params=params, headers=auth_cookie(boss))

    assert sheet.status_code == 404, sheet.text
    assert sheet.json()["detail"] == "Працівника не знайдено"
    assert book.status_code == 200, book.text
    workbook = openpyxl.load_workbook(io.BytesIO(book.content), data_only=True)
    assert [row[1] for row in table(workbook["Явка"], 1)] == ["Видалений працівник"]
    assert [row[1:5] for row in table(workbook["Виробіток"], 1)] == [
        ("Видалений працівник", "PRO-6S3P", "Паяння", 5)
    ]


async def test_a_hidden_person_is_on_both(client, db, make_worker, auth_cookie):
    """Invariant 4's other side: payroll has no stealth filter, so neither may
    these — a sheet that dropped a hidden person would disagree with the workbook."""
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="Прихований Відомість", is_hidden=True)
    await worked(db, foreman, worker, date(2019, 10, 14), 8)
    params = {"start_date": "2019-10-14", "end_date": "2019-10-14"}

    sheet = await client.get(SHEET_URL.format(worker.id), params=params, headers=auth_cookie(boss))
    book = await client.get(DAY_BOOK_URL, params=params, headers=auth_cookie(boss))

    assert sheet.status_code == 200, sheet.text
    assert book.status_code == 200, book.text
    workbook = openpyxl.load_workbook(io.BytesIO(book.content), data_only=True)
    assert [row[1] for row in table(workbook["Явка"], 1)] == ["Прихований Відомість"]


async def test_a_period_with_no_day_answers_why(client, db, make_worker, auth_cookie):
    hr = await make_worker("hr")
    worker = await make_worker("worker", full_name="Порожній Період")

    res = await client.get(
        SHEET_URL.format(worker.id),
        params={"start_date": "2019-11-01", "end_date": "2019-11-30"},
        headers=auth_cookie(hr),
    )

    assert res.status_code == 404
    assert res.json()["detail"].startswith("Порожній Період: за цей період немає")


# --- the cap --------------------------------------------------------------------


@pytest.mark.parametrize("url", ["sheet", "day-book"])
async def test_ninety_two_days_pass_and_ninety_three_are_refused(
    client, db, make_worker, auth_cookie, url
):
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="Межа Періоду")
    await worked(db, foreman, worker, date(2019, 1, 15), 8)
    path = SHEET_URL.format(worker.id) if url == "sheet" else DAY_BOOK_URL
    start = date(2019, 1, 1)

    allowed = await client.get(
        path,
        params={"start_date": str(start), "end_date": str(start + timedelta(days=91))},
        headers=auth_cookie(boss),
    )
    refused = await client.get(
        path,
        params={"start_date": str(start), "end_date": str(start + timedelta(days=92))},
        headers=auth_cookie(boss),
    )
    reversed_ = await client.get(
        path,
        params={"start_date": "2019-02-01", "end_date": "2019-01-01"},
        headers=auth_cookie(boss),
    )

    assert allowed.status_code == 200, allowed.text
    assert refused.status_code == 413, refused.text
    assert refused.json()["detail"].startswith("Період не більше 92 днів")
    assert reversed_.status_code == 422
    assert reversed_.json()["detail"] == "Початкова дата пізніша за кінцеву"


# --- the day-book ---------------------------------------------------------------


async def test_the_day_book_is_the_one_day_exports_concatenated(
    client, db, make_worker, auth_cookie
):
    """Two seeded days, two foremen on the first — the merge at work — and a
    Sunday with nothing between: the period file is the two one-day files, row
    for row, with «Дата» in front, and the empty day is named under the sheet."""
    boss = await make_worker("super_admin")
    first_foreman = await make_worker("sub_admin")
    second_foreman = await make_worker("sub_admin")
    welder = await make_worker("worker", specialization="welder", full_name="Зварник Книга")
    solderer = await make_worker("worker", specialization="solderer", full_name="Паяльщик Книга")
    saturday, monday = date(2019, 4, 13), date(2019, 4, 15)

    for foreman, hours in ((first_foreman, 9), (second_foreman, 8)):
        shift = Shift(
            foreman_id=foreman.id, date=saturday, status="closed", submitted_at=now_kyiv()
        )
        db.add(shift)
        await db.flush()
        db.add(
            Attendance(
                shift_id=shift.id, worker_id=welder.id, is_present=True, hours=hours, minutes=0
            )
        )
        db.add(
            WorkLog(
                shift_id=shift.id,
                worker_id=welder.id,
                battery_name="PRO-13S4P",
                task_type="Зварювання",
                amount=4 + hours,
                time_period="MORNING",
                is_defect=False,
            )
        )
    shift = Shift(
        foreman_id=first_foreman.id, date=monday, status="exported", submitted_at=now_kyiv()
    )
    db.add(shift)
    await db.flush()
    db.add_all(
        [
            Attendance(
                shift_id=shift.id, worker_id=welder.id, is_present=False, absence_reason="vacation"
            ),
            Attendance(
                shift_id=shift.id,
                worker_id=solderer.id,
                is_present=True,
                hours=7,
                minutes=30,
                comment="=1+2 пізніше",
            ),
            WorkLog(
                shift_id=shift.id,
                worker_id=solderer.id,
                battery_name="PRO-6S3P",
                task_type="Паяння",
                amount=10,
                time_period="EVENING",
                is_defect=False,
            ),
            WorkLog(
                shift_id=shift.id,
                worker_id=solderer.id,
                battery_name="PRO-6S3P",
                task_type="Паяння",
                amount=2,
                time_period="EVENING",
                is_defect=True,
                defect_reason="cold_joint",
            ),
        ]
    )
    await db.flush()

    expected_attendance, expected_output = [], []
    for day in (saturday, monday):
        res = await client.get(
            ONE_DAY_URL, params={"target_date": str(day)}, headers=auth_cookie(boss)
        )
        assert res.status_code == 200, res.text
        one_day = openpyxl.load_workbook(io.BytesIO(res.content), data_only=True)
        expected_attendance += [(day, *row[:5]) for row in table(one_day["Явка"], 0)]
        expected_output += [(day, *row[:8]) for row in table(one_day["Виробіток"], 0)]

    res = await client.get(
        DAY_BOOK_URL,
        params={"start_date": str(saturday), "end_date": str(monday)},
        headers=auth_cookie(boss),
    )

    assert res.status_code == 200, res.text
    assert unquote(res.headers["content-disposition"].split("filename*=UTF-8''")[1]) == (
        "Явка_і_виробіток_2019-04-13_2019-04-15.xlsx"
    )
    book = openpyxl.load_workbook(io.BytesIO(res.content), data_only=True)
    assert book.sheetnames == ["Явка", "Виробіток"]
    attendance = [(row[0].date(), *row[1:6]) for row in table(book["Явка"], 1)]
    output = [(row[0].date(), *row[1:9]) for row in table(book["Виробіток"], 1)]
    assert len(expected_attendance) == 3 and len(expected_output) == 2
    assert attendance == expected_attendance
    assert output == expected_output
    notes = [row[0] for row in book["Явка"].iter_rows(values_only=True) if row[0]]
    assert "Днів без зданих змін: 1 (14.04)" in notes


async def test_a_period_with_no_handed_in_day_answers_why(client, db, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    # A draft is a foreman still typing: not a day the book reads.
    db.add(Shift(foreman_id=foreman.id, date=date(2019, 12, 2), status="draft"))
    await db.flush()

    res = await client.get(
        DAY_BOOK_URL,
        params={"start_date": "2019-12-01", "end_date": "2019-12-31"},
        headers=auth_cookie(boss),
    )

    assert res.status_code == 404
    assert res.json()["detail"].startswith("Закритих змін за цей період не знайдено")


async def test_a_plain_worker_is_refused_the_day_book(client, make_worker, auth_cookie):
    worker = await make_worker("worker")

    res = await client.get(
        DAY_BOOK_URL,
        params={"start_date": "2019-12-01", "end_date": "2019-12-31"},
        headers=auth_cookie(worker),
    )

    assert res.status_code == 403, res.text


# --- what the files are made of -------------------------------------------------


async def test_a_cell_that_looks_like_a_formula_stays_text_and_every_word_is_ukrainian(
    client, db, make_worker, auth_cookie
):
    """SAFE_STRINGS: a name or a comment that starts with «=» is a string in the
    file, never a formula Excel runs; and nothing a person reads is Russian."""
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="=HYPERLINK(1) Формула")
    await worked(db, foreman, worker, date(2019, 3, 4), 8, comment="=1+2")
    params = {"start_date": "2019-03-04", "end_date": "2019-03-04"}

    sheet = await client.get(SHEET_URL.format(worker.id), params=params, headers=auth_cookie(boss))
    book = await client.get(DAY_BOOK_URL, params=params, headers=auth_cookie(boss))

    for res in (sheet, book):
        assert res.status_code == 200, res.text
        with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
            sheets = [name for name in zf.namelist() if name.startswith("xl/worksheets/sheet")]
            assert not any("<f>" in zf.read(name).decode("utf-8") for name in sheets)
            strings = zf.read("xl/sharedStrings.xml").decode("utf-8")
        assert not set(strings) & set("ыэъёЫЭЪЁ")
