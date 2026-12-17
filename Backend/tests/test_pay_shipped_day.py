"""The pay calendar's hours on a day already on Drive («Р-27y», plan P-228 D3, D4).

The window opens a shipped day with the «Х-9» block already standing, so the
reason is asked in the same window and one press writes. Pinned here: the pay
read says which days are on Drive (`exported` on every day, unpaid day and
absence) and, for the office only, what the confirmation says first; the
correction of a shipped day passes only with its reason; and a paid day keeps
its receipt when its hours are changed afterwards. The gate itself is
`exported_day.pass_exported_day`, unchanged: `test_exported_day_frozen.py`.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance, DayExport, Shift, Specialization
from services import payments

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

CARD = "/api/v1/director/payments/worker/{id}"
MY_PAY = "/api/v1/auth/profile/pay"
OVERRIDE = "/api/v1/director/attendance/override-day"


@pytest.fixture(autouse=True)
async def payouts_recorded_from_long_ago(db):
    """«БХ-5»: every unsettled day here is a debt, as in `test_payments.py`."""
    (await payments.payroll_settings(db)).payouts_from = date(2000, 1, 1)
    await db.flush()


@pytest.fixture
def started(monkeypatch):
    """The background re-export, recorded instead of run (its own session
    cannot see this test's transaction)."""
    from services import exported_day

    calls: list[tuple] = []
    monkeypatch.setattr(
        exported_day,
        "start_correction_export",
        lambda work_date, actor_name, revision: calls.append((work_date, actor_name, revision)),
    )
    return calls


def day_of_month(n: int) -> date:
    if today_kyiv().day <= n:
        pytest.skip(f"the month is {today_kyiv().day} days old; day {n} is not past yet")
    return today_kyiv().replace(day=n)


async def a_person(db, make_worker, pay_rate, code: str):
    db.add(
        Specialization(
            code=code,
            label_uk=f"Посада {code}",
            display_order=640,
            pay_rate_id=await pay_rate(high=False),
        )
    )
    await db.flush()
    return await make_worker("worker", specialization=code)


async def worked(db, foreman, person, day: date, *, status: str = "closed") -> Shift:
    shift = Shift(foreman_id=foreman.id, date=day, status=status, submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=person.id,
            is_present=True,
            hours=8,
            minutes=0,
            spec_code=person.specialization,
        )
    )
    await db.flush()
    return shift


async def ship(db, shift: Shift, *, by: str | None = "Головна Бухгалтерка") -> None:
    shift.status = "exported"
    db.add(
        DayExport(
            work_date=shift.date,
            revision=1,
            file_name="Табель.xlsx",
            drive_link="https://drive.example/1",
            triggered_by_name=by,
        )
    )
    await db.flush()


async def test_the_pay_read_says_which_days_are_on_drive(
    db, client, make_worker, pay_rate, auth_cookie
):
    shipped_day, open_day = day_of_month(2), day_of_month(3)
    foreman = await make_worker("sub_admin")
    boss = await make_worker("super_admin")
    person = await a_person(db, make_worker, pay_rate, "pay_y1")
    await ship(db, await worked(db, foreman, person, shipped_day))
    await worked(db, foreman, person, open_day)

    read = await client.get(
        CARD.format(id=person.id),
        params={"month": today_kyiv().isoformat()},
        headers=auth_cookie(boss),
    )

    assert read.status_code == 200, read.text
    data = read.json()["data"]
    flags = {d["date"]: d["exported"] for d in data["days"]}
    assert flags[shipped_day.isoformat()] is True
    assert flags[open_day.isoformat()] is False
    assert {d["date"]: d["exported"] for d in data["unpaid"]} == {
        shipped_day.isoformat(): True,
        open_day.isoformat(): False,
    }
    facts = data["shipped_days"][shipped_day.isoformat()]
    assert (facts["revision"], facts["next_revision"]) == (1, 2)
    assert facts["triggered_by_name"] == "Головна Бухгалтерка"
    assert facts["file_name"] == "Табель.xlsx"
    assert facts["exported_at"] is not None
    assert open_day.isoformat() not in data["shipped_days"]
    assert data["may_correct_exported"] is True


async def test_the_own_phone_is_told_the_flag_and_not_the_export(
    db, client, make_worker, pay_rate, auth_cookie
):
    shipped_day = day_of_month(2)
    foreman = await make_worker("sub_admin")
    person = await a_person(db, make_worker, pay_rate, "pay_y2")
    await ship(db, await worked(db, foreman, person, shipped_day))

    read = await client.get(
        MY_PAY, params={"month": today_kyiv().isoformat()}, headers=auth_cookie(person)
    )

    assert read.status_code == 200, read.text
    data = read.json()["data"]
    assert next(d for d in data["days"] if d["date"] == shipped_day.isoformat())["exported"]
    assert "shipped_days" not in data
    assert "may_correct_exported" not in data


async def test_a_holder_of_the_payroll_without_the_correction_right_is_told_so(
    db, client, make_worker, pay_rate, auth_cookie
):
    """The window draws the sentence instead of the reason field."""
    shipped_day = day_of_month(2)
    foreman = await make_worker("sub_admin")
    hr = await make_worker("super_admin", revoked_permissions=["correct_exported_day"])
    person = await a_person(db, make_worker, pay_rate, "pay_y3")
    await ship(db, await worked(db, foreman, person, shipped_day))

    read = await client.get(
        CARD.format(id=person.id),
        params={"month": today_kyiv().isoformat()},
        headers=auth_cookie(hr),
    )

    assert read.status_code == 200, read.text
    assert read.json()["data"]["may_correct_exported"] is False


async def test_a_shipped_day_changes_only_with_its_reason_in_one_press(
    db, client, make_worker, pay_rate, auth_cookie, started
):
    shipped_day = day_of_month(2)
    foreman = await make_worker("sub_admin")
    boss = await make_worker("super_admin")
    person = await a_person(db, make_worker, pay_rate, "pay_y4")
    shift = await worked(db, foreman, person, shipped_day)
    await ship(db, shift)
    body = {
        "worker_id": person.id,
        "target_date": shipped_day.isoformat(),
        "is_present": True,
        "hours": 6,
        "minutes": 0,
    }

    bare = await client.put(OVERRIDE, json=body, headers=auth_cookie(boss))
    assert bare.status_code == 409, bare.text
    assert bare.json()["code"] == "day_exported"
    short = await client.put(
        OVERRIDE,
        json={**body, "confirm_correction": True, "reason": "ой"},
        headers=auth_cookie(boss),
    )
    assert short.status_code == 422, short.text
    assert started == []

    done = await client.put(
        OVERRIDE,
        json={**body, "confirm_correction": True, "reason": "Пішов о 14:00, бригадир забув"},
        headers=auth_cookie(boss),
    )

    assert done.status_code == 200, done.text
    mark = (
        await db.execute(select(Attendance).where(Attendance.worker_id == person.id))
    ).scalar_one()
    await db.refresh(mark)
    assert (mark.hours, mark.minutes) == (6, 0)
    assert started == [(shipped_day, boss.full_name, 2)]


async def test_a_paid_shipped_day_keeps_its_receipt(
    db, client, make_worker, pay_rate, auth_cookie, started
):
    """D4: the receipt does not move; the timesheet says the new hours beside it."""
    paid_day = day_of_month(2)
    foreman = await make_worker("sub_admin")
    boss = await make_worker("super_admin")
    person = await a_person(db, make_worker, pay_rate, "pay_y5")
    shift = await worked(db, foreman, person, paid_day)
    await payments.pay_days(db, person.id, [paid_day], boss)
    await ship(db, shift)

    done = await client.put(
        OVERRIDE,
        json={
            "worker_id": person.id,
            "target_date": paid_day.isoformat(),
            "is_present": True,
            "hours": 7,
            "minutes": 0,
            "confirm_correction": True,
            "reason": "Пішов на годину раніше",
        },
        headers=auth_cookie(boss),
    )
    assert done.status_code == 200, done.text

    data = await payments.worker_payments(db, person.id, today_kyiv(), shipped_facts=True)
    settled = next(d for d in data["days"] if d["date"] == paid_day.isoformat())
    assert settled["paid"] is True
    assert settled["hours"] == Decimal("7.00")
    assert settled["receipt"]["hours"] == Decimal("8.00")
    assert settled["receipt"]["amount"] == Decimal("1200.00")
    # The press reopened the day for its correction: it is no longer on Drive.
    assert settled["exported"] is False
