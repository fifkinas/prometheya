"""
Once a day is exported, nobody rewrites its timesheet.

`assert_can_edit_shift` freezes a submitted shift everywhere a foreman touches
it, but the four director-side attendance writers went straight to the rows and
never looked at `Shift.status`. So any VIEW_ALL_LOGS holder — which includes
every foreman — could rewrite payroll for a day whose report had already been
uploaded to Drive and paid from. The file on Drive and the database then
disagreed, with nothing to say which was right.

The guard is one query (`_assert_day_not_exported`) placed in all four; these
tests pin each of them, and pin that an ordinary closed day is still editable —
correcting yesterday's mark before the 17:40 export is normal work.

The freeze is no longer permanent: CORRECT_EXPORTED_DAY can unlock the day, with a
written reason, and re-export it afterwards as a numbered correction. The tests
for that live here too, because "frozen" and "how it thaws" are one rule.
"""

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import Attendance

pytestmark = pytest.mark.asyncio

EXPORTED_DETAIL_FRAGMENT = "вже зведено"


async def _open_panel(client, headers):
    resp = await client.get("/api/v1/foreman/shift/current", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _mark_row_for(db, worker_id) -> Attendance:
    res = await db.execute(select(Attendance).where(Attendance.worker_id == worker_id))
    return res.scalars().first()


async def _export_the_day(db, shift_id):
    from database.models import Shift

    res = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res.scalar_one()
    shift.status = "exported"
    await db.flush()


async def test_single_row_override_is_refused_on_an_exported_day(
    db, client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    mark = await _mark_row_for(db, worker.id)
    await _export_the_day(db, state["shift_id"])

    resp = await client.put(
        f"/api/v1/director/attendance/{mark.id}/override",
        headers=auth_cookie(director),
        json={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "truancy"},
    )
    assert resp.status_code == 409, resp.text
    assert EXPORTED_DETAIL_FRAGMENT in resp.json()["detail"]

    await db.refresh(mark)
    assert mark.is_present is True, "the override rewrote a day that was already paid out"


async def test_day_override_is_refused_on_an_exported_day(db, client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=auth_cookie(director),
        json={
            "worker_id": worker.id,
            "target_date": today_kyiv().isoformat(),
            "is_present": False,
            "hours": 0,
            "minutes": 0,
        },
    )
    assert resp.status_code == 409, resp.text
    assert EXPORTED_DETAIL_FRAGMENT in resp.json()["detail"]


async def test_worker_reset_is_refused_on_an_exported_day(db, client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.post(
        "/api/v1/director/attendance/reset",
        headers=auth_cookie(director),
        json={"worker_id": worker.id, "target_date": today_kyiv().isoformat()},
    )
    assert resp.status_code == 409, resp.text

    assert await _mark_row_for(db, worker.id) is not None, (
        "the reset erased marks that an uploaded report was built from"
    )


async def test_day_reset_is_refused_on_an_exported_day(db, client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.post(
        "/api/v1/director/attendance/reset-day",
        headers=auth_cookie(director),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert resp.status_code == 409, resp.text


async def test_a_closed_day_is_still_editable(db, client, make_worker, auth_cookie):
    """The guard names `exported` only. Correcting a mark on a closed shift
    before the 17:40 export is exactly what the override is for."""
    from database.models import Shift

    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    mark = await _mark_row_for(db, worker.id)

    res = await db.execute(select(Shift).where(Shift.id == state["shift_id"]))
    res.scalar_one().status = "closed"
    await db.flush()

    resp = await client.put(
        f"/api/v1/director/attendance/{mark.id}/override",
        headers=auth_cookie(director),
        json={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "truancy"},
    )
    assert resp.status_code == 200, resp.text

    await db.refresh(mark)
    assert mark.is_present is False


async def test_unlocking_the_day_makes_the_timesheet_writable_again(
    db, client, make_worker, auth_cookie
):
    """The way out of the freeze, and the reason it exists.

    Until the unlock endpoint there was none: an exported day refused every
    write path here and reopen_shift refused the foremen, so a mistake spotted
    after 17:40 could only be undone with an UPDATE typed into the database.
    """
    from database.models import Shift

    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    state = await _open_panel(client, auth_cookie(foreman))
    mark = await _mark_row_for(db, worker.id)
    await _export_the_day(db, state["shift_id"])

    unlock = await client.post(
        f"/api/v1/director/timesheet/{today_kyiv().isoformat()}/reopen",
        headers=auth_cookie(director),
        json={"reason": "переплутано години у двох працівників"},
    )
    assert unlock.status_code == 200, unlock.text

    res = await db.execute(select(Shift).where(Shift.id == state["shift_id"]))
    shift = res.scalar_one()
    await db.refresh(shift)
    # Back to `closed`, not `draft`: the data was submitted and only needs
    # correcting, and demoting it would make every foreman resubmit.
    assert shift.status == "closed"
    assert shift.reopened_at is not None

    resp = await client.put(
        f"/api/v1/director/attendance/{mark.id}/override",
        headers=auth_cookie(director),
        json={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "truancy"},
    )
    assert resp.status_code == 200, resp.text
    await db.refresh(mark)
    assert mark.is_present is False


async def test_unlocking_a_day_that_was_never_exported_is_refused(
    db, client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    await _open_panel(client, auth_cookie(foreman))

    resp = await client.post(
        f"/api/v1/director/timesheet/{today_kyiv().isoformat()}/reopen",
        headers=auth_cookie(director),
        json={"reason": "просто так"},
    )
    assert resp.status_code == 409, resp.text


async def test_a_foreman_cannot_unlock_a_day(db, client, make_worker, auth_cookie):
    """CORRECT_EXPORTED_DAY only («Х-9»). A foreman's own shift is a different endpoint."""
    foreman = await make_worker("sub_admin")
    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.post(
        f"/api/v1/director/timesheet/{today_kyiv().isoformat()}/reopen",
        headers=auth_cookie(foreman),
        json={"reason": "хочу виправити"},
    )
    assert resp.status_code == 403, resp.text


async def test_unlocking_demands_a_written_reason(db, client, make_worker, auth_cookie):
    """It goes into the action log verbatim; an empty one records nothing."""
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.post(
        f"/api/v1/director/timesheet/{today_kyiv().isoformat()}/reopen",
        headers=auth_cookie(director),
        json={"reason": ""},
    )
    assert resp.status_code == 422, resp.text


async def test_one_exported_shift_freezes_the_whole_date(db, client, make_worker, auth_cookie):
    """Several foremen own separate shifts per date and the export merges them,
    so a single exported row means the date's report is out — the other
    foremen's shifts are frozen with it."""
    foreman_a = await make_worker("sub_admin")
    foreman_b = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    state_a = await _open_panel(client, auth_cookie(foreman_a))
    await _open_panel(client, auth_cookie(foreman_b))
    # Only A's shift is exported; B's is still draft.
    await _export_the_day(db, state_a["shift_id"])

    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=auth_cookie(director),
        json={
            "worker_id": worker.id,
            "target_date": today_kyiv().isoformat(),
            "is_present": True,
            "hours": 12,
            "minutes": 0,
        },
    )
    assert resp.status_code == 409, resp.text


# --- «Х-9»: one confirmed press after the day has gone to Drive -------------


def _day_override(worker_id: int, **extra) -> dict:
    return {
        "worker_id": worker_id,
        "target_date": today_kyiv().isoformat(),
        "is_present": True,
        "hours": 6,
        "minutes": 30,
        **extra,
    }


@pytest.fixture
def started(monkeypatch):
    """The background re-export, recorded instead of run: it opens its own
    session, which cannot see this test's transaction."""
    from services import exported_day

    calls: list[tuple] = []
    monkeypatch.setattr(
        exported_day,
        "start_correction_export",
        lambda work_date, actor_name, revision: calls.append((work_date, actor_name, revision)),
    )
    return calls


async def test_somebody_without_the_right_is_told_who_can(db, client, make_worker, auth_cookie):
    """HR rewrites marks on an ordinary day and never a shipped one."""
    foreman = await make_worker("sub_admin")
    hr = await make_worker("hr")
    worker = await make_worker("worker")
    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=auth_cookie(hr),
        json=_day_override(worker.id, confirm_correction=True, reason="помилка в годинах"),
    )
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert "code" not in body
    assert body["detail"] == (
        f"Табель за {today_kyiv():%d.%m.%Y} вже зведено. Зміну після зведення вносить "
        "директор, керівник зміни або програміст з картки людини"
    )


async def test_a_holder_without_confirmation_gets_the_consequences(
    db, client, make_worker, auth_cookie, started
):
    from database.models import DayExport, Shift

    foreman = await make_worker("sub_admin")
    lead = await make_worker("shift_lead")
    worker = await make_worker("worker")
    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])
    db.add(
        DayExport(
            work_date=today_kyiv(),
            revision=1,
            file_name="Табель.xlsx",
            drive_link="https://drive.example/1",
        )
    )
    await db.flush()

    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=auth_cookie(lead),
        json=_day_override(worker.id),
    )
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "day_exported"
    assert EXPORTED_DETAIL_FRAGMENT in body["detail"]
    assert body["revision"] == 1 and body["next_revision"] == 2
    assert body["triggered_by_name"] is None
    assert body["exported_at"] is not None
    assert body["files"] == [{"name": "Табель.xlsx", "link": "https://drive.example/1"}]
    assert body["before"] == {"is_present": True, "hours": 9, "minutes": 0}
    assert body["after"] == {"is_present": True, "hours": 6, "minutes": 30}
    assert started == [], "nothing may start before the press is confirmed"

    shift = (await db.execute(select(Shift).where(Shift.id == state["shift_id"]))).scalar_one()
    await db.refresh(shift)
    assert shift.status == "exported"


async def _pay_pair_for(db, client, make_worker, auth_cookie, **lead_kwargs):
    """The 409 a «Керівник зміни» gets for a rated worker on a shipped day."""
    foreman = await make_worker("sub_admin")
    lead = await make_worker("shift_lead", **lead_kwargs)
    worker = await make_worker("worker", hourly_rate=150)
    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=auth_cookie(lead),
        json=_day_override(worker.id),
    )
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "day_exported"
    return body


async def test_the_pay_pair_reaches_a_holder_of_export_salary(
    db, client, make_worker, auth_cookie, started
):
    body = await _pay_pair_for(db, client, make_worker, auth_cookie)

    assert body["pay_before"] > body["pay_after"] > 0


async def test_the_pay_pair_is_left_out_without_export_salary(
    db, client, make_worker, auth_cookie, started
):
    """«Р-27m» review: `correct_exported_day` does not imply the payroll right."""
    body = await _pay_pair_for(
        db, client, make_worker, auth_cookie, revoked_permissions=["export_salary"]
    )

    assert "pay_before" not in body
    assert "pay_after" not in body
    # The marks themselves are the correction's subject, not the money.
    assert body["before"] == {"is_present": True, "hours": 9, "minutes": 0}
    assert body["after"] == {"is_present": True, "hours": 6, "minutes": 30}


async def test_a_short_reason_is_refused_in_words(db, client, make_worker, auth_cookie, started):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")
    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=auth_cookie(director),
        json=_day_override(worker.id, confirm_correction=True, reason="ой"),
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == "Вкажіть причину зміни після зведення"
    assert started == []


async def test_the_confirmed_press_unlocks_writes_and_starts_the_correction(
    db, client, make_worker, auth_cookie, started
):
    from database.models import AdminActionLog, Shift

    foreman = await make_worker("sub_admin")
    programmer = await make_worker("programmer")
    worker = await make_worker("worker")
    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=auth_cookie(programmer),
        json=_day_override(
            worker.id, confirm_correction=True, reason="переплутано години у двох людей"
        ),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["message"] == (
        "Явку перезаписано; корекція №1 формується - файл з’явиться на Drive за хвилину, "
        "керівники отримають повідомлення"
    )

    shift = (await db.execute(select(Shift).where(Shift.id == state["shift_id"]))).scalar_one()
    await db.refresh(shift)
    assert shift.status == "closed"
    assert shift.reopened_at is not None

    mark = await _mark_row_for(db, worker.id)
    await db.refresh(mark)
    assert (mark.hours, mark.minutes, mark.locked_at is not None) == (6, 30, True)

    journal = (
        (
            await db.execute(
                select(AdminActionLog.action_type, AdminActionLog.description).where(
                    AdminActionLog.admin_name == programmer.full_name
                )
            )
        )
        .tuples()
        .all()
    )
    kinds = [kind for kind, _ in journal]
    assert "Табель" in kinds and "Явка" in kinds
    assert any("Причина: переплутано години у двох людей" in text for _, text in journal)
    assert started == [(today_kyiv(), programmer.full_name, 1)]


async def test_the_single_row_override_confirms_the_same_way(
    db, client, make_worker, auth_cookie, started
):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")
    state = await _open_panel(client, auth_cookie(foreman))
    mark = await _mark_row_for(db, worker.id)
    await _export_the_day(db, state["shift_id"])

    resp = await client.put(
        f"/api/v1/director/attendance/{mark.id}/override",
        headers=auth_cookie(director),
        json={
            "is_present": False,
            "hours": 0,
            "minutes": 0,
            "absence_reason": "sick",
            "confirm_correction": True,
            "reason": "лікарняний приніс пізніше",
        },
    )
    assert resp.status_code == 200, resp.text
    await db.refresh(mark)
    assert mark.is_present is False
    assert len(started) == 1


async def test_a_supervisor_in_the_foreman_panel_is_sent_to_the_card(
    db, client, make_worker, auth_cookie
):
    """The panel has no screen for the consequences, so it names the one that does."""
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")
    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])

    resp = await client.put(
        f"/api/v1/foreman/shift/{state['shift_id']}/attendance/{worker.id}",
        headers=auth_cookie(director),
        json={"is_present": False, "hours": 0, "minutes": 0},
    )
    assert resp.status_code == 409, resp.text
    assert "з картки людини" in resp.json()["detail"]


async def test_a_shift_lead_may_unlock_a_day_and_hr_may_not(db, client, make_worker, auth_cookie):
    """The unlock route moved from MANAGE_SYSTEM to CORRECT_EXPORTED_DAY («Х-9»)."""
    foreman = await make_worker("sub_admin")
    hr = await make_worker("hr")
    lead = await make_worker("shift_lead")
    state = await _open_panel(client, auth_cookie(foreman))
    await _export_the_day(db, state["shift_id"])
    url = f"/api/v1/director/timesheet/{today_kyiv().isoformat()}/reopen"

    refused = await client.post(url, headers=auth_cookie(hr), json={"reason": "хочу виправити"})
    assert refused.status_code == 403, refused.text
    allowed = await client.post(url, headers=auth_cookie(lead), json={"reason": "хочу виправити"})
    assert allowed.status_code == 200, allowed.text
