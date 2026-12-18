"""«БХ-5»: the plant's debt is counted from a date somebody names.

The plant pays cash outside the system — four receipts for two people in the
whole database — so «a worked day with no receipt is debt» printed millions on
«Оплати» and told nearly every worker «Борг заводу перед вами». Every worked day
now carries one of three states (`services/payments.pay_state`):

- `paid` — a live receipt line, whatever its date;
- `owed` — no receipt, worked on or after «Виплати ведуться з»;
- `untracked` — no receipt, and the date is empty or later than the day.

The debt counts `owed` days only; with no date nothing is a debt anywhere.
Everything here goes through the routes the screens call.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select

from core.security import VIEW_AS_WRITE_REFUSAL
from core.timeutils import now_kyiv, today_kyiv
from database.models import AdminActionLog, Attendance, PaidDay, Shift, Specialization
from services import payments

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

GRID = "/api/v1/director/payments"
CARD = "/api/v1/director/payments/worker/{id}"
SETTINGS = "/api/v1/director/payments/settings"
VOID = "/api/v1/director/payments/payout/{id}"
MY_PAY = "/api/v1/auth/profile/pay"


@pytest_asyncio.fixture
async def fresh_redis_connections():
    """The session and the view-as mode live in Redis; a pooled connection must
    not outlive this test's event loop (`test_view_as.py`)."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


def days_ago(n: int) -> date:
    return today_kyiv() - timedelta(days=n)


async def set_date(db, day: date | None) -> None:
    (await payments.payroll_settings(db)).payouts_from = day
    await db.flush()


@pytest.fixture
def floor(db, make_worker, pay_rate):
    """A person on «Звичайна» (150 ₴/h × 8 h = 1 200 ₴ a day), a foreman, the boss,
    and `worked(n)` marking the person present `n` days ago in a closed shift."""

    async def _floor(code: str):
        db.add(
            Specialization(
                code=code,
                label_uk=f"Посада {code}",
                display_order=650,
                pay_rate_id=await pay_rate(high=False),
            )
        )
        await db.flush()
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin", full_name="Бухгалтерія Тестова")
        person = await make_worker("worker", specialization=code)

        async def worked(*ns: int) -> None:
            for n in ns:
                shift = Shift(
                    foreman_id=foreman.id,
                    date=days_ago(n),
                    status="closed",
                    submitted_at=now_kyiv(),
                )
                db.add(shift)
                await db.flush()
                db.add(
                    Attendance(
                        shift_id=shift.id,
                        worker_id=person.id,
                        is_present=True,
                        hours=8,
                        minutes=0,
                        spec_code=code,
                    )
                )
            await db.flush()

        return person, boss, worked

    return _floor


async def card(client, auth_cookie, boss, person, month: date | None = None) -> dict:
    """The person page; `month` is the calendar's (the debt never depends on it)."""
    res = await client.get(
        CARD.format(id=person.id),
        params={"month": (month or today_kyiv()).isoformat()},
        headers=auth_cookie(boss),
    )
    assert res.status_code == 200, res.text
    return res.json()["data"]


async def grid_row(client, auth_cookie, boss, person) -> tuple[dict, dict]:
    res = await client.get(
        GRID,
        params={"start": days_ago(20).isoformat(), "end": today_kyiv().isoformat()},
        headers=auth_cookie(boss),
    )
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    [row] = [r for r in data["people"] if r["worker_id"] == person.id]
    return data, row


async def own_pay(client, auth_cookie, person, month: date | None = None) -> dict:
    res = await client.get(
        MY_PAY, params={"month": (month or today_kyiv()).isoformat()}, headers=auth_cookie(person)
    )
    assert res.status_code == 200, res.text
    return res.json()["data"]


class TestNoDateNoDebt:
    async def test_nothing_is_a_debt_and_every_unpaid_day_is_untracked(
        self, client, db, floor, auth_cookie
    ):
        person, boss, worked = await floor("bh5_a")
        await worked(3, 2)
        await set_date(db, None)

        data = await card(client, auth_cookie, boss, person)
        assert data["payouts_from"] is None
        assert data["debt"]["days"] == 0
        assert Decimal(str(data["debt"]["amount"])) == 0
        assert data["debt"]["oldest"] is None
        assert data["debt"]["by_rate"] == []
        # The office keeps the list a payout is made from, every day marked.
        assert [d["pay_state"] for d in data["unpaid"]] == ["untracked", "untracked"]
        shown = await card(client, auth_cookie, boss, person, month=days_ago(3))
        assert {d["date"]: d["pay_state"] for d in shown["days"]}[days_ago(3).isoformat()] == (
            "untracked"
        )

        grid, row = await grid_row(client, auth_cookie, boss, person)
        assert grid["payouts_from"] is None
        assert (row["debt_days"], Decimal(str(row["debt_amount"]))) == (0, 0)
        assert {c["pay_state"] for c in row["cells"].values()} == {"untracked"}
        assert all(c["paid"] is False for c in row["cells"].values())

    async def test_the_worker_is_told_of_no_debt(self, client, db, floor, auth_cookie):
        person, _boss, worked = await floor("bh5_b")
        await worked(2)
        await set_date(db, None)

        mine = await own_pay(client, auth_cookie, person, month=days_ago(2))

        assert mine["unpaid"] == []
        assert mine["debt"]["days"] == 0
        assert mine["payouts_from"] is None
        # The day itself is still drawn; only the claim is gone.
        assert [d["pay_state"] for d in mine["days"] if d["date"] == days_ago(2).isoformat()] == [
            "untracked"
        ]

    async def test_a_receipt_is_a_fact_without_a_date(self, client, db, floor, auth_cookie):
        person, boss, worked = await floor("bh5_c")
        await worked(3, 2)
        await set_date(db, None)
        await payments.pay_days(db, person.id, [days_ago(3)], boss)

        data = await card(client, auth_cookie, boss, person)

        _grid, row = await grid_row(client, auth_cookie, boss, person)
        states = {day: cell["pay_state"] for day, cell in row["cells"].items()}
        assert states[days_ago(3).isoformat()] == "paid"
        assert states[days_ago(2).isoformat()] == "untracked"
        assert data["debt"]["days"] == 0


class TestADateNamed:
    async def test_the_day_before_is_untracked_the_day_on_it_owed(
        self, client, db, floor, auth_cookie
    ):
        person, boss, worked = await floor("bh5_d")
        await worked(5, 4, 3)
        await set_date(db, days_ago(4))

        data = await card(client, auth_cookie, boss, person)
        assert data["payouts_from"] == days_ago(4).isoformat()
        assert {d["date"]: d["pay_state"] for d in data["unpaid"]} == {
            days_ago(5).isoformat(): "untracked",
            days_ago(4).isoformat(): "owed",
            days_ago(3).isoformat(): "owed",
        }
        assert data["debt"]["days"] == 2
        assert Decimal(str(data["debt"]["amount"])) == Decimal("2400.00")
        assert data["debt"]["oldest"] == days_ago(4).isoformat()
        [group] = data["debt"]["by_rate"]
        assert group["days"] == 2

        grid, row = await grid_row(client, auth_cookie, boss, person)
        assert grid["payouts_from"] == days_ago(4).isoformat()
        assert row["debt_days"] == 2
        assert Decimal(str(row["debt_amount"])) == Decimal("2400.00")
        assert row["cells"][days_ago(5).isoformat()]["pay_state"] == "untracked"
        assert row["cells"][days_ago(4).isoformat()]["pay_state"] == "owed"

        mine = await own_pay(client, auth_cookie, person)
        assert [d["date"] for d in mine["unpaid"]] == [
            days_ago(4).isoformat(),
            days_ago(3).isoformat(),
        ]
        assert mine["debt"]["days"] == 2

    async def test_a_receipt_before_the_date_changes_nothing_in_the_debt(
        self, client, db, floor, auth_cookie
    ):
        person, boss, worked = await floor("bh5_e")
        await worked(5, 3)
        await set_date(db, days_ago(4))
        before = await card(client, auth_cookie, boss, person)

        await payments.pay_days(db, person.id, [days_ago(5)], boss)

        after = await card(client, auth_cookie, boss, person)
        assert before["debt"] == after["debt"]
        _grid, row = await grid_row(client, auth_cookie, boss, person)
        assert row["cells"][days_ago(5).isoformat()]["pay_state"] == "paid"
        assert [d["date"] for d in after["unpaid"]] == [days_ago(3).isoformat()]

    async def test_a_future_date_owes_nothing_yet(self, client, db, floor, auth_cookie):
        person, boss, worked = await floor("bh5_f")
        await worked(2)
        await set_date(db, today_kyiv() + timedelta(days=10))

        data = await card(client, auth_cookie, boss, person)

        assert data["debt"]["days"] == 0
        assert [d["pay_state"] for d in data["unpaid"]] == ["untracked"]


class TestVoiding:
    async def _journal(self, db) -> str:
        return (
            (
                await db.execute(
                    select(AdminActionLog.description)
                    .where(AdminActionLog.description.like("Скасував виплату%"))
                    .order_by(AdminActionLog.id.desc())
                )
            )
            .scalars()
            .first()
        )

    async def test_a_day_on_the_date_returns_to_the_debt(self, client, db, floor, auth_cookie):
        person, boss, worked = await floor("bh5_g")
        await worked(3)
        await set_date(db, days_ago(10))
        paid = await payments.pay_days(db, person.id, [days_ago(3)], boss)

        res = await client.delete(VOID.format(id=paid["payout_id"]), headers=auth_cookie(boss))

        assert res.status_code == 200, res.text
        data = await card(client, auth_cookie, boss, person)
        assert [d["pay_state"] for d in data["unpaid"]] == ["owed"]
        assert data["debt"]["days"] == 1
        assert (await self._journal(db)).endswith("- дні повернуто в борг")

    async def test_a_day_before_the_date_returns_untracked(self, client, db, floor, auth_cookie):
        person, boss, worked = await floor("bh5_h")
        await worked(5)
        await set_date(db, days_ago(4))
        paid = await payments.pay_days(db, person.id, [days_ago(5)], boss)

        res = await client.delete(VOID.format(id=paid["payout_id"]), headers=auth_cookie(boss))

        assert res.status_code == 200, res.text
        data = await card(client, auth_cookie, boss, person)
        assert [d["pay_state"] for d in data["unpaid"]] == ["untracked"]
        assert data["debt"]["days"] == 0
        assert (await self._journal(db)).endswith("- запис про виплату знято, дні до обліку виплат")
        assert (await db.execute(select(PaidDay))).scalars().first().voided_at is not None

    async def test_one_owed_day_of_several_is_enough_for_the_debt_line(self, db, floor):
        person, boss, worked = await floor("bh5_i")
        await worked(5, 3)
        await set_date(db, days_ago(4))
        paid = await payments.pay_days(db, person.id, [days_ago(5), days_ago(3)], boss)

        await payments.void_payout(db, paid["payout_id"], boss)

        assert (await self._journal(db)).endswith("- дні повернуто в борг")


class TestTheSetting:
    async def _lines(self, db) -> list[str]:
        return list(
            (
                await db.execute(
                    select(AdminActionLog.description)
                    .where(AdminActionLog.description.like("«Виплати ведуться з»%"))
                    .order_by(AdminActionLog.id)
                )
            )
            .scalars()
            .all()
        )

    async def test_set_journal_clear_and_a_future_date_kept(
        self, client, db, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        await set_date(db, None)
        later = today_kyiv() + timedelta(days=30)

        put = await client.put(
            SETTINGS, json={"payouts_from": "2026-12-01"}, headers=auth_cookie(boss)
        )
        assert put.status_code == 200, put.text
        assert put.json()["data"] == {"payouts_from": "2026-12-01"}

        future = await client.put(
            SETTINGS, json={"payouts_from": later.isoformat()}, headers=auth_cookie(boss)
        )
        assert future.json()["data"] == {"payouts_from": later.isoformat()}
        assert (await payments.payroll_settings(db)).payouts_from == later

        cleared = await client.put(SETTINGS, json={"payouts_from": None}, headers=auth_cookie(boss))
        assert cleared.json()["data"] == {"payouts_from": None}
        # The same value again writes nothing.
        again = await client.put(SETTINGS, json={"payouts_from": None}, headers=auth_cookie(boss))
        assert again.status_code == 200

        assert await self._lines(db) == [
            "«Виплати ведуться з» не вказано → 01.12.2026",
            f"«Виплати ведуться з» 01.12.2026 → {later:%d.%m.%Y}",
            f"«Виплати ведуться з» {later:%d.%m.%Y} → не вказано",
        ]

    async def test_the_right_is_manage_pay_rates(self, client, db, make_worker, auth_cookie):
        """«БХ-2a»: the date is a rule of «Оплати», not a payment -- the
        accountant, who pays, is refused it by the right the detail names."""
        foreman = await make_worker("sub_admin")
        accountant = await make_worker("accountant", specialization="accountant")
        await set_date(db, None)
        foreman_headers = auth_cookie(foreman)
        accountant_headers = auth_cookie(accountant)

        res = await client.put(
            SETTINGS, json={"payouts_from": "2026-12-01"}, headers=foreman_headers
        )
        assert res.status_code == 403
        res = await client.put(
            SETTINGS, json={"payouts_from": "2026-12-01"}, headers=accountant_headers
        )

        assert res.status_code == 403
        assert res.json()["detail"] == "Відмова в доступі. Потрібне право: manage_pay_rates"
        assert (await payments.payroll_settings(db)).payouts_from is None

    async def test_refused_under_view_as(
        self, client, db, make_worker, device_cookie, fresh_redis_connections
    ):
        actor = await make_worker("programmer", full_name="Петренко Петро")
        accountant = await make_worker("hr", full_name="Облік Чужий")
        await set_date(db, None)
        headers = await device_cookie(actor)
        entered = await client.post(f"/api/v1/admin/view-as/{accountant.id}", headers=headers)
        assert entered.status_code == 200, entered.text
        worn = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies.get('view_as')}"}

        res = await client.put(SETTINGS, json={"payouts_from": "2026-12-01"}, headers=worn)

        assert res.status_code == 403
        assert res.json()["detail"] == VIEW_AS_WRITE_REFUSAL
        assert (await payments.payroll_settings(db)).payouts_from is None

    async def test_it_is_not_a_premium_setting(self, client, db, make_worker, auth_cookie):
        """A cached premium form that knows nothing of the field cannot clear it."""
        boss = await make_worker("super_admin")
        await set_date(db, date(2026, 12, 1))

        res = await client.put(
            "/api/v1/director/premiums/settings",
            json={"coefficient": "1.30", "threshold": 105, "premium_from": None},
            headers=auth_cookie(boss),
        )

        assert res.status_code == 200, res.text
        assert (await payments.payroll_settings(db)).payouts_from == date(2026, 12, 1)
