"""«ДФ-3»: a supervisor's own mark never waits in a draft (P-149, 16.11.2026).

The symptom: on 16.11.2026 the programmer marked himself on the own-mark card
while his own book held a draft with a few people he had corrected in
«Години». The row stayed in that draft (the «Х-10» rule for a crew draft),
nobody hands a programmer's book in, and the 17:40 export never saw his day.

A supervisor (rank ≥ SUPERVISOR_RANK who may mark himself) hands nobody in, so
wherever his own mark would stay in a draft it goes to the date's management
shift instead, unlocked and authored by himself. A foreman, a senior and a
group leader keep the old contract: their own mark goes with the hand-in.
These pin each road (the card, the book, the recall), the hand-in that must
never fork a second row, the exported day nothing may write into, and the
names every view gives such a row.
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select

from core.errors import AttendanceLockedError, ShiftStateError
from core.permissions import Permission
from core.role_registry import SUPERVISOR_RANK, refresh_roles
from core.schemas import AttendanceItem, AttendanceUpdate, SyncShiftRequest
from core.timeutils import now_kyiv, today_kyiv
from database.models import AdminActionLog, Attendance, Role, RolePermission, Shift
from services import director_service, own_shift, self_attendance
from services.admin_reports import _gather_consolidated_attendance
from services.export_job import _consolidate_shift_attendance
from services.foreman_service import (
    _shift_state,
    close_shift_and_notify,
    process_offline_sync,
    reopen_shift,
    upsert_attendance,
)
from services.own_shift import own_row_home
from services.worked_days import load_worked_days

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


def _mark(hours: int = 7, minutes: int = 30) -> AttendanceUpdate:
    return AttendanceUpdate(is_present=True, hours=hours, minutes=minutes)


async def _rows_of(db, worker_id: int) -> list[tuple[Attendance, Shift]]:
    """Every row of the person on today's date, with its shift."""
    res = await db.execute(
        select(Attendance, Shift)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(Shift.date == today_kyiv(), Attendance.worker_id == worker_id)
        .order_by(Attendance.id)
    )
    return [(row[0], row[1]) for row in res.all()]


async def _crew_draft(db, make_shift, make_worker, holder) -> tuple[Shift, int]:
    """The holder's own draft with one person he actually marked in «Години»."""
    crew = await make_worker("worker", specialization="welder")
    shift = await make_shift(holder)
    db.add(
        Attendance(
            shift_id=shift.id, worker_id=crew.id, is_present=True, hours=8, edited_by_id=holder.id
        )
    )
    await db.flush()
    return shift, crew.id


async def _management_shift(db, status: str = "closed") -> Shift:
    shift = Shift(date=today_kyiv(), foreman_id=None, status=status, is_management=True)
    db.add(shift)
    await db.flush()
    return shift


def _payload(holder, attendances) -> SyncShiftRequest:
    return SyncShiftRequest(
        shift_date=today_kyiv(),
        foreman_code=holder.unique_code,
        attendances=attendances,
        work_logs=[],
    )


def _item(worker_id: int, hours: int) -> AttendanceItem:
    return AttendanceItem(worker_id=worker_id, is_present=True, hours=hours, minutes=0)


# ------------------------------------------------------------------ the card


async def test_a_supervisors_card_with_a_crew_draft_lands_in_the_management_shift(
    db, make_worker, make_shift
):
    """The plant's case of 16.11: the row leaves the draft and counts at once."""
    programmer = await make_worker("programmer", can_mark_self=True)
    draft, crew_id = await _crew_draft(db, make_shift, make_worker, programmer)
    # The deploy day: a row the old rule left in the draft.
    db.add(
        Attendance(
            shift_id=draft.id,
            worker_id=programmer.id,
            is_present=True,
            hours=9,
            edited_by_id=programmer.id,
        )
    )
    await db.flush()

    state = await self_attendance.mark_own_attendance(db, programmer, _mark())

    rows = await _rows_of(db, programmer.id)
    assert len(rows) == 1
    row, shift = rows[0]
    assert shift.is_management is True and shift.status == "closed"
    assert row.locked_at is None and row.edited_by_id == programmer.id
    assert (row.hours, row.minutes) == (7, 30)
    assert state["shift_status"] == "closed" and state["crew_count"] == 0
    assert state["own_never_waits"] is True and state["draft_others"] == 1

    await db.refresh(draft)
    assert draft.status == "draft"
    crew = (
        await db.execute(
            select(Attendance).where(
                Attendance.shift_id == draft.id, Attendance.worker_id == crew_id
            )
        )
    ).scalar_one()
    assert crew.hours == 8, "the crew's marks are not touched"

    days = await load_worked_days(db, today_kyiv(), today_kyiv(), worker_ids=[programmer.id])
    assert [d.hours for d in days] == [Decimal("7.5")], "in the day's export pool"

    line = (
        await db.execute(
            select(AdminActionLog.description).where(
                AdminActionLog.action_type == "Явка",
                AdminActionLog.description.like("%перенесено з чернетки%"),
            )
        )
    ).scalar_one()
    assert line == (
        f"Власну відмітку {programmer.full_name} за {today_kyiv():%d.%m.%Y} "
        f"перенесено з чернетки #{draft.id} у корекцію керівництва"
    )


async def test_a_second_save_updates_the_same_management_row(db, make_worker, make_shift):
    director = await make_worker("super_admin", can_mark_self=True)
    await _crew_draft(db, make_shift, make_worker, director)

    await self_attendance.mark_own_attendance(db, director, _mark(7, 30))
    first = await _rows_of(db, director.id)
    state = await self_attendance.mark_own_attendance(db, director, _mark(5, 0))
    assert state["hours"] == 5, "the save answers with the row it wrote"

    rows = await _rows_of(db, director.id)
    assert len(rows) == 1
    assert rows[0][0].id == first[0][0].id
    assert rows[0][0].hours == 5


async def test_a_foremans_card_with_a_crew_draft_still_waits_in_the_draft(
    db, make_worker, make_shift
):
    """Card «В-122», option a: a foreman keeps today's contract word for word."""
    foreman = await make_worker("sub_admin", can_mark_self=True, specialization="foreman")
    draft, _ = await _crew_draft(db, make_shift, make_worker, foreman)

    state = await self_attendance.mark_own_attendance(db, foreman, _mark())

    rows = await _rows_of(db, foreman.id)
    assert [shift.id for _, shift in rows] == [draft.id]
    assert state["shift_status"] == "draft" and state["crew_count"] == 1
    assert state["own_never_waits"] is False
    assert (
        await db.execute(select(Shift.id).where(Shift.is_management.is_(True)))
    ).scalar_one_or_none() is None


async def test_own_row_home_with_two_rows_lets_the_lock_win(db, make_worker, make_shift):
    """An override writes a locked copy into the draft; the management shift
    holds an own row. Two rows of one person must not raise."""
    lead = await make_worker("shift_lead", can_mark_self=True)
    draft = await make_shift(lead)
    management = await _management_shift(db)
    db.add_all(
        [
            Attendance(
                shift_id=draft.id,
                worker_id=lead.id,
                is_present=True,
                hours=6,
                locked_at=now_kyiv(),
                edited_by_id=lead.id,
            ),
            Attendance(
                shift_id=management.id,
                worker_id=lead.id,
                is_present=True,
                hours=9,
                edited_by_id=lead.id,
            ),
        ]
    )
    await db.flush()

    home = await own_row_home(db, lead.id, today_kyiv())

    assert home is not None and home.shift.id == draft.id and home.row.hours == 6
    with pytest.raises(AttendanceLockedError):
        await self_attendance.mark_own_attendance(db, lead, _mark())


# ------------------------------------------------------------------ the book


async def test_a_supervisors_book_mark_on_a_draft_goes_to_the_management_shift(
    db, client, make_worker, auth_cookie
):
    director = await make_worker("super_admin", can_mark_self=True)
    welder = await make_worker("worker", specialization="welder")
    opened = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(director))
    assert opened.status_code == 200, opened.text
    shift_id = opened.json()["shift_id"]
    # Another foreman's book, to read `others_marks` from the other side.
    other = await make_worker("sub_admin", specialization="foreman")
    other_shift = Shift(date=today_kyiv(), foreman_id=other.id, status="draft")
    db.add(other_shift)
    await db.flush()

    put = await client.put(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{director.id}",
        headers=auth_cookie(director),
        json={"is_present": True, "hours": 8, "minutes": 0, "comment": "Ранній вихід"},
    )
    assert put.status_code == 200, put.text

    rows = await _rows_of(db, director.id)
    assert len(rows) == 1
    row, shift = rows[0]
    assert shift.is_management is True and row.edited_by_id == director.id
    assert row.locked_at is None

    own = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(director))
    body = own.json()
    assert body["shift_id"] == shift_id
    mine = [a for a in body["attendances"] if a["worker_id"] == director.id]
    assert [(a["id"], a["hours"]) for a in mine] == [(row.id, 8)]
    assert all(m["worker_id"] != director.id for m in body["others_marks"])
    assert all(c["worker_id"] != director.id for c in body["others_comments"])
    assert welder.id in {a["worker_id"] for a in body["attendances"]}

    state = await _shift_state(db, other_shift)
    seen = [m for m in state["others_marks"] if m["worker_id"] == director.id]
    assert [m["foreman_name"] for m in seen] == ["Власна відмітка"]
    notes = [c for c in state["others_comments"] if c["worker_id"] == director.id]
    assert [c["foreman_name"] for c in notes] == ["Власна відмітка"]


async def test_a_foremans_book_mark_stays_in_his_draft(db, make_worker, make_shift):
    foreman = await make_worker("sub_admin", can_mark_self=True, specialization="foreman")
    draft = await make_shift(foreman)

    await upsert_attendance(
        db, draft.id, foreman.id, _mark(), edited_by_id=foreman.id, actor=foreman
    )

    assert [shift.id for _, shift in await _rows_of(db, foreman.id)] == [draft.id]


async def test_a_holder_excluded_from_self_marking_is_never_redirected(db, make_worker, make_shift):
    """The column alone is not the gate: an HR post on a rank-5 bundle with the
    switch still on keeps the old rule."""
    lead = await make_worker("shift_lead", can_mark_self=True, specialization="hr_manager")
    draft, _ = await _crew_draft(db, make_shift, make_worker, lead)

    await upsert_attendance(db, draft.id, lead.id, _mark(), edited_by_id=lead.id, actor=lead)

    assert [shift.id for _, shift in await _rows_of(db, lead.id)] == [draft.id]
    assert (await self_attendance.own_attendance(db, lead))["own_never_waits"] is False


async def test_the_book_after_the_export_with_a_management_row_is_refused(
    db, make_worker, make_shift
):
    director = await make_worker("super_admin", can_mark_self=True)
    draft = await make_shift(director)
    management = await _management_shift(db, status="exported")
    db.add(
        Attendance(
            shift_id=management.id,
            worker_id=director.id,
            is_present=True,
            hours=9,
            edited_by_id=director.id,
        )
    )
    await db.flush()

    with pytest.raises(ShiftStateError, match="вже зведено"):
        await upsert_attendance(
            db, draft.id, director.id, _mark(), edited_by_id=director.id, actor=director
        )


async def test_the_book_after_the_export_without_a_management_row_stays_in_the_draft(
    db, make_worker, make_shift
):
    """D3: nothing makes a management shift on an exported day by itself."""
    director = await make_worker("super_admin", can_mark_self=True)
    foreman = await make_worker("sub_admin")
    await make_shift(foreman, status="exported")
    draft = await make_shift(director)

    await upsert_attendance(
        db, draft.id, director.id, _mark(), edited_by_id=director.id, actor=director
    )

    assert [shift.id for _, shift in await _rows_of(db, director.id)] == [draft.id]
    assert (
        await db.execute(select(Shift.id).where(Shift.is_management.is_(True)))
    ).scalar_one_or_none() is None


# ------------------------------------------------------------------ the hand-in


async def _held_in_management(db, make_worker, make_shift, hours: int = 9, **row):
    director = await make_worker("super_admin", can_mark_self=True)
    welder = await make_worker("worker", specialization="welder")
    draft = await make_shift(director)
    management = await _management_shift(db, status=row.pop("status", "closed"))
    own = Attendance(
        shift_id=management.id,
        worker_id=director.id,
        is_present=True,
        hours=hours,
        edited_by_id=director.id,
        **row,
    )
    db.add(own)
    await db.flush()
    return director, welder, draft, own


async def test_a_hand_in_ends_with_exactly_one_row_of_the_holder(db, make_worker, make_shift):
    """The most important pin: the payload carries the holder, and his row
    lives in the management shift. One row on the date, updated in place."""
    director, welder, draft, own = await _held_in_management(db, make_worker, make_shift)

    await process_offline_sync(
        _payload(director, [_item(director.id, 6), _item(welder.id, 8)]),
        db,
        BackgroundTasks(),
        director,
    )

    rows = await _rows_of(db, director.id)
    assert len(rows) == 1
    assert rows[0][0].id == own.id and rows[0][0].hours == 6
    assert rows[0][1].is_management is True
    await db.refresh(draft)
    assert draft.status == "closed"
    assert [shift.id for _, shift in await _rows_of(db, welder.id)] == [draft.id]


async def test_the_same_payload_replayed_twice_changes_nothing_more(db, make_worker, make_shift):
    director, welder, _draft, own = await _held_in_management(db, make_worker, make_shift)
    payload = _payload(director, [_item(director.id, 6), _item(welder.id, 8)])

    for _ in range(2):
        await process_offline_sync(payload, db, BackgroundTasks(), director)

    rows = await _rows_of(db, director.id)
    assert [(row.id, row.hours) for row, _ in rows] == [(own.id, 6)]
    assert len(await _rows_of(db, welder.id)) == 1


async def test_the_payloads_own_entry_never_rewrites_a_locked_management_row(
    db, make_worker, make_shift
):
    director, welder, draft, own = await _held_in_management(
        db, make_worker, make_shift, hours=4, locked_at=now_kyiv()
    )

    await process_offline_sync(
        _payload(director, [_item(director.id, 9), _item(welder.id, 8)]),
        db,
        BackgroundTasks(),
        director,
    )

    rows = await _rows_of(db, director.id)
    assert [(row.id, row.hours) for row, _ in rows] == [(own.id, 4)]
    assert [shift.id for _, shift in await _rows_of(db, welder.id)] == [draft.id]


async def test_the_payloads_own_entry_never_rewrites_an_exported_management_row(
    db, make_worker, make_shift
):
    """A late hand-in after the export: the rest lands, his exported row stands."""
    director, welder, draft, own = await _held_in_management(
        db, make_worker, make_shift, hours=4, status="exported"
    )

    await process_offline_sync(
        _payload(director, [_item(director.id, 9), _item(welder.id, 8)]),
        db,
        BackgroundTasks(),
        director,
    )

    rows = await _rows_of(db, director.id)
    assert [(row.id, row.hours) for row, _ in rows] == [(own.id, 4)]
    assert [shift.id for _, shift in await _rows_of(db, welder.id)] == [draft.id]


async def test_a_hand_in_passes_on_the_management_row_alone_and_writes_no_auto_row(
    db, make_worker, make_shift
):
    director, welder, _draft, own = await _held_in_management(db, make_worker, make_shift)

    await process_offline_sync(
        _payload(director, [_item(welder.id, 8)]), db, BackgroundTasks(), director
    )

    rows = await _rows_of(db, director.id)
    assert [row.id for row, _ in rows] == [own.id]
    assert rows[0][0].is_auto_self is False


async def test_a_hand_in_with_the_holder_unmarked_anywhere_is_refused(db, make_worker, make_shift):
    director = await make_worker("super_admin", can_mark_self=True)
    welder = await make_worker("worker", specialization="welder")
    await make_shift(director)

    with pytest.raises(ShiftStateError, match="Ви не відмітили себе"):
        await process_offline_sync(
            _payload(director, [_item(welder.id, 8)]), db, BackgroundTasks(), director
        )


# ------------------------------------------------------------------ the recall


async def test_a_recall_moves_a_supervisors_manual_own_row(db, make_worker, make_shift):
    lead = await make_worker("shift_lead", can_mark_self=True)
    closed = await make_shift(lead, status="closed")
    db.add(
        Attendance(
            shift_id=closed.id, worker_id=lead.id, is_present=True, hours=9, edited_by_id=lead.id
        )
    )
    await db.flush()

    await reopen_shift(db, closed.id, lead, BackgroundTasks())

    rows = await _rows_of(db, lead.id)
    assert len(rows) == 1 and rows[0][1].is_management is True
    await db.refresh(closed)
    assert closed.status == "draft"
    journal = (
        await db.execute(
            select(AdminActionLog.description).where(
                AdminActionLog.description.like(f"%перенесено з чернетки #{closed.id}%")
            )
        )
    ).scalar_one()
    assert lead.full_name in journal


@pytest.mark.parametrize(
    ("role", "row"),
    [
        ("sub_admin", {}),
        ("shift_lead", {"is_auto_self": True, "edited_by_id": None}),
        ("shift_lead", {"locked_at": "now"}),
    ],
    ids=["a-foremans-row", "an-auto-row", "a-locked-row"],
)
async def test_a_recall_leaves_other_own_rows_where_they_are(
    db, make_worker, make_shift, role, row
):
    holder = await make_worker(role, can_mark_self=True, specialization="foreman")
    closed = await make_shift(holder, status="closed")
    values = {"edited_by_id": holder.id, **row}
    if values.get("locked_at") == "now":
        values["locked_at"] = now_kyiv()
    db.add(Attendance(shift_id=closed.id, worker_id=holder.id, is_present=True, hours=9, **values))
    await db.flush()

    await reopen_shift(db, closed.id, holder, BackgroundTasks())

    assert [shift.id for _, shift in await _rows_of(db, holder.id)] == [closed.id]


async def test_the_recall_of_an_exported_own_shift_moves_nothing(db, make_worker, make_shift):
    lead = await make_worker("shift_lead", can_mark_self=True)
    exported = await make_shift(lead, status="exported")
    db.add(
        Attendance(
            shift_id=exported.id,
            worker_id=lead.id,
            is_present=True,
            hours=9,
            edited_by_id=lead.id,
        )
    )
    await db.flush()

    await reopen_shift(db, exported.id, lead, BackgroundTasks())

    assert [shift.id for _, shift in await _rows_of(db, lead.id)] == [exported.id]
    assert (
        await db.execute(select(Shift.id).where(Shift.is_management.is_(True)))
    ).scalar_one_or_none() is None


# ------------------------------------------------------------------ the names


async def test_every_view_names_an_own_mark_as_such(db, make_worker, make_shift):
    """D6: the board ships `is_own`; both comment prefixes say «Власна відмітка»;
    an override in the same shift keeps «Корекція керівництва»."""
    director = await make_worker("super_admin", can_mark_self=True)
    nobody_held = await make_worker("worker")
    management = await _management_shift(db)
    db.add_all(
        [
            Attendance(
                shift_id=management.id,
                worker_id=director.id,
                is_present=True,
                hours=9,
                edited_by_id=director.id,
                comment="Був на нараді",
            ),
            Attendance(
                shift_id=management.id,
                worker_id=nobody_held.id,
                is_present=True,
                hours=5,
                edited_by_id=director.id,
                locked_at=now_kyiv(),
                locked_by_id=director.id,
                comment="Виправлено",
            ),
        ]
    )
    await db.flush()

    _, board = await director_service.get_live_attendance_board(db, today_kyiv())
    by_worker = {row["worker_id"]: row for row in board}
    assert [m["is_own"] for m in by_worker[director.id]["marks"]] == [True]
    assert [m["is_own"] for m in by_worker[nobody_held.id]["marks"]] == [False]

    evening, _ = await _consolidate_shift_attendance(db, [management.id], today_kyiv())
    assert evening[director.id]["comments"] == ["Власна відмітка: Був на нараді"]
    assert evening[nobody_held.id]["comments"] == ["Корекція керівництва: Виправлено"]

    download = await _gather_consolidated_attendance(db, [management], today_kyiv())
    assert download[director.id]["comments"] == ["Власна відмітка: Був на нараді"]
    assert download[nobody_held.id]["comments"] == ["Корекція керівництва: Виправлено"]


async def test_a_card_mark_beside_an_old_draft_row_is_named_on_the_card(
    db, make_worker, make_shift
):
    """D7: a supervisor's row still in a draft (written under the old rule)
    reads as such — `shift_status` «draft» with `own_never_waits`."""
    director = await make_worker("super_admin", can_mark_self=True)
    draft, _ = await _crew_draft(db, make_shift, make_worker, director)
    db.add(
        Attendance(
            shift_id=draft.id,
            worker_id=director.id,
            is_present=True,
            hours=9,
            edited_by_id=director.id,
            marked_at=now_kyiv() - timedelta(hours=1),
        )
    )
    await db.flush()

    state = await self_attendance.own_attendance(db, director)

    assert state["shift_status"] == "draft" and state["own_never_waits"] is True
    assert state["draft_others"] == 1


# ------------------------------------------------------------------ D9: the prefills

# The plant's book of 16.11.2026: 110 rows, 108 of them the panel's untouched
# prefills, 2 tapped by the holder. Handed in as they stood, every person on
# the roster went into the day's export with 9 hours.
PREFILLS = 108


async def _prefilled_book(
    db, make_worker, make_shift, holder, own_mark: bool = True
) -> tuple[Shift, list[int], list[int]]:
    """The holder's draft: PREFILLS untouched 9-hour rows and two people he tapped
    in «Години» (one present at the default, one absent), then his own card mark
    (skipped with `own_mark=False`, for a holder who may not mark himself)."""
    shift = await make_shift(holder)
    crew = [await make_worker("worker", specialization="welder") for _ in range(PREFILLS + 2)]
    db.add_all(
        [
            Attendance(shift_id=shift.id, worker_id=w.id, is_present=True, hours=9, minutes=0)
            for w in crew
        ]
    )
    await db.flush()
    tapped = [crew[0].id, crew[1].id]
    await upsert_attendance(
        db,
        shift.id,
        tapped[0],
        AttendanceUpdate(is_present=True, hours=9, minutes=0),
        edited_by_id=holder.id,
        actor=holder,
    )
    await upsert_attendance(
        db,
        shift.id,
        tapped[1],
        AttendanceUpdate(is_present=False, absence_reason="Лікарняний"),
        edited_by_id=holder.id,
        actor=holder,
    )
    if own_mark:
        await self_attendance.mark_own_attendance(db, holder, _mark(9, 0))
    return shift, [w.id for w in crew[2:]], tapped


async def _others_in(db, shift: Shift, holder) -> dict[int, Attendance]:
    res = await db.execute(
        select(Attendance).where(Attendance.shift_id == shift.id, Attendance.worker_id != holder.id)
    )
    return {row.worker_id: row for row in res.scalars().all()}


def _whole_book(prefill_ids: list[int], tapped: list[int]) -> list[AttendanceItem]:
    """What the tablet sends: every line of the book as it shows it."""
    return [
        AttendanceItem(worker_id=tapped[0], is_present=True, hours=9, minutes=0),
        AttendanceItem(worker_id=tapped[1], is_present=False, absence_reason="Лікарняний"),
        *[_item(wid, 9) for wid in prefill_ids],
    ]


async def _prune_line(db, shift: Shift) -> str:
    return (
        await db.execute(
            select(AdminActionLog.description).where(
                AdminActionLog.action_type == "Зміна",
                AdminActionLog.description.like(f"Здача зміни #{shift.id} %"),
            )
        )
    ).scalar_one()


async def test_d9_a_supervisors_button_hands_in_only_the_tapped_rows(db, make_worker, make_shift):
    programmer = await make_worker("programmer", can_mark_self=True)
    shift, _prefill_ids, tapped = await _prefilled_book(db, make_worker, make_shift, programmer)

    await close_shift_and_notify(shift.id, db, BackgroundTasks())

    await db.refresh(shift)
    assert shift.status == "closed"
    rows = await _others_in(db, shift, programmer)
    assert sorted(rows) == sorted(tapped)
    assert rows[tapped[1]].is_present is False
    assert f"знято {PREFILLS} типових рядків" in await _prune_line(db, shift)
    own = await _rows_of(db, programmer.id)
    assert len(own) == 1 and own[0][1].is_management is True


async def test_d9_a_supervisors_sync_with_the_whole_book_hands_in_only_the_tapped_rows(
    db, make_worker, make_shift
):
    """The trap: the upsert stamps an author on every payload row. The server's
    rows are read first, and a line equal to an untouched prefill stays one."""
    director = await make_worker("super_admin", can_mark_self=True)
    shift, prefill_ids, tapped = await _prefilled_book(db, make_worker, make_shift, director)
    book = _whole_book(prefill_ids, tapped)
    assert len(book) == PREFILLS + 2

    await process_offline_sync(_payload(director, book), db, BackgroundTasks(), director)

    await db.refresh(shift)
    assert shift.status == "closed"
    rows = await _others_in(db, shift, director)
    assert sorted(rows) == sorted(tapped)
    assert all(row.edited_by_id == director.id for row in rows.values())
    assert f"знято {PREFILLS} типових рядків" in await _prune_line(db, shift)

    # The same payload replayed after a lost response brings none of them back.
    await process_offline_sync(_payload(director, book), db, BackgroundTasks(), director)
    assert sorted(await _others_in(db, shift, director)) == sorted(tapped)


async def test_d9_a_line_the_payload_changed_is_a_decision(db, make_worker, make_shift):
    """A prefill the tablet changed offline (4 hours, a note) is somebody's answer."""
    lead = await make_worker("shift_lead", can_mark_self=True)
    shift, prefill_ids, tapped = await _prefilled_book(db, make_worker, make_shift, lead)
    book = _whole_book(prefill_ids, tapped)
    book[2] = _item(prefill_ids[0], 4)
    book[3] = AttendanceItem(
        worker_id=prefill_ids[1], is_present=True, hours=9, minutes=0, comment="Пізно прийшов"
    )

    await process_offline_sync(_payload(lead, book), db, BackgroundTasks(), lead)

    rows = await _others_in(db, shift, lead)
    assert sorted(rows) == sorted([*tapped, prefill_ids[0], prefill_ids[1]])
    assert rows[prefill_ids[0]].hours == 4 and rows[prefill_ids[0]].edited_by_id == lead.id
    assert rows[prefill_ids[1]].comment == "Пізно прийшов"


async def test_d9_a_foremans_book_of_the_same_shape_hands_in_all_its_rows(
    db, make_worker, make_shift
):
    """Card «В-122», option a: a foreman's hand-in is the whole book, as today."""
    foreman = await make_worker("sub_admin", can_mark_self=True, specialization="foreman")
    shift, prefill_ids, tapped = await _prefilled_book(db, make_worker, make_shift, foreman)

    await process_offline_sync(
        _payload(foreman, _whole_book(prefill_ids, tapped)), db, BackgroundTasks(), foreman
    )

    rows = await _others_in(db, shift, foreman)
    assert len(rows) == PREFILLS + 2
    assert (
        await db.execute(
            select(AdminActionLog.id).where(AdminActionLog.description.like("Здача зміни #%"))
        )
    ).first() is None


async def test_d9_the_days_export_pays_nobody_nine_hours_from_the_supervisors_book(
    db, make_worker, make_shift
):
    programmer = await make_worker("programmer", can_mark_self=True)
    shift, prefill_ids, tapped = await _prefilled_book(db, make_worker, make_shift, programmer)

    await close_shift_and_notify(shift.id, db, BackgroundTasks())

    days = await load_worked_days(db, today_kyiv(), today_kyiv(), worker_ids=prefill_ids)
    assert days == [], "no untouched prefill reaches the day's export"
    evening, _ = await _consolidate_shift_attendance(db, [shift.id], today_kyiv())
    assert not set(prefill_ids) & set(evening)
    assert tapped[0] in evening


async def _prune_lines(db, shift: Shift) -> int:
    return len(
        (
            await db.execute(
                select(AdminActionLog.id).where(
                    AdminActionLog.description.like(f"Здача зміни #{shift.id} %")
                )
            )
        ).all()
    )


@pytest.mark.parametrize("after", ["closed", "exported"])
async def test_d9_a_replay_after_the_hand_in_adds_no_row_and_no_second_journal_line(
    db, make_worker, make_shift, after
):
    """The review's probe: the shift closes with 2 rows, then (17:40) may be
    exported, and the tablet's queue replays the same 110-line payload after a
    lost response. A line with no server row on a closed or exported shift is a
    prefill; nothing is inserted, nothing deleted, nothing journalled again."""
    programmer = await make_worker("programmer", can_mark_self=True)
    shift, prefill_ids, tapped = await _prefilled_book(db, make_worker, make_shift, programmer)
    book = _whole_book(prefill_ids, tapped)
    await process_offline_sync(_payload(programmer, book), db, BackgroundTasks(), programmer)
    before = {wid: row.id for wid, row in (await _others_in(db, shift, programmer)).items()}
    if after == "exported":
        shift.status = "exported"
        await db.flush()

    replay = await process_offline_sync(
        _payload(programmer, book), db, BackgroundTasks(), programmer
    )

    # The replay's answer names the shift as it was handed in, not a new count.
    assert replay["handed_in"] == 2 and replay["left_out"] == PREFILLS
    rows = await _others_in(db, shift, programmer)
    assert {wid: row.id for wid, row in rows.items()} == before, "same rows, none re-inserted"
    assert sorted(rows) == sorted(tapped)
    assert await _prune_lines(db, shift) == 1
    days = await load_worked_days(db, today_kyiv(), today_kyiv(), worker_ids=prefill_ids)
    assert days == []


async def test_d9_a_replay_of_only_untouched_lines_answers_the_same_counts(
    db, make_worker, make_shift
):
    """The early return: a replayed payload whose every line is an untouched
    default (no tapped line at all) still answers what the hand-in did, and
    changes nothing."""
    programmer = await make_worker("programmer", can_mark_self=True)
    shift, prefill_ids, tapped = await _prefilled_book(db, make_worker, make_shift, programmer)
    await process_offline_sync(
        _payload(programmer, _whole_book(prefill_ids, tapped)), db, BackgroundTasks(), programmer
    )
    before = {wid: row.id for wid, row in (await _others_in(db, shift, programmer)).items()}

    replay = await process_offline_sync(
        _payload(programmer, [_item(wid, 9) for wid in prefill_ids]),
        db,
        BackgroundTasks(),
        programmer,
    )

    assert replay["handed_in"] == 2 and replay["left_out"] == PREFILLS
    rows = await _others_in(db, shift, programmer)
    assert {wid: row.id for wid, row in rows.items()} == before
    assert await _prune_lines(db, shift) == 1


async def test_d9_a_tap_whose_put_failed_is_a_decision_in_a_draft(db, make_worker, make_shift):
    """The review's probe: a manager gets no prefill row, a tap marks him
    «Присутній 9 год», and a failed PUT is silent on the tablet. In a draft a
    line with no server row can only be such a tap — it is kept."""
    director = await make_worker("super_admin", can_mark_self=True)
    shift, prefill_ids, tapped = await _prefilled_book(db, make_worker, make_shift, director)
    lead = await make_worker("shift_lead")
    book = [*_whole_book(prefill_ids, tapped), _item(lead.id, 9)]

    await process_offline_sync(_payload(director, book), db, BackgroundTasks(), director)

    rows = await _others_in(db, shift, director)
    assert sorted(rows) == sorted([*tapped, lead.id])
    assert rows[lead.id].hours == 9 and rows[lead.id].edited_by_id == director.id


async def test_the_hand_in_keeps_the_management_stamp_without_autoflush(
    db, make_worker, make_shift
):
    """Production runs `autoflush=False`: the reads that refresh the holder's
    management row must flush first, or the `last_activity_at` stamp the hand-in
    put on the management shift is overwritten by the stored value."""
    director, welder, _draft, own = await _held_in_management(db, make_worker, make_shift)
    management = (await db.execute(select(Shift).where(Shift.id == own.shift_id))).scalar_one()
    stale = now_kyiv() - timedelta(days=2)
    management.last_activity_at = stale
    await db.flush()

    db.sync_session.autoflush = False
    try:
        await process_offline_sync(
            _payload(director, [_item(director.id, 6), _item(welder.id, 8)]),
            db,
            BackgroundTasks(),
            director,
        )
    finally:
        db.sync_session.autoflush = True

    await db.refresh(management)
    assert management.last_activity_at is not None and management.last_activity_at > stale


async def test_a_recall_racing_a_card_mark_keeps_one_row_and_answers(
    db, make_worker, make_shift, monkeypatch
):
    """Invariant 8: the card mark lands in the management shift while the
    recall runs. The recall copies with ON CONFLICT DO NOTHING and deletes the
    draft's copy — no unique-key error, the card's row stands."""
    lead = await make_worker("shift_lead", can_mark_self=True)
    closed = await make_shift(lead, status="closed")
    db.add(
        Attendance(
            shift_id=closed.id, worker_id=lead.id, is_present=True, hours=9, edited_by_id=lead.id
        )
    )
    await db.flush()
    real = own_shift.management_shift

    async def racing(session, work_date):
        target = await real(session, work_date)
        session.add(
            Attendance(
                shift_id=target.id,
                worker_id=lead.id,
                is_present=True,
                hours=6,
                edited_by_id=lead.id,
            )
        )
        await session.flush()
        return target

    async def read_before_the_mark(session, person_id, work_date):
        # Any read of the management row made before the card's mark landed.
        return None

    monkeypatch.setattr(own_shift, "management_shift", racing)
    monkeypatch.setattr(own_shift, "management_row", read_before_the_mark)

    await reopen_shift(db, closed.id, lead, BackgroundTasks())

    rows = await _rows_of(db, lead.id)
    assert [(row.hours, shift.is_management) for row, shift in rows] == [(6, True)]


# ------------------------------------------------------- P-154 C: the gate and what is said

# The keys `_shift_state` shipped before «ДФ-3» C2 — a foreman's book carries
# exactly these, no more.
FOREMAN_STATE_KEYS = {
    "status",
    "shift_id",
    "shift_status",
    "submitted_at",
    "others_comments",
    "others_marks",
    "attendances",
    "work_logs",
}


async def _rank5_bundle(db, make_worker, code: str, **worker):
    """A custom bundle a director could raise to rank 5 this morning («post_30»)."""
    db.add(
        Role(
            code=code,
            label_uk="Тестова посада",
            rank=SUPERVISOR_RANK,
            display_order=97,
            is_builtin=False,
            is_management=True,
            long_session=False,
        )
    )
    db.add(RolePermission(role_code=code, permission_code=Permission.SUBMIT_REPORTS.value))
    await db.flush()
    await refresh_roles(db)
    return await make_worker(code, **worker)


async def _no_row_moved(db, holder) -> None:
    """D1–D5 did not apply: nothing of the holder sits in the management shift."""
    rows = await _rows_of(db, holder.id)
    assert all(not shift.is_management for _row, shift in rows)


async def test_c1_a_rank5_holder_with_self_marking_off_hands_in_only_the_tapped_rows(
    db, make_worker, make_shift
):
    """C1: the gate is the rank alone — the self-mark column decides only where
    his own row lives, never what his press means for other people."""
    programmer = await make_worker("programmer", can_mark_self=False)
    assert not own_shift.own_mark_never_waits(programmer)
    assert own_shift.book_hands_in_decided_only(programmer)
    shift, prefill_ids, tapped = await _prefilled_book(
        db, make_worker, make_shift, programmer, own_mark=False
    )

    summary = await close_shift_and_notify(shift.id, db, BackgroundTasks())

    await db.refresh(shift)
    assert shift.status == "closed"
    rows = await _others_in(db, shift, programmer)
    assert sorted(rows) == sorted(tapped)
    assert summary == {"handed_in": 2, "left_out": PREFILLS}
    assert f"знято {PREFILLS} типових рядків" in await _prune_line(db, shift)
    await _no_row_moved(db, programmer)
    days = await load_worked_days(db, today_kyiv(), today_kyiv(), worker_ids=prefill_ids)
    assert days == []


async def test_c1_a_custom_rank5_bundle_hands_in_only_the_tapped_rows(db, make_worker, make_shift):
    holder = await _rank5_bundle(db, make_worker, "post_9301", can_mark_self=False)
    shift, prefill_ids, tapped = await _prefilled_book(
        db, make_worker, make_shift, holder, own_mark=False
    )

    result = await process_offline_sync(
        _payload(holder, _whole_book(prefill_ids, tapped)), db, BackgroundTasks(), holder
    )

    await db.refresh(shift)
    assert shift.status == "closed"
    assert sorted(await _others_in(db, shift, holder)) == sorted(tapped)
    assert result["handed_in"] == 2 and result["left_out"] == PREFILLS
    await _no_row_moved(db, holder)


def _normalised(rows: dict[int, Attendance], crew: list[int], holder_id: int) -> list[tuple]:
    """A book's closed rows with the people replaced by their place in the book."""
    return sorted(
        (
            crew.index(wid),
            row.is_present,
            row.hours,
            row.minutes,
            row.absence_reason,
            row.comment,
            row.edited_by_id == holder_id,
            row.is_auto_self,
            row.locked_at is not None,
        )
        for wid, row in rows.items()
    )


@pytest.mark.parametrize("road", ["button", "sync"])
async def test_c_a_foremans_closed_rows_are_what_they_were_before_d9(
    db, make_worker, make_shift, road
):
    """Payroll: a foreman's hand-in is what it was before D9. The closed rows
    are pinned to the base behaviour (cffdf3b2^): every one of the 108
    prefills goes in present at 9 hours — untouched by the button, written
    under the foreman's name by the sync, which upserts every line — and the
    two tapped rows go in as he tapped them. His own row and the answer carry
    nothing new."""
    foreman = await make_worker("sub_admin", can_mark_self=True, specialization="foreman")
    assert not own_shift.book_hands_in_decided_only(foreman)
    shift, prefill_ids, tapped = await _prefilled_book(db, make_worker, make_shift, foreman)
    if road == "button":
        answer = await close_shift_and_notify(shift.id, db, BackgroundTasks())
    else:
        answer = await process_offline_sync(
            _payload(foreman, _whole_book(prefill_ids, tapped)), db, BackgroundTasks(), foreman
        )
    await db.refresh(shift)
    assert shift.status == "closed"

    crew = [*tapped, *prefill_ids]
    rows = _normalised(await _others_in(db, shift, foreman), crew, foreman.id)
    assert len(rows) == PREFILLS + 2
    # (place, present, hours, minutes, reason, comment, by him, auto-self, locked)
    by_foreman = road == "sync"
    assert rows == [
        (0, True, 9, 0, None, None, True, False, False),
        (1, False, 0, 0, "Лікарняний", None, True, False, False),
        *[(i, True, 9, 0, None, None, by_foreman, False, False) for i in range(2, PREFILLS + 2)],
    ]
    own = sorted(
        (s.id == shift.id, s.is_management, r.hours, r.is_auto_self, r.locked_at is not None)
        for r, s in await _rows_of(db, foreman.id)
    )
    assert own == [(True, False, 9, False, False)]
    if road == "button":
        assert answer is None
    else:
        assert answer == {"status": "success", "message": "Звіт та склад успішно синхронізовано"}


async def test_c2_the_book_state_says_decided_only_for_a_supervisor_and_nothing_for_a_foreman(
    db, make_worker, make_shift
):
    lead = await make_worker("shift_lead", can_mark_self=True)
    shift, prefill_ids, _tapped = await _prefilled_book(db, make_worker, make_shift, lead)

    state = await _shift_state(db, shift)
    assert state["decided_only"] is True
    assert state["undecided_count"] == PREFILLS
    assert set(state) == FOREMAN_STATE_KEYS | {"decided_only", "undecided_count"}

    # One more person tapped: one fewer left out.
    await upsert_attendance(
        db, shift.id, prefill_ids[0], _mark(9, 0), edited_by_id=lead.id, actor=lead
    )
    assert (await _shift_state(db, shift))["undecided_count"] == PREFILLS - 1

    # Handed in: nothing is left to leave out.
    await close_shift_and_notify(shift.id, db, BackgroundTasks())
    await db.refresh(shift)
    assert (await _shift_state(db, shift))["undecided_count"] == 0

    foreman = await make_worker("sub_admin", can_mark_self=True, specialization="foreman")
    book, _p, _t = await _prefilled_book(db, make_worker, make_shift, foreman)
    assert set(await _shift_state(db, book)) == FOREMAN_STATE_KEYS


async def test_c2_a_rank5_holder_with_self_marking_off_still_reads_decided_only(
    db, make_worker, make_shift
):
    programmer = await make_worker("programmer", can_mark_self=False)
    shift, _p, _t = await _prefilled_book(db, make_worker, make_shift, programmer, own_mark=False)
    state = await _shift_state(db, shift)
    assert state["decided_only"] is True and state["undecided_count"] == PREFILLS


async def test_c2_the_answers_name_what_went_in_and_what_did_not(
    db, client, make_worker, make_shift, auth_cookie
):
    """`/sync-shift` and `/close` answer `handed_in` / `left_out` for a book under
    D9; a foreman's answer is the bare status it always was."""
    director = await make_worker("super_admin", can_mark_self=True)
    _shift, prefill_ids, tapped = await _prefilled_book(db, make_worker, make_shift, director)
    body = {
        "shift_date": today_kyiv().isoformat(),
        "foreman_code": "ignored",
        "attendances": [item.model_dump(mode="json") for item in _whole_book(prefill_ids, tapped)],
        "work_logs": [],
    }

    synced = await client.post(
        "/api/v1/foreman/sync-shift", headers=auth_cookie(director), json=body
    )
    assert synced.status_code == 200, synced.text
    assert synced.json() == {"status": "success", "handed_in": 2, "left_out": PREFILLS}

    lead = await make_worker("shift_lead", can_mark_self=True)
    book, _p, _t = await _prefilled_book(db, make_worker, make_shift, lead)
    closed = await client.post(f"/api/v1/foreman/shift/{book.id}/close", headers=auth_cookie(lead))
    assert closed.status_code == 200, closed.text
    assert closed.json() == {"status": "success", "handed_in": 2, "left_out": PREFILLS}

    foreman = await make_worker("sub_admin", can_mark_self=True, specialization="foreman")
    _fbook, f_prefills, f_tapped = await _prefilled_book(db, make_worker, make_shift, foreman)
    body["attendances"] = [
        item.model_dump(mode="json") for item in _whole_book(f_prefills, f_tapped)
    ]
    plain = await client.post("/api/v1/foreman/sync-shift", headers=auth_cookie(foreman), json=body)
    assert plain.status_code == 200, plain.text
    assert plain.json() == {"status": "success"}
