"""
What the schema does with a person's rows, and the guards on the one door left.

Since «Ш-3» (the owner, 16.10.2026: «ничего не удаляется») no door of the site
deletes a person: `remove_worker` archives, and its old hard-delete branch —
with the unpaid-days guard that stood in front of it — is gone. The schema's
own promise (owner decisions D-3/D-4) still matters, because the plant holds
rows orphaned before «Ш-3» and a row can still leave by hand outside the site:
shifts are orphaned rather than cascaded, crew rows survive, and the reports
still see all of it. The first three tests delete the row directly, as such a
hand would, and pin that promise; the rest pin the guards of the archive door.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy.future import select

from database.models import Attendance, PrintLog, Shift, Worker, WorkLog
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


async def _delete_row_by_hand(db, worker_id: int) -> None:
    """What a hand outside the site would do — no door of the site does it."""
    row = (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one()
    await db.delete(row)
    await db.flush()
    db.expire_all()


async def test_a_foreman_row_removed_by_hand_orphans_the_shift_and_keeps_the_crew(db, crew_shift):
    _boss, foreman, crew, shift = crew_shift
    crew_id, shift_id = crew.id, shift.id

    await _delete_row_by_hand(db, foreman.id)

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


async def test_the_orphaned_shift_still_reaches_the_daily_export(db, crew_shift):
    _boss, foreman, crew, shift = crew_shift
    crew_name, shift_date = crew.full_name, shift.date

    await _delete_row_by_hand(db, foreman.id)

    attendance, logs = await get_daily_shift_data(db, shift_date)

    names = {row["Працівник"] for row in attendance}
    assert crew_name in names, "явка бригади зникла зі звіту разом із бригадиром"
    assert any(r["Працівник"] == crew_name for r in logs), (
        "виробіток бригади зник зі звіту разом із бригадиром"
    )


async def test_a_crew_row_removed_by_hand_keeps_their_hours(db, crew_shift):
    """The schema's promise (D-3): attendance keeps its row with a NULL key."""
    _boss, _foreman, crew, shift = crew_shift
    crew_id, shift_id = crew.id, shift.id

    await _delete_row_by_hand(db, crew_id)

    atts = (
        (await db.execute(select(Attendance).where(Attendance.shift_id == shift_id)))
        .scalars()
        .all()
    )
    assert len(atts) == 1, "рядок явки мав вціліти після видалення рядка працівника"
    assert atts[0].worker_id is None


async def test_the_archive_door_keeps_the_print_journal(db, crew_shift):
    """«Ш-3»: the door that used to cascade `print_logs` away archives now."""
    boss, _foreman, crew, _shift = crew_shift
    crew_id = crew.id
    db.add(PrintLog(worker_id=crew_id, role="solderer", amount=3))
    await db.flush()

    result = await remove_worker(db, crew_id, boss)
    db.expire_all()

    assert result["mode"] == "archive"
    prints = (
        (await db.execute(select(PrintLog).where(PrintLog.worker_id == crew_id))).scalars().all()
    )
    assert len(prints) == 1, "журнал друку мав лишитися за архівною карткою"


async def test_a_foreman_cannot_archive_management(db, make_worker):
    foreman = await make_worker(role="sub_admin")
    director = await make_worker(role="super_admin")

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, director.id, foreman)
    assert exc.value.status_code == 403


async def test_a_director_archives_another_director(db, make_worker):
    """
    The top tier manages its own: «Директор» and «Програміст» are level, so
    either may archive the other. Before this, two directors could not correct
    each other at all — the strictly-below ladder blocked both directions.
    """
    director = await make_worker(role="super_admin", full_name="Директор Перший")
    peer = await make_worker(role="super_admin", full_name="Директор Другий")
    peer_id = peer.id

    await remove_worker(db, peer_id, director)
    db.expire_all()

    kept = (await db.execute(select(Worker).where(Worker.id == peer_id))).scalar_one()
    assert kept.archived_at is not None, "директора мали архівувати, а рядок — лишити"


async def test_a_director_cannot_archive_himself(db, make_worker):
    """One of the two self-guards the owner chose to keep."""
    director = await make_worker(role="super_admin")

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, director.id, director)
    assert exc.value.status_code == 400
    assert "самого себе" in exc.value.detail


async def test_the_archive_is_open_to_somebody_who_is_owed(db, crew_shift):
    """Somebody leaving with a fortnight unsettled is the payments module's
    MAIN case, and archiving is how they leave — the row stays, so the debt
    column keeps answering."""
    boss, _foreman, crew, _shift = crew_shift
    crew_id = crew.id

    result = await remove_worker(db, crew_id, boss, mode="archive")

    assert result["mode"] == "archive"
    db.expire_all()
    archived = (await db.execute(select(Worker).where(Worker.id == crew_id))).scalar_one()
    assert archived.archived_at is not None
