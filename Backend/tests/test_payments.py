"""Which days have been paid for, and what happens when two people pay one twice.

The owner's request of 27.08.2026: «оплатити зараз і всі борги покажуться».
The plant pays cash, the record was a notebook, and the question
«за які дні вже заплатили» had no answer.

The rules pinned here are the ones that cost money if they slip:

- a day is priced by the post held THAT day, so a trainee promoted mid-month
  has two prices in one month and neither one reaches the other's days;
- a day is paid ONCE, and the second attempt is refused by name rather than
  silently ignored;
- the amounts come from the server, never from the request — the client sends
  dates and the rates it showed, and nothing else;
- an archived person still has debts, which is the main case rather than an
  edge one: somebody leaves and the last fortnight has to be settled.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from core.errors import ConflictError, ValidationError
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    PaidDay,
    Payout,
    SalaryReportRun,
    Shift,
    Specialization,
)
from services import payments
from services.worked_days import load_worked_days

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


@pytest.fixture(autouse=True)
async def payouts_recorded_from_long_ago(db):
    """«БХ-5»: an early «Виплати ведуться з», so every unsettled day in this
    file is a debt exactly as it was before the date existed."""
    (await payments.payroll_settings(db)).payouts_from = date(2000, 1, 1)
    await db.flush()


GRID = "/api/v1/director/payments"
CARD = "/api/v1/director/payments/worker/{id}"
MY_PAY = "/api/v1/auth/profile/pay"


@pytest.fixture
def make_post(db, pay_rate):
    """A row in «Довідник посад» with a code no other test can be holding."""

    made: list[str] = []

    async def _make(code: str, **kwargs) -> Specialization:
        # «Щ»: the old flag picks one of the two seeded rates.
        high = kwargs.pop("is_high_rate", None)
        if high is not None:
            kwargs["pay_rate_id"] = await pay_rate(high=high)
        spec = Specialization(
            code=code,
            # `label_uk` is NOT NULL since f3b8d2c6a917 and `code` may hold
            # nothing but an English slug. Nothing here reads the label, so it
            # only has to be Ukrainian and traceable back to the row.
            label_uk=kwargs.pop("label_uk", f"Посада {code}"),
            display_order=kwargs.pop("display_order", 600 + len(made)),
            **kwargs,
        )
        db.add(spec)
        await db.flush()
        made.append(code)
        return spec

    return _make


@pytest.fixture
def worked(db):
    """Marks somebody present on a date, in a shift that has been handed in.

    `status="closed"`, because an open shift is a foreman still typing and a
    day inside one is not payable. One shift per foreman per date
    (`uq_shifts_foreman_date`), so it is fetched before it is created.
    """

    async def _worked(foreman, worker, day, *, minutes=480, spec_code=None, **kwargs):
        shift = (
            await db.execute(select(Shift).where(Shift.foreman_id == foreman.id, Shift.date == day))
        ).scalar_one_or_none()
        if shift is None:
            shift = Shift(foreman_id=foreman.id, date=day, status="closed", submitted_at=now_kyiv())
            db.add(shift)
            await db.flush()
        db.add(
            Attendance(
                shift_id=shift.id,
                worker_id=worker.id,
                is_present=minutes > 0,
                hours=minutes // 60,
                minutes=minutes % 60,
                spec_code=spec_code if spec_code is not None else worker.specialization,
                **kwargs,
            )
        )
        await db.flush()
        return shift

    return _worked


def days_ago(n: int):
    return today_kyiv() - timedelta(days=n)


def in_this_month(n: int):
    """Day `n` of the month the panel is showing — a day already past.

    `days_ago` is the wrong unit for whatever the panel bounds BY MONTH: the
    settled days and the absences. «Два дні тому» is in the PREVIOUS month on
    the 1st and the 2nd, and the panel is right not to carry it, so three of
    these tests failed on 02.09.2026 for the calendar rather than for the code.
    The debt is unbounded on purpose (forgotten money is old money), which is
    why most of the file can keep counting backwards from today.

    Pair it with `month_holds(n)` — early in a month there may be no `n`-th
    past day at all, and the same «місяць ще молодий» skip already guards the
    grid test below.
    """
    return today_kyiv().replace(day=n)


def month_holds(n: int) -> None:
    """Skip when day `n` of the current month has not happened yet."""
    if today_kyiv().day < n:
        pytest.skip(f"the month is {today_kyiv().day} days old; day {n} is still ahead")


class TestWhatADayIsWorth:
    async def test_the_post_held_that_day_prices_it_not_the_one_held_now(
        self, db, make_worker, make_post, worked
    ):
        """A trainee promoted on Wednesday is a trainee for Monday and Tuesday.

        The single most expensive thing this feature could get wrong: pricing
        the whole month at the post the card reads today would either overpay
        every day before a promotion or underpay every day after one.
        """
        await make_post("pay_trainee", is_high_rate=False)
        await make_post("pay_solderer", is_high_rate=True)
        foreman = await make_worker("sub_admin")
        # The card says what they are NOW. The marks say what they were.
        person = await make_worker("worker", specialization="pay_solderer")
        await worked(foreman, person, days_ago(4), spec_code="pay_trainee")
        await worked(foreman, person, days_ago(3), spec_code="pay_trainee")
        await worked(foreman, person, days_ago(2), spec_code="pay_solderer")

        data = await payments.worker_payments(db, person.id, today_kyiv())

        # 8h each. Two days at the low rate, one at the high one.
        by_date = {d["date"]: d for d in data["unpaid"]}
        assert by_date[days_ago(4).isoformat()]["amount"] == Decimal("1200.00")
        assert by_date[days_ago(2).isoformat()]["amount"] == Decimal("1440.00")
        assert data["debt"]["amount"] == Decimal("3840.00")

    async def test_an_absent_day_is_not_a_debt(self, db, make_worker, make_post, worked):
        await make_post("pay_packer", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_packer")
        await worked(foreman, person, days_ago(2), minutes=0, absence_reason="sick")

        data = await payments.worker_payments(db, person.id, today_kyiv())

        assert data["unpaid"] == []
        assert data["debt"]["days"] == 0

    async def test_a_day_in_an_open_shift_is_not_payable_yet(
        self, db, make_worker, make_post, worked
    ):
        """The foreman has not handed the timesheet in; the figure can still move."""
        await make_post("pay_packer2", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_packer2")
        shift = await worked(foreman, person, days_ago(1))
        shift.status = "draft"
        await db.flush()

        assert await load_worked_days(db, worker_ids=[person.id]) == []

    async def test_two_foremen_disagreeing_pay_the_smaller_figure(
        self, db, make_worker, make_post, worked
    ):
        """The merge rule is `core/timesheet.py`'s, not this module's own."""
        await make_post("pay_welder", is_high_rate=False)
        one = await make_worker("sub_admin")
        two = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_welder")
        day = days_ago(2)
        await worked(one, person, day, minutes=540)
        await worked(two, person, day, minutes=360)

        data = await payments.worker_payments(db, person.id, today_kyiv())

        assert [d["hours"] for d in data["unpaid"]] == [Decimal("6.00")]
        assert data["debt"]["amount"] == Decimal("900.00")

    async def test_the_price_comes_from_the_list_not_from_the_last_payroll_run(
        self, db, make_worker, make_post, worked
    ):
        """«Щ»: a workbook made at another pair no longer prices the office screen —
        the screen and the sheet read the one list (the gap of F3 closed)."""
        await make_post("pay_welder2", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_welder2")
        await worked(foreman, person, days_ago(2))
        db.add(
            SalaryReportRun(
                period_start=days_ago(30),
                period_end=days_ago(1),
                rate_high=Decimal("220.00"),
                rate_low=Decimal("175.00"),
                high_rate_codes="",
                row_count=1,
                total_hours=Decimal("8.00"),
                total_salary=Decimal("1400.00"),
            )
        )
        await db.flush()

        data = await payments.worker_payments(db, person.id, today_kyiv())

        assert data["rate_now"] == {
            "amount": Decimal("150.00"),
            "label": "Звичайна",
            "source": "post",
        }
        assert data["unpaid"][0]["rate"]["label"] == "Звичайна"
        assert data["debt"]["amount"] == Decimal("1200.00")
        assert data["debt"]["by_rate"] == [
            {
                "label": "Звичайна",
                "amount": Decimal("150.00"),
                "source": "post",
                "days": 1,
                "hours": Decimal("8.00"),
                "total": Decimal("1200.00"),
            }
        ]


class TestPayingThem:
    async def test_paying_settles_exactly_the_days_named(self, db, make_worker, make_post, worked):
        await make_post("pay_p1", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p1")
        for n in (2, 3, 4):
            await worked(foreman, person, days_ago(n))

        result = await payments.pay_days(db, person.id, [days_ago(4), days_ago(3)], boss)

        assert result["days"] == 2
        assert result["total_amount"] == Decimal("2400.00")
        data = await payments.worker_payments(db, person.id, today_kyiv())
        assert [d["date"] for d in data["unpaid"]] == [days_ago(2).isoformat()]
        assert data["debt"]["amount"] == Decimal("1200.00")

    async def test_the_same_day_cannot_be_paid_twice(self, db, make_worker, make_post, worked):
        await make_post("pay_p2", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p2")
        await worked(foreman, person, days_ago(2))
        await payments.pay_days(db, person.id, [days_ago(2)], boss)

        with pytest.raises(ConflictError) as exc:
            await payments.pay_days(db, person.id, [days_ago(2)], boss)

        assert "вже оплачені" in str(exc.value)
        assert len((await db.execute(select(PaidDay))).scalars().all()) == 1

    async def test_a_clash_on_one_day_pays_none_of_them(self, db, make_worker, make_post, worked):
        """Half a payment is worse than none: nobody could say what was settled."""
        await make_post("pay_p3", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p3")
        for n in (2, 3):
            await worked(foreman, person, days_ago(n))
        await payments.pay_days(db, person.id, [days_ago(3)], boss)

        with pytest.raises(ConflictError):
            await payments.pay_days(db, person.id, [days_ago(3), days_ago(2)], boss)

        paid = (await db.execute(select(PaidDay))).scalars().all()
        assert [row.work_date for row in paid] == [days_ago(3)]
        assert len((await db.execute(select(Payout))).scalars().all()) == 1

    async def test_a_day_nobody_worked_is_refused_by_name(self, db, make_worker, make_post, worked):
        await make_post("pay_p4", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p4")
        await worked(foreman, person, days_ago(2))

        with pytest.raises(ValidationError) as exc:
            await payments.pay_days(db, person.id, [days_ago(2), days_ago(9)], boss)

        assert f"{days_ago(9):%d.%m}" in str(exc.value)

    async def test_a_future_day_is_refused(self, db, make_worker, make_post, worked):
        await make_post("pay_p5", is_high_rate=False)
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p5")

        with pytest.raises(ValidationError) as exc:
            await payments.pay_days(db, person.id, [today_kyiv() + timedelta(days=1)], boss)

        assert "ще не настав" in str(exc.value)

    async def test_paying_writes_the_journal_line(self, db, make_worker, make_post, worked):
        await make_post("pay_p6", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin", full_name="Оплатник Тест")
        person = await make_worker("worker", specialization="pay_p6", full_name="Отримувач Тест")
        await worked(foreman, person, days_ago(2))

        await payments.pay_days(db, person.id, [days_ago(2)], boss)

        entry = (
            (
                await db.execute(
                    select(AdminActionLog)
                    .where(AdminActionLog.action_type == "Оплати")
                    .order_by(AdminActionLog.id)
                )
            )
            .scalars()
            .all()[-1]
        )
        assert entry.admin_name == "Оплатник Тест"
        assert "Отримувач Тест" in entry.description
        # «Ж-1d»: the sum and the rate pair as the screens write them, hard
        # spaces and one sign for the pair, so the journal line and the
        # «Оплати» tile beside it read as one number.
        assert "\u00a0₴ (ставки: Звичайна 150\u00a0₴/год × 8 год)" in entry.description
        # Never purged: «Оплати» is not on the cosmetic list, and the default
        # for anything unnamed is forever.
        assert entry.keep_forever is True

    async def test_the_journal_line_of_a_gapped_payment_lists_the_runs(
        self, db, make_worker, make_post, worked
    ):
        """«Щ-7» (P-162 D4): four days out of eight never read as all eight paid."""
        await make_post("pay_p6g", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p6g")
        chosen = [days_ago(9), days_ago(8), days_ago(5), days_ago(2)]
        for day in (*chosen, days_ago(7), days_ago(6)):
            await worked(foreman, person, day)

        result = await payments.pay_days(db, person.id, chosen, boss)

        first, second, third, last = chosen
        if first.year == last.year:
            named = f"{first:%d.%m}–{second:%d.%m}, {third:%d.%m}, {last:%d.%m}.{last.year}"
        else:
            named = f"{first:%d.%m.%Y}–{second:%d.%m.%Y}, {third:%d.%m.%Y}, {last:%d.%m.%Y}"
        assert result["days_phrase"] == named
        # The route keeps first–last for the callers that read it.
        assert result["period"] == f"{first:%d.%m.%Y}–{last:%d.%m.%Y}"
        entry = (
            (
                await db.execute(
                    select(AdminActionLog)
                    .where(AdminActionLog.action_type == "Оплати")
                    .order_by(AdminActionLog.id)
                )
            )
            .scalars()
            .all()[-1]
        )
        assert f"4 дн. за {named}, " in entry.description
        assert result["period"] not in entry.description

    async def test_the_picked_days_sum_is_the_receipts_total(
        self, db, make_worker, make_post, worked
    ):
        """«Щ-7» D3: the bar adds the picked days' `amount` from the read; the
        server prices the receipt. Two rates in one pick, and the two agree."""
        await make_post("pay_p6s", is_high_rate=False)
        await make_post("pay_p6t", is_high_rate=True)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p6s")
        await worked(foreman, person, days_ago(6), minutes=450)
        await worked(foreman, person, days_ago(4), spec_code="pay_p6t")
        await worked(foreman, person, days_ago(3))
        picked = {days_ago(6).isoformat(), days_ago(3).isoformat(), days_ago(4).isoformat()}

        read = await payments.worker_payments(db, person.id, today_kyiv())
        bar = sum((d["amount"] for d in read["unpaid"] if d["date"] in picked), Decimal(0))
        result = await payments.pay_days(
            db, person.id, [date.fromisoformat(d) for d in picked], boss
        )

        assert result["total_amount"] == bar
        after = await payments.worker_payments(db, person.id, days_ago(3))
        receipt = next(d for d in after["days"] if d["date"] == days_ago(3).isoformat())["receipt"]
        assert receipt["total"] == bar
        assert receipt["days"] == 3
        assert receipt["days_phrase"] == result["days_phrase"]

    async def test_the_receipt_does_not_move_when_the_day_is_corrected_later(
        self, db, make_worker, make_post, worked
    ):
        """What was handed over is what was handed over.

        A director overriding a September day in November must not silently
        rewrite September's receipt — the difference is the whole point, and it
        is what somebody argues about.
        """
        # A day inside the month the card is then asked for: `data["days"]` is
        # the one collection bounded by it.
        month_holds(2)
        await make_post("pay_p7", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p7")
        day = in_this_month(2)
        await worked(foreman, person, day)
        await payments.pay_days(db, person.id, [day], boss)

        mark = (
            await db.execute(select(Attendance).where(Attendance.worker_id == person.id))
        ).scalar_one()
        mark.hours = 4
        await db.flush()

        data = await payments.worker_payments(db, person.id, today_kyiv())
        settled = [d for d in data["days"] if d["date"] == day.isoformat()]
        assert settled and settled[0]["paid"] is True
        assert settled[0]["amount"] == Decimal("1200.00")


class TestWhoMarkedTheDay:
    """«Р-12» (the owner, 20.09.2026, item #20).

    «Мені не поставили» and «мені поставили не те» used to end with somebody
    walking to the shop floor to ask which foreman had the tablet that morning.
    The day now names its author on both payment screens, and the two read the
    same pair — a grid cell and the calendar's day are one fact.
    """

    async def test_the_day_names_the_foreman_who_handed_the_shift_in(
        self, db, make_worker, make_post, worked
    ):
        await make_post("pay_m1", is_high_rate=False)
        foreman = await make_worker("sub_admin", full_name="Шпак Жанна")
        person = await make_worker("worker", specialization="pay_m1")
        day = days_ago(3)
        await worked(foreman, person, day)

        data = await payments.worker_payments(db, person.id, today_kyiv())

        [cell] = [d for d in data["unpaid"] if d["date"] == day.isoformat()]
        assert cell["marked_by"] == "Шпак Жанна"
        assert cell["marked_at"] is not None

    async def test_whoever_corrected_the_row_outranks_the_foreman(
        self, db, make_worker, make_post, worked
    ):
        """A director who reopened the day is who answers for what it says now."""
        await make_post("pay_m2", is_high_rate=False)
        foreman = await make_worker("sub_admin", full_name="Шпак Жанна")
        boss = await make_worker("super_admin", full_name="Погорєлов Сергій")
        person = await make_worker("worker", specialization="pay_m2")
        day = days_ago(3)
        await worked(foreman, person, day, edited_by_id=boss.id)

        data = await payments.worker_payments(db, person.id, today_kyiv())

        [cell] = [d for d in data["unpaid"] if d["date"] == day.isoformat()]
        assert cell["marked_by"] == "Погорєлов Сергій"

    async def test_the_grid_cell_says_the_same_thing_as_the_calendar(
        self, db, make_worker, make_post, worked
    ):
        month_holds(4)
        await make_post("pay_m3", is_high_rate=False)
        foreman = await make_worker("sub_admin", full_name="Шпак Жанна")
        person = await make_worker("worker", specialization="pay_m3")
        day = in_this_month(4)
        await worked(foreman, person, day)

        grid = await payments.month_grid(db, today_kyiv())
        card = await payments.worker_payments(db, person.id, today_kyiv())

        [row] = [r for r in grid["people"] if r["worker_id"] == person.id]
        cell = row["cells"][day.isoformat()]
        [calendar_day] = [d for d in card["days"] if d["date"] == day.isoformat()]
        assert cell["marked_by"] == calendar_day["marked_by"] == "Шпак Жанна"
        assert cell["marked_at"] == calendar_day["marked_at"]

    async def test_a_mark_whose_author_was_deleted_names_nobody(
        self, db, make_worker, make_post, worked
    ):
        """Null rather than a guess: the line exists to settle an argument, and
        a name nobody can check would start another one. `edited_by_id` is SET
        NULL on deletion, so this is the shape a deleted director leaves."""
        await make_post("pay_m4", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_m4")
        day = days_ago(3)
        shift = await worked(foreman, person, day)
        await db.execute(
            update(Attendance)
            .where(Attendance.shift_id == shift.id, Attendance.worker_id == person.id)
            .values(edited_by_id=None)
        )
        await db.execute(update(Shift).where(Shift.id == shift.id).values(foreman_id=None))
        await db.flush()

        data = await payments.worker_payments(db, person.id, today_kyiv())

        [cell] = [d for d in data["unpaid"] if d["date"] == day.isoformat()]
        assert cell["marked_by"] is None


class TestTheArchivedAndTheGrid:
    async def test_an_archived_person_still_has_a_debt(self, db, make_worker, make_post, worked):
        """The main case, not an edge one: settling somebody who has left."""
        await make_post("pay_a1", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_a1")
        await worked(foreman, person, days_ago(3))
        person.archived_at = now_kyiv()
        await db.flush()

        data = await payments.worker_payments(db, person.id, today_kyiv())

        assert data["worker"]["is_archived"] is True
        assert data["debt"]["days"] == 1

    async def test_an_archived_person_is_in_the_grid_flagged(
        self, db, make_worker, make_post, worked
    ):
        await make_post("pay_a2", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_a2")
        await worked(foreman, person, days_ago(2))
        person.archived_at = now_kyiv()
        await db.flush()

        grid = await payments.month_grid(db, today_kyiv())

        row = next(r for r in grid["people"] if r["worker_id"] == person.id)
        assert row["is_archived"] is True
        assert row["debt_days"] == 1
        # Nobody archived before «К-N16» carries a reason, and this fixture is
        # that shape: the column travels to the grid as it stands, and the mark
        # beside the name reads «Архів» from the absence rather than inventing
        # a word. The failed-trainee case is pinned by the test below.
        assert row["archive_reason"] is None

    async def test_a_failed_trainee_is_marked_by_the_ending_not_by_the_word_archive(
        self, db, make_worker, make_post, worked
    ):
        # The one live screen these people stay on, because the plant owes them
        # for days already worked. The row says WHICH ending this was, so the
        # mark beside the name reads «Не пройшов стажування» and never «Архів»
        # — the word the owner asked never to write about them («К-N16b»).
        await make_post("pay_a2b", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_a2b")
        await worked(foreman, person, days_ago(2))
        person.archived_at = now_kyiv()
        person.archive_reason = "internship_failed"
        await db.flush()

        grid = await payments.month_grid(db, today_kyiv())

        row = next(r for r in grid["people"] if r["worker_id"] == person.id)
        assert row["is_archived"] is True
        assert row["archive_reason"] == "internship_failed"

    async def test_the_grid_cells_say_paid_or_not(self, db, make_worker, make_post, worked):
        await make_post("pay_a3", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_a3")
        # Two days inside the month being asked about, whichever day of the
        # month the suite happens to run on.
        first, _ = payments.month_bounds(today_kyiv())
        early, later = first, first + timedelta(days=1)
        if later > today_kyiv():
            pytest.skip("the month is one day old; there is no pair of past days in it")
        await worked(foreman, person, early)
        await worked(foreman, person, later)
        await payments.pay_days(db, person.id, [early], boss)

        grid = await payments.month_grid(db, today_kyiv())

        row = next(r for r in grid["people"] if r["worker_id"] == person.id)
        assert row["cells"][early.isoformat()]["paid"] is True
        assert row["cells"][later.isoformat()]["paid"] is False
        assert row["debt_days"] == 1

    async def test_the_grid_debt_reaches_back_beyond_the_month_shown(
        self, db, make_worker, make_post, worked
    ):
        """A fortnight unpaid in March is invisible in a September grid.

        Which is exactly why the debt column is not bounded by the month: the
        person opening this screen is looking for the money that was forgotten,
        and forgotten money is by definition not in the month on screen.
        """
        await make_post("pay_a4", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_a4")
        long_ago = today_kyiv() - timedelta(days=120)
        await worked(foreman, person, long_ago)

        grid = await payments.month_grid(db, today_kyiv())

        row = next(r for r in grid["people"] if r["worker_id"] == person.id)
        assert row["cells"] == {}
        assert row["debt_days"] == 1
        assert row["debt_amount"] == Decimal("1200.00")


class TestFlexiblePayments:
    """Batch «Г4»: the calendar explains absences, receipts stand apart from
    the timesheet, and a wrong payout can be cancelled whole."""

    async def test_an_absence_shows_in_the_month_with_its_reason(
        self, db, make_worker, make_post, worked
    ):
        """An empty cell could mean «no shift handed in»; a dot with a reason
        means the merge settled the day as «not here». The panel needs the
        code, not a label — the dictionary lives on the frontend."""
        # Both days inside the month asked for — the absences are bounded by
        # it, as the test below this one pins.
        month_holds(3)
        await make_post("pay_f1", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_f1")
        await worked(foreman, person, in_this_month(2), minutes=0, absence_reason="sick")
        await worked(foreman, person, in_this_month(3), minutes=0)

        data = await payments.worker_payments(db, person.id, today_kyiv())

        by_date = {a["date"]: a["reason"] for a in data["absences"]}
        assert by_date.get(in_this_month(2).isoformat()) == "sick"
        # No reason recorded is the tablet's own default, and the same one.
        assert by_date.get(in_this_month(3).isoformat()) == "truancy"
        # An absence is never money: not in the debt, not among the cells.
        assert data["unpaid"] == []
        assert data["days"] == []

    async def test_absences_are_bounded_by_the_month_shown(
        self, db, make_worker, make_post, worked
    ):
        """Unlike the debt, which reaches back forever: an old absence owes
        nothing and explains nothing that is on screen."""
        await make_post("pay_f2", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_f2")
        long_ago = today_kyiv() - timedelta(days=120)
        await worked(foreman, person, long_ago, minutes=0, absence_reason="vacation")

        data = await payments.worker_payments(db, person.id, today_kyiv())

        assert data["absences"] == []

    async def test_a_paid_day_carries_its_receipt_beside_the_timesheet(
        self, db, make_worker, make_post, worked
    ):
        """After a correction the cell must show BOTH figures: the hours the
        timesheet says now, and the pair frozen when the cash changed hands."""
        month_holds(2)
        await make_post("pay_f3", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_f3")
        day = in_this_month(2)
        await worked(foreman, person, day)
        await payments.pay_days(db, person.id, [day], boss)

        mark = (
            await db.execute(select(Attendance).where(Attendance.worker_id == person.id))
        ).scalar_one()
        mark.hours = 4
        await db.flush()

        data = await payments.worker_payments(db, person.id, today_kyiv())
        settled = next(d for d in data["days"] if d["date"] == day.isoformat())
        assert settled["hours"] == Decimal("4.00")
        assert settled["receipt"] == {
            "hours": Decimal("8.00"),
            "amount": Decimal("1200.00"),
            # «Щ-7»: the whole receipt the day belongs to.
            "days": 1,
            "days_phrase": f"{day:%d.%m.%Y}",
            "total": Decimal("1200.00"),
        }
        # An unpaid day has no receipt to show.
        unpaid_views = data["unpaid"]
        assert all(d["receipt"] is None for d in unpaid_views)

    async def test_voiding_a_payout_returns_its_days_to_the_debt(
        self, db, make_worker, make_post, worked
    ):
        await make_post("pay_f4", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_f4")
        for n in (2, 3):
            await worked(foreman, person, days_ago(n))
        paid = await payments.pay_days(db, person.id, [days_ago(3), days_ago(2)], boss)

        result = await payments.void_payout(db, paid["payout_id"], boss)

        assert result["days"] == 2
        assert result["total_amount"] == Decimal("2400.00")
        # «Ш-6»: the receipt and its day rows are stamped together, never
        # deleted, and the debt definition — a worked day with no LIVE receipt
        # line — recovers both.
        payouts = (await db.execute(select(Payout))).scalars().all()
        assert [p.voided_at is not None for p in payouts] == [True]
        lines = (await db.execute(select(PaidDay))).scalars().all()
        assert len(lines) == 2
        assert all(line.voided_at is not None for line in lines)
        data = await payments.worker_payments(db, person.id, today_kyiv())
        assert data["debt"]["days"] == 2

    async def test_voiding_writes_the_journal_and_a_missing_payout_is_named(
        self, db, make_worker, make_post, worked
    ):
        from core.errors import NotFoundError

        await make_post("pay_f5", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin", full_name="Скасувальник Тест")
        person = await make_worker("worker", specialization="pay_f5")
        await worked(foreman, person, days_ago(2))
        paid = await payments.pay_days(db, person.id, [days_ago(2)], boss)

        await payments.void_payout(db, paid["payout_id"], boss)

        entry = (
            (
                await db.execute(
                    select(AdminActionLog)
                    .where(AdminActionLog.action_type == "Оплати")
                    .order_by(AdminActionLog.id)
                )
            )
            .scalars()
            .all()[-1]
        )
        assert entry.admin_name == "Скасувальник Тест"
        assert f"№{paid['payout_id']}" in entry.description
        assert "повернуто в борг" in entry.description

        # «Ш-6»: the receipt is still there, so a second void is told who was first.
        with pytest.raises(ConflictError) as exc:
            await payments.void_payout(db, paid["payout_id"], boss)
        assert str(exc.value).startswith("Виплату вже скасовано: Скасувальник Тест, ")

        with pytest.raises(NotFoundError) as missing:
            await payments.void_payout(db, 999_999_999, boss)
        assert "Виплату не знайдено" in str(missing.value)

    async def test_a_foreman_may_not_void_a_payout(
        self, client, db, make_worker, make_post, worked, auth_cookie
    ):
        await make_post("pay_f6", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_f6")
        await worked(foreman, person, days_ago(2))
        paid = await payments.pay_days(db, person.id, [days_ago(2)], boss)
        url = f"/api/v1/director/payments/payout/{paid['payout_id']}"

        refused = await client.delete(url, headers=auth_cookie(foreman))
        assert refused.status_code == 403
        assert len((await db.execute(select(Payout))).scalars().all()) == 1

        allowed = await client.delete(url, headers=auth_cookie(boss))
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["days"] == 1
        db.expire_all()
        voided = (await db.execute(select(Payout))).scalars().all()
        assert [p.voided_at is not None for p in voided] == [True]


class TestWhoMayLook:
    async def test_a_foreman_may_not_read_the_payments_panel(
        self, client, make_worker, auth_cookie
    ):
        foreman = await make_worker("sub_admin")

        res = await client.get(
            GRID, params={"month": today_kyiv().isoformat()}, headers=auth_cookie(foreman)
        )

        assert res.status_code == 403

    async def test_a_foreman_may_not_pay_anybody(self, client, make_worker, auth_cookie):
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker")

        res = await client.post(
            CARD.format(id=person.id),
            json={
                "work_dates": [days_ago(2).isoformat()],
            },
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 403

    async def test_the_owner_reads_and_pays(
        self, client, db, make_worker, make_post, worked, auth_cookie
    ):
        await make_post("pay_r1", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_r1")
        await worked(foreman, person, days_ago(2))

        read = await client.get(
            CARD.format(id=person.id),
            params={"month": today_kyiv().isoformat()},
            headers=auth_cookie(boss),
        )
        assert read.status_code == 200
        assert read.json()["data"]["debt"]["days"] == 1

        paid = await client.post(
            CARD.format(id=person.id),
            json={
                "work_dates": [days_ago(2).isoformat()],
            },
            headers=auth_cookie(boss),
        )
        assert paid.status_code == 200, paid.text
        assert paid.json()["days"] == 1

    async def test_the_second_payment_is_a_409_a_person_can_read(
        self, client, db, make_worker, make_post, worked, auth_cookie
    ):
        await make_post("pay_r2", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_r2")
        await worked(foreman, person, days_ago(2))
        body = {
            "work_dates": [days_ago(2).isoformat()],
        }
        await client.post(CARD.format(id=person.id), json=body, headers=auth_cookie(boss))

        again = await client.post(CARD.format(id=person.id), json=body, headers=auth_cookie(boss))

        assert again.status_code == 409
        assert "вже оплачені" in again.json()["detail"]


class TestAPeriodNotAMonth:
    """«Р-21» (owner 20.09.2026, item #31): «Оплати» for any stretch up to a
    quarter, and every row says what it is filtered by.

    The month is now just the period `month_bounds` names, so the one thing
    that must never happen is a day priced differently by the two doors.
    """

    async def test_a_period_across_the_end_of_a_month_keys_its_days_by_date(
        self, db, make_worker, make_post, worked
    ):
        await make_post("pay_p1", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_p1")
        first_of_this, _ = payments.month_bounds(today_kyiv())
        last_of_previous = first_of_this - timedelta(days=1)
        await worked(foreman, person, last_of_previous)
        await worked(foreman, person, first_of_this)

        grid = await payments.period_grid(
            db, last_of_previous - timedelta(days=2), first_of_this + timedelta(days=2)
        )
        before = await payments.month_grid(db, last_of_previous)
        after = await payments.month_grid(db, first_of_this)

        [row] = [r for r in grid["people"] if r["worker_id"] == person.id]
        [row_before] = [r for r in before["people"] if r["worker_id"] == person.id]
        [row_after] = [r for r in after["people"] if r["worker_id"] == person.id]
        assert set(row["cells"]) == {last_of_previous.isoformat(), first_of_this.isoformat()}
        assert row["period_amount"] == row_before["period_amount"] + row_after["period_amount"]
        assert grid["month"] is None
        assert len(grid["days"]) == 6  # three days of each month
        assert grid["days"][0] == (last_of_previous - timedelta(days=2)).isoformat()

    async def test_a_month_asked_as_a_period_is_the_same_answer(
        self, db, make_worker, make_post, worked
    ):
        await make_post("pay_p2", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_p2")
        await worked(foreman, person, days_ago(1))
        first, last = payments.month_bounds(days_ago(1))

        as_month = await payments.month_grid(db, days_ago(1))
        as_period = await payments.period_grid(db, first, last)

        assert as_month == as_period
        assert as_month["month"] == f"{first:%Y-%m}"
        assert len(as_month["days"]) == last.day

    async def test_a_row_says_its_post_its_group_and_its_paperwork(
        self, db, make_worker, make_post, worked
    ):
        """The viewer holds `export_salary`, which does not open the post
        dictionary — so the grid itself names the post and its group."""
        await make_post(
            "pay_p3", is_high_rate=False, label_uk="Паяльщик плат", group_code="solderer"
        )
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="pay_p3", employment_kind="official")
        loose = await make_worker("worker", specialization="pay_free_text_post")
        await worked(foreman, person, days_ago(2))
        await worked(foreman, loose, days_ago(2))

        grid = await payments.month_grid(db, days_ago(2))

        [row] = [r for r in grid["people"] if r["worker_id"] == person.id]
        assert row["post_label"] == "Паяльщик плат"
        assert row["group_code"] == "solderer"
        assert row["employment_kind"] == "official"
        [free] = [r for r in grid["people"] if r["worker_id"] == loose.id]
        assert free["post_label"] == "pay_free_text_post"
        assert free["group_code"] is None
        assert {"code": "solderer", "label": "Паяльщики"} in grid["groups"]

    async def test_a_quarter_is_the_longest_period(self, db):
        first = date(2026, 6, 1)

        await payments.period_grid(db, first, first + timedelta(days=91))
        with pytest.raises(ValidationError) as refusal:
            await payments.period_grid(db, first, first + timedelta(days=92))

        assert "не більше 92 днів" in refusal.value.detail

    async def test_an_end_before_the_start_is_refused_by_name(self, db):
        with pytest.raises(ValidationError) as refusal:
            await payments.period_grid(db, date(2026, 9, 10), date(2026, 9, 1))

        assert "Кінець періоду раніше" in refusal.value.detail

    async def test_the_route_takes_a_period(self, client, make_worker, auth_cookie):
        boss = await make_worker("super_admin")

        res = await client.get(
            GRID,
            params={"start": "2026-08-25", "end": "2026-09-05"},
            headers=auth_cookie(boss),
        )

        assert res.status_code == 200, res.text
        data = res.json()["data"]
        assert data["start"] == "2026-08-25"
        assert data["end"] == "2026-09-05"
        assert len(data["days"]) == 12

    async def test_the_route_refuses_half_a_period(self, client, make_worker, auth_cookie):
        boss = await make_worker("super_admin")

        half = await client.get(GRID, params={"start": "2026-08-25"}, headers=auth_cookie(boss))
        nothing = await client.get(GRID, headers=auth_cookie(boss))

        assert half.status_code == 422
        assert "двома датами" in half.json()["detail"]
        assert nothing.status_code == 422
        assert "Оберіть місяць або період" in nothing.json()["detail"]


class TestTheMonthAsked:
    """`?month=` is typed by whoever is holding the URL, and the calendar has
    an end. December 9999 has no next month to step back a day from, so the
    arithmetic used to raise ValueError and the route answered 500 — to a
    logged-in worker, on their own phone, without touching anything else."""

    async def test_the_last_representable_month_is_refused_rather_than_raising(self):
        with pytest.raises(ValidationError) as refusal:
            payments.month_bounds(date(9999, 12, 31))

        assert "Некоректний місяць" in refusal.value.detail

    async def test_the_month_before_it_still_computes(self):
        # The guard is the one month that cannot be represented and not a step
        # back from the end of the calendar.
        assert payments.month_bounds(date(9999, 11, 15)) == (
            date(9999, 11, 1),
            date(9999, 11, 30),
        )

    async def test_the_office_card_answers_422(self, client, make_worker, auth_cookie):
        boss = await make_worker("super_admin")
        person = await make_worker("worker")

        res = await client.get(
            CARD.format(id=person.id),
            params={"month": "9999-12-01"},
            headers=auth_cookie(boss),
        )

        assert res.status_code == 422, res.text
        assert "Некоректний місяць" in res.json()["detail"]

    async def test_the_cabinet_answers_422_too(self, client, make_worker, auth_cookie):
        # The second reader of the same function, and the one an ordinary
        # worker can reach: one guard has to cover both.
        person = await make_worker("worker")

        res = await client.get(MY_PAY, params={"month": "9999-12-01"}, headers=auth_cookie(person))

        assert res.status_code == 422, res.text
        assert "Некоректний місяць" in res.json()["detail"]
