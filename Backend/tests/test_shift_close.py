"""
Closing a shift, and re-sending the same close.

`POST /foreman/sync-shift` is the only way the foreman panel closes a shift, and
it is also the endpoint the tablet's offline queue replays. Both facts matter:
the payload it sends carries attendance and an *empty* `work_logs` list, and it
can arrive more than once for the same shift.
"""

from decimal import Decimal

import pytest
from sqlalchemy import select
from stock_helpers import shelve

from database.models import Attendance, Material, MaterialTransaction, Shift, WorkLog

pytestmark = pytest.mark.asyncio


async def _close_via_sync(client, headers, shift, worker, work_logs=None):
    """Exactly what ForemanDashboard.executeCloseShift sends."""
    return await client.post(
        "/api/v1/foreman/sync-shift",
        headers=headers,
        json={
            "shift_date": shift.date.isoformat(),
            "foreman_code": "ignored -- identity comes from the cookie",
            "attendances": [
                {"worker_id": worker.id, "is_present": True, "hours": 8, "minutes": 30}
            ],
            "work_logs": work_logs if work_logs is not None else [],
        },
    )


async def test_closing_a_shift_keeps_the_output_recorded_during_it(
    db, client, make_worker, make_shift, auth_cookie
):
    """
    The symptom: every «Виробіток» sheet came out empty again after Phase 2 had
    fixed the join that used to empty it.

    Output is written during the shift by POST /shift/{id}/log. The close then
    goes through sync-shift with `work_logs: []`, and sync-shift deleted every
    WorkLog on the shift before inserting the payload's -- of which there were
    none. So the act of closing a shift erased the shift's entire output.
    """
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)

    logged = await client.post(
        f"/api/v1/foreman/shift/{shift.id}/log",
        headers=headers,
        json={
            "worker_id": worker.id,
            "battery_name": "6СТ-190",
            "task_type": "Паяння",
            "amount": 40,
            "time_period": "MORNING",
        },
    )
    assert logged.status_code == 200, logged.text

    response = await _close_via_sync(client, headers, shift, worker)
    assert response.status_code == 200, response.text

    surviving = (
        (await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))).scalars().all()
    )
    assert len(surviving) == 1, "closing the shift deleted the output recorded during it"
    assert surviving[0].amount == 40


async def test_closing_a_shift_records_the_attendance(
    db, client, make_worker, make_shift, auth_cookie
):
    """The close must still do its actual job -- guards the fix above."""
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")

    response = await _close_via_sync(client, auth_cookie(foreman), shift, worker)
    assert response.status_code == 200, response.text

    att = (
        await db.execute(
            select(Attendance).where(
                Attendance.shift_id == shift.id, Attendance.worker_id == worker.id
            )
        )
    ).scalar_one()
    assert att.is_present is True
    assert (att.hours, att.minutes) == (8, 30)

    await db.refresh(shift)
    assert shift.status == "closed"
    assert shift.submitted_at is not None


async def test_a_payload_carrying_output_replaces_the_shifts_output(
    db, client, make_worker, make_shift, auth_cookie
):
    """
    The offline case, which is what the delete existed for: a tablet that was
    offline all shift replays the whole shift at once, and its payload is
    authoritative. Replaying it must not append a second copy of every row.
    """
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)

    logs = [
        {
            "worker_id": worker.id,
            "battery_name": "6СТ-190",
            "task_type": "Паяння",
            "amount": 40,
            "time_period": "MORNING",
        }
    ]

    first = await _close_via_sync(client, headers, shift, worker, work_logs=logs)
    assert first.status_code == 200, first.text
    second = await _close_via_sync(client, headers, shift, worker, work_logs=logs)
    assert second.status_code == 200, second.text

    surviving = (
        (await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))).scalars().all()
    )
    assert len(surviving) == 1, "the replay duplicated the shift's output"
    assert surviving[0].amount == 40


async def test_replaying_a_sync_does_not_deduct_stock_twice(
    db, client, make_worker, make_shift, auth_cookie
):
    """
    The symptom: warehouse stock drifting down with no matching production.

    A payload that carries output deducts material for it. The tablet's queue
    keeps a report and retries it every 30 s whenever the *response* was lost --
    which is the normal failure on factory Wi-Fi, and says nothing about whether
    the server committed. Each retry deducted the same material again, and wrote
    a second AUTO_SPEND row, so the audit trail agreed with the wrong number.
    """
    from database.models import BatteryConfig, BatterySpec

    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    headers = auth_cookie(foreman)

    material = Material(name=f"Свинець {shift.id}", unit="кг", current_stock=Decimal("1000"))
    db.add(material)
    # «Ж-4e»: a bill of material belongs to a card, and the book finds it by
    # the name the report carries.
    card = BatteryConfig(name=f"6СТ-190-{shift.id}", norm=1)
    db.add(card)
    await db.flush()
    await shelve(db, material)
    db.add(BatterySpec(battery_id=card.id, material_id=material.id, quantity_per_unit=Decimal("2")))
    await db.flush()

    logs = [
        {
            "worker_id": worker.id,
            "battery_name": card.name,
            "task_type": "Збірка",
            "amount": 10,
            "time_period": "MORNING",
        }
    ]

    for _ in range(3):
        response = await _close_via_sync(client, headers, shift, worker, work_logs=logs)
        assert response.status_code == 200, response.text

    await db.refresh(material)
    # Exactly, not approximately. This assertion used to need pytest.approx
    # because the column was double precision and the write-off compared two
    # roundings of the same number; that is also why the code needed
    # STOCK_EPSILON. Both are gone.
    assert material.current_stock == Decimal("980"), (
        "10 batteries × 2 kg is 20 kg of lead, however many times the report arrives"
    )

    spends = (
        (
            await db.execute(
                select(MaterialTransaction).where(MaterialTransaction.material_id == material.id)
            )
        )
        .scalars()
        .all()
    )
    assert sum(t.amount for t in spends) == Decimal("-20")


async def test_a_shift_still_closes_when_the_shelf_cannot_cover_its_output(
    db, client, make_worker, make_shift, auth_cookie
):
    """
    Payroll must not be lost over a warehouse record.

    Stock cannot go below zero -- the column says so now, not just the service.
    But the write-off runs inside the request that closes the shift, and that
    request is also carrying the shift's attendance. An IntegrityError from the
    constraint would abort the whole transaction, so a shop that had produced
    more than its recorded stock allows would lose the day's timesheet.

    So the write-off skips the material it cannot cover, loudly in the log, and
    leaves the shift under-charged. The next sync of the same report tries again,
    which is the right outcome once the shelf has been restocked.
    """
    from database.models import BatteryConfig, BatterySpec

    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")

    material = Material(name=f"Свинець дефіцит {shift.id}", unit="кг", current_stock=Decimal("5"))
    db.add(material)
    card = BatteryConfig(name=f"6СТ-190-{shift.id}", norm=1)
    db.add(card)
    await db.flush()
    await shelve(db, material)
    db.add(BatterySpec(battery_id=card.id, material_id=material.id, quantity_per_unit=Decimal("2")))
    await db.flush()

    response = await _close_via_sync(
        client,
        auth_cookie(foreman),
        shift,
        worker,
        work_logs=[
            {
                "worker_id": worker.id,
                "battery_name": card.name,
                "task_type": "Збірка",
                "amount": 10,
                "time_period": "MORNING",
            }
        ],
    )
    assert response.status_code == 200, response.text

    await db.refresh(shift)
    assert shift.status == "closed", "the shift did not close"

    # Filtered to the payload's worker: the sync also writes the foreman's own
    # auto-presence row (is_auto_self), which is not the timesheet under test.
    attendance = (
        (
            await db.execute(
                select(Attendance).where(
                    Attendance.shift_id == shift.id, Attendance.worker_id == worker.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(attendance) == 1 and attendance[0].hours == 8, "the timesheet was lost"

    await db.refresh(material)
    assert material.current_stock == Decimal("5"), "stock moved when it could not cover the output"

    spends = (
        (
            await db.execute(
                select(MaterialTransaction).where(MaterialTransaction.material_id == material.id)
            )
        )
        .scalars()
        .all()
    )
    assert spends == [], "a write-off was recorded that never happened"


async def test_a_foreman_cannot_close_another_foremans_shift(
    db, client, make_worker, make_shift, auth_cookie
):
    """
    sync-shift keys the shift on (date, authenticated foreman), so a second
    foreman syncing the same date must get their own shift rather than writing
    into someone else's timesheet.
    """
    mine = await make_worker("sub_admin")
    theirs = await make_worker("sub_admin")
    worker = await make_worker("worker")
    their_shift = await make_shift(theirs, status="draft")

    response = await _close_via_sync(client, auth_cookie(mine), their_shift, worker)
    assert response.status_code == 200, response.text

    await db.refresh(their_shift)
    assert their_shift.status == "draft", "someone else's shift was closed"

    my_shifts = (
        (
            await db.execute(
                select(Shift).where(Shift.foreman_id == mine.id, Shift.date == their_shift.date)
            )
        )
        .scalars()
        .all()
    )
    assert len(my_shifts) == 1 and my_shifts[0].status == "closed"
