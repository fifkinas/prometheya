"""
Two requests at the same moment.

Every other test in this suite runs inside one transaction on one connection,
which is what stops them leaving debris behind -- and which makes them
structurally unable to catch any of the faults below. A race needs two
connections holding two transactions, so these tests commit for real and clean
up after themselves.

The races are forced rather than hoped for: one session takes the row lock, the
other is started and asserted to be *blocked*, and only then does the first
commit. `asyncio.gather` would usually interleave the same way and occasionally
would not, which is the one thing a regression test may not do.

What each of these looked like in production:

* two tablets opening the foreman panel at the same second created two shifts
  for one foreman on one day, after which every open and every close of that
  day answered 500 (`MultipleResultsFound`) with no way out from the UI;
* two warehouse movements committing together lost one of them, because the
  arithmetic happened in Python between a read and a write;
* and the "is there enough" check tested a number that was already stale, so
  both of two issues could pass it and overdraw the shelf.
"""

import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from core.errors import InsufficientStockError
from core.schemas import MaterialTxCreate
from core.timeutils import today_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    Attendance,
    Material,
    MaterialTransaction,
    Shift,
    Worker,
)
from services.admin_service import create_worker_manually
from services.auth_service import get_next_worker_code_async
from services.foreman_service import _get_or_insert_shift
from services.warehouse_service import process_transaction

pytestmark = pytest.mark.asyncio

# Children before parents.
CLEANUP_ORDER = (MaterialTransaction, Attendance, Shift, Material, Worker)

# Long enough for a blocked statement to have reached the lock, short enough not
# to slow the suite down noticeably.
BLOCKED = 0.3


class Scratch:
    """Sessions that really commit, and a record of what to delete afterwards."""

    def __init__(self):
        self._sessions: list = []
        self._rows: dict = {}

    def session(self):
        session = AsyncSessionLocal()
        self._sessions.append(session)
        return session

    def track(self, *objects):
        for obj in objects:
            self._rows.setdefault(type(obj), set()).add(obj.id)
        return objects[0] if len(objects) == 1 else objects

    async def close(self):
        for session in self._sessions:
            await session.close()
        async with AsyncSessionLocal() as cleaner:
            # First the rows these tests caused without ever seeing them: the
            # ledger written by a movement, the timesheet built for a shift.
            # material_transactions.material_id is ON DELETE RESTRICT -- the
            # ledger is a financial record and is meant to outlive tidying up --
            # so the material cannot go until its movements have.
            materials = self._rows.get(Material)
            if materials:
                await cleaner.execute(
                    delete(MaterialTransaction).where(
                        MaterialTransaction.material_id.in_(materials)
                    )
                )
            shifts = self._rows.get(Shift)
            if shifts:
                await cleaner.execute(delete(Attendance).where(Attendance.shift_id.in_(shifts)))

            for model in CLEANUP_ORDER:
                ids = self._rows.get(model)
                if ids:
                    await cleaner.execute(delete(model).where(model.id.in_(ids)))
            await cleaner.commit()


@pytest_asyncio.fixture
async def scratch():
    helper = Scratch()
    try:
        yield helper
    finally:
        await helper.close()


@pytest_asyncio.fixture
async def committed_foreman(scratch):
    import uuid

    async with AsyncSessionLocal() as session:
        foreman = Worker(
            full_name=f"Бригадир {uuid.uuid4().hex[:6]}",
            unique_code=f"C{uuid.uuid4().hex[:8]}",
            system_role="sub_admin",
            tg_chat_id="1000000",
        )
        session.add(foreman)
        await session.commit()
        await session.refresh(foreman)
    return scratch.track(foreman)


@pytest_asyncio.fixture
async def committed_material(scratch):
    import uuid

    async def _make(stock: str) -> Material:
        async with AsyncSessionLocal() as session:
            material = Material(
                name=f"Свинець {uuid.uuid4().hex[:6]}",
                unit="кг",
                current_stock=Decimal(stock),
            )
            session.add(material)
            await session.commit()
            await session.refresh(material)
        return scratch.track(material)

    return _make


async def _stock(material_id: int) -> Decimal:
    async with AsyncSessionLocal() as session:
        return (
            await session.execute(select(Material.current_stock).where(Material.id == material_id))
        ).scalar_one()


async def _ledger(material_id: int) -> list:
    async with AsyncSessionLocal() as session:
        return list(
            (
                await session.execute(
                    select(MaterialTransaction.amount).where(
                        MaterialTransaction.material_id == material_id
                    )
                )
            )
            .scalars()
            .all()
        )


# --------------------------------------------------------------------------
# One shift per foreman per day
# --------------------------------------------------------------------------


async def test_two_panels_opening_at_once_create_one_shift(scratch, committed_foreman):
    """
    The second request must find the first one's shift, not make another.

    Before the unique key this produced two rows, and from that moment
    scalar_one_or_none() raised MultipleResultsFound on every open and every
    close of that foreman's day.
    """
    day = today_kyiv()
    first, second = scratch.session(), scratch.session()

    mine = await _get_or_insert_shift(first, committed_foreman.id, day)
    scratch.track(mine)

    # The second request arrives while the first is still uncommitted, so its
    # insert has to wait on the other transaction rather than succeed or fail.
    racer = asyncio.create_task(_get_or_insert_shift(second, committed_foreman.id, day))
    await asyncio.sleep(BLOCKED)
    assert not racer.done(), "the second insert did not wait for the first"

    await first.commit()
    theirs = await racer
    await second.commit()

    assert theirs.id == mine.id, "the second request created a second shift"

    async with AsyncSessionLocal() as session:
        rows = (
            (
                await session.execute(
                    select(Shift).where(Shift.foreman_id == committed_foreman.id, Shift.date == day)
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == 1


async def test_a_second_shift_for_the_same_day_is_refused(scratch, committed_foreman):
    """The constraint itself, with the service out of the way."""
    day = today_kyiv()
    async with AsyncSessionLocal() as session:
        first = Shift(date=day, foreman_id=committed_foreman.id, status="draft")
        session.add(first)
        await session.commit()
        await session.refresh(first)
        scratch.track(first)

    with pytest.raises(IntegrityError):
        async with AsyncSessionLocal() as session:
            session.add(Shift(date=day, foreman_id=committed_foreman.id, status="draft"))
            await session.commit()


async def test_one_timesheet_row_per_worker_per_shift(scratch, committed_foreman):
    """
    Two rows for one worker are read by the payroll merge as two foremen
    disagreeing about them, and it pays the lower of the two.
    """
    async with AsyncSessionLocal() as session:
        shift = Shift(date=today_kyiv(), foreman_id=committed_foreman.id, status="draft")
        session.add(shift)
        await session.commit()
        await session.refresh(shift)
        scratch.track(shift)

        session.add(
            Attendance(
                shift_id=shift.id,
                worker_id=committed_foreman.id,
                is_present=True,
                hours=9,
                minutes=0,
            )
        )
        await session.commit()

    with pytest.raises(IntegrityError):
        async with AsyncSessionLocal() as session:
            session.add(
                Attendance(
                    shift_id=shift.id,
                    worker_id=committed_foreman.id,
                    is_present=True,
                    hours=4,
                    minutes=0,
                )
            )
            await session.commit()


# --------------------------------------------------------------------------
# Payroll numbers
# --------------------------------------------------------------------------


async def test_a_manual_number_waits_for_an_in_flight_auto_assignment(scratch, committed_foreman):
    """
    The manual «табельний номер» path takes the SAME advisory lock as the QR
    auto-assignment. Without it, a director typing a number while a QR
    registration is mid-flight could both claim the same code — the auto scan
    ran before the manual insert landed.
    """
    import uuid

    first, second = scratch.session(), scratch.session()

    # The auto path in flight: the lock is now held by `first` and the next
    # free code has been computed but not yet inserted.
    next_code = await get_next_worker_code_async(first)

    racer = asyncio.create_task(
        create_worker_manually(
            second,
            SimpleNamespace(
                full_name=f"Ручний Номер {uuid.uuid4().hex[:6]}",
                specialization="handyman",
                phone=None,
                email=None,
                unique_code=next_code,
            ),
            committed_foreman,
        )
    )
    await asyncio.sleep(BLOCKED)
    assert not racer.done(), "the manual path never waited for the advisory lock"

    # The auto registration lands its worker and commits, releasing the lock.
    auto_worker = Worker(
        full_name=f"Авто Номер {uuid.uuid4().hex[:6]}",
        unique_code=next_code,
        system_role="worker",
    )
    first.add(auto_worker)
    await first.commit()
    await first.refresh(auto_worker)
    scratch.track(auto_worker)

    # The manual request wakes up, re-checks, and finds the number taken.
    with pytest.raises(HTTPException) as refused:
        await racer
    assert refused.value.status_code == 409
    assert next_code in refused.value.detail


# --------------------------------------------------------------------------
# The warehouse
# --------------------------------------------------------------------------


async def test_a_concurrent_receipt_is_not_lost(scratch, committed_material):
    """
    Two deliveries of 50 into an empty store leave 100, not 50.

    The arithmetic used to happen in Python: both read 0, both wrote 50, and one
    delivery vanished while its ledger row stayed to say it had arrived.
    """
    material = await committed_material("0")
    holder, racer_session = scratch.session(), scratch.session()

    # Hold the row so the second movement is provably still in flight when the
    # first one changes the value it is working from.
    await holder.execute(select(Material).where(Material.id == material.id).with_for_update())

    racer = asyncio.create_task(
        process_transaction(
            racer_session,
            MaterialTxCreate(material_id=material.id, amount=Decimal("50"), tx_type="IN"),
            BackgroundTasks(),
        )
    )
    await asyncio.sleep(BLOCKED)
    assert not racer.done(), "the second movement never had to wait"

    await process_transaction(
        holder,
        MaterialTxCreate(material_id=material.id, amount=Decimal("50"), tx_type="IN"),
        BackgroundTasks(),
    )
    await racer

    assert await _stock(material.id) == Decimal("100"), "one of the two deliveries was lost"
    assert sorted(await _ledger(material.id)) == [Decimal("50"), Decimal("50")]


async def test_two_concurrent_issues_cannot_overdraw_the_shelf(scratch, committed_material):
    """
    100 in stock, two people each taking 60: one of them is told no.

    The check ran in Python against a value read before the write, so both could
    pass it. The stock then looked plausible -- 40 -- while the ledger recorded
    120 issued against 60 deducted.
    """
    material = await committed_material("100")
    holder, racer_session = scratch.session(), scratch.session()

    await holder.execute(select(Material).where(Material.id == material.id).with_for_update())

    racer = asyncio.create_task(
        process_transaction(
            racer_session,
            MaterialTxCreate(material_id=material.id, amount=Decimal("60"), tx_type="OUT"),
            BackgroundTasks(),
        )
    )
    await asyncio.sleep(BLOCKED)
    assert not racer.done()

    await process_transaction(
        holder,
        MaterialTxCreate(material_id=material.id, amount=Decimal("60"), tx_type="OUT"),
        BackgroundTasks(),
    )

    with pytest.raises(InsufficientStockError) as refused:
        await racer
    assert refused.value.status_code == 409

    assert await _stock(material.id) == Decimal("40")
    assert await _ledger(material.id) == [Decimal("-60")], (
        "the refused issue still wrote to the ledger"
    )


async def test_the_database_refuses_negative_stock_whoever_asks(scratch, committed_material):
    """
    The service checks this, and so does the column.

    The service is one code path; a fix script, a future endpoint or a psql
    session is not, and stock below zero is not a state this business has.
    """
    material = await committed_material("5")

    with pytest.raises(IntegrityError):
        async with AsyncSessionLocal() as session:
            await session.execute(
                Material.__table__.update()
                .where(Material.id == material.id)
                .values(current_stock=Decimal("-1"))
            )
            await session.commit()

    assert await _stock(material.id) == Decimal("5")
