"""
remove_worker after owner decisions D-3/D-4: the schema owns what deletion means.

The old implementation deleted the foreman's shifts by hand, and the shift
CASCADE took the whole crew's timesheet and output with it -- ten people's
records died because one person left. It also caught every exception and
answered an anonymous 500 with nothing in the log (A-30). These tests pin the
new contract: shifts are orphaned, crew rows survive, and the reports still
see all of it.
"""

from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy.future import select

from database.models import AdminActionLog, Attendance, PrintLog, Shift, Worker, WorkLog
from services import payments
from services.admin_service import get_daily_shift_data, remove_worker

pytestmark = pytest.mark.db


@pytest.fixture
async def crew_shift(db, make_worker, make_shift):
    """A closed shift with one crew member's timesheet row and output row."""
    boss = await make_worker(role="super_admin")
    foreman = await make_worker(role="sub_admin", full_name="Бригадир Звільнюваний")
    crew = await make_worker(role="worker", full_name="Робітник Вцілілий")
    shift = await make_shift(foreman, status="closed")

    db.add(Attendance(shift_id=shift.id, worker_id=crew.id, is_present=True, hours=9, minutes=0))
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=crew.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=5,
            time_period="MORNING",
            is_defect=False,
        )
    )
    await db.flush()
    return boss, foreman, crew, shift


async def test_deleting_a_foreman_orphans_the_shift_and_keeps_the_crew(db, crew_shift):
    boss, foreman, crew, shift = crew_shift
    # Plain values up front: expire_all() below empties the held instances, and
    # a later attribute access would lazy-load synchronously (MissingGreenlet).
    foreman_name, crew_id, shift_id = foreman.full_name, crew.id, shift.id

    await remove_worker(db, foreman.id, boss)
    # expire_on_commit=False keeps pre-delete attribute values; the SET NULL
    # happened in the database, so re-read from there.
    db.expire_all()

    survivor = (await db.execute(select(Shift).where(Shift.id == shift_id))).scalar_one_or_none()
    assert survivor is not None, "зміна мала осиротіти, а не зникнути"
    assert survivor.foreman_id is None

    atts = (
        (await db.execute(select(Attendance).where(Attendance.shift_id == shift_id)))
        .scalars()
        .all()
    )
    assert [a.worker_id for a in atts] == [crew_id], "табель бригади мав вціліти"

    logs = (await db.execute(select(WorkLog).where(WorkLog.shift_id == shift_id))).scalars().all()
    assert [wl.worker_id for wl in logs] == [crew_id], "виробіток бригади мав вціліти"

    audit = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Видалення")))
        .scalars()
        .all()
    )
    assert any(foreman_name in entry.description for entry in audit), (
        "видалення мало лишити слід у журналі дій"
    )


async def test_the_orphaned_shift_still_reaches_the_daily_export(db, crew_shift):
    boss, foreman, crew, shift = crew_shift
    crew_name, shift_date = crew.full_name, shift.date

    await remove_worker(db, foreman.id, boss)
    db.expire_all()

    attendance, logs = await get_daily_shift_data(db, shift_date)

    names = {row["Працівник"] for row in attendance}
    assert crew_name in names, "явка бригади зникла зі звіту разом із бригадиром"
    assert any(r["Працівник"] == crew_name for r in logs), (
        "виробіток бригади зник зі звіту разом із бригадиром"
    )


async def test_deleting_a_crew_worker_keeps_their_hours(db, crew_shift):
    """
    The service path must match the schema's promise (D-3): no manual
    delete(Attendance) sneaking back in front of the SET NULL rule.
    """
    boss, _foreman, crew, shift = crew_shift
    crew_id, shift_id = crew.id, shift.id
    db.add(PrintLog(worker_id=crew_id, role="solderer", amount=3))
    await db.flush()
    # The day has to be settled before the card can go: see the debt guard
    # below. What this test is about starts after that.
    await payments.pay_days(db, crew_id, [shift.date], Decimal(180), Decimal(150), boss)

    await remove_worker(db, crew_id, boss)
    db.expire_all()

    atts = (
        (await db.execute(select(Attendance).where(Attendance.shift_id == shift_id)))
        .scalars()
        .all()
    )
    assert len(atts) == 1, "рядок явки мав вціліти після видалення працівника"
    assert atts[0].worker_id is None

    # Print history is the one thing that does die with the worker -- by the
    # schema's CASCADE, not by a hand-written delete.
    prints = (
        (await db.execute(select(PrintLog).where(PrintLog.worker_id == crew_id))).scalars().all()
    )
    assert prints == [], "print_logs мали каскадно видалитися разом із працівником"


async def test_a_foreman_cannot_delete_management(db, make_worker):
    foreman = await make_worker(role="sub_admin")
    director = await make_worker(role="super_admin")

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, director.id, foreman)
    assert exc.value.status_code == 403


async def test_a_director_deletes_another_director(db, make_worker):
    """
    The top tier manages its own: «Директор» and «Програміст» are level, so
    either may remove the other. Before this, two directors could not correct
    each other at all — the strictly-below ladder blocked both directions.
    """
    director = await make_worker(role="super_admin", full_name="Директор Перший")
    peer = await make_worker(role="super_admin", full_name="Директор Другий")
    peer_id = peer.id

    await remove_worker(db, peer_id, director)
    db.expire_all()

    gone = (await db.execute(select(Worker).where(Worker.id == peer_id))).scalar_one_or_none()
    assert gone is None, "директор мав бути видалений"


async def test_a_director_cannot_delete_himself(db, make_worker):
    """One of the two self-guards the owner chose to keep."""
    director = await make_worker(role="super_admin")

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, director.id, director)
    assert exc.value.status_code == 400
    assert "самого себе" in exc.value.detail


async def test_a_card_with_an_unpaid_day_on_it_is_not_deleted(db, crew_shift):
    """
    Hard delete is for a card typed by mistake, and money owed says it is not
    one. The attendance survives the delete (D-3), but it pools under the
    DELETED bucket, where «Оплати» stops counting it — `month_grid` skips a
    non-int worker_id — so the debt would leave the screen with the row and
    nothing in the plant would say the man is still owed a fortnight.
    """
    boss, _foreman, crew, _shift = crew_shift
    crew_id, crew_name = crew.id, crew.full_name

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, crew_id, boss)

    assert exc.value.status_code == 409
    # The count and the repair, both named: «є борг» would send somebody
    # looking for a screen the message does not name.
    assert crew_name in exc.value.detail
    # Counted in agreeing Ukrainian, not «1 відпрацьованих неоплачених днів».
    # The number here is whatever the data says, and this is the sentence an
    # HR manager reads at the moment they are being stopped.
    assert "1 відпрацьований неоплачений день" in exc.value.detail
    assert "«Оплати»" in exc.value.detail

    db.expire_all()
    still_there = (
        await db.execute(select(Worker).where(Worker.id == crew_id))
    ).scalar_one_or_none()
    assert still_there is not None, "картку не можна було чіпати після відмови"


async def test_the_same_delete_succeeds_once_the_day_is_paid(db, crew_shift):
    """The repair the message names, taken: the receipt covers the day, the
    debt is zero, and the card goes as it always did."""
    boss, _foreman, crew, shift = crew_shift
    crew_id = crew.id

    await payments.pay_days(db, crew_id, [shift.date], Decimal(180), Decimal(150), boss)
    await remove_worker(db, crew_id, boss)
    db.expire_all()

    gone = (await db.execute(select(Worker).where(Worker.id == crew_id))).scalar_one_or_none()
    assert gone is None, "оплаченого працівника мали видалити"


async def test_the_archive_is_still_open_to_somebody_who_is_owed(db, crew_shift):
    """The guard is on the delete branch alone. Somebody leaving with a
    fortnight unsettled is the payments module's MAIN case, and archiving is
    how they leave — the row stays, so the debt column keeps answering."""
    boss, _foreman, crew, _shift = crew_shift
    crew_id = crew.id

    result = await remove_worker(db, crew_id, boss, mode="archive")

    assert result["mode"] == "archive"
    db.expire_all()
    archived = (await db.execute(select(Worker).where(Worker.id == crew_id))).scalar_one()
    assert archived.archived_at is not None
