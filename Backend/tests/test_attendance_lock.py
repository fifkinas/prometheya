"""
«Перезаписати явку в усіх бригадирів» has to survive the foreman's next autosave.

The owner reported the button as broken. It was not: it wrote its value into
every shift of the date exactly as designed (every shift that holds the person
since «Х-8», 07.10.2026), and then the foreman panel — which
autosaves through /sync-shift, carrying his own mark for the same worker — wrote
straight back over it. `_upsert_attendance` had no guard, so the override lasted
seconds; then the merge handed the day to whoever submitted last and there was
nothing on any screen to say what had happened.

The reset button never had this problem, because it leaves an `attendance_resets`
tombstone the foreman writers honour. The override deleted that tombstone and put
nothing in its place. `locked_at` is that missing counterpart: not "this day has
no value" but "this day has THIS value".

These tests are the regression, at the level the defect actually lived — a real
override followed by a real sync, against the real schema.
"""

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select

from core.errors import AttendanceLockedError
from core.schemas import AttendanceItem, SyncShiftRequest
from core.timeutils import today_kyiv
from database.models import Attendance
from services import director_service, foreman_service

pytestmark = pytest.mark.db


class _Override:
    """What the router hands the service — is_present/hours/minutes/reason."""

    def __init__(self, is_present, hours=0, minutes=0, absence_reason=None, comment=None):
        self.is_present = is_present
        self.hours = hours
        self.minutes = minutes
        self.absence_reason = absence_reason
        self.comment = comment


async def _mark(db, shift, worker, is_present=True, hours=9, minutes=0, reason=None):
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=worker.id,
            is_present=is_present,
            hours=hours,
            minutes=minutes,
            absence_reason=reason,
        )
    )
    await db.flush()


async def _row(db, shift, worker) -> Attendance:
    res = await db.execute(
        select(Attendance).where(Attendance.shift_id == shift.id, Attendance.worker_id == worker.id)
    )
    return res.scalar_one()


async def test_the_override_stamps_every_shift_that_holds_the_person(db, make_worker, make_shift):
    director = await make_worker("super_admin", full_name="Директор")
    shpak = await make_worker("sub_admin", full_name="Шпак Ж.")
    brazhnyk = await make_worker("sub_admin", full_name="Бражник С.")
    worker = await make_worker("worker", full_name="Струмілова Л. О.")

    shift_a = await make_shift(shpak, status="closed")
    shift_b = await make_shift(brazhnyk, status="closed")
    await _mark(db, shift_a, worker, True, 9, 0)
    await _mark(db, shift_b, worker, False, 0, 0, reason="personal")

    touched = await director_service.override_day_attendance(
        db, worker.id, today_kyiv(), _Override(True, 9, 0), director
    )

    assert touched == 2
    for shift in (shift_a, shift_b):
        row = await _row(db, shift, worker)
        assert row.locked_at is not None, "the mark carries no lock"
        assert row.locked_by_id == director.id
        assert row.is_present is True
        assert row.hours == 9


async def test_a_tablet_autosave_cannot_undo_the_override(db, make_worker, make_shift):
    """
    The defect, end to end. The foreman's panel is still open with «Відгул» in
    it; its next autosave used to win, and the director's decision vanished with
    no error and no trace on any screen.
    """
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin", full_name="Бражник С.")
    worker = await make_worker("worker")

    shift = await make_shift(foreman, status="draft")
    await _mark(db, shift, worker, False, 0, 0, reason="personal")

    await director_service.override_day_attendance(
        db, worker.id, today_kyiv(), _Override(True, 9, 0), director
    )

    # Exactly what the tablet replays: the whole shift, marks included.
    await foreman_service._upsert_attendance(
        db,
        shift,
        [AttendanceItem(worker_id=worker.id, is_present=False, hours=0, minutes=0)],
        foreman,
    )

    row = await _row(db, shift, worker)
    assert row.is_present is True, "the tablet overwrote the director's mark"
    assert row.hours == 9
    assert row.locked_at is not None


async def test_an_unlocked_worker_in_the_same_payload_still_saves(db, make_worker, make_shift):
    """
    The guard is per row, not per statement. One locked worker must not silence
    the foreman's marks for everybody else in the same autosave — that would turn
    a narrow rule into a panel that mysteriously stops saving.
    """
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    locked_worker = await make_worker("worker", full_name="Закріплений")
    free_worker = await make_worker("worker", full_name="Звичайний")

    shift = await make_shift(foreman, status="draft")
    await _mark(db, shift, locked_worker, True, 9, 0)
    await _mark(db, shift, free_worker, True, 9, 0)

    await director_service.override_day_attendance(
        db, locked_worker.id, today_kyiv(), _Override(False, absence_reason="sick"), director
    )

    await foreman_service._upsert_attendance(
        db,
        shift,
        [
            AttendanceItem(worker_id=locked_worker.id, is_present=True, hours=9, minutes=0),
            AttendanceItem(worker_id=free_worker.id, is_present=True, hours=4, minutes=30),
        ],
        foreman,
    )

    assert (await _row(db, shift, locked_worker)).is_present is False
    free_row = await _row(db, shift, free_worker)
    assert (free_row.hours, free_row.minutes) == (4, 30)


async def test_a_live_mark_on_a_locked_day_is_refused_out_loud(db, make_worker, make_shift):
    """
    The replay path drops locked rows in silence — an offline queue has nobody to
    tell. Here a foreman is looking at the switch he just flipped, and a mark
    that quietly springs back is the exact experience this lock exists to end.
    """
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")

    shift = await make_shift(foreman, status="draft")
    await _mark(db, shift, worker, True, 9, 0)
    await director_service.override_day_attendance(
        db, worker.id, today_kyiv(), _Override(False, absence_reason="truancy"), director
    )

    with pytest.raises(AttendanceLockedError) as excinfo:
        await foreman_service.upsert_attendance(db, shift.id, worker.id, _Override(True, 9, 0))

    assert "закріпив" in str(excinfo.value.detail)
    assert (await _row(db, shift, worker)).is_present is False


async def test_an_unlocked_worker_is_still_markable_live(db, make_worker, make_shift):
    """The ordinary path must not start raising because a column was added."""
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    await _mark(db, shift, worker, True, 9, 0)

    await foreman_service.upsert_attendance(db, shift.id, worker.id, _Override(True, 4, 30))

    row = await _row(db, shift, worker)
    assert (row.hours, row.minutes) == (4, 30)


async def test_a_second_override_moves_a_locked_day(db, make_worker, make_shift):
    """The lock stops foremen, not the director who set it."""
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")

    shift = await make_shift(foreman, status="closed")
    await _mark(db, shift, worker, True, 9, 0)

    await director_service.override_day_attendance(
        db, worker.id, today_kyiv(), _Override(False, absence_reason="sick"), director
    )
    await director_service.override_day_attendance(
        db, worker.id, today_kyiv(), _Override(True, 6, 0), director
    )

    row = await _row(db, shift, worker)
    assert row.is_present is True
    assert row.hours == 6


async def test_the_day_export_pays_the_locked_figure(db, make_worker, make_shift):
    """
    The end the owner actually reads. Two foremen disagree, the director settles
    it upwards, and the merged timesheet has to carry HIS number — not the
    smaller of theirs, and not whoever submitted last.
    """
    from services.export_job import _consolidate_shift_attendance

    director = await make_worker("super_admin")
    shpak = await make_worker("sub_admin", full_name="Шпак Ж.")
    brazhnyk = await make_worker("sub_admin", full_name="Бражник С.")
    worker = await make_worker("worker", full_name="Струмілова Л. О.")

    shift_a = await make_shift(shpak, status="closed")
    shift_b = await make_shift(brazhnyk, status="closed")
    await _mark(db, shift_a, worker, True, 9, 0)
    await _mark(db, shift_b, worker, False, 0, 0, reason="personal")

    await director_service.override_day_attendance(
        db, worker.id, today_kyiv(), _Override(True, 9, 0), director
    )

    consolidated, conflict = await _consolidate_shift_attendance(
        db, [shift_a.id, shift_b.id], today_kyiv()
    )

    paid = consolidated[worker.id]
    assert paid["is_present"] is True
    assert (paid["hours"], paid["minutes"]) == (9, 0)
    assert conflict is False, "a settled day was reported as a disagreement"


async def test_without_the_override_the_absence_settles_the_day(db, make_worker, make_shift):
    """
    The other half of the owner's rule, at the same level: with nobody
    overriding, «Відгул» from one foreman beats «Є 9г» from another whichever of
    them submitted last.
    """
    from services.export_job import _consolidate_shift_attendance

    shpak = await make_worker("sub_admin", full_name="Шпак Ж.")
    brazhnyk = await make_worker("sub_admin", full_name="Бражник С.")
    worker = await make_worker("worker")

    shift_a = await make_shift(shpak, status="closed")
    shift_b = await make_shift(brazhnyk, status="closed")
    await _mark(db, shift_a, worker, True, 9, 0)
    await _mark(db, shift_b, worker, False, 0, 0, reason="personal")

    consolidated, conflict = await _consolidate_shift_attendance(
        db, [shift_a.id, shift_b.id], today_kyiv()
    )

    paid = consolidated[worker.id]
    assert paid["is_present"] is False
    assert paid["absence_reason"] == "personal"
    assert conflict is True, "an unsettled disagreement must still be flagged"


async def test_the_offline_replay_keeps_the_lock(db, make_worker, make_shift):
    """
    Through the path the tablet actually calls, not just the helper. This is the
    one that ran every few seconds while the panel was open, and it is where the
    override went to die.
    """
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")

    shift = await make_shift(foreman, status="draft")
    await _mark(db, shift, worker, True, 9, 0)
    await director_service.override_day_attendance(
        db, worker.id, today_kyiv(), _Override(False, absence_reason="sick"), director
    )

    payload = SyncShiftRequest(
        shift_date=today_kyiv(),
        foreman_code=foreman.unique_code,
        attendances=[AttendanceItem(worker_id=worker.id, is_present=True, hours=9, minutes=0)],
        work_logs=[],
    )
    await foreman_service.process_offline_sync(payload, db, BackgroundTasks(), foreman)

    assert (await _row(db, shift, worker)).is_present is False


async def test_the_tablet_is_told_which_marks_are_locked(db, make_worker, make_shift):
    """
    The guard alone is not enough: a control that silently refuses to move reads
    as a broken tablet. The panel needs the flag to show the mark read-only and
    say who settled it, so the payload has to carry it.
    """
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    locked_worker = await make_worker("worker", full_name="Закріплений П.")
    free_worker = await make_worker("worker", full_name="Звичайний І.")

    shift = await make_shift(foreman, status="draft")
    await _mark(db, shift, locked_worker, True, 9, 0)
    await _mark(db, shift, free_worker, True, 8, 0)
    await director_service.override_day_attendance(
        db, locked_worker.id, today_kyiv(), _Override(True, 7, 0), director
    )

    state = await foreman_service._shift_state(db, shift)
    by_worker = {a["worker_id"]: a for a in state["attendances"]}

    assert by_worker[locked_worker.id]["locked_at"] is not None
    assert by_worker[free_worker.id]["locked_at"] is None
