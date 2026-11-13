"""The premium for exceeding the norm («ПР-1», P-85): the formula, the period, the receipt.

Every figure here is small enough to check by hand. A person on a personal
rate of 150 UAH an hour marked for 10 hours is paid 1 500 ₴ that day; a day at
120 % of the norm is +300 ₴ over it, and at the coefficient 1,30 a period of
that one day pays 390 ₴. The rules pinned are the ones that move money:

- days net out over the period, weighted by each day's pay, and a period at
  or under «Премія від» pays nothing and carries to the next look;
- a day without a norm is not counted, a day without marked hours holds the
  whole period;
- the period's first day is the system's, its last day is the accountant's
  and never today;
- the money is rounded once, from the exact sum, and the receipt freezes the
  coefficient and the rates it was paid at;
- a void is a status with a reason, releases the days, and touches only the
  latest receipt.
"""

import io
import uuid
from datetime import date, timedelta
from decimal import Decimal

import openpyxl
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from core.errors import ConflictError, ValidationError
from core.serials import mint_serial
from core.timeutils import now_kyiv, start_of_day_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    BatteryConfig,
    BatteryUnit,
    NormBalanceReset,
    PaidDay,
    Payout,
    PremiumPaidDay,
    PremiumPayout,
    Shift,
    StageEvent,
    WorkerPayRate,
)
from main import CONSTRAINT_MESSAGES
from services import director_salary, norm_balance, norms_service, pay_sheet, premium
from services.director_service import generate_salary_report
from services.pay_rates import payroll_settings

pytestmark = pytest.mark.db

PEOPLE = "/api/v1/director/premiums"
PERSON = "/api/v1/director/premiums/worker/{id}"
SETTINGS = "/api/v1/director/premiums/settings"
RECEIPTS = "/api/v1/director/premiums/receipts"
PRODUCTION = "/api/v1/auth/profile/production"
NBSP = "\u00a0"


def ago(days: int) -> date:
    return today_kyiv() - timedelta(days=days)


async def a_card(db, norm_weld: int | None) -> BatteryConfig:
    card = BatteryConfig(name=f"PR-{uuid.uuid4().hex[:6]}", norm=1, norm_weld=norm_weld)
    db.add(card)
    await db.flush()
    return card


async def welds(db, card, person, packs: int, day: date) -> None:
    """`packs` first-pass welds before noon of `day`, four minutes apart."""
    noon = start_of_day_kyiv(day) + timedelta(hours=12)
    for i in range(packs):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage="welded")
        db.add(unit)
        await db.flush()
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage="welded",
                pass_no=1,
                worker_id=person.id,
                scanned_at=noon - timedelta(minutes=4 * (packs - i)),
                source="station",
            )
        )
    await db.flush()


@pytest.fixture
def floor(db, make_worker):
    """A person on a personal 150 UAH an hour, a foreman who marks them, and the switch on."""

    async def _floor(rate: str = "150", since: int = 30, **settings):
        person = await make_worker("worker", specialization="welder")
        foreman = await make_worker("sub_admin")
        db.add(WorkerPayRate(worker_id=person.id, amount=Decimal(rate), valid_from=ago(90)))
        row = await payroll_settings(db)
        row.premium_from = ago(since)
        row.premium_coefficient = Decimal(settings.get("coefficient", "1.30"))
        row.piece_bonus_threshold = settings.get("threshold", 105)
        await db.flush()
        return person, foreman

    return _floor


async def marked(db, foreman, person, day: date, hours: int = 10, minutes: int = 0) -> None:
    """Present on `day` in a handed-in shift."""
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
            worker_id=person.id,
            is_present=True,
            hours=hours,
            minutes=minutes,
            spec_code=person.specialization,
        )
    )
    await db.flush()


async def a_day(db, foreman, person, day: date, norm: int, packs: int, hours: int = 10) -> None:
    await welds(db, await a_card(db, norm), person, packs, day)
    await marked(db, foreman, person, day, hours)


async def period_of(db, person, end: date | None = None) -> dict:
    return (await premium.person(db, person.id, end))["period"]


# --- the formula ----------------------------------------------------------------


async def test_a_day_at_120_percent_of_a_1500_day_pays_390(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)

    period = await period_of(db, person)

    assert (period["percent"], period["base"], period["amount"]) == ("120.0", "300.00", "390.00")
    assert period["payable"] is True and period["reason"] is None
    [day] = period["days"]
    assert (day["kind"], day["hours"], day["rate"], day["delta"]) == (
        "counted",
        "10.00",
        "150.00",
        "300.00",
    )

    receipt = (await premium.pay(db, person.id, ago(1), boss, Decimal("390.00")))["receipt"]

    assert (receipt["amount"], receipt["coefficient"], receipt["percent"]) == (
        "390.00",
        "1.30",
        "120.0",
    )
    [line] = (
        (await db.execute(select(PremiumPaidDay).where(PremiumPaidDay.worker_id == person.id)))
        .scalars()
        .all()
    )
    assert (line.day, line.hours, line.rate_amount, line.delta_amount, line.void) == (
        ago(1),
        Decimal("10.00"),
        Decimal("150.00"),
        Decimal("300.00"),
        False,
    )


async def test_106_percent_pays_117(db, floor):
    person, foreman = await floor()
    await a_day(db, foreman, person, ago(1), norm=50, packs=53)

    period = await period_of(db, person)

    assert (period["base"], period["amount"]) == ("90.00", "117.00")


async def test_104_percent_pays_nothing_and_carries_and_105_exactly_is_not_above(db, floor):
    person, foreman = await floor()
    await a_day(db, foreman, person, ago(3), norm=25, packs=26)

    first = await period_of(db, person, ago(3))
    assert (first["percent"], first["base"], first["amount"]) == ("104.0", "60.00", None)
    assert first["payable"] is False
    assert first["reason"].startswith("Період не вище 105 % — премії немає")
    assert first["reason"].endswith("переходить далі")

    # +60 and +90 over 3 000 ₴ are 105 % exactly: the gate is «above», not «at».
    await a_day(db, foreman, person, ago(2), norm=50, packs=53)
    second = await period_of(db, person, ago(2))
    assert (second["start"], second["percent"], second["amount"]) == (
        ago(30).isoformat(),
        "105.0",
        None,
    )

    # A third day at 106 %: +240 over 4 500 ₴ is 105,3 %, and the carried
    # +60 is paid with the rest: 1,30 × 240 = 312.
    await a_day(db, foreman, person, ago(1), norm=50, packs=53)
    third = await period_of(db, person)
    assert (third["percent"], third["base"], third["amount"]) == ("105.3", "240.00", "312.00")


async def test_a_day_over_and_a_day_under_on_equal_pay_net_to_nothing(db, floor):
    person, foreman = await floor()
    await a_day(db, foreman, person, ago(2), norm=10, packs=12)
    await a_day(db, foreman, person, ago(1), norm=10, packs=8)

    period = await period_of(db, person)

    assert (period["percent"], period["base"], period["amount"]) == ("100.0", "0.00", None)
    assert period["counted_days"] == 2


async def test_the_period_percent_is_weighted_by_each_days_pay(db, floor):
    """120 % on 1 500 ₴ and 80 % on 750 ₴: the plain mean is 100 %, the money is 106,7 %."""
    person, foreman = await floor()
    await a_day(db, foreman, person, ago(2), norm=10, packs=12, hours=10)
    await a_day(db, foreman, person, ago(1), norm=10, packs=8, hours=5)

    period = await period_of(db, person)

    assert (period["percent"], period["base"], period["amount"]) == ("106.7", "150.00", "195.00")


async def test_a_higher_gate_and_coefficient_are_read_from_the_settings(db, floor):
    person, foreman = await floor(coefficient="2.00", threshold=125)
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)

    period = await period_of(db, person)

    assert period["amount"] is None
    assert period["reason"].startswith("Період не вище 125 %")


# --- what counts --------------------------------------------------------------------


async def test_a_day_without_a_norm_is_not_counted(db, floor):
    person, foreman = await floor()
    await a_day(db, foreman, person, ago(2), norm=None, packs=40)
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)

    period = await period_of(db, person)

    assert period["counted_days"] == 1
    assert period["amount"] == "390.00"
    unmeasured = next(d for d in period["days"] if d["date"] == ago(2).isoformat())
    assert (unmeasured["kind"], unmeasured["note"], unmeasured["percent"], unmeasured["delta"]) == (
        "no_norm",
        "без норми",
        None,
        None,
    )


async def test_an_assembly_or_testing_day_has_no_norm_and_moves_no_money(db, floor):
    """«У-5b»: assembly and «ВТК» have no norm, whatever the card's welding norm says."""
    person, foreman = await floor()
    card = await a_card(db, 10)
    for stage, day in (("assembled", ago(3)), ("tested_ok", ago(2))):
        await welds(db, card, person, 40, day)
        await db.execute(
            text(
                "UPDATE stage_events SET stage = :stage WHERE worker_id = :w "
                "AND stage = 'welded' AND scanned_at >= :start AND scanned_at < :end"
            ),
            {
                "stage": stage,
                "w": person.id,
                "start": start_of_day_kyiv(day),
                "end": start_of_day_kyiv(day + timedelta(days=1)),
            },
        )
        await marked(db, foreman, person, day)
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)

    period = await period_of(db, person)

    # The weld alone is counted: 120 % of 1 500 ₴, the same 390 as a day by itself.
    assert period["counted_days"] == 1
    assert period["amount"] == "390.00"
    kinds = {d["date"]: (d["kind"], d["percent"]) for d in period["days"]}
    assert kinds[ago(3).isoformat()] == ("no_norm", None)
    assert kinds[ago(2).isoformat()] == ("no_norm", None)


async def test_a_day_without_marked_hours_holds_the_period(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(2), norm=10, packs=12)
    await welds(db, await a_card(db, 10), person, 12, ago(1))

    period = await period_of(db, person)

    assert period["payable"] is False
    assert period["waiting_days"] == 1
    assert period["reason"] == f"Явку не відмічено за 1 день — премія чекає ({ago(1):%d.%m})"
    waiting = next(d for d in period["days"] if d["date"] == ago(1).isoformat())
    assert (waiting["kind"], waiting["note"]) == ("no_hours", "явку не відмічено")
    with pytest.raises(ConflictError) as refused:
        await premium.pay(db, person.id, ago(1), boss)
    assert str(refused.value) == period["reason"]
    assert (await db.execute(select(PremiumPayout))).first() is None

    # «по» before the waiting day pays what is settled.
    earlier = await period_of(db, person, ago(2))
    assert (earlier["payable"], earlier["amount"]) == (True, "390.00")


async def test_a_debit_on_a_day_without_output_weighs_on_the_period(
    db, make_worker, floor, monkeypatch
):
    """«КЯ-5b»: −2 packs at a norm of 10 on a 1 500 ₴ day is −300 ₴, and its pay is no base."""
    person, foreman = await floor()
    await a_day(db, foreman, person, ago(2), norm=10, packs=14)
    await marked(db, foreman, person, ago(1))

    async def charged(db_, start, end, worker_ids):
        return {person.id: {ago(1)}}

    real_day_norms = norms_service.day_norms

    async def with_debits(db_, day, worker_ids=None, now=None, lines=None):
        days = await real_day_norms(db_, day, worker_ids, now, lines)
        if day == ago(1):
            days[person.id]["tasks"] = [
                {
                    "task": "welding",
                    "percent": -20.0,
                    "without_norm": 0,
                    "articles": [
                        {
                            "battery_id": 1,
                            "battery_name": "X",
                            "count": -2,
                            "norm": 10,
                            "percent": -20.0,
                        }
                    ],
                }
            ]
        return days

    monkeypatch.setattr(premium, "debit_days", charged)
    monkeypatch.setattr(norms_service, "day_norms", with_debits)

    period = await period_of(db, person)

    debit = next(d for d in period["days"] if d["date"] == ago(1).isoformat())
    assert (debit["kind"], debit["delta"], debit["debit_percent"]) == ("debit", "-300.00", "-20.0")
    # +600 − 300 over the one worked day's 1 500 ₴ — the debit day is no base.
    assert (period["percent"], period["base"], period["amount"]) == ("120.0", "300.00", "390.00")


# --- the period -----------------------------------------------------------------------


async def test_the_period_starts_at_the_latest_of_receipt_switch_and_reset(db, make_worker, floor):
    person, _ = await floor(since=6)
    assert (await period_of(db, person))["start"] == ago(6).isoformat()

    db.add(
        PremiumPayout(
            worker_id=person.id,
            date_from=ago(6),
            date_to=ago(5),
            base_amount=Decimal(1),
            coefficient=Decimal("1.30"),
            amount=Decimal("1.30"),
            percent=Decimal("101.0"),
            days_count=1,
        )
    )
    # A voided receipt with a later end moves nothing.
    db.add(
        PremiumPayout(
            worker_id=person.id,
            date_from=ago(4),
            date_to=ago(2),
            base_amount=Decimal(1),
            coefficient=Decimal("1.30"),
            amount=Decimal("1.30"),
            percent=Decimal("101.0"),
            days_count=1,
            voided_at=now_kyiv(),
            void_reason="помилка",
        )
    )
    await db.flush()
    assert (await period_of(db, person))["start"] == ago(4).isoformat()

    db.add(
        NormBalanceReset(worker_id=person.id, reset_from=ago(3), reason="скидання", by_name="Хтось")
    )
    await db.flush()
    assert (await period_of(db, person))["start"] == ago(3).isoformat()


async def test_the_end_is_yesterday_at_the_latest(db, make_worker, floor):
    person, _ = await floor()
    boss = await make_worker("super_admin")

    assert (await period_of(db, person))["end"] == ago(1).isoformat()
    with pytest.raises(ValidationError):
        await premium.person(db, person.id, today_kyiv())
    with pytest.raises(ValidationError):
        await premium.pay(db, person.id, today_kyiv(), boss)


async def test_a_day_in_a_live_receipt_is_refused_by_the_schema(db, make_worker):
    person = await make_worker()
    payout = PremiumPayout(
        worker_id=person.id,
        date_from=ago(3),
        date_to=ago(1),
        base_amount=Decimal(1),
        coefficient=Decimal("1.30"),
        amount=Decimal("1.30"),
        percent=Decimal("101.0"),
        days_count=1,
    )
    db.add(payout)
    await db.flush()
    line = {
        "payout_id": payout.id,
        "worker_id": person.id,
        "day": ago(2),
        "hours": 8,
        "rate_amount": 150,
    }
    db.add(PremiumPaidDay(**line, delta_amount=Decimal(1)))
    await db.flush()

    async with db.begin_nested():
        db.add(PremiumPaidDay(**line, delta_amount=Decimal(1)))
        with pytest.raises(IntegrityError) as refused:
            await db.flush()
    assert "uq_premium_paid_days_worker_day_live" in str(refused.value)
    assert CONSTRAINT_MESSAGES["uq_premium_paid_days_worker_day_live"] == (
        "Цей день уже оплачено премією"
    )


async def test_a_day_another_receipt_holds_is_refused_by_name_and_nothing_lands(
    db, make_worker, floor
):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)
    # A line the period cannot see (its receipt ends before the period): the
    # race in which another payout landed the day a moment earlier.
    stray = PremiumPayout(
        worker_id=person.id,
        date_from=ago(40),
        date_to=ago(40),
        base_amount=Decimal(1),
        coefficient=Decimal("1.30"),
        amount=Decimal("1.30"),
        percent=Decimal("101.0"),
        days_count=1,
    )
    db.add(stray)
    await db.flush()
    db.add(
        PremiumPaidDay(
            payout_id=stray.id,
            worker_id=person.id,
            day=ago(1),
            hours=Decimal(8),
            rate_amount=Decimal(150),
            delta_amount=Decimal(1),
        )
    )
    await db.commit()
    stray_id = stray.id

    with pytest.raises(ConflictError) as refused:
        await premium.pay(db, person.id, ago(1), boss)

    assert str(refused.value) == premium.DAY_ALREADY_PAID.format(days=f"{ago(1):%d.%m.%Y}")
    payouts = (await db.execute(select(PremiumPayout.id))).scalars().all()
    assert payouts == [stray_id]


# --- the money ------------------------------------------------------------------------


async def test_the_premium_is_rounded_once_from_the_exact_sum(db, make_worker, floor):
    """Three days of 8 packs at a norm of 7: +214,2857… ₴ each.

    Rounded per day the base would be 642,87 and the premium 835,73; the
    receipt rounds the exact sum once — 642,86 and 835,71.
    """
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    for days_back in (3, 2, 1):
        await a_day(db, foreman, person, ago(days_back), norm=7, packs=8)

    period = await period_of(db, person)

    assert [d["delta"] for d in period["days"]] == ["214.29"] * 3
    assert (period["base"], period["amount"]) == ("642.86", "835.71")
    receipt = (await premium.pay(db, person.id, ago(1), boss))["receipt"]
    assert (receipt["base_amount"], receipt["amount"]) == ("642.86", "835.71")


async def test_the_receipt_freezes_the_coefficient_and_the_rates(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)
    paid = (await premium.pay(db, person.id, ago(1), boss))["receipt"]

    await premium.set_settings(db, Decimal("2.00"), 105, ago(30), boss)
    db.add(WorkerPayRate(worker_id=person.id, amount=Decimal(300), valid_from=ago(5)))
    await db.flush()

    [receipt] = (await premium.person(db, person.id))["receipts"]
    assert receipt["id"] == paid["id"]
    assert (receipt["coefficient"], receipt["amount"]) == ("1.30", "390.00")
    line = (
        await db.execute(select(PremiumPaidDay).where(PremiumPaidDay.payout_id == paid["id"]))
    ).scalar_one()
    assert line.rate_amount == Decimal("150.00")


async def test_a_figure_that_moved_since_the_page_was_drawn_is_refused(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)

    with pytest.raises(ConflictError) as refused:
        await premium.pay(db, person.id, ago(1), boss, Decimal("312.00"))

    assert "тепер 390" in str(refused.value)
    assert (await db.execute(select(PremiumPayout))).first() is None


async def test_one_computing_place_the_list_the_page_and_the_payout_agree(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    for days_back, packs in ((3, 13), (2, 9), (1, 12)):
        await a_day(db, foreman, person, ago(days_back), norm=10, packs=packs)

    listed = next(
        row for row in (await premium.people(db))["people"] if row["worker_id"] == person.id
    )
    shown = await period_of(db, person)
    receipt = (await premium.pay(db, person.id, ago(1), boss, Decimal(shown["amount"])))["receipt"]

    assert listed["amount"] == shown["amount"] == receipt["amount"]
    assert listed["percent"] == shown["percent"] == receipt["percent"]
    assert (listed["base"], shown["base"]) == (receipt["base_amount"], receipt["base_amount"])


# --- the void ---------------------------------------------------------------------------


async def test_a_void_needs_a_reason_and_releases_the_days(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)
    paid = (await premium.pay(db, person.id, ago(1), boss))["receipt"]
    assert (await period_of(db, person))["start"] == today_kyiv().isoformat()

    with pytest.raises(ValidationError) as short:
        await premium.void(db, paid["id"], " ab ", boss)
    assert str(short.value) == premium.VOID_REASON_SHORT

    voided = (await premium.void(db, paid["id"], "не той день", boss))["receipt"]

    assert voided["live"] is False and voided["void_reason"] == "не той день"
    row = await db.get(PremiumPayout, paid["id"])
    assert row is not None and row.voided_by_id == boss.id and row.voided_at is not None
    lines = (
        (
            await db.execute(
                select(PremiumPaidDay.void).where(PremiumPaidDay.payout_id == paid["id"])
            )
        )
        .scalars()
        .all()
    )
    assert lines == [True]
    again = await period_of(db, person)
    assert (again["start"], again["amount"]) == (ago(30).isoformat(), "390.00")

    with pytest.raises(ConflictError):
        await premium.void(db, paid["id"], "ще раз", boss)
    second = (await premium.pay(db, person.id, ago(1), boss))["receipt"]
    assert second["id"] != paid["id"]


async def test_only_the_latest_receipt_is_voided(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(2), norm=10, packs=12)
    first = (await premium.pay(db, person.id, ago(2), boss))["receipt"]
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)
    await premium.pay(db, person.id, ago(1), boss)

    with pytest.raises(ConflictError) as refused:
        await premium.void(db, first["id"], "помилка", boss)

    assert str(refused.value).startswith("Анулювати можна лише останню премію людини")


@pytest.mark.parametrize("reason", [None, "ab", "  a  "])
async def test_the_schema_refuses_a_void_without_a_reason(db, make_worker, reason):
    """No reason at all is refused too: `btrim(NULL)` alone would let it through."""
    person = await make_worker()
    async with db.begin_nested():
        db.add(
            PremiumPayout(
                worker_id=person.id,
                date_from=ago(2),
                date_to=ago(1),
                base_amount=Decimal(1),
                coefficient=Decimal("1.30"),
                amount=Decimal("1.30"),
                percent=Decimal("101.0"),
                days_count=1,
                voided_at=now_kyiv(),
                void_reason=reason,
            )
        )
        with pytest.raises(IntegrityError) as refused:
            await db.flush()
    assert "ck_premium_payouts_void" in str(refused.value)


# --- the norm balance and the corrections ------------------------------------------------


async def test_the_balance_freezes_on_the_premium_receipt_not_the_salary_one(
    db, make_worker, floor
):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(2), norm=10, packs=12)
    await a_day(db, foreman, person, ago(1), norm=10, packs=8)
    await premium.pay(db, person.id, ago(2), boss)
    salary = Payout(worker_id=person.id, worker_name=person.full_name, total_amount=Decimal(1500))
    db.add(salary)
    await db.flush()
    db.add(
        PaidDay(
            payout_id=salary.id,
            worker_id=person.id,
            work_date=ago(1),
            hours=Decimal(10),
            amount=Decimal(1500),
        )
    )
    await db.flush()

    data = await norm_balance.person_balance(db, person.id, ago(3), ago(0))

    assert {d["date"]: d["paid"] for d in data["days"]} == {
        ago(2).isoformat(): True,
        ago(1).isoformat(): False,
    }
    # The balance starts anew after the receipt: only the 80 % day is on it.
    assert data["balance_percent"] == -20.0


async def test_a_premium_paid_day_is_found_with_its_receipt_date(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)
    await premium.pay(db, person.id, ago(1), boss)

    found = await premium.premium_paid_day(db, [(person.id, ago(1)), (person.id, ago(2))])

    assert found == (person.id, ago(1), today_kyiv())
    assert premium.paid_day_refusal(ago(1), today_kyiv(), person.full_name).startswith(
        f"День уже оплачено премією (квитанція від {today_kyiv():%d.%m})"
    )
    assert await premium.premium_paid_day(db, [(person.id, ago(2))]) is None


# --- the settings ------------------------------------------------------------------------


@pytest.mark.parametrize("coefficient", ["0.99", "3.01", "1.234"])
async def test_a_coefficient_outside_one_to_three_is_refused(db, make_worker, coefficient):
    boss = await make_worker("super_admin")
    with pytest.raises(ValidationError) as refused:
        await premium.set_settings(db, Decimal(coefficient), 105, None, boss)
    assert str(refused.value) == "Коефіцієнт премії — від 1,00 до 3,00"


@pytest.mark.parametrize("threshold", [99, 201])
async def test_a_threshold_outside_100_to_200_is_refused(db, make_worker, threshold):
    boss = await make_worker("super_admin")
    with pytest.raises(ValidationError) as refused:
        await premium.set_settings(db, Decimal("1.30"), threshold, None, boss)
    assert str(refused.value) == premium.THRESHOLD_OUT_OF_RANGE
    assert CONSTRAINT_MESSAGES["ck_payroll_settings_bonus_threshold"] == (
        premium.THRESHOLD_OUT_OF_RANGE
    )


async def test_the_settings_are_journaled_was_to_now_and_the_date_switches(db, make_worker):
    boss = await make_worker("super_admin")
    row = await payroll_settings(db)
    row.premium_from = None
    row.premium_coefficient = Decimal("1.30")
    row.piece_bonus_threshold = 105
    await db.flush()

    on = await premium.set_settings(db, Decimal("1.5"), 110, date(2026, 11, 1), boss)
    assert on == {
        "coefficient": "1.50",
        "threshold": 110,
        "premium_from": "2026-11-01",
        "enabled": True,
        "off_text": None,
    }
    off = await premium.set_settings(db, Decimal("1.50"), 110, None, boss)
    assert (off["enabled"], off["off_text"]) == (False, premium.OFF)
    lines = (
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.description.like("Премія за перевиконання норми:%"))
                .order_by(AdminActionLog.id)
            )
        )
        .scalars()
        .all()
    )
    assert lines[-2:] == [
        "Премія за перевиконання норми: коефіцієнт 1,30 → 1,50; «Премія від» 105 → 110 %; "
        "«Премія діє з» не задано → 01.11.2026",
        "Премія за перевиконання норми: «Премія діє з» 01.11.2026 → не задано",
    ]


async def test_off_computes_nothing_payable(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)
    (await payroll_settings(db)).premium_from = None
    await db.flush()

    listed = await premium.people(db)
    page = await premium.person(db, person.id)

    assert listed["people"] == [] and listed["settings"]["off_text"] == premium.OFF
    assert (page["period"]["payable"], page["period"]["reason"]) == (False, premium.OFF)
    with pytest.raises(ConflictError) as refused:
        await premium.pay(db, person.id, ago(1), boss)
    assert str(refused.value) == premium.OFF


# --- the routes ------------------------------------------------------------------------


async def test_the_routes_need_export_salary(client, make_worker, auth_cookie):
    worker = await make_worker("worker")
    for method, url in (
        ("GET", PEOPLE),
        ("GET", SETTINGS),
        ("PUT", SETTINGS),
        ("GET", PERSON.format(id=worker.id)),
        ("POST", PERSON.format(id=worker.id)),
        ("GET", f"{RECEIPTS}?start_date={ago(7)}&end_date={ago(1)}"),
    ):
        body = {"coefficient": "1.30", "threshold": 105} if method == "PUT" else None
        if method == "POST":
            body = {"date_to": ago(1).isoformat()}
        resp = await client.request(method, url, json=body, headers=auth_cookie(worker))
        assert resp.status_code == 403, (method, url, resp.text)


async def test_the_page_sends_strings_and_the_list_is_ordered_by_post_then_surname(
    client, db, make_worker, auth_cookie, floor
):
    boss = await make_worker("super_admin")
    first, foreman = await floor()
    first.full_name = "Яковенко Петро"
    second = await make_worker("worker", specialization="welder", full_name="Андрієнко Іван")
    db.add(WorkerPayRate(worker_id=second.id, amount=Decimal(150), valid_from=ago(90)))
    await db.flush()
    for person in (first, second):
        await a_day(db, foreman, person, ago(1), norm=10, packs=12)

    listed = await client.get(PEOPLE, headers=auth_cookie(boss))
    page = await client.get(PERSON.format(id=first.id), headers=auth_cookie(boss))

    assert listed.status_code == 200, listed.text
    ids = [row["worker_id"] for row in listed.json()["data"]["people"]]
    assert ids.index(second.id) < ids.index(first.id)
    period = page.json()["data"]["period"]
    assert (period["amount"], period["base"], period["coefficient"]) == ("390.00", "300.00", "1.30")


async def test_receipts_are_listed_by_the_day_they_were_paid_and_bounded(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)
    await premium.pay(db, person.id, ago(1), boss)

    today = await premium.receipts(db, today_kyiv(), today_kyiv())
    before = await premium.receipts(db, ago(5), ago(1))

    assert [r["amount"] for r in today["receipts"]] == ["390.00"]
    assert before["receipts"] == []
    with pytest.raises(ValidationError):
        await premium.receipts(db, ago(93), ago(1))


async def test_the_station_strips_a_premium_from_the_clock():
    clock = {"packs_left": 2, "premium": "390.00", "bonus_kopecks": 1, "rate_missing": False}
    assert norms_service.clock_without_money(clock) == {"packs_left": 2}


# --- the surfaces («ПР-3»): the pay sheet, the workbook, the phone ------------------------


def _rows(content: bytes, sheet: str) -> list[tuple]:
    book = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    return [tuple(row) for row in book[sheet].iter_rows(values_only=True)]


async def test_the_pay_sheet_carries_each_day_premium_and_its_status(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(3), norm=10, packs=12)  # 120 %: +300 ₴
    await a_day(db, foreman, person, ago(2), norm=25, packs=26)  # 104 %: +60 ₴
    await premium.pay(db, person.id, ago(3), boss, Decimal("390.00"))

    sheet = await pay_sheet.collect(db, person, ago(5), ago(1))

    assert [(line.work_date, line.premium) for line in sheet.lines] == [
        (ago(3), Decimal("300.00")),
        (ago(2), Decimal("60.00")),
    ]
    paid = f"{today_kyiv():%d.%m}"
    assert sheet.premium_status == f"Премія: виплачено {paid} · не виплачено 1 день"

    rows = _rows(pay_sheet.build(sheet, "Тест", now_kyiv()).getvalue(), pay_sheet.SHEET)
    header = next(row for row in rows if row[0] == "Дата")
    assert list(header) == pay_sheet.HEADERS
    column = pay_sheet.HEADERS.index("Премія, ₴")
    first = rows.index(header) + 1
    assert [rows[first][column], rows[first + 1][column]] == [300, 60]
    total = next(row for row in rows if row[0] == "ВСЬОГО:")
    assert total[column] == 360
    assert total[column + 1] == sheet.premium_status


async def test_a_pay_sheet_without_a_premium_day_says_nothing_about_it(db, make_worker, floor):
    person, foreman = await floor()
    row = await payroll_settings(db)
    row.premium_from = None
    await db.flush()
    await a_day(db, foreman, person, ago(2), norm=10, packs=12)

    sheet = await pay_sheet.collect(db, person, ago(5), ago(1))

    assert [line.premium for line in sheet.lines] == [None]
    assert sheet.premium_status is None and sheet.total_premium is None


async def _receipt(db, worker, paid_at, amount: str, voided: bool = False) -> PremiumPayout:
    payout = PremiumPayout(
        worker_id=worker.id,
        date_from=to_kyiv(paid_at).date() - timedelta(days=7),
        date_to=to_kyiv(paid_at).date() - timedelta(days=1),
        base_amount=Decimal("100.00"),
        coefficient=Decimal("1.30"),
        amount=Decimal(amount),
        percent=Decimal("110.0"),
        days_count=1,
        paid_at=paid_at,
        **({"voided_at": paid_at, "void_reason": "помилка"} if voided else {}),
    )
    db.add(payout)
    await db.flush()
    return payout


async def test_the_workbook_counts_the_premiums_paid_in_its_period(db, make_worker, floor):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(3), norm=10, packs=12)
    await premium.pay(db, person.id, ago(3), boss, Decimal("390.00"))
    # Paid in the period with no hours in it: a row of its own, or the column
    # would not add up to the sheet «Премії».
    left = await make_worker("worker", specialization="welder", full_name="Пішов Раніше")
    await _receipt(db, left, now_kyiv() - timedelta(hours=1), "130.00")
    # Paid before the period, and voided inside it: neither is money handed
    # over in these days.
    early = await make_worker("worker", specialization="welder", full_name="Давно Виплачено")
    await _receipt(db, early, now_kyiv() - timedelta(days=40), "999.00")
    await _receipt(db, early, now_kyiv() - timedelta(hours=2), "555.00", voided=True)

    content = (await generate_salary_report(db, ago(5), today_kyiv())).getvalue()

    salary = _rows(content, "Зарплата")
    header = salary[2]
    column = header.index(director_salary.PREMIUM_COLUMN)
    by_name = {row[0]: row for row in salary[3:] if row[0] and row[0] != "ВСЬОГО:"}
    assert by_name[person.full_name][column] == 390
    assert by_name["Пішов Раніше"][column] == 130
    assert by_name["Пішов Раніше"][2] == 0
    assert "Давно Виплачено" not in by_name
    total = next(row for row in salary if row[0] == "ВСЬОГО:")
    assert total[column] == 520

    premiums = _rows(content, director_salary.PREMIUM_SHEET)
    assert list(premiums[2]) == director_salary.PREMIUM_HEADERS
    listed = [row for row in premiums[3:] if row[0] and row[0] != "ВСЬОГО:"]
    assert sorted((row[0], row[7]) for row in listed) == [
        ("Пішов Раніше", 130),
        (person.full_name, 390),
    ]
    assert next(row for row in premiums if row[0] == "ВСЬОГО:")[7] == 520


async def test_a_workbook_period_without_premiums_says_so(db, make_worker, floor):
    person, foreman = await floor()
    await a_day(db, foreman, person, ago(2), norm=10, packs=12)

    content = (await generate_salary_report(db, ago(5), ago(1))).getvalue()

    premiums = _rows(content, director_salary.PREMIUM_SHEET)
    assert premiums[3][0] == director_salary.NO_PREMIUMS
    salary = _rows(content, "Зарплата")
    column = salary[2].index(director_salary.PREMIUM_COLUMN)
    mine = next(row for row in salary if row[0] == person.full_name)
    assert mine[column] == 0


async def test_paid_in_reads_only_live_receipts_paid_inside_the_days(db, make_worker):
    person = await make_worker("worker", specialization="welder")
    inside = await _receipt(db, person, start_of_day_kyiv(ago(3)) + timedelta(hours=18), "130.00")
    await _receipt(db, person, start_of_day_kyiv(ago(6)) + timedelta(hours=18), "260.00")
    await _receipt(db, person, start_of_day_kyiv(ago(2)) + timedelta(hours=18), "390.00", True)

    paid = await premium.paid_in(db, ago(4), ago(1))

    assert [(r.worker_id, r.amount, r.paid_on) for r in paid] == [
        (person.id, inside.amount, ago(3))
    ]


async def test_the_phone_line_follows_the_period_and_the_receipt(
    db, client, auth_cookie, make_worker, floor
):
    person, foreman = await floor()
    boss = await make_worker("super_admin")
    await a_day(db, foreman, person, ago(3), norm=10, packs=12)

    phone = await client.get(PRODUCTION, headers=auth_cookie(person))
    assert phone.status_code == 200, phone.text
    # The period is the system's: from «Премія діє з», 30 days back, to yesterday.
    span = premium._span(ago(30), ago(1))
    assert phone.json()["data"]["premium"] == {
        "lines": [f"Премія: 390{NBSP}₴ за {span} · не виплачено"]
    }

    await premium.pay(db, person.id, ago(1), boss, Decimal("390.00"))

    lines = (await premium.own_lines(db, person))["lines"]
    assert lines == [f"Премія: 390{NBSP}₴ за {span} · виплачено {today_kyiv():%d.%m}"]


async def test_the_phone_says_a_period_below_the_gate_and_nothing_when_off(db, make_worker, floor):
    person, foreman = await floor()
    await a_day(db, foreman, person, ago(2), norm=100, packs=97)

    assert (await premium.own_lines(db, person))["lines"] == ["Премії за період немає: 97,0 %"]

    row = await payroll_settings(db)
    row.premium_from = None
    await db.flush()
    assert await premium.own_lines(db, person) is None
