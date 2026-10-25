"""«Звірка»'s exit read: may the dual run end («З-10»)?

Five working days in a row before today, each with at least 95 % of its scans
credited to a person and no row of the reconciliation more than 2 % off the
foreman's book. A working day is one either book holds something for, so a
Sunday nobody worked is skipped rather than failed, and today is never judged
— its foreman's book is not closed yet.

The days sit far in the future so nothing another test wrote can fall inside
the window the read looks at.
"""

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv
from database.models import BatteryConfig, BatteryUnit, StageEvent, TaskType, WorkLog
from services import production_reads

pytestmark = pytest.mark.db

TODAY = date(2031, 3, 17)  # a Monday


def before(days: int) -> date:
    return TODAY - timedelta(days=days)


@pytest.fixture
async def card(db) -> BatteryConfig:
    row = BatteryConfig(name=f"PRO-EXIT-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(row)
    await db.flush()
    return row


@pytest.fixture
def scan(db):
    """`count` welds on `day`, each on its own unit; `worker=None` is an unbound table."""

    async def _scan(card, day: date, worker=None, count: int = 1) -> None:
        units = []
        for _ in range(count):
            n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
            units.append(BatteryUnit(serial=mint_serial(n), battery_id=card.id))
        db.add_all(units)
        await db.flush()
        db.add_all(
            StageEvent(
                unit_id=unit.id,
                stage="welded",
                worker_id=worker.id if worker is not None else None,
                scanned_at=start_of_day_kyiv(day) + timedelta(hours=9, seconds=i),
                source="station",
            )
            for i, unit in enumerate(units)
        )
        await db.flush()

    return _scan


@pytest.fixture
def foreman_book(db, make_worker, make_shift):
    async def _log(worker, card, day: date, amount: int) -> None:
        shift = await make_shift(await make_worker(role="sub_admin"), date=day)
        db.add(
            WorkLog(
                shift_id=shift.id,
                worker_id=worker.id,
                battery_name=card.name,
                task_type=TaskType.WELDING.value,
                amount=amount,
            )
        )
        await db.flush()

    return _log


@pytest.fixture
def clean_day(scan, foreman_book):
    """A day both books agree on: ten welds scanned, ten written."""

    async def _day(worker, card, day: date) -> None:
        await scan(card, day, worker, 10)
        await foreman_book(worker, card, day, 10)

    return _day


async def test_five_clean_working_days_end_the_dual_run(db, make_worker, card, clean_day, scan):
    """Sunday 16.03 holds nothing and is skipped; today's bad day is not judged."""
    worker = await make_worker()
    for days_back in (2, 3, 4, 5, 6):  # Saturday 15.03 back to Tuesday 11.03
        await clean_day(worker, card, before(days_back))
    await clean_day(worker, card, before(7))  # a sixth day, older than the five
    await scan(card, TODAY, None, 5)  # today: every scan unbound

    data = await production_reads.exit_read(db, TODAY)

    assert [d["date"] for d in data["days"]] == [before(n).isoformat() for n in (2, 3, 4, 5, 6)]
    assert all(d["passed"] for d in data["days"])
    assert (data["streak"], data["passed"]) == (5, True)
    assert (data["needed"], data["bind_percent"], data["delta_percent"]) == (5, 95, 2)


async def test_fewer_than_five_days_never_pass(db, make_worker, card, clean_day):
    worker = await make_worker()
    for days_back in (1, 2, 3):
        await clean_day(worker, card, before(days_back))

    data = await production_reads.exit_read(db, TODAY)

    assert (len(data["days"]), data["streak"], data["passed"]) == (3, 3, False)


async def test_ninety_five_percent_bound_passes_and_less_fails(
    db, make_worker, card, scan, foreman_book
):
    """19 of 20 is exactly 95 % and passes; 18 of 20 does not."""
    worker = await make_worker()
    await scan(card, before(1), worker, 19)
    await scan(card, before(1), None, 1)
    await foreman_book(worker, card, before(1), 19)
    await scan(card, before(2), worker, 18)
    await scan(card, before(2), None, 2)
    await foreman_book(worker, card, before(2), 18)

    newest, older = (await production_reads.exit_read(db, TODAY))["days"]

    assert (newest["bind_rate"], newest["bind_ok"], newest["passed"]) == (0.95, True, True)
    assert (older["bind_rate"], older["bind_ok"], older["passed"]) == (0.9, False, False)
    assert older["delta_ok"] is True


async def test_two_percent_off_passes_and_more_fails_with_the_row_named(
    db, make_worker, card, scan, foreman_book
):
    """Against a book of 50, one extra scan is 2 % and passes; two are 4 % and fail."""
    worker = await make_worker(full_name="Шпак Жанна")
    await scan(card, before(1), worker, 51)
    await foreman_book(worker, card, before(1), 50)
    await scan(card, before(2), worker, 52)
    await foreman_book(worker, card, before(2), 50)

    newest, older = (await production_reads.exit_read(db, TODAY))["days"]

    assert (newest["delta_ok"], newest["rows_over"], newest["passed"]) == (True, 0, True)
    assert newest["worst"]["share"] == 0.02
    assert (older["delta_ok"], older["rows_over"], older["passed"]) == (False, 1, False)
    worst = older["worst"]
    assert (worst["full_name"], worst["battery_name"], worst["task"]) == (
        "Шпак Жанна",
        card.name,
        "welding",
    )
    assert (worst["scanned"], worst["foreman"], worst["delta"], worst["share"]) == (52, 50, 2, 0.04)


async def test_a_row_the_foreman_never_wrote_fails_the_day(db, make_worker, card, scan):
    worker = await make_worker()
    await scan(card, before(1), worker, 3)

    [day] = (await production_reads.exit_read(db, TODAY))["days"]

    assert (day["bind_ok"], day["delta_ok"], day["passed"]) == (True, False, False)
    assert (day["worst"]["foreman"], day["worst"]["share"]) == (0, None)


async def test_a_day_with_only_the_foremans_book_fails_for_want_of_scans(
    db, make_worker, card, foreman_book
):
    worker = await make_worker()
    await foreman_book(worker, card, before(1), 10)

    [day] = (await production_reads.exit_read(db, TODAY))["days"]

    assert (day["scans"], day["bind_rate"], day["bind_ok"], day["passed"]) == (
        0,
        None,
        False,
        False,
    )


async def test_the_streak_stops_at_the_newest_failure(db, make_worker, card, clean_day, scan):
    worker = await make_worker()
    await clean_day(worker, card, before(1))
    await scan(card, before(2), None, 4)  # a day of unbound scans
    for days_back in (3, 4, 5):
        await clean_day(worker, card, before(days_back))

    data = await production_reads.exit_read(db, TODAY)

    assert [d["passed"] for d in data["days"]] == [True, False, True, True, True]
    assert (data["streak"], data["passed"]) == (1, False)


async def test_a_day_past_the_lookback_is_not_read(db, make_worker, card, clean_day):
    worker = await make_worker()
    await clean_day(worker, card, before(production_reads.EXIT_LOOKBACK_DAYS + 1))

    assert (await production_reads.exit_read(db, TODAY))["days"] == []


async def test_the_route_is_the_production_read(client, make_worker, auth_cookie):
    ok = await client.get(
        "/api/v1/production/reconcile/exit",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )
    assert ok.status_code == 200, ok.text
    assert set(ok.json()["data"]) == {
        "needed",
        "bind_percent",
        "delta_percent",
        "lookback_days",
        "days",
        "streak",
        "passed",
    }

    # A line worker: «Старший» reads the floor since «КЯ-4» (25.10.2026).
    refused = await client.get(
        "/api/v1/production/reconcile/exit",
        headers=auth_cookie(await make_worker(role="worker")),
    )
    assert refused.status_code == 403
