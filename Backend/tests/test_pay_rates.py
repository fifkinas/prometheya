"""Salary rates as a list («Щ», the owner's words of 16.10.2026).

What is pinned here is the money, not the plumbing:

- the amount on a day is the entry in force that day — before the first entry
  the earliest one, an entry that has not started does not price anything;
- a person's own rate wins over the post's from its date, and the «за посадою»
  entry hands him back to the post's;
- a day with an unknown post and the pooled deleted rows price at the default;
- every change to the list lands in «Оплати», a personal one in the person's
  own journal too, and each refusal says what to do instead;
- the workbook is priced from the list — nothing a request carries prices it;
- all of it is behind EXPORT_SALARY.
"""

import io
import re
import zipfile
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from core.money import per_hour
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    PaidDay,
    Payout,
    PayRate,
    PayRateAmount,
    Shift,
    Specialization,
    WorkerJournalEntry,
    WorkerPayRate,
)
from services import pay_rates, payments
from services.pay_rates import Pricing
from services.worked_days import DELETED, WorkedDay

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


@pytest.fixture(autouse=True)
async def payouts_recorded_from_long_ago(db):
    """«БХ-5»: an early «Виплати ведуться з», so every unsettled day in this
    file is a debt exactly as it was before the date existed."""
    (await payments.payroll_settings(db)).payouts_from = date(2000, 1, 1)
    await db.flush()


RATES = "/api/v1/director/pay-rates"
EXPORT = "/api/v1/director/export/salary"
PERSON = "/api/v1/admin/worker/{id}/pay-rate"

D = date


@pytest.fixture(autouse=True)
def a_fresh_rates_budget():
    """Every write here shares the one `payroll_rates` budget (30 per ten
    minutes, one address), and this file alone makes more than thirty. The
    suite clears the counters once per session; this clears the rates' own
    before each test, synchronously, as that fixture does."""
    import os

    import redis as redis_sync

    client = redis_sync.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
    try:
        for key in client.scan_iter("rl:payroll_rates:*"):
            client.delete(key)
    finally:
        client.close()


def _day(worker_id, on: date, code: str = "post_a", hours: str = "8") -> WorkedDay:
    return WorkedDay(
        worker_id=worker_id,
        work_date=on,
        hours=Decimal(hours),
        spec_code=code,
        spec_label=code,
        worker_name="Тест",
    )


def _pricing(**personal) -> Pricing:
    return Pricing(
        amounts={
            1: [(D(2026, 10, 1), Decimal(180)), (D(2026, 11, 1), Decimal(190))],
            2: [(D(2026, 10, 1), Decimal(150))],
        },
        labels={1: "Висока", 2: "Звичайна"},
        post_rate={"post_a": 1, "post_b": 2},
        default_rate_id=2,
        personal={int(k[1:]): v for k, v in personal.items()},
    )


class TestTheAmountOnADay:
    def test_before_the_first_entry_the_earliest_prices_it(self):
        assert _pricing().rate_for(_day(7, D(2026, 9, 1))).amount == Decimal(180)

    def test_between_entries_the_one_in_force(self):
        assert _pricing().rate_for(_day(7, D(2026, 10, 31))).amount == Decimal(180)
        assert _pricing().rate_for(_day(7, D(2026, 11, 1))).amount == Decimal(190)

    def test_the_personal_rate_wins_from_its_date_and_the_null_entry_ends_it(self):
        pricing = _pricing(w7=[(D(2026, 10, 10), Decimal(200)), (D(2026, 10, 20), None)])
        before = pricing.rate_for(_day(7, D(2026, 10, 9)))
        during = pricing.rate_for(_day(7, D(2026, 10, 15)))
        after = pricing.rate_for(_day(7, D(2026, 10, 25)))
        assert (before.amount, before.label, before.source) == (Decimal(180), "Висока", "post")
        assert (during.amount, during.label, during.source) == (
            Decimal(200),
            "особиста",
            "personal",
        )
        assert (after.amount, after.source) == (Decimal(180), "post")

    def test_an_unknown_code_and_the_deleted_pool_price_at_the_default(self):
        unknown = _pricing().rate_for(_day(7, D(2026, 10, 5), code="legacy_word"))
        empty = _pricing().rate_for(_day(7, D(2026, 10, 5), code=""))
        pooled = _pricing().rate_for(_day(DELETED, D(2026, 10, 5), code="post_a"))
        assert (unknown.amount, unknown.source) == (Decimal(150), "default")
        assert (empty.amount, empty.source) == (Decimal(150), "default")
        # The pool keeps its stamped post: only a person's own rate is personal.
        assert pooled.amount == Decimal(180)


@pytest.fixture
def worked(db):
    async def _worked(foreman, worker, day, *, hours=8, spec_code=None):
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
                is_present=True,
                hours=hours,
                minutes=0,
                spec_code=spec_code or worker.specialization,
            )
        )
        await db.flush()

    return _worked


async def _journal(db) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description)
        .where(AdminActionLog.action_type == "Оплати")
        .order_by(AdminActionLog.id)
    )
    return list(rows.scalars().all())


def _sheet_numbers(body: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(body)) as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    return re.findall(r"<v>([^<]+)</v>", sheet_xml)


class TestTheList:
    async def test_the_seed_is_the_pair_the_default_is_the_ordinary(
        self, client, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        res = await client.get(RATES, headers=auth_cookie(boss))
        assert res.status_code == 200, res.text
        rates = {r["label"]: r for r in res.json()["data"]["rates"]}
        assert rates["Висока"]["amount_now"] == 180
        assert rates["Звичайна"]["amount_now"] == 150
        assert rates["Звичайна"]["is_default"] is True
        assert "solderer" in {p["code"] for p in rates["Висока"]["posts"]}
        assert "trainee" in {p["code"] for p in rates["Звичайна"]["posts"]}

    async def test_add_rename_change_and_the_journal(self, db, client, make_worker, auth_cookie):
        boss = await make_worker("super_admin")
        later = today_kyiv() + timedelta(days=10)
        made = await client.post(
            RATES,
            json={"label": "Бригадна", "amount": "162.50", "valid_from": today_kyiv().isoformat()},
            headers=auth_cookie(boss),
        )
        assert made.status_code == 201, made.text
        rate_id = made.json()["data"]["id"]

        renamed = await client.patch(
            f"{RATES}/{rate_id}", json={"label": "Бригадирська"}, headers=auth_cookie(boss)
        )
        assert renamed.status_code == 200, renamed.text

        raised = await client.post(
            f"{RATES}/{rate_id}/amounts",
            json={"amount": "170", "valid_from": later.isoformat()},
            headers=auth_cookie(boss),
        )
        assert raised.status_code == 200, raised.text
        # A second entry on the same future date replaces the first.
        again = await client.post(
            f"{RATES}/{rate_id}/amounts",
            json={"amount": "175", "valid_from": later.isoformat()},
            headers=auth_cookie(boss),
        )
        assert again.status_code == 200, again.text

        listed = await client.get(RATES, headers=auth_cookie(boss))
        row = next(r for r in listed.json()["data"]["rates"] if r["id"] == rate_id)
        assert row["amount_now"] == 162.5
        assert row["next"] == {"amount": 175, "valid_from": later.isoformat()}

        lines = await _journal(db)
        assert any("Додано ставку «Бригадна»" in line for line in lines)
        assert any("перейменовано на «Бригадирська»" in line for line in lines)
        assert any(f"з {later:%d.%m.%Y}" in line and "175" in line for line in lines)

    async def test_a_twin_name_in_any_case_is_refused(self, client, make_worker, auth_cookie):
        boss = await make_worker("super_admin")
        res = await client.post(
            RATES,
            json={"label": "висока", "amount": "200", "valid_from": today_kyiv().isoformat()},
            headers=auth_cookie(boss),
        )
        assert res.status_code == 409
        assert res.json()["detail"] == "Ставка «Висока» уже є"

    async def test_an_amount_that_already_started_is_history(
        self, db, client, make_worker, auth_cookie, pay_rate
    ):
        boss = await make_worker("super_admin")
        high = await pay_rate(high=True)
        started = (
            await db.execute(select(PayRateAmount.valid_from).where(PayRateAmount.rate_id == high))
        ).scalar_one()
        res = await client.post(
            f"{RATES}/{high}/amounts",
            json={"amount": "200", "valid_from": started.isoformat()},
            headers=auth_cookie(boss),
        )
        assert res.status_code == 409
        assert res.json()["detail"] == (
            f"Сума з {started:%d.%m.%Y} уже діяла - задайте нову з іншої дати"
        )
        gone = await client.delete(
            f"{RATES}/{high}/amounts/{started.isoformat()}", headers=auth_cookie(boss)
        )
        assert gone.status_code == 409

    async def test_a_future_amount_can_be_withdrawn(
        self, client, make_worker, auth_cookie, pay_rate
    ):
        boss = await make_worker("super_admin")
        high = await pay_rate(high=True)
        later = (today_kyiv() + timedelta(days=5)).isoformat()
        await client.post(
            f"{RATES}/{high}/amounts",
            json={"amount": "195", "valid_from": later},
            headers=auth_cookie(boss),
        )
        gone = await client.delete(f"{RATES}/{high}/amounts/{later}", headers=auth_cookie(boss))
        assert gone.status_code == 200, gone.text

    async def test_retiring_is_refused_while_posts_point_at_it_or_it_is_the_default(
        self, client, make_worker, auth_cookie, pay_rate
    ):
        boss = await make_worker("super_admin")
        high = await pay_rate(high=True)
        low = await pay_rate(high=False)

        busy = await client.post(f"{RATES}/{high}/retire", headers=auth_cookie(boss))
        assert busy.status_code == 409
        detail = busy.json()["detail"]
        assert detail.startswith("На цій ставці ") and detail.endswith(
            "- спершу переведіть їх на іншу"
        )

        default = await client.post(f"{RATES}/{low}/retire", headers=auth_cookie(boss))
        assert default.status_code == 409
        assert default.json()["detail"] == "Ця ставка типова - спершу зробіть типовою іншу"

    async def test_retire_restore_and_make_default(self, db, client, make_worker, auth_cookie):
        boss = await make_worker("super_admin")
        made = await client.post(
            RATES,
            json={"label": "Пробна", "amount": "120", "valid_from": today_kyiv().isoformat()},
            headers=auth_cookie(boss),
        )
        rate_id = made.json()["data"]["id"]

        assert (
            await client.post(f"{RATES}/{rate_id}/retire", headers=auth_cookie(boss))
        ).status_code == 200
        refused = await client.post(f"{RATES}/{rate_id}/make-default", headers=auth_cookie(boss))
        assert refused.status_code == 409
        assert (
            await client.post(f"{RATES}/{rate_id}/restore", headers=auth_cookie(boss))
        ).status_code == 200
        assert (
            await client.post(f"{RATES}/{rate_id}/make-default", headers=auth_cookie(boss))
        ).status_code == 200
        lines = await _journal(db)
        assert "Списано ставку «Пробна»" in lines
        assert "Повернуто ставку «Пробна»" in lines
        assert "Типова ставка: «Звичайна» → «Пробна»" in lines
        retired = (await db.execute(select(PayRate).where(PayRate.id == rate_id))).scalar_one()
        assert retired.retired_at is None

    async def test_nothing_of_it_without_export_salary(self, client, make_worker, auth_cookie):
        foreman = await make_worker("sub_admin")
        assert (await client.get(RATES, headers=auth_cookie(foreman))).status_code == 403
        made = await client.post(
            RATES,
            json={"label": "Чужа", "amount": "1", "valid_from": today_kyiv().isoformat()},
            headers=auth_cookie(foreman),
        )
        assert made.status_code == 403
        person = await make_worker("worker")
        assert (
            await client.get(PERSON.format(id=person.id), headers=auth_cookie(foreman))
        ).status_code == 403


class TestThePersonalRate:
    async def test_set_return_to_the_post_and_the_history(
        self, db, client, make_worker, auth_cookie, worked
    ):
        boss = await make_worker("super_admin", full_name="Директор Ставок")
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="solderer", full_name="Петренко Іван")
        start = today_kyiv() - timedelta(days=5)
        end = today_kyiv() - timedelta(days=2)
        await worked(foreman, person, start - timedelta(days=1))
        await worked(foreman, person, start)
        await worked(foreman, person, end)

        own = await client.post(
            PERSON.format(id=person.id),
            json={"amount": "200", "valid_from": start.isoformat(), "note": "за наставництво"},
            headers=auth_cookie(boss),
        )
        assert own.status_code == 200, own.text
        back = await client.post(
            PERSON.format(id=person.id),
            json={"amount": None, "valid_from": end.isoformat()},
            headers=auth_cookie(boss),
        )
        assert back.status_code == 200, back.text
        twice = await client.post(
            PERSON.format(id=person.id),
            json={"amount": None, "valid_from": end.isoformat()},
            headers=auth_cookie(boss),
        )
        assert twice.status_code == 409
        assert twice.json()["detail"] == "На цю дату особиста ставка вже задана"

        card = await client.get(
            f"/api/v1/director/payments/worker/{person.id}",
            params={"month": today_kyiv().isoformat()},
            headers=auth_cookie(boss),
        )
        unpaid = {d["date"]: d for d in card.json()["data"]["unpaid"]}
        assert unpaid[(start - timedelta(days=1)).isoformat()]["rate"]["label"] == "Висока"
        assert unpaid[start.isoformat()]["rate"] == {
            "amount": 200,
            "label": "особиста",
            "source": "personal",
        }
        assert unpaid[end.isoformat()]["rate"]["source"] == "post"

        history = await client.get(PERSON.format(id=person.id), headers=auth_cookie(boss))
        entries = history.json()["data"]["history"]
        assert [e["valid_from"] for e in entries] == [end.isoformat(), start.isoformat()]
        assert entries[0]["amount"] is None
        assert entries[1]["set_by_name"] == "Директор Ставок"

        lines = await _journal(db)
        assert any(
            line.startswith("Особиста ставка Петренко Іван: за посадою → 200")
            and "(за наставництво)" in line
            for line in lines
        )
        own_tab = (
            (
                await db.execute(
                    select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == person.id)
                )
            )
            .scalars()
            .all()
        )
        assert [e.action_type for e in own_tab] == ["payout", "payout"]
        assert "→ за посадою" in own_tab[-1].details

    async def test_returning_to_the_post_with_no_personal_rate_is_refused(
        self, client, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        person = await make_worker("worker")
        res = await client.post(
            PERSON.format(id=person.id),
            json={"amount": None, "valid_from": today_kyiv().isoformat()},
            headers=auth_cookie(boss),
        )
        assert res.status_code == 409
        assert "людина й так за ставкою посади" in res.json()["detail"]

    async def test_a_zero_is_a_422(self, client, make_worker, auth_cookie):
        boss = await make_worker("super_admin")
        person = await make_worker("worker")
        res = await client.post(
            PERSON.format(id=person.id),
            json={"amount": "0", "valid_from": today_kyiv().isoformat()},
            headers=auth_cookie(boss),
        )
        assert res.status_code == 422


class TestTheWorkbook:
    async def test_the_workbook_is_priced_from_the_list_and_ignores_the_request(
        self, db, client, make_worker, auth_cookie, worked, pay_rate
    ):
        boss = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="senior_welder")
        day = today_kyiv() - timedelta(days=1)
        await worked(foreman, person, day, hours=1)
        high = await pay_rate(high=True)
        for row in (
            (await db.execute(select(PayRateAmount).where(PayRateAmount.rate_id == high)))
            .scalars()
            .all()
        ):
            row.amount = Decimal(250)
        await db.commit()

        res = await client.get(
            EXPORT,
            params={
                "start_date": day.isoformat(),
                "end_date": day.isoformat(),
                "rate_high": "999",
                "rate_low": "999",
            },
            headers=auth_cookie(boss),
        )
        assert res.status_code == 200, res.text
        numbers = _sheet_numbers(res.content)
        assert "250" in numbers
        assert "999" not in numbers

    async def test_a_new_post_is_born_on_the_default_rate(self, db, pay_rate):
        spec = Specialization(code="rate_born_probe", label_uk="Проба народження")
        db.add(spec)
        await db.flush()
        await db.refresh(spec)
        assert spec.pay_rate_id == await pay_rate(high=False)


async def _move_seed_back(db, rate_id: int, day: date) -> None:
    """The seeded amount starts a month before `day`, so a new one can start on it."""
    for row in (
        (await db.execute(select(PayRateAmount).where(PayRateAmount.rate_id == rate_id)))
        .scalars()
        .all()
    ):
        row.valid_from = day - timedelta(days=30)
    await db.flush()


class TestPaying:
    async def test_nothing_is_typed_and_every_line_freezes_its_rate(
        self, db, client, make_worker, auth_cookie, worked, pay_rate
    ):
        """A raise between two days and a personal rate on a third: one receipt,
        three prices, each line keeping the one it was paid at."""
        boss = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="solderer", full_name="Три Ставки")
        one, two, three = (today_kyiv() - timedelta(days=n) for n in (4, 3, 2))
        for day in (one, two, three):
            await worked(foreman, person, day)
        high = await pay_rate(high=True)
        await _move_seed_back(db, high, one)
        db.add(PayRateAmount(rate_id=high, amount=Decimal(190), valid_from=two))
        await db.flush()
        await pay_rates.set_personal(db, person.id, Decimal(200), three, None, boss)
        await db.commit()

        res = await client.post(
            f"/api/v1/director/payments/worker/{person.id}",
            json={"work_dates": [d.isoformat() for d in (one, two, three)]},
            headers=auth_cookie(boss),
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total_amount"] == 8 * 180 + 8 * 190 + 8 * 200
        assert "особиста 200" in body["rates"]

        lines = (
            await db.execute(
                select(PaidDay.work_date, PaidDay.rate_amount, PaidDay.rate_label)
                .where(PaidDay.worker_id == person.id)
                .order_by(PaidDay.work_date)
            )
        ).all()
        assert [(r.rate_amount, r.rate_label) for r in lines] == [
            (Decimal("180.00"), "Висока"),
            (Decimal("190.00"), "Висока"),
            (Decimal("200.00"), "особиста"),
        ]
        payout = (
            await db.execute(select(Payout).where(Payout.worker_id == person.id))
        ).scalar_one()
        assert (payout.rate_high, payout.rate_low) == (None, None)
        journal = await _journal(db)
        assert any(
            "ставки: Висока 180" in line and "Висока 190" in line and "особиста 200" in line
            for line in journal
        )

    async def test_the_one_off_amount_prices_every_day_and_names_the_list_total(
        self, db, client, make_worker, auth_cookie, worked
    ):
        boss = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="packer", full_name="Вручну Тест")
        days = [today_kyiv() - timedelta(days=n) for n in (3, 2)]
        for day in days:
            await worked(foreman, person, day)

        zero = await client.post(
            f"/api/v1/director/payments/worker/{person.id}",
            json={"work_dates": [d.isoformat() for d in days], "rate_override": "0"},
            headers=auth_cookie(boss),
        )
        assert zero.status_code == 422

        res = await client.post(
            f"/api/v1/director/payments/worker/{person.id}",
            json={"work_dates": [d.isoformat() for d in days], "rate_override": "200"},
            headers=auth_cookie(boss),
        )
        assert res.status_code == 200, res.text
        assert res.json()["total_amount"] == 3200
        assert res.json()["rates"] == "ставка вручну: 200 ₴/год × 16 год"
        labels = (
            (await db.execute(select(PaidDay.rate_label).where(PaidDay.worker_id == person.id)))
            .scalars()
            .all()
        )
        assert labels == ["вручну", "вручну"]
        journal = await _journal(db)
        assert any(
            "за сумою, введеною вручну: 200 ₴/год (за списком було б 2 400 ₴)" in line
            for line in journal
        )

    async def test_an_old_receipt_keeps_its_pair_and_shows_no_rate(self, db, make_worker, worked):
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="packer")
        day = today_kyiv() - timedelta(days=2)
        await worked(foreman, person, day)
        payout = Payout(
            worker_id=person.id,
            worker_name=person.full_name,
            rate_high=Decimal(200),
            rate_low=Decimal(160),
            total_amount=Decimal(1280),
        )
        db.add(payout)
        await db.flush()
        db.add(
            PaidDay(
                payout_id=payout.id,
                worker_id=person.id,
                work_date=day,
                hours=Decimal(8),
                spec_code="packer",
                amount=Decimal(1280),
            )
        )
        await db.flush()

        # The month of the worked day, not of today: on the 1st and 2nd of a
        # month the day two days back is in the previous month's calendar.
        data = await payments.worker_payments(db, person.id, day)

        settled = next(d for d in data["days"] if d["date"] == day.isoformat())
        assert settled["amount"] == Decimal(1280)
        assert settled["rate"] is None
        assert data["debt"]["days"] == 0


class TestThePostsSelect:
    async def test_the_dictionary_offers_the_live_rates_and_a_post_moves(
        self, db, client, make_worker, auth_cookie, pay_rate
    ):
        boss = await make_worker("super_admin")
        made = await client.post(
            RATES,
            json={"label": "Списувана", "amount": "99", "valid_from": today_kyiv().isoformat()},
            headers=auth_cookie(boss),
        )
        retired_id = made.json()["data"]["id"]
        await client.post(f"{RATES}/{retired_id}/retire", headers=auth_cookie(boss))

        manage = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(boss))
        offered = {r["label"] for r in manage.json()["pay_rates"]}
        assert {"Висока", "Звичайна"} <= offered
        assert "Списувана" not in offered

        packer = next(r for r in manage.json()["data"] if r["value"] == "packer")
        refused = await client.put(
            f"/api/v1/admin/specializations/{packer['id']}",
            json={"pay_rate_id": retired_id},
            headers=auth_cookie(boss),
        )
        assert refused.status_code == 409
        assert refused.json()["detail"] == (
            "Ставку «Списувана» списано - оберіть іншу або спершу поверніть її"
        )
        moved = await client.put(
            f"/api/v1/admin/specializations/{packer['id']}",
            json={"pay_rate_id": await pay_rate(high=True)},
            headers=auth_cookie(boss),
        )
        assert moved.status_code == 200, moved.text

    async def test_a_new_post_takes_the_picked_rate_or_the_default(
        self, db, client, make_worker, auth_cookie, pay_rate
    ):
        boss = await make_worker("super_admin")
        plain = await client.post(
            "/api/v1/admin/specializations",
            json={"name": "Проба Типова"},
            headers=auth_cookie(boss),
        )
        picked = await client.post(
            "/api/v1/admin/specializations",
            json={"name": "Проба Висока", "pay_rate_id": await pay_rate(high=True)},
            headers=auth_cookie(boss),
        )
        assert plain.status_code == 201 and picked.status_code == 201, picked.text
        rows = {
            r.code: r.pay_rate_id
            for r in (await db.execute(select(Specialization))).scalars().all()
        }
        assert rows[plain.json()["data"]["value"]] == await pay_rate(high=False)
        assert rows[picked.json()["data"]["value"]] == await pay_rate(high=True)

    async def test_the_rate_is_not_the_post_changers_business(
        self, client, make_worker, auth_cookie, pay_rate
    ):
        """MANAGE_POSTS moves a post's rate; a foreman has neither that nor the list."""
        foreman = await make_worker("sub_admin")
        res = await client.put(
            "/api/v1/admin/specializations/1",
            json={"pay_rate_id": await pay_rate(high=True)},
            headers=auth_cookie(foreman),
        )
        assert res.status_code == 403


# ------------------------------------------------------------------------------
# the review of 17.10.2026: the grid's pricing, a future personal entry, the
# override field, the voided receipt paid again, the cabinet, the stamp
# ------------------------------------------------------------------------------

CARD = "/api/v1/director/payments/worker/{id}"
GRID = "/api/v1/director/payments"
MY_PAY = "/api/v1/auth/profile/pay"
PAY = "/api/v1/director/payments/worker/{id}"


def _last_month_day(today: date) -> date:
    """A day of the month before today's — the grid's period in the tests below."""
    return today.replace(day=1) - timedelta(days=3)


class TestTheGridPricesLikeTheCard:
    async def test_a_dated_rate_and_a_personal_rate_after_the_period(
        self, db, client, make_worker, auth_cookie, worked, pay_rate
    ):
        """Last month's grid owes this month's unpaid days at this month's rules —
        the debt column is the person's whole debt, the sum «Оплати» names."""
        boss = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        raised = await make_worker("worker", specialization="solderer", full_name="Дата Ставки")
        own = await make_worker("worker", specialization="packer", full_name="Своя Пізніше")
        today = today_kyiv()
        before, this_month = _last_month_day(today), today.replace(day=1)
        for person in (raised, own):
            await worked(foreman, person, before)
            await worked(foreman, person, today)
        high = await pay_rate(high=True)
        await _move_seed_back(db, high, before)
        db.add(PayRateAmount(rate_id=high, amount=Decimal(190), valid_from=this_month))
        await pay_rates.set_personal(db, own.id, Decimal(200), this_month, None, boss)
        await db.commit()

        grid = await client.get(
            GRID, params={"month": before.isoformat()}, headers=auth_cookie(boss)
        )
        assert grid.status_code == 200, grid.text
        rows = {row["worker_id"]: row for row in grid.json()["data"]["people"]}
        for person, expected, in_period in (
            (raised, 8 * 180 + 8 * 190, 8 * 180),
            (own, 8 * 150 + 8 * 200, 8 * 150),
        ):
            card = await client.get(
                CARD.format(id=person.id),
                params={"month": today.isoformat()},
                headers=auth_cookie(boss),
            )
            assert card.json()["data"]["debt"]["amount"] == expected
            assert rows[person.id]["debt_amount"] == expected
            # The period's own cell is the day's price under the period's rule.
            assert rows[person.id]["cells"][before.isoformat()]["amount"] == in_period


class TestAFuturePersonalEntry:
    async def test_replaced_on_its_date_while_it_has_not_started(
        self, db, client, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        person = await make_worker("worker", full_name="Майбутня Ставка")
        later = today_kyiv() + timedelta(days=10)

        first = await client.post(
            PERSON.format(id=person.id),
            json={"amount": "2000", "valid_from": later.isoformat()},
            headers=auth_cookie(boss),
        )
        assert first.status_code == 200, first.text
        fixed = await client.post(
            PERSON.format(id=person.id),
            json={"amount": "200", "valid_from": later.isoformat(), "note": "описка"},
            headers=auth_cookie(boss),
        )
        assert fixed.status_code == 200, fixed.text

        history = (await client.get(PERSON.format(id=person.id), headers=auth_cookie(boss))).json()
        assert [(e["valid_from"], e["amount"]) for e in history["data"]["history"]] == [
            (later.isoformat(), 200)
        ]
        assert history["data"]["history"][0]["note"] == "описка"
        assert history["data"]["next"] == {"amount": 200, "valid_from": later.isoformat()}
        assert any(
            f"Майбутня Ставка: за посадою → {per_hour(Decimal(200))}" in line
            and f"замінено запис {per_hour(Decimal(2000))}, що ще не діяв" in line
            for line in await _journal(db)
        )

    async def test_a_started_date_keeps_its_409(self, client, make_worker, auth_cookie):
        boss = await make_worker("super_admin")
        person = await make_worker("worker")
        today = today_kyiv().isoformat()
        made = await client.post(
            PERSON.format(id=person.id),
            json={"amount": "200", "valid_from": today},
            headers=auth_cookie(boss),
        )
        assert made.status_code == 200, made.text
        again = await client.post(
            PERSON.format(id=person.id),
            json={"amount": "210", "valid_from": today},
            headers=auth_cookie(boss),
        )
        assert again.status_code == 409
        assert again.json()["detail"] == "На цю дату особиста ставка вже задана"

    async def test_withdrawn_while_it_has_not_started_and_journaled_twice(
        self, db, client, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        person = await make_worker("worker", full_name="Скасований Запис")
        now, later = today_kyiv(), today_kyiv() + timedelta(days=15)
        for amount, day in (("200", now), ("250", later)):
            res = await client.post(
                PERSON.format(id=person.id),
                json={"amount": amount, "valid_from": day.isoformat()},
                headers=auth_cookie(boss),
            )
            assert res.status_code == 200, res.text

        gone = await client.delete(
            f"{PERSON.format(id=person.id)}/{later.isoformat()}", headers=auth_cookie(boss)
        )
        assert gone.status_code == 200, gone.text
        history = (await client.get(PERSON.format(id=person.id), headers=auth_cookie(boss))).json()
        assert [e["valid_from"] for e in history["data"]["history"]] == [now.isoformat()]
        assert history["data"]["next"] is None

        line = (
            f"Особиста ставка Скасований Запис: запис {per_hour(Decimal(250))} з {later:%d.%m.%Y} "
            "скасовано - не почав діяти"
        )
        assert line in await _journal(db)
        own_tab = (
            (
                await db.execute(
                    select(WorkerJournalEntry)
                    .where(WorkerJournalEntry.worker_id == person.id)
                    .order_by(WorkerJournalEntry.id)
                )
            )
            .scalars()
            .all()
        )
        assert (own_tab[-1].action_type, own_tab[-1].details) == ("payout", line)

        started = await client.delete(
            f"{PERSON.format(id=person.id)}/{now.isoformat()}", headers=auth_cookie(boss)
        )
        assert started.status_code == 409
        assert started.json()["detail"] == (
            f"Запис з {now:%d.%m.%Y} уже діє - задайте нову ставку з іншої дати"
        )
        missing = await client.delete(
            f"{PERSON.format(id=person.id)}/{later.isoformat()}", headers=auth_cookie(boss)
        )
        assert missing.status_code == 404

    async def test_withdrawing_needs_export_salary(self, db, client, make_worker, auth_cookie):
        boss = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker")
        later = today_kyiv() + timedelta(days=5)
        await pay_rates.set_personal(db, person.id, Decimal(200), later, None, boss)
        await db.commit()
        res = await client.delete(
            f"{PERSON.format(id=person.id)}/{later.isoformat()}", headers=auth_cookie(foreman)
        )
        assert res.status_code == 403
        left = (
            await db.execute(select(WorkerPayRate).where(WorkerPayRate.worker_id == person.id))
        ).scalar_one()
        assert left.valid_from == later


class TestTheOverrideField:
    async def test_a_bad_amount_is_a_422_naming_the_field(
        self, client, make_worker, auth_cookie, worked
    ):
        boss = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="packer")
        day = today_kyiv() - timedelta(days=1)
        await worked(foreman, person, day)

        for typed in ("200.555", "0", "-5"):
            res = await client.post(
                PAY.format(id=person.id),
                json={"work_dates": [day.isoformat()], "rate_override": typed},
                headers=auth_cookie(boss),
            )
            assert res.status_code == 422, typed
            assert "Інша сума для цих днів" in res.text
            assert "не більше двох знаків після коми" in res.text


class TestAVoidedReceiptPaidAgain:
    async def test_the_new_lines_are_priced_by_todays_rule(
        self, db, client, make_worker, auth_cookie, worked, pay_rate
    ):
        boss = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="solderer", full_name="Двічі Оплачений")
        day = today_kyiv() - timedelta(days=2)
        await worked(foreman, person, day)
        await _move_seed_back(db, await pay_rate(high=True), day)
        await db.commit()

        dates = {"work_dates": [day.isoformat()]}
        paid = await client.post(PAY.format(id=person.id), json=dates, headers=auth_cookie(boss))
        assert paid.status_code == 200, paid.text
        # The rule changes after the receipt: a personal amount from that day.
        await pay_rates.set_personal(db, person.id, Decimal(200), day, None, boss)
        await db.commit()
        voided = await client.delete(
            f"/api/v1/director/payments/payout/{paid.json()['payout_id']}",
            headers=auth_cookie(boss),
        )
        assert voided.status_code == 200, voided.text

        again = await client.post(PAY.format(id=person.id), json=dates, headers=auth_cookie(boss))
        assert again.status_code == 200, again.text
        assert again.json()["total_amount"] == 8 * 200

        lines = (
            await db.execute(
                select(PaidDay.rate_amount, PaidDay.rate_label, PaidDay.voided_at.isnot(None))
                .where(PaidDay.worker_id == person.id)
                .order_by(PaidDay.id)
            )
        ).all()
        assert [tuple(row) for row in lines] == [
            (Decimal("180.00"), "Висока", True),
            (Decimal("200.00"), "особиста", False),
        ]


def _numbers(node) -> set[float]:
    """Every number in a decoded JSON answer, at any depth."""
    if isinstance(node, bool):
        return set()
    if isinstance(node, (int, float)):
        return {node}
    if isinstance(node, dict):
        node = list(node.values())
    if isinstance(node, list):
        found: set[float] = set()
        for item in node:
            found |= _numbers(item)
        return found
    return set()


class TestTheCabinet:
    async def test_the_worker_sees_his_own_rate_and_nothing_of_another(
        self, db, client, make_worker, auth_cookie, worked
    ):
        boss = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        me = await make_worker("worker", specialization="packer", full_name="Мій Кабінет")
        other = await make_worker("worker", specialization="packer", full_name="Чужий Сусід")
        day = today_kyiv() - timedelta(days=1)
        for person in (me, other):
            await worked(foreman, person, day)
        await pay_rates.set_personal(db, me.id, Decimal(210), day, None, boss)
        await pay_rates.set_personal(db, other.id, Decimal(777), day, None, boss)
        await db.commit()

        res = await client.get(
            # The worked day's month: yesterday is last month on the 1st.
            MY_PAY,
            params={"month": day.isoformat()},
            headers=auth_cookie(me),
        )
        assert res.status_code == 200, res.text
        data = res.json()["data"]
        mine = {"amount": 210, "label": "особиста", "source": "personal"}
        assert data["worker"]["id"] == me.id
        assert data["rate_now"] == mine
        assert [d["rate"] for d in data["unpaid"]] == [mine]
        assert [d["rate"] for d in data["days"]] == [mine]
        assert "Чужий Сусід" not in res.text
        # The other person's rate must not appear as a value anywhere in the
        # answer. A substring test on the raw text failed once on a timestamp
        # whose microseconds ended in "777" (run 415, 08.11.2026).
        assert 777 not in _numbers(data)


class TestTheStamp:
    async def test_two_runs_give_the_same_sentence_in_id_order(
        self, db, client, make_worker, auth_cookie, pay_rate
    ):
        """A rename rewrites the row, and Postgres may then return it last unless
        the query says otherwise; the stamp must not follow the heap."""
        from services.director_salary import _pricing_note

        boss = await make_worker("super_admin")
        high = await pay_rate(high=True)
        renamed = await client.patch(
            f"{RATES}/{high}", json={"label": "Висока нова"}, headers=auth_cookie(boss)
        )
        assert renamed.status_code == 200, renamed.text
        day = today_kyiv()

        first = await pay_rates.load_pricing(db, None, day)
        second = await pay_rates.load_pricing(db, None, day)
        assert list(first.labels) == sorted(first.labels)
        assert await _pricing_note(db, first, day, day, 0) == await _pricing_note(
            db, second, day, day, 0
        )

    async def test_the_note_names_each_change_once_and_the_default_by_its_name(self, db, pay_rate):
        """«Висока 180 ₴/год, з 16.10 — 180 ₴/год, з 17.10 — 200 ₴/год» repeated
        the starting amount; «типова» sat among the posts as if it were one."""
        from services.director_salary import _pricing_note

        start = today_kyiv() - timedelta(days=10)
        first, raised = start + timedelta(days=5), start + timedelta(days=6)
        for rate_id, rows in (
            (await pay_rate(high=True), ((first, 180), (raised, 200))),
            (await pay_rate(high=False), ((first, 150),)),
        ):
            for row in (
                (await db.execute(select(PayRateAmount).where(PayRateAmount.rate_id == rate_id)))
                .scalars()
                .all()
            ):
                await db.delete(row)
            await db.flush()
            for valid_from, amount in rows:
                db.add(
                    PayRateAmount(rate_id=rate_id, amount=Decimal(amount), valid_from=valid_from)
                )
        await db.flush()

        pricing = await pay_rates.load_pricing(db, None, start + timedelta(days=9))
        note = await _pricing_note(db, pricing, start, start + timedelta(days=9), 0)
        assert (
            f"Висока {per_hour(Decimal(180))}, з {raised:%d.%m.%Y} — {per_hour(Decimal(200))} ("
            in note
        )
        assert f"з {first:%d.%m.%Y}" not in note
        assert f"Звичайна (типова) {per_hour(Decimal(150))}" in note
        assert ", типова" not in note
