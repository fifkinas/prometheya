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

Since «Ж-4a» the stock lies on shelves, one per warehouse, and the races are
the same ones a shelf deeper: two issues from one shelf, a transfer whose
second leg fails, a transfer racing its own reverse.
"""

import asyncio
import contextlib
import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.routers.admin import SpecUpdate
from core.errors import ConflictError, InsufficientStockError, NotFoundError
from core.schemas import ForemanMoveCreate, MaterialTxCreate, TransferCreate
from core.timeutils import now_kyiv, today_kyiv
from database.config import AsyncSessionLocal, engine
from database.models import (
    AdminActionLog,
    AssistantUsageDay,
    Attendance,
    AttendanceReset,
    Material,
    MaterialStock,
    MaterialTransaction,
    ProductionOrder,
    ProductionOrderFile,
    ProductionOrderTruck,
    Shift,
    VoidedAttendance,
    Warehouse,
    Worker,
    WorkerDevice,
    WorkerJournalEntry,
    WorkerRemoval,
)
from main import integrity_error_handler
from services import (
    admin_people,
    assistant,
    assistant_settings,
    assistant_tools,
    employment_history,
    foreman_warehouse,
    order_service,
    similar_people,
    warehouse_ledger,
    worker_devices,
    worker_merge,
)
from services.admin_service import create_worker_manually
from services.auth_service import get_next_worker_code_async
from services.foreman_service import get_or_insert_shift
from services.warehouse_service import process_transaction, record_transfer

pytestmark = pytest.mark.asyncio

# Children before parents. A material's shelves go with it (CASCADE); a
# warehouse goes after the materials whose shelves and rows pointed at it.
CLEANUP_ORDER = (MaterialTransaction, Attendance, Shift, Material, Warehouse, Worker)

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

    async def _make(stock: str, shelves: dict[int, str] | None = None) -> Material:
        """A committed material; its stock on the default shelf unless `shelves` splits it."""
        async with AsyncSessionLocal() as session:
            material = Material(
                name=f"Свинець {uuid.uuid4().hex[:6]}",
                unit="кг",
                current_stock=Decimal(stock),
            )
            session.add(material)
            await session.flush()
            if shelves is None:
                shelves = {await warehouse_ledger.default_warehouse_id(session): stock}
            for warehouse_id, quantity in shelves.items():
                session.add(
                    MaterialStock(
                        material_id=material.id,
                        warehouse_id=warehouse_id,
                        quantity=Decimal(quantity),
                    )
                )
            await session.commit()
            await session.refresh(material)
        return scratch.track(material)

    return _make


@pytest_asyncio.fixture
async def committed_warehouse(scratch):
    import uuid

    async def _make() -> Warehouse:
        async with AsyncSessionLocal() as session:
            row = Warehouse(name=f"Склад {uuid.uuid4().hex[:6]}")
            session.add(row)
            await session.commit()
            await session.refresh(row)
        return scratch.track(row)

    return _make


async def _shelf(material_id: int, warehouse_id: int) -> Decimal:
    async with AsyncSessionLocal() as session:
        found = await session.scalar(
            select(MaterialStock.quantity).where(
                MaterialStock.material_id == material_id,
                MaterialStock.warehouse_id == warehouse_id,
            )
        )
    return Decimal(found if found is not None else 0)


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

    mine = await get_or_insert_shift(first, committed_foreman.id, day)
    scratch.track(mine)

    # The second request arrives while the first is still uncommitted, so its
    # insert has to wait on the other transaction rather than succeed or fail.
    racer = asyncio.create_task(get_or_insert_shift(second, committed_foreman.id, day))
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


async def test_a_concurrent_receipt_is_not_lost(scratch, committed_material, committed_foreman):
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
            committed_foreman,
        )
    )
    await asyncio.sleep(BLOCKED)
    assert not racer.done(), "the second movement never had to wait"

    await process_transaction(
        holder,
        MaterialTxCreate(material_id=material.id, amount=Decimal("50"), tx_type="IN"),
        BackgroundTasks(),
        committed_foreman,
    )
    await racer

    assert await _stock(material.id) == Decimal("100"), "one of the two deliveries was lost"
    assert sorted(await _ledger(material.id)) == [Decimal("50"), Decimal("50")]
    async with AsyncSessionLocal() as session:
        default = await warehouse_ledger.default_warehouse_id(session)
    assert await _shelf(material.id, default) == Decimal("100"), "the shelf lost a delivery"


async def test_two_concurrent_issues_cannot_overdraw_the_shelf(
    scratch, committed_material, committed_foreman
):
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
            committed_foreman,
        )
    )
    await asyncio.sleep(BLOCKED)
    assert not racer.done()

    await process_transaction(
        holder,
        MaterialTxCreate(material_id=material.id, amount=Decimal("60"), tx_type="OUT"),
        BackgroundTasks(),
        committed_foreman,
    )

    with pytest.raises(InsufficientStockError) as refused:
        await racer
    assert refused.value.status_code == 409

    assert await _stock(material.id) == Decimal("40")
    assert await _ledger(material.id) == [Decimal("-60")], (
        "the refused issue still wrote to the ledger"
    )


async def test_two_issues_from_one_shelf_cannot_overdraw_it_while_the_total_could_cover_both(
    scratch, committed_material, committed_warehouse, committed_foreman
):
    """
    60 on this shelf and 40 on another: two issues of 50 from this one, at once.

    The total (100) covers both; the shelf does not. One of them is told no,
    naming the shelf, and the other shelf is never touched — the test of the
    total alone would have let both through and driven the shelf to −40.
    """
    other = await committed_warehouse()
    async with AsyncSessionLocal() as session:
        here = await warehouse_ledger.default_warehouse_id(session)
    material = await committed_material("100", {here: "60", other.id: "40"})
    holder, racer_session = scratch.session(), scratch.session()

    await holder.execute(select(Material).where(Material.id == material.id).with_for_update())

    def issue(session):
        return process_transaction(
            session,
            MaterialTxCreate(
                material_id=material.id, amount=Decimal("50"), tx_type="OUT", warehouse_id=here
            ),
            BackgroundTasks(),
            committed_foreman,
        )

    racer = asyncio.create_task(issue(racer_session))
    await asyncio.sleep(BLOCKED)
    assert not racer.done(), "the second issue never had to wait"

    await issue(holder)

    with pytest.raises(InsufficientStockError) as refused:
        await racer
    assert refused.value.status_code == 409
    assert "залишок 10" in refused.value.detail

    assert await _shelf(material.id, here) == Decimal("10")
    assert await _shelf(material.id, other.id) == Decimal("40")
    assert await _stock(material.id) == Decimal("50"), "the refused issue moved the total"
    assert await _ledger(material.id) == [Decimal("-50")]


async def test_a_double_tap_on_the_foremans_phone_is_one_take(
    scratch, committed_material, committed_foreman
):
    """
    «Записати видачу» pressed twice, the two requests in flight at once («Ж-4b»).

    The look-up for the twin runs after the material's row is locked, so the
    second request waits for the first to commit and then finds its row: one
    movement, the shelf moved once, the same row answered to both.
    """
    material = await committed_material("10")
    holder, racer_session = scratch.session(), scratch.session()

    await holder.execute(select(Material).where(Material.id == material.id).with_for_update())

    def take(session):
        return foreman_warehouse.record(
            session,
            ForemanMoveCreate(material_id=material.id, quantity=Decimal("2")),
            "OUT",
            committed_foreman,
            BackgroundTasks(),
        )

    racer = asyncio.create_task(take(racer_session))
    await asyncio.sleep(BLOCKED)
    assert not racer.done(), "the second tap never had to wait"

    first, first_is_new = await take(holder)
    second, second_is_new = await racer

    assert (first_is_new, second_is_new) == (True, False)
    assert second == first
    assert await _ledger(material.id) == [Decimal("-2")]
    async with AsyncSessionLocal() as session:
        here = await warehouse_ledger.default_warehouse_id(session)
    assert await _shelf(material.id, here) == Decimal("8")
    assert await _stock(material.id) == Decimal("8")


async def test_a_transfer_whose_second_leg_fails_leaves_the_source_untouched(
    scratch, committed_material, committed_warehouse, committed_foreman, monkeypatch
):
    """
    The destination's shelf cannot be written: the source gives nothing either.

    The failure is a real one from the database (the destination's first
    shelf row refused by `ck_material_stocks_non_negative`), raised inside the
    transfer after its first leg has moved. Even a caller that commits after
    the refusal finds both shelves, the total and the ledger as they were.
    """
    source, target = await committed_warehouse(), await committed_warehouse()
    material = await committed_material("30", {source.id: "30"})
    real_apply = warehouse_ledger.apply
    calls = 0

    async def second_leg_breaks(db, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            await db.execute(
                text(
                    "INSERT INTO material_stocks (material_id, warehouse_id, quantity) "
                    "VALUES (:m, :w, -1)"
                ),
                {"m": material.id, "w": target.id},
            )
        return await real_apply(db, **kwargs)

    monkeypatch.setattr(warehouse_ledger, "apply", second_leg_breaks)
    session = scratch.session()
    with pytest.raises(IntegrityError):
        await record_transfer(
            session,
            TransferCreate(
                material_id=material.id,
                from_warehouse_id=source.id,
                to_warehouse_id=target.id,
                amount=Decimal("12"),
            ),
            committed_foreman,
        )
    await session.commit()

    assert calls == 2, "the failure did not come from the second leg"
    assert await _shelf(material.id, source.id) == Decimal("30"), "the source gave its half"
    assert await _shelf(material.id, target.id) == Decimal("0")
    assert await _stock(material.id) == Decimal("30")
    assert await _ledger(material.id) == [], "a leg of the failed transfer stayed in the ledger"


async def test_a_transfer_and_its_reverse_at_once_neither_deadlock_nor_lose_anything(
    scratch, committed_material, committed_warehouse, committed_foreman
):
    """
    A→B and B→A of one material, started together behind a held lock.

    Each would take its source shelf first and the other's second, which is
    the textbook deadlock; the writer takes the material's row before either
    shelf, so the two queue instead. Both land, and the shelves end where
    they began.
    """
    a, b = await committed_warehouse(), await committed_warehouse()
    material = await committed_material("50", {a.id: "25", b.id: "25"})
    holder, first_session, second_session = scratch.session(), scratch.session(), scratch.session()
    await holder.execute(select(Material).where(Material.id == material.id).with_for_update())

    def move(session, source, target):
        return record_transfer(
            session,
            TransferCreate(
                material_id=material.id,
                from_warehouse_id=source,
                to_warehouse_id=target,
                amount=Decimal("10"),
            ),
            committed_foreman,
        )

    forth = asyncio.create_task(move(first_session, a.id, b.id))
    back = asyncio.create_task(move(second_session, b.id, a.id))
    await asyncio.sleep(BLOCKED)
    assert not forth.done() and not back.done(), "neither transfer had to wait"

    await holder.commit()
    await asyncio.wait_for(asyncio.gather(forth, back), timeout=10)

    assert await _shelf(material.id, a.id) == Decimal("25")
    assert await _shelf(material.id, b.id) == Decimal("25")
    assert await _stock(material.id) == Decimal("50")
    assert sorted(await _ledger(material.id)) == [
        Decimal("-10"),
        Decimal("-10"),
        Decimal("10"),
        Decimal("10"),
    ]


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


# --------------------------------------------------------------------------
# «СК-35»: a chat bound from a phone while somebody forgets that phone
# --------------------------------------------------------------------------
@pytest_asyncio.fixture
async def committed_phone(scratch, committed_foreman):
    """A trusted phone of the committed person, and a clean journal afterwards."""
    import uuid

    async with AsyncSessionLocal() as session:
        phone = WorkerDevice(
            worker_id=committed_foreman.id,
            token_hash=uuid.uuid4().hex,
            label="Телефон",
            trusted_at=now_kyiv() - timedelta(hours=2),
            trusted_by="first",
        )
        session.add(phone)
        worker = await session.get(Worker, committed_foreman.id)
        worker.tg_chat_id = None
        await session.commit()
        await session.refresh(phone)
    yield phone
    async with AsyncSessionLocal() as cleaner:
        await cleaner.execute(
            delete(AdminActionLog).where(
                AdminActionLog.description.like(f"{committed_foreman.full_name}:%")
            )
        )
        await cleaner.commit()


async def test_a_forget_that_goes_first_stops_the_bind(scratch, committed_foreman, committed_phone):
    """The bot waits on the phone's row, then sees it revoked and binds nothing."""
    forgetting, binding = scratch.session(), scratch.session()
    phone = await forgetting.get(WorkerDevice, committed_phone.id)
    phone.revoked_at = now_kyiv()
    phone.revoked_reason = "Забуто"
    await forgetting.flush()

    racer = asyncio.create_task(
        worker_devices.hold_live_phone(binding, committed_foreman.id, committed_phone.id)
    )
    await asyncio.sleep(BLOCKED)
    assert not racer.done(), "the bind did not wait for the forget's row lock"

    await forgetting.commit()

    assert await racer is False
    await binding.rollback()


async def test_a_bind_that_goes_first_is_seen_by_the_forget(
    scratch, committed_foreman, committed_phone
):
    """The forget waits on the phone's row, then reads the chat the bind just wrote.

    Read before the lock, the chat would look empty, stay bound, and go on answering
    for the account after the phone that bound it was forgotten: F4 again, by timing.
    """
    binding, forgetting = scratch.session(), scratch.session()
    # Loaded before the bind, so it is the stale copy a real request would hold.
    person = await forgetting.get(Worker, committed_foreman.id)
    phone = await forgetting.get(WorkerDevice, committed_phone.id)
    assert person.tg_chat_id is None

    assert await worker_devices.hold_live_phone(binding, committed_foreman.id, committed_phone.id)
    bound = await binding.get(Worker, committed_foreman.id)
    bound.tg_chat_id = "1000099"
    bound.tg_bound_device_id = committed_phone.id
    await binding.flush()

    racer = asyncio.create_task(
        worker_devices.forget_device(
            forgetting, phone, person, reason="Забуто", actor_name="Директор", acting_device_id=None
        )
    )
    await asyncio.sleep(BLOCKED)
    assert not racer.done(), "the forget did not wait for the bind's row lock"

    await binding.commit()
    await racer

    async with AsyncSessionLocal() as session:
        after = await session.get(Worker, committed_foreman.id)
        assert after.tg_chat_id is None
        assert after.tg_bound_device_id == committed_phone.id


# --------------------------------------------------------------------------
# «Оформлення» on the card («Ж-9»)
# --------------------------------------------------------------------------


async def test_two_saves_of_one_card_cannot_misfile_the_person(scratch):
    """The second save waits on the card's row, then judges «Діє з» by the
    rows the first one committed.

    Unlocked, both read the history before either committed: the first filed
    «Офіційно» from five days ago, the second «Стажер» from ten -- each valid
    alone -- and the card said «Стажер» while the dated rows answered
    «Офіційно» for today (review of «Ж-9», probe 5).
    """
    import uuid

    t = today_kyiv()
    async with AsyncSessionLocal() as session:
        # The director: the second save types a day ten days back, which
        # «Ж-11b» leaves to full authority, so the refusal here is the lock's.
        office = Worker(
            full_name=f"Кадри {uuid.uuid4().hex[:6]}",
            unique_code=f"C{uuid.uuid4().hex[:8]}",
            system_role="super_admin",
            tg_chat_id="1000000",
        )
        person = Worker(
            full_name=f"Гонка Оформлення {uuid.uuid4().hex[:6]}",
            unique_code=f"C{uuid.uuid4().hex[:8]}",
            system_role="worker",
            employment_kind="unofficial",
            employment_kind_since=t - timedelta(days=30),
        )
        session.add_all([office, person])
        await session.flush()
        await employment_history.record(
            session, person, "unofficial", person.employment_kind_since, office
        )
        await session.commit()
        await session.refresh(office)
        await session.refresh(person)
    scratch.track(office, person)

    racer = None
    try:
        first, second = scratch.session(), scratch.session()
        # The first save in flight: the card's row locked, its change written, not committed.
        held = (
            await first.execute(select(Worker).where(Worker.id == person.id).with_for_update())
        ).scalar_one()
        await admin_people._employment_change(
            first,
            held,
            SpecUpdate(employment_kind="official", employment_kind_since=t - timedelta(days=5)),
            await first.get(Worker, office.id),
            [],
        )
        await first.flush()

        racer = asyncio.create_task(
            admin_people.update_worker_profile(
                second,
                person.id,
                SpecUpdate(employment_kind="trainee", employment_kind_since=t - timedelta(days=10)),
                await second.get(Worker, office.id),
            )
        )
        await asyncio.sleep(BLOCKED)
        assert not racer.done(), "the second save never waited for the card's row lock"

        await first.commit()

        with pytest.raises(HTTPException) as refused:
            await racer
        assert refused.value.status_code == 422
        assert f"{t - timedelta(days=5):%d.%m.%Y}" in refused.value.detail
        await second.rollback()

        async with AsyncSessionLocal() as session:
            card = await session.get(Worker, person.id)
            assert (card.employment_kind, card.employment_kind_since) == (
                "official",
                t - timedelta(days=5),
            )
            held_today = await employment_history.kinds_on(session, [person.id], [t])
            assert held_today[(person.id, t)].kind == "official"
    finally:
        # A red run (the lock gone) lets the racer commit its save, and the
        # plant-wide log line it writes is not a row `scratch` tracks.
        if racer is not None and not racer.done():
            await first.rollback()
            with contextlib.suppress(Exception):
                await racer
        async with AsyncSessionLocal() as cleaner:
            await cleaner.execute(
                delete(AdminActionLog).where(
                    AdminActionLog.description.like(f"%'{person.full_name}'%")
                )
            )
            await cleaner.commit()


async def test_two_registrars_typing_one_person_are_serialised_by_the_surname(
    scratch, committed_foreman
):
    """«ДЛ-1a» (P-159 D2): the second registrar reads the first one's card.

    P-158 was two registrars hours apart; at the same second the exact-name
    check would not even have seen the other card, because each read the
    table before the other's insert landed. The surname's advisory lock is
    taken before the read: here one registrar holds it with the short card
    inserted and uncommitted, the other's full name is started and asserted
    to be blocked, and once the first commits the second is refused with
    the first card named.
    """
    surname = f"Гонитва{uuid_hex()}"
    first, second = scratch.session(), scratch.session()
    racer = None
    try:
        await similar_people.lock_name(first, f"{surname} Олександр")
        short = Worker(
            full_name=f"{surname} Олександр",
            unique_code=f"R{uuid_hex()}",
            system_role="worker",
        )
        first.add(short)
        await first.flush()

        racer = asyncio.create_task(
            create_worker_manually(
                second,
                SimpleNamespace(
                    full_name=f"{surname} Олесандр Петрович",
                    specialization=None,
                    phone=None,
                    email=None,
                    unique_code=None,
                ),
                committed_foreman,
            )
        )
        await asyncio.sleep(BLOCKED)
        assert not racer.done(), "the second registrar never waited for the surname's lock"

        await first.commit()
        await first.refresh(short)
        scratch.track(short)

        with pytest.raises(ConflictError) as refused:
            await racer
        assert refused.value.code == "duplicate_name"
        assert short.unique_code in refused.value.detail
        assert [m["id"] for m in refused.value.extra["matches"]] == [short.id]  # type: ignore[attr-defined]
        await second.rollback()
    finally:
        if racer is not None and not racer.done():
            await first.rollback()
            with contextlib.suppress(Exception):
                await racer
        # A red run lets the racer register its card; it is not a row `scratch` tracks.
        async with AsyncSessionLocal() as cleaner:
            await cleaner.execute(delete(Worker).where(Worker.full_name.like(f"{surname}%")))
            await cleaner.execute(
                delete(AdminActionLog).where(AdminActionLog.description.like(f"%{surname}%"))
            )
            await cleaner.commit()


def uuid_hex() -> str:
    import uuid

    return uuid.uuid4().hex[:6]


# -- «ДЛ-1b»: a merge and an empty-card removal racing a foreman's save ------
#
# P-159 amendment 1, A1/A2/A9. The windows, in the order a press meets them:
# a save committed before the act (the digest refuses), a save in flight when
# the act starts (NOWAIT refuses at once, nothing written), and a save that
# arrives while the act holds its locks (it waits; the kept card's then
# applies, the duplicate's is refused with its sentence, never a 500).


def _foremans_save(shift_id: int, worker_id: int, hours: int, foreman_id: int):
    """The foreman's autosave, in the shape `_upsert_attendance` writes it.

    `INSERT … ON CONFLICT (shift, worker) DO UPDATE … WHERE locked_at IS NULL`
    — for a mark that already exists it changes no foreign key, so a lock on
    the card alone never held it back. That is what A1 is about.
    """
    stmt = pg_insert(Attendance).values(
        shift_id=shift_id,
        worker_id=worker_id,
        is_present=True,
        hours=hours,
        minutes=0,
        is_auto_self=False,
        marked_at=now_kyiv(),
        edited_by_id=foreman_id,
    )
    return stmt.on_conflict_do_update(
        constraint="uq_attendances_shift_worker",
        set_={
            "hours": stmt.excluded.hours,
            "marked_at": stmt.excluded.marked_at,
            "edited_by_id": stmt.excluded.edited_by_id,
        },
        where=Attendance.locked_at.is_(None),
    )


@pytest_asyncio.fixture
async def merge_pair(scratch, committed_foreman):
    """A programmer, two cards of one person, one shift — committed; swept after."""
    tag = uuid_hex()
    async with AsyncSessionLocal() as session:
        actor = Worker(
            full_name=f"Програміст {tag}", unique_code=f"M{tag}a", system_role="programmer"
        )
        kept = Worker(full_name=f"Залишена {tag}", unique_code=f"M{tag}k", system_role="worker")
        removed = Worker(full_name=f"Дубль {tag}", unique_code=f"M{tag}r", system_role="worker")
        session.add_all([actor, kept, removed])
        await session.flush()
        shift = Shift(foreman_id=committed_foreman.id, date=today_kyiv(), status="draft")
        session.add(shift)
        await session.commit()
        for row in (actor, kept, removed, shift):
            await session.refresh(row)
    scratch.track(actor, kept, removed)
    scratch.track(shift)
    pair = SimpleNamespace(
        tag=tag, actor=actor, kept=kept, removed=removed, shift=shift, foreman=committed_foreman
    )
    try:
        yield pair
    finally:
        ids = [actor.id, kept.id, removed.id]
        async with AsyncSessionLocal() as cleaner:
            await cleaner.execute(
                delete(WorkerRemoval).where(WorkerRemoval.removed_worker_id.in_(ids))
            )
            await cleaner.execute(delete(AttendanceReset).where(AttendanceReset.worker_id.in_(ids)))
            await cleaner.execute(
                delete(VoidedAttendance).where(VoidedAttendance.shift_id == shift.id)
            )
            await cleaner.execute(
                delete(WorkerJournalEntry).where(WorkerJournalEntry.worker_id.in_(ids))
            )
            await cleaner.execute(
                delete(AdminActionLog).where(AdminActionLog.admin_name == actor.full_name)
            )
            await cleaner.commit()


async def _mark(pair, worker: Worker, hours: int) -> int:
    async with AsyncSessionLocal() as session:
        row = Attendance(
            shift_id=pair.shift.id, worker_id=worker.id, hours=hours, edited_by_id=pair.foreman.id
        )
        session.add(row)
        await session.commit()
        return row.id


async def _actor_in(session, pair) -> Worker:
    actor = await session.get(Worker, pair.actor.id)
    assert actor is not None
    return actor


async def _nothing_written(pair) -> None:
    async with AsyncSessionLocal() as session:
        assert await session.get(Worker, pair.removed.id) is not None
        filed = await session.execute(
            select(WorkerRemoval.id).where(WorkerRemoval.removed_worker_id == pair.removed.id)
        )
        assert list(filed.scalars()) == []


async def _without_waiting(act):
    """Run the act against a held row; it must refuse, never queue behind it.

    Without the NOWAIT lock on the marks the act waits for the foreman's
    commit, and the foreman's commit waits for the test — the deadline turns
    that hang into a failure (checked by hand 25.11.2026: it hung).
    """
    try:
        return await asyncio.wait_for(act, timeout=10)
    except TimeoutError:
        pytest.fail("the act queued behind a save in flight instead of refusing at once")


async def test_window_1_a_save_committed_after_the_preview_refuses_the_merge_by_the_digest(
    scratch, merge_pair
):
    pair = merge_pair
    await _mark(pair, pair.removed, 8)
    merging = scratch.session()
    actor = await _actor_in(merging, pair)
    seen = await worker_merge.preview(merging, pair.removed.id, pair.kept.id, actor)
    await merging.rollback()

    async with AsyncSessionLocal() as foreman:
        await foreman.execute(_foremans_save(pair.shift.id, pair.removed.id, 5, pair.foreman.id))
        await foreman.commit()

    actor = await _actor_in(merging, pair)
    with pytest.raises(ConflictError) as refused:
        await worker_merge.merge(merging, pair.removed.id, pair.kept.id, seen["digest"], actor)
    assert refused.value.code == "merge_stale"
    await merging.rollback()
    await _nothing_written(pair)


async def test_window_2_a_save_in_flight_refuses_the_merge_at_once_and_nothing_is_written(
    scratch, merge_pair
):
    pair = merge_pair
    await _mark(pair, pair.removed, 8)
    merging, foreman = scratch.session(), scratch.session()
    actor = await _actor_in(merging, pair)
    seen = await worker_merge.preview(merging, pair.removed.id, pair.kept.id, actor)

    # The foreman's autosave has run and not yet committed: it holds the row.
    await foreman.execute(_foremans_save(pair.shift.id, pair.removed.id, 5, pair.foreman.id))
    try:
        started = asyncio.get_running_loop().time()
        with pytest.raises(ConflictError) as refused:
            await _without_waiting(
                worker_merge.merge(merging, pair.removed.id, pair.kept.id, seen["digest"], actor)
            )
        assert asyncio.get_running_loop().time() - started < BLOCKED, "the act waited"
        assert refused.value.code == "merge_busy"
        assert refused.value.detail == worker_merge.BUSY
    finally:
        await foreman.commit()
        await merging.rollback()
    await _nothing_written(pair)


async def test_window_3_a_save_for_the_kept_card_waits_and_after_the_commit_its_mark_stands(
    scratch, merge_pair
):
    pair = merge_pair
    await _mark(pair, pair.removed, 8)  # moves to the kept card
    merging, foreman = scratch.session(), scratch.session()
    actor = await _actor_in(merging, pair)
    seen = await worker_merge.preview(merging, pair.removed.id, pair.kept.id, actor)
    await worker_merge.merge(merging, pair.removed.id, pair.kept.id, seen["digest"], actor)

    async def save() -> None:
        await foreman.execute(_foremans_save(pair.shift.id, pair.kept.id, 6, pair.foreman.id))
        await foreman.commit()

    racer = asyncio.create_task(save())
    try:
        await asyncio.sleep(BLOCKED)
        assert not racer.done(), "the kept card's save did not wait for the merge"
        await merging.commit()
        await racer
    finally:
        if not racer.done():
            await merging.rollback()
            with contextlib.suppress(Exception):
                await racer

    async with AsyncSessionLocal() as session:
        marks = await session.execute(
            select(Attendance.hours, Attendance.edited_by_id).where(
                Attendance.shift_id == pair.shift.id,
                Attendance.worker_id.in_([pair.kept.id, pair.removed.id]),
            )
        )
        assert [tuple(m) for m in marks] == [(6, pair.foreman.id)]


async def test_window_4_a_save_for_the_removed_card_waits_and_is_refused_with_a_sentence(
    scratch, merge_pair
):
    pair = merge_pair
    await _mark(pair, pair.removed, 8)
    merging, foreman = scratch.session(), scratch.session()
    actor = await _actor_in(merging, pair)
    seen = await worker_merge.preview(merging, pair.removed.id, pair.kept.id, actor)
    await worker_merge.merge(merging, pair.removed.id, pair.kept.id, seen["digest"], actor)

    async def save() -> None:
        await foreman.execute(_foremans_save(pair.shift.id, pair.removed.id, 6, pair.foreman.id))
        await foreman.commit()

    racer = asyncio.create_task(save())
    try:
        await asyncio.sleep(BLOCKED)
        assert not racer.done(), "the duplicate's save did not wait for the merge"
        await merging.commit()
        with pytest.raises(IntegrityError) as refused:
            await racer
    finally:
        if not racer.done():
            await merging.rollback()
            with contextlib.suppress(Exception):
                await racer
        await foreman.rollback()

    answer = await integrity_error_handler(None, refused.value)  # type: ignore[arg-type]
    assert answer.status_code == 409
    assert json.loads(answer.body) == {
        "detail": "Картку цієї людини щойно об’єднано з іншою або видалено - оновіть сторінку"
    }
    async with AsyncSessionLocal() as session:
        hours = await session.execute(
            select(Attendance.hours).where(Attendance.worker_id == pair.kept.id)
        )
        assert list(hours.scalars()) == [8], "the merged mark stands, untouched"


async def test_window_1_for_an_empty_card_a_worked_hour_saved_first_refuses_the_removal(
    scratch, merge_pair
):
    pair = merge_pair
    async with AsyncSessionLocal() as foreman:
        await foreman.execute(_foremans_save(pair.shift.id, pair.removed.id, 8, pair.foreman.id))
        await foreman.commit()
    removing = scratch.session()
    actor = await _actor_in(removing, pair)

    with pytest.raises(ConflictError) as refused:
        await worker_merge.remove_empty(removing, pair.removed.id, actor)
    assert refused.value.code == "empty_refused"
    assert {"label": worker_merge.WORKED_HOURS, "count": 1} in refused.value.extra["holds"]
    await removing.rollback()
    await _nothing_written(pair)


async def test_window_2_for_an_empty_card_a_save_in_flight_refuses_the_removal_at_once(
    scratch, merge_pair
):
    pair = merge_pair
    async with AsyncSessionLocal() as session:
        session.add(
            Attendance(shift_id=pair.shift.id, worker_id=pair.removed.id, is_present=False, hours=0)
        )
        await session.commit()
    removing, foreman = scratch.session(), scratch.session()
    actor = await _actor_in(removing, pair)

    # The foreman is turning that absence into a worked hour right now.
    await foreman.execute(_foremans_save(pair.shift.id, pair.removed.id, 8, pair.foreman.id))
    try:
        with pytest.raises(ConflictError) as refused:
            await _without_waiting(worker_merge.remove_empty(removing, pair.removed.id, actor))
        assert refused.value.detail == worker_merge.BUSY
    finally:
        await foreman.commit()
        await removing.rollback()
    await _nothing_written(pair)


async def test_window_4_for_an_empty_card_a_new_mark_waits_and_is_refused_with_a_sentence(
    scratch, merge_pair
):
    pair = merge_pair
    removing, foreman = scratch.session(), scratch.session()
    actor = await _actor_in(removing, pair)
    await worker_merge.remove_empty(removing, pair.removed.id, actor)

    async def save() -> None:
        await foreman.execute(_foremans_save(pair.shift.id, pair.removed.id, 8, pair.foreman.id))
        await foreman.commit()

    racer = asyncio.create_task(save())
    try:
        await asyncio.sleep(BLOCKED)
        assert not racer.done(), "a new mark did not wait for the removal"
        await removing.commit()
        with pytest.raises(IntegrityError) as refused:
            await racer
    finally:
        if not racer.done():
            await removing.rollback()
            with contextlib.suppress(Exception):
                await racer
        await foreman.rollback()
    name = getattr(getattr(refused.value.orig, "diag", None), "constraint_name", None)
    assert name == "attendances_worker_id_fkey"


# -- «ДЛ-1b» round 2: the act never waits, anywhere (P-159 R1) ----------------
#
# The first two statements are NOWAIT; a later one can still meet a row a
# foreman's save holds. Each case below is a lock cycle that PostgreSQL would
# break with 40P01 — and the victim could be the foreman. Under
# `never_waits` the act's own `lock_timeout` fires first and it withdraws.


async def test_the_act_timeout_stays_below_the_servers_deadlock_timeout(scratch):
    session = scratch.session()
    shown = (await session.execute(text("SHOW deadlock_timeout"))).scalar_one()
    await session.rollback()

    def ms(value: str) -> float:
        for unit, factor in (("ms", 1), ("s", 1000), ("min", 60000)):
            if value.endswith(unit):
                return float(value[: -len(unit)]) * factor
        return float(value)

    assert ms(worker_merge.ACT_LOCK_TIMEOUT) < ms(shown)


async def test_the_acts_lock_timeout_ends_with_its_transaction_on_the_same_connection(
    merge_pair,
):
    """`SET LOCAL`: the next transaction on the very same connection — what a
    pooled connection hands the next request — waits by the server's default."""
    pair = merge_pair
    await _mark(pair, pair.removed, 8)
    async with AsyncSessionLocal() as probe:
        default = (await probe.execute(text("SHOW lock_timeout"))).scalar_one()
    async with engine.connect() as conn:
        session = AsyncSession(bind=conn, expire_on_commit=False)
        pid = (await session.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        actor = await _actor_in(session, pair)
        seen = await worker_merge.preview(session, pair.removed.id, pair.kept.id, actor)
        await worker_merge.merge(session, pair.removed.id, pair.kept.id, seen["digest"], actor)
        inside = (await session.execute(text("SHOW lock_timeout"))).scalar_one()
        await session.commit()
        after = (
            await session.execute(text("SELECT pg_backend_pid(), current_setting('lock_timeout')"))
        ).one()
        await session.rollback()

        # And a refusal ends it the same way: a second act on the card that is gone.
        actor = await _actor_in(session, pair)
        with pytest.raises(NotFoundError):
            await worker_merge.remove_empty(session, pair.removed.id, actor)
        await session.rollback()
        after_refusal = (await session.execute(text("SHOW lock_timeout"))).scalar_one()
        await session.rollback()
        await session.close()

    assert inside == worker_merge.ACT_LOCK_TIMEOUT
    assert tuple(after) == (pid, default)
    assert after_refusal == default


async def _backend_pid(session) -> int:
    return (await session.execute(text("SELECT pg_backend_pid()"))).scalar_one()


async def _until_blocked_by(holder: int, waiter: int, task: asyncio.Task, never: str) -> None:
    """Return once Postgres itself says `waiter` waits for a lock `holder` has.

    Asked of the database and not of the clock: how long the insert takes to
    reach the lock is the machine's speed.
    """
    blockers = text("SELECT pg_blocking_pids(:waiter)")
    async with AsyncSessionLocal() as watcher, asyncio.timeout(30):
        while holder not in (await watcher.execute(blockers, {"waiter": waiter})).scalar_one():
            assert not task.done(), never
            await asyncio.sleep(0.01)


async def _save_waits_before_the_plan(monkeypatch, merging, foreman, save) -> list[asyncio.Task]:
    """The save starts once the act holds its locks, and the act goes on once it waits for one.

    The save begins to wait first, so its own deadlock check (a second into its
    wait) meets the act's timeout (half a second into the act's) whenever the
    act comes to the save's row over half a second later, and then the SAVE is
    the victim. That is the machine's speed; these tests ask what the act does,
    so the save's check is put off for its transaction. The list holds the
    save's task once it has started.
    """
    book = await _backend_pid(foreman)
    await foreman.execute(select(func.set_config("deadlock_timeout", "60s", True)))
    racer: list[asyncio.Task] = []
    real_build_plan = worker_merge.build_plan

    async def plan_after_the_save_waits(*args, **kwargs):
        act = await _backend_pid(merging)
        racer.append(asyncio.create_task(save()))
        await _until_blocked_by(act, book, racer[0], "the save did not wait on the act's lock")
        return await real_build_plan(*args, **kwargs)

    monkeypatch.setattr(worker_merge, "build_plan", plan_after_the_save_waits)
    return racer


async def test_r1a_a_save_that_deleted_the_reset_makes_the_act_withdraw_not_deadlock(
    scratch, merge_pair, monkeypatch
):
    """R has a director's reset today. A live save for R deletes the reset row
    first (`write_attendance_row`), then inserts the mark — which waits on the
    act's lock on R; the act's set-aside DELETE waits on the reset row the
    save already deleted. The act gives up; the save then goes through."""
    pair = merge_pair
    async with AsyncSessionLocal() as session:
        session.add(
            AttendanceReset(
                worker_id=pair.removed.id, work_date=today_kyiv(), reset_by_name="Директор"
            )
        )
        await session.commit()
    merging, foreman = scratch.session(), scratch.session()
    actor = await _actor_in(merging, pair)
    seen = await worker_merge.preview(merging, pair.removed.id, pair.kept.id, actor)
    await merging.rollback()

    await foreman.execute(
        delete(AttendanceReset).where(
            AttendanceReset.worker_id == pair.removed.id,
            AttendanceReset.work_date == today_kyiv(),
        )
    )

    async def save() -> None:
        await foreman.execute(_foremans_save(pair.shift.id, pair.removed.id, 7, pair.foreman.id))
        await foreman.commit()

    racer = await _save_waits_before_the_plan(monkeypatch, merging, foreman, save)
    actor = await _actor_in(merging, pair)
    try:
        with pytest.raises(ConflictError) as refused:
            await _without_waiting(
                worker_merge.merge(merging, pair.removed.id, pair.kept.id, seen["digest"], actor)
            )
        assert refused.value.code == "merge_busy"
        assert refused.value.detail == worker_merge.BUSY
        await merging.rollback()
        await asyncio.wait_for(racer[0], timeout=10)
    finally:
        for task in racer:
            if not task.done():
                task.cancel()
        await merging.rollback()
    await _nothing_written(pair)
    async with AsyncSessionLocal() as session:
        mark = await session.execute(
            select(Attendance.hours, Attendance.edited_by_id).where(
                Attendance.worker_id == pair.removed.id
            )
        )
        assert [tuple(m) for m in mark] == [(7, pair.foreman.id)]


async def test_r1b_a_new_kept_mark_in_the_index_makes_the_act_withdraw_not_deadlock(
    scratch, merge_pair, monkeypatch
):
    """The foreman's book puts a new (S, K) row in the unique index; its
    foreign-key check then waits on the act's lock on K, while the act's move
    of R's mark onto (S, K) waits on that index entry. The act gives up."""
    pair = merge_pair
    await _mark(pair, pair.removed, 8)
    merging, foreman = scratch.session(), scratch.session()
    actor = await _actor_in(merging, pair)
    seen = await worker_merge.preview(merging, pair.removed.id, pair.kept.id, actor)
    await merging.rollback()

    async def save() -> None:
        await foreman.execute(_foremans_save(pair.shift.id, pair.kept.id, 6, pair.foreman.id))
        await foreman.commit()

    # The save waits on K for its foreign-key check, which runs after the row is
    # in the unique index: once it is blocked by the act, it sits in that index.
    racer = await _save_waits_before_the_plan(monkeypatch, merging, foreman, save)
    actor = await _actor_in(merging, pair)
    try:
        with pytest.raises(ConflictError) as refused:
            await _without_waiting(
                worker_merge.merge(merging, pair.removed.id, pair.kept.id, seen["digest"], actor)
            )
        assert refused.value.detail == worker_merge.BUSY
        await merging.rollback()
        await asyncio.wait_for(racer[0], timeout=10)
    finally:
        for task in racer:
            if not task.done():
                task.cancel()
        await merging.rollback()
    await _nothing_written(pair)
    async with AsyncSessionLocal() as session:
        marks = await session.execute(
            select(Attendance.worker_id, Attendance.hours, Attendance.edited_by_id)
            .where(Attendance.shift_id == pair.shift.id)
            .order_by(Attendance.worker_id)
        )
        assert sorted(tuple(m) for m in marks) == sorted(
            [(pair.kept.id, 6, pair.foreman.id), (pair.removed.id, 8, pair.foreman.id)]
        )


USAGE_COLUMNS = (
    "questions",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "web_searches",
)


async def test_two_askers_at_the_last_search_of_the_day_get_one_answer(
    scratch, tmp_path, monkeypatch
):
    """«ПМ-2c» (P-197 D3): the day's search cap holds under two askers at once.

    Each asker's own lock is his alone, and the day's count moves only when an
    answer ends, so both used to read «one search left» and both got an
    answer that may search three times. Here the plant has spent all but one
    search: the first asker is accepted and holds the plant-wide lock with
    his answer stored and uncommitted, the second is started and asserted to
    be blocked, and once the first commits the second counts that pending
    answer as three searches and is refused with the limit's sentence.
    """
    key = tmp_path / "anthropic_api_key"
    key.write_text("test-placeholder\n", encoding="utf-8")
    monkeypatch.setattr(assistant, "KEY_FILE", key)

    today = today_kyiv()
    async with AsyncSessionLocal() as session:
        kept = (
            await session.execute(select(AssistantUsageDay).where(AssistantUsageDay.day == today))
        ).scalar_one_or_none()
        before = None if kept is None else {name: getattr(kept, name) for name in USAGE_COLUMNS}
        await assistant_settings.add_usage(session, web_searches=4)
        askers = [
            Worker(
                full_name=f"Питач {uuid_hex()}",
                unique_code=f"A{uuid_hex()}",
                system_role="super_admin",
            )
            for _ in range(2)
        ]
        session.add_all(askers)
        await session.commit()
        cap = await assistant_settings.searches_today(session) + 1
        for asker in askers:
            await session.refresh(asker)
    scratch.track(*askers)

    async def web_settings(_db: AsyncSession) -> assistant_settings.Settings:
        return assistant_settings.Settings(web_search_enabled=True, web_searches_per_day=cap)

    monkeypatch.setattr(assistant_settings, "load", web_settings)

    first, second = scratch.session(), scratch.session()
    racer = None
    try:
        *_, searches = await assistant.ask(
            first, askers[0], "Струм 21700?", None, assistant_tools.SOURCE_WEB, "everyday"
        )
        assert searches == 1

        racer = asyncio.create_task(
            assistant.ask(
                second, askers[1], "Струм 18650?", None, assistant_tools.SOURCE_WEB, "everyday"
            )
        )
        await asyncio.sleep(BLOCKED)
        assert not racer.done(), "the second asker never waited for the plant's search lock"

        await first.commit()
        with pytest.raises(ConflictError) as refused:
            await racer
        assert refused.value.code == "web_limit"
        assert refused.value.detail == assistant.WEB_LIMIT
        await second.rollback()
    finally:
        if racer is not None and not racer.done():
            await first.rollback()
            with contextlib.suppress(Exception):
                await racer
        # The askers' threads go with them (CASCADE); the day's usage row is
        # put back as it was, or removed if this test made it.
        async with AsyncSessionLocal() as cleaner:
            if before is None:
                await cleaner.execute(
                    delete(AssistantUsageDay).where(AssistantUsageDay.day == today)
                )
            else:
                await cleaner.execute(
                    update(AssistantUsageDay).where(AssistantUsageDay.day == today).values(**before)
                )
            await cleaner.commit()


async def test_two_scans_at_the_eleventh_cannot_both_be_the_twelfth(scratch, committed_foreman):
    """
    A truck with eleven waybill scans in all, one live: two uploads at once («ЗВ-16»).

    A scan taken off keeps its bytes for good, so a truck carries twelve in
    all. The count runs under the order's row lock, so the second upload
    waits, counts twelve and is told why; a count read before the lock would
    have let both through.
    """
    pdf = b"%PDF-1.4\n%%EOF\n"
    async with AsyncSessionLocal() as setup:
        order = ProductionOrder(order_number=f"ORD-RACE-{uuid_hex()}", customer="ТОВ «Гонка»")
        setup.add(order)
        await setup.flush()
        truck = ProductionOrderTruck(order_id=order.id, number=1, sent_at=now_kyiv())
        setup.add(truck)
        await setup.flush()
        for n in range(11):
            off = n < 10
            setup.add(
                ProductionOrderFile(
                    order_id=order.id,
                    truck_id=truck.id,
                    kind="waybill",
                    filename=f"{n}.pdf",
                    content_type="application/pdf",
                    size_bytes=len(pdf),
                    sha256="a" * 64,
                    data=pdf,
                    voided_at=now_kyiv() if off else None,
                    voided_by_name=committed_foreman.full_name if off else None,
                    void_reason="Не та накладна" if off else None,
                )
            )
        await setup.commit()
        order_id, truck_id = order.id, truck.id

    holder, racer_session = scratch.session(), scratch.session()
    try:
        await holder.execute(
            select(ProductionOrder).where(ProductionOrder.id == order_id).with_for_update()
        )

        def upload(session, name):
            return order_service.add_truck_file(
                session, order_id, truck_id, committed_foreman, filename=name, data=pdf
            )

        racer = asyncio.create_task(upload(racer_session, "racer.pdf"))
        await asyncio.sleep(BLOCKED)
        assert not racer.done(), "the second upload never had to wait"

        await upload(holder, "holder.pdf")

        with pytest.raises(ConflictError) as refused:
            await racer
        assert refused.value.status_code == 409
        assert refused.value.detail == order_service.TRUCK_FILES_SPENT
        await racer_session.rollback()

        async with AsyncSessionLocal() as reader:
            names = (
                (
                    await reader.execute(
                        select(ProductionOrderFile.filename).where(
                            ProductionOrderFile.truck_id == truck_id
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert len(names) == 12
        assert "holder.pdf" in names and "racer.pdf" not in names
    finally:
        await racer_session.rollback()
        await holder.rollback()
        async with AsyncSessionLocal() as cleaner:
            # The trucks and the files go with the order (CASCADE).
            await cleaner.execute(delete(ProductionOrder).where(ProductionOrder.id == order_id))
            await cleaner.execute(
                delete(AdminActionLog).where(
                    AdminActionLog.admin_name == committed_foreman.full_name
                )
            )
            await cleaner.commit()
