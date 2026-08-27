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

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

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

GRID = "/api/v1/director/payments"
CARD = "/api/v1/director/payments/worker/{id}"


@pytest.fixture
def make_post(db):
    """A row in «Довідник посад» with a code no other test can be holding."""

    made: list[str] = []

    async def _make(code: str, **kwargs) -> Specialization:
        spec = Specialization(
            code=code, display_order=kwargs.pop("display_order", 600 + len(made)), **kwargs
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

    async def test_the_rates_come_from_the_last_payroll_run(
        self, db, make_worker, make_post, worked
    ):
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

        assert data["rates"]["rate_low"] == Decimal("175.00")
        assert data["rates"]["source"] is not None
        assert data["debt"]["amount"] == Decimal("1400.00")


class TestPayingThem:
    async def test_paying_settles_exactly_the_days_named(self, db, make_worker, make_post, worked):
        await make_post("pay_p1", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p1")
        for n in (2, 3, 4):
            await worked(foreman, person, days_ago(n))

        result = await payments.pay_days(
            db, person.id, [days_ago(4), days_ago(3)], Decimal(200), Decimal(160), boss
        )

        assert result["days"] == 2
        assert result["total_amount"] == Decimal("2560.00")
        data = await payments.worker_payments(db, person.id, today_kyiv())
        assert [d["date"] for d in data["unpaid"]] == [days_ago(2).isoformat()]
        # What is LEFT owing is quoted at the suggested rates, not at the ones
        # this payout happened to use: the next payment confirms its own pair.
        assert data["debt"]["amount"] == Decimal("1200.00")

    async def test_the_same_day_cannot_be_paid_twice(self, db, make_worker, make_post, worked):
        await make_post("pay_p2", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p2")
        await worked(foreman, person, days_ago(2))
        await payments.pay_days(db, person.id, [days_ago(2)], Decimal(200), Decimal(160), boss)

        with pytest.raises(ConflictError) as exc:
            await payments.pay_days(db, person.id, [days_ago(2)], Decimal(200), Decimal(160), boss)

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
        await payments.pay_days(db, person.id, [days_ago(3)], Decimal(200), Decimal(160), boss)

        with pytest.raises(ConflictError):
            await payments.pay_days(
                db, person.id, [days_ago(3), days_ago(2)], Decimal(200), Decimal(160), boss
            )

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
            await payments.pay_days(
                db, person.id, [days_ago(2), days_ago(9)], Decimal(200), Decimal(160), boss
            )

        assert f"{days_ago(9):%d.%m}" in str(exc.value)

    async def test_a_future_day_is_refused(self, db, make_worker, make_post, worked):
        await make_post("pay_p5", is_high_rate=False)
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p5")

        with pytest.raises(ValidationError) as exc:
            await payments.pay_days(
                db, person.id, [today_kyiv() + timedelta(days=1)], Decimal(200), Decimal(160), boss
            )

        assert "ще не настав" in str(exc.value)

    async def test_paying_writes_the_journal_line(self, db, make_worker, make_post, worked):
        await make_post("pay_p6", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin", full_name="Оплатник Тест")
        person = await make_worker("worker", specialization="pay_p6", full_name="Отримувач Тест")
        await worked(foreman, person, days_ago(2))

        await payments.pay_days(db, person.id, [days_ago(2)], Decimal(200), Decimal(160), boss)

        entry = (
            (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Оплати")))
            .scalars()
            .all()[-1]
        )
        assert entry.admin_name == "Оплатник Тест"
        assert "Отримувач Тест" in entry.description
        # Never purged: «Оплати» is not on the cosmetic list, and the default
        # for anything unnamed is forever.
        assert entry.keep_forever is True

    async def test_the_receipt_does_not_move_when_the_day_is_corrected_later(
        self, db, make_worker, make_post, worked
    ):
        """What was handed over is what was handed over.

        A director overriding a September day in November must not silently
        rewrite September's receipt — the difference is the whole point, and it
        is what somebody argues about.
        """
        await make_post("pay_p7", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="pay_p7")
        day = days_ago(2)
        await worked(foreman, person, day)
        await payments.pay_days(db, person.id, [day], Decimal(200), Decimal(160), boss)

        mark = (
            await db.execute(select(Attendance).where(Attendance.worker_id == person.id))
        ).scalar_one()
        mark.hours = 4
        await db.flush()

        data = await payments.worker_payments(db, person.id, today_kyiv())
        settled = [d for d in data["days"] if d["date"] == day.isoformat()]
        assert settled and settled[0]["paid"] is True
        assert settled[0]["amount"] == Decimal("1280.00")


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
        await payments.pay_days(db, person.id, [early], Decimal(200), Decimal(160), boss)

        grid = await payments.month_grid(db, today_kyiv())

        row = next(r for r in grid["people"] if r["worker_id"] == person.id)
        assert row["cells"][str(early.day)]["paid"] is True
        assert row["cells"][str(later.day)]["paid"] is False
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
                "rate_high": "200",
                "rate_low": "160",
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
                "rate_high": "200",
                "rate_low": "160",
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
            "rate_high": "200",
            "rate_low": "160",
        }
        await client.post(CARD.format(id=person.id), json=body, headers=auth_cookie(boss))

        again = await client.post(CARD.format(id=person.id), json=body, headers=auth_cookie(boss))

        assert again.status_code == 409
        assert "вже оплачені" in again.json()["detail"]
