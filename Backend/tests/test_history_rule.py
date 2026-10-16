"""«Ш-3» — the history rule, site by site (the owner, 16.10.2026: «ничего не удаляется»).

Three kinds of row, three answers (`docs/database.md`, «What is never deleted»):

- **history** (something that happened) is never deleted;
- a **draft** its author has not handed in may still be removed by that author
  (fork f) — and once he has, his replay of the submit may add but not remove;
- a **dictionary** row is retired while history names it, deleted only when
  nothing does.

This file holds the sites «Ш-3» changed: the submit replayed onto a handed-in
shift, and the three dictionaries whose history references are text with no
foreign key behind them (a defect reason, a battery card — in
`test_battery_label_config.py` — and a printer).
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from core.errors import ConflictError
from core.timeutils import now_kyiv
from database.models import Attendance, DefectReason, LabelRun, Printer, Shift, WorkLog
from services import defect_service, printer_admin_service
from services.foreman_service import SUBMITTED_NO_REMOVALS

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


def _log(worker_id, amount, battery="PRO-6S3P"):
    return {
        "worker_id": worker_id,
        "battery_name": battery,
        "task_type": "Паяння",
        "amount": amount,
        "time_period": "MORNING",
        "is_defect": False,
    }


async def _sync(client, headers, day, marks, logs=()):
    """Plain ids and a date: a refused request rolls the shared session back,
    and an expired instance read afterwards would lazy-load (MissingGreenlet)."""
    return await client.post(
        "/api/v1/foreman/sync-shift",
        headers=headers,
        json={
            "shift_date": day.isoformat(),
            "foreman_code": "ignored",
            "attendances": [
                {"worker_id": w, "is_present": True, "hours": 8, "minutes": 0} for w in marks
            ],
            "work_logs": list(logs),
        },
    )


async def _set_state(db, shift_id, status, submitted=True):
    """`closed` with a `submitted_at` is what the first submit leaves."""
    shift = (await db.execute(select(Shift).where(Shift.id == shift_id))).scalar_one()
    shift.status = status
    shift.submitted_at = now_kyiv() - timedelta(minutes=5) if submitted else None
    await db.flush()


async def _marked(db, shift_id) -> set[int]:
    rows = await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == shift_id))
    return set(rows.scalars().all())


async def _output_ids(db, shift_id) -> list[int]:
    rows = await db.execute(
        select(WorkLog.id).where(WorkLog.shift_id == shift_id).order_by(WorkLog.id)
    )
    return list(rows.scalars().all())


async def _crew(make_worker, make_shift, auth_cookie, *, extra=0):
    foreman = await make_worker("sub_admin")
    crew = [(await make_worker("worker")).id for _ in range(1 + extra)]
    shift = await make_shift(foreman, status="draft")
    return auth_cookie(foreman), shift.id, shift.date, crew


# --- a handed-in shift: the replay may add, never remove ---------------------


async def test_a_replay_that_leaves_a_mark_out_of_a_handed_in_shift_is_refused(
    db, client, make_worker, make_shift, auth_cookie
):
    headers, shift_id, day, (stays, goes) = await _crew(
        make_worker, make_shift, auth_cookie, extra=1
    )
    assert (await _sync(client, headers, day, [stays, goes])).status_code == 200
    await _set_state(db, shift_id, "closed")

    res = await _sync(client, headers, day, [stays])

    assert res.status_code == 409, res.text
    assert res.json()["detail"] == "Зміну вже здано — виправлення робить керівник зміни"
    assert {stays, goes} <= await _marked(db, shift_id)


async def test_the_same_replay_after_a_lost_response_is_still_accepted(
    db, client, make_worker, make_shift, auth_cookie
):
    """The ordinary case the queue exists for: nothing removed, nothing refused,
    and the output rows keep their ids."""
    headers, shift_id, day, (crew,) = await _crew(make_worker, make_shift, auth_cookie)
    logs = [_log(crew, 5), _log(crew, 2)]
    assert (await _sync(client, headers, day, [crew], logs)).status_code == 200
    before = await _output_ids(db, shift_id)
    await _set_state(db, shift_id, "closed")

    res = await _sync(client, headers, day, [crew], logs)

    assert res.status_code == 200, res.text
    assert await _output_ids(db, shift_id) == before


async def test_a_replay_that_drops_output_from_a_handed_in_shift_is_refused(
    db, client, make_worker, make_shift, auth_cookie
):
    headers, shift_id, day, (crew,) = await _crew(make_worker, make_shift, auth_cookie)
    logs = [_log(crew, 5), _log(crew, 2)]
    assert (await _sync(client, headers, day, [crew], logs)).status_code == 200
    before = await _output_ids(db, shift_id)
    await _set_state(db, shift_id, "exported")

    res = await _sync(client, headers, day, [crew], [_log(crew, 5)])

    assert res.status_code == 409, res.text
    assert res.json()["detail"] == SUBMITTED_NO_REMOVALS
    assert await _output_ids(db, shift_id) == before


async def test_a_replay_that_adds_output_to_a_handed_in_shift_appends_it(
    db, client, make_worker, make_shift, auth_cookie
):
    headers, shift_id, day, (crew,) = await _crew(make_worker, make_shift, auth_cookie)
    assert (await _sync(client, headers, day, [crew], [_log(crew, 5)])).status_code == 200
    before = await _output_ids(db, shift_id)
    await _set_state(db, shift_id, "closed")

    res = await _sync(client, headers, day, [crew], [_log(crew, 5), _log(crew, 3)])

    assert res.status_code == 200, res.text
    after = await _output_ids(db, shift_id)
    assert after[: len(before)] == before, "the rows already handed in keep their ids"
    assert len(after) == 2


async def test_the_author_still_removes_from_a_draft(
    db, client, make_worker, make_shift, auth_cookie
):
    """Fork (f): before the hand-in it is his draft, and removal is his — the
    self-mark's `closed` without `submitted_at` («ДФ-1») counts as a draft."""
    headers, shift_id, day, (crew,) = await _crew(make_worker, make_shift, auth_cookie)
    logs = [_log(crew, 5), _log(crew, 2)]
    assert (await _sync(client, headers, day, [crew], logs)).status_code == 200
    await _set_state(db, shift_id, "closed", submitted=False)

    res = await _sync(client, headers, day, [crew], [_log(crew, 5)])

    assert res.status_code == 200, res.text
    assert len(await _output_ids(db, shift_id)) == 1


# --- dictionaries named by history as text ------------------------------------


async def test_a_defect_reason_a_record_names_is_retired_not_deleted(db, make_worker, make_shift):
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman)
    reason = await defect_service.create_defect_reason(db, "Тріщина корпусу", director)
    reason_id = reason.id
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=foreman.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=1,
            is_defect=True,
            defect_reason="Тріщина корпусу",
        )
    )
    await db.flush()

    with pytest.raises(ConflictError) as exc:
        await defect_service.delete_reason(db, reason_id, director)

    assert str(exc.value.detail) == (
        "Є записи історії з причиною браку «Тріщина корпусу» (записів: 1): "
        "виведіть її з ужитку замість видалення"
    )
    kept = await db.execute(select(DefectReason).where(DefectReason.id == reason_id))
    assert kept.scalar_one_or_none() is not None


async def test_a_printer_the_print_history_names_is_switched_off_not_deleted(db, make_worker):
    director = await make_worker("super_admin")
    db.add(
        Printer(
            code="spare_hist",
            label_uk="Запасний з історією",
            usb_serial="HIST0001",
            device_fallback="MOCK",
            width_mm=58,
            height_mm=40,
            gap_mm=3,
            darkness=12,
            speed=4,
        )
    )
    db.add(LabelRun(printer_code="spare_hist", label_kind="unit_qr", requested=1, source="phone"))
    await db.flush()

    with pytest.raises(ConflictError) as exc:
        await printer_admin_service.delete_printer(db, "spare_hist", director)

    assert str(exc.value.detail) == (
        "Є записи історії з принтером «Запасний з історією» (запусків друку: 1): "
        "вимкніть його замість видалення"
    )
    kept = await db.execute(select(Printer).where(Printer.code == "spare_hist"))
    assert kept.scalar_one_or_none() is not None


async def test_the_refusals_reach_the_client_as_409(db, client, make_worker, auth_cookie):
    """The dictionary refusal over the route, so the panel reads the sentence."""
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    reason = await defect_service.create_defect_reason(db, "Скол", director)
    shift = Shift(foreman_id=foreman.id, date=now_kyiv().date(), status="draft")
    db.add(shift)
    await db.flush()
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=foreman.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=1,
            is_defect=True,
            defect_reason="Скол",
        )
    )
    await db.flush()

    res = await client.delete(
        f"/api/v1/director/quality/reasons/{reason.id}", headers=auth_cookie(director)
    )

    assert res.status_code == 409, res.text
    assert "виведіть її з ужитку" in res.json()["detail"]


# --- the author's own removals stop at the hand-in (verified, unchanged) ------


async def test_the_author_cannot_remove_an_output_line_once_handed_in(
    db, client, make_worker, make_shift, auth_cookie
):
    headers, shift_id, day, (crew,) = await _crew(make_worker, make_shift, auth_cookie)
    assert (await _sync(client, headers, day, [crew], [_log(crew, 5)])).status_code == 200
    (log_id,) = await _output_ids(db, shift_id)

    res = await client.delete(f"/api/v1/foreman/shift/log/{log_id}", headers=headers)

    assert res.status_code == 409, res.text
    assert await _output_ids(db, shift_id) == [log_id]


async def test_the_author_cannot_take_a_mark_off_once_handed_in(
    db, client, make_worker, make_shift, auth_cookie
):
    headers, shift_id, day, (crew,) = await _crew(make_worker, make_shift, auth_cookie)
    assert (await _sync(client, headers, day, [crew])).status_code == 200

    res = await client.delete(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{crew}", headers=headers
    )

    assert res.status_code == 409, res.text
    assert crew in await _marked(db, shift_id)
