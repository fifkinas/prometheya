"""«Моя явка»: the one attendance write whose subject is the person writing it.

Every other path in this codebase records a day somebody else witnessed — a
foreman marks his crew, a director corrects a mark, the submit stamps the
foreman's own row as a side effect of handing the statement in. None of that
reaches the people who run the plant from a desk: a senior, a foreman between
shifts, HR, the director. They are in nobody's roster with anybody looking at
it, so their hours never entered the timesheet at all (owner, 27.08.2026).

Three rules hold this apart from the paths that write about other people:

1.  **Only yourself.** There is no worker id on the route or in the payload,
    the same shape argument `ProfileEdit` makes: a guard can be forgotten, and
    an id that cannot be sent cannot be forged.
2.  **Only today.** The date comes from `today_kyiv()`. Correcting an older day
    is somebody else's judgement about you, and that still runs through the
    director's override.
3.  **Only if the plant said so.** `can_mark_self` is the per-person switch in
    the dossier; rank is the floor under it. A line worker's day is recorded by
    the person who watched them work, which is the whole point of «Явка».

The write lands in the person's OWN shift for the day, because that is what
`shifts.foreman_id` means and what the roster reads back as «сам про себе».
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ForbiddenError
from core.logger import logger
from core.role_registry import role_rank
from core.schemas import AttendanceUpdate
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from database.models import AdminActionLog, Attendance, Shift, Worker
from services.director_common import assert_day_not_exported
from services.foreman_service import get_or_insert_shift, write_attendance_row

# The floor under the per-person switch: `senior` and up.
#
# A number rather than a list of codes, for the reason SUPERVISOR_RANK is one:
# the plant invents bundles from «Системні ролі» without a deploy, and a new
# one at rank 2 is management by the owner's own definition. Rank 0 is the line
# worker, whose day is recorded by whoever watched them work.
SELF_MARK_RANK = 1

# The one bundle above the floor that does not record its own day.
#
# A code rather than a rank, because rank cannot say it: HR sits at 4, between
# the foreman at 3 and the director at 6, and both of those do mark themselves.
# The owner drew the line by name on 28.08.2026 («кроме ейчар менеджер») —
# HR keeps the calendar and the paperwork for everybody else, and their own
# hours are entered the way any office worker's are, by whoever runs payroll.
SELF_MARK_EXCLUDED_ROLES = frozenset({"hr"})


def self_mark_is_offered(worker: Worker) -> bool:
    """Whether the per-person switch means anything on this person's card.

    The two halves above the switch: the rank floor and the named exclusion.
    Deliberately WITHOUT `can_mark_self`, because this is the question the
    dossier asks before drawing that very switch — reading the switch to decide
    whether to draw the switch would leave it off for good.

    Public because the dossier used to answer it by name («not `worker` and not
    `hr`»), which reads every post bundle as management: a welder on his post's
    own bundle sits at rank 0 and got a switch that saves and then does nothing,
    while a foreman on his sat at rank 3 and got the same switch for the right
    reason. One predicate, and the card reads it («Л-2d», fix 4).
    """
    return (
        role_rank(worker.system_role) >= SELF_MARK_RANK
        and worker.system_role not in SELF_MARK_EXCLUDED_ROLES
    )


def may_mark_self(worker: Worker) -> bool:
    """All three: the rank's default, the named exclusion, and the person's switch.

    Public because `foreman_service` asks the same question from the other side:
    it refuses to accept a shift from somebody who may mark themselves and has
    not. The two must agree exactly, or the panel demands a mark this module
    would then refuse to record — so there is one predicate and both read it.
    """
    return self_mark_is_offered(worker) and worker.can_mark_self is True


async def _own_row(db: AsyncSession, worker: Worker) -> tuple[Attendance | None, str | None]:
    """This person's mark in this person's own shift for today, and that shift's status.

    Deliberately not «any mark for today»: a foreman who marked the director
    present wrote a row in HIS shift, and that is his statement about somebody
    else, not something this widget may edit away.

    The status rides along because a mark inside a draft is saved and still
    absent from the board and the export until the draft is handed in («ДФ-1b»).
    """
    res = await db.execute(
        select(Attendance, Shift.status)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(
            Shift.date == today_kyiv(),
            Shift.foreman_id == worker.id,
            Attendance.worker_id == worker.id,
        )
    )
    found = res.one_or_none()
    return (found[0], found[1]) if found else (None, None)


def _state(worker: Worker, row: Attendance | None, shift_status: str | None) -> dict[str, Any]:
    """What the widget renders, whether or not the day has been marked yet."""
    return {
        "date": today_kyiv().isoformat(),
        "allowed": may_mark_self(worker),
        "marked": row is not None,
        "is_present": row.is_present if row else True,
        "hours": row.hours if row else 9,
        "minutes": row.minutes if row else 0,
        "absence_reason": row.absence_reason if row else None,
        # The switch the director's «Перезаписати явку» throws. The widget goes
        # read-only rather than offering a save the server would refuse.
        "locked": bool(row and row.locked_at),
        "marked_at": (
            to_kyiv(row.marked_at).isoformat() if row and row.marked_at is not None else None
        ),
        # «draft» means the mark sits in a shift the person's crew is still
        # filling: saved, and not on the board or in the 17:40 export until
        # that shift is handed in. The card says so instead of «saved» alone.
        "shift_status": shift_status,
    }


async def own_attendance(db: AsyncSession, worker: Worker) -> dict[str, Any]:
    """Today's own mark as it stands. Readable even when marking is not allowed.

    `allowed: false` with the real state, rather than a refusal: somebody whose
    switch is off should still see what their day says, and the widget renders
    it as a sentence instead of a form.
    """
    return _state(worker, *await _own_row(db, worker))


async def _shift_holds_nobody_else(db: AsyncSession, shift: Shift, worker_id: int) -> bool:
    """Is this shift empty of everyone but the person about to mark themselves?

    Asked before the write, and by content rather than by who created the row:
    «did this endpoint make the shift» is a fact the next request cannot see,
    and a foreman who self-marks at 08:00 and opens his tablet at 08:05 must not
    end up with a day that was quietly submitted behind him.

    `is_distinct_from`, not `!=`: a row whose worker was deleted carries NULL,
    and `NULL != 5` is NULL, so plain inequality would read a shift full of
    former employees as empty and close somebody's working day.
    """
    res = await db.execute(
        select(Attendance.id)
        .where(
            Attendance.shift_id == shift.id,
            Attendance.worker_id.is_distinct_from(worker_id),
        )
        .limit(1)
    )
    return res.scalar_one_or_none() is None


async def mark_own_attendance(
    db: AsyncSession, worker: Worker, data: AttendanceUpdate
) -> dict[str, Any]:
    """Record how long you were here today.

    Raises `AttendanceLockedError` (through the shared row writer) when a
    director has settled the day, and `ShiftStateError` once the date has gone
    to Drive — the same two refusals every other timesheet writer honours.
    """
    if not may_mark_self(worker):
        raise ForbiddenError("Відмічати власну явку вам не дозволено — зверніться до керівництва")

    today = today_kyiv()
    await assert_day_not_exported(db, today)

    shift = await get_or_insert_shift(db, worker.id, today)
    created_empty = await _shift_holds_nobody_else(db, shift, worker.id)

    await write_attendance_row(db, shift.id, worker.id, data, edited_by_id=worker.id)

    # A shift holding nothing but this one mark is finished the moment it is
    # written: nobody is going to press «Здати зміну» on a director's day, and
    # the 17:40 export claims `closed` shifts only (services/export_job.py) — so
    # left in draft these hours would never reach payroll at all.
    #
    # A shift holding anybody else is somebody's working day. Closing it here
    # would hand in their crew's timesheet hours before it is finished, so its
    # status is left exactly as it was. Opening the foreman panel on a shift
    # closed this way changes nothing («ДФ-1», 02.10.2026): a crew comes in only
    # through «Відкрити зміну для бригади» (foreman_service.reopen_shift).
    if created_empty and shift.status == "draft":
        shift.status = "closed"

    shift.last_activity_at = now_kyiv()

    spent = f"{data.hours} год {data.minutes} хв" if data.is_present else "відсутній"
    db.add(
        AdminActionLog(
            admin_name=worker.full_name,
            action_type="Явка",
            description=(f"Відмітив(ла) власну явку за {today.strftime('%d.%m.%Y')}: {spent}"),
        )
    )
    await db.commit()
    logger.info("[ЯВКА] %s відмітив(ла) себе: %s", worker.full_name, spent)

    return _state(worker, *await _own_row(db, worker))
