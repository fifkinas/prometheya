"""Which shift a mark lands in when nobody's list holds the person («Х-10»).

Two writers put a row into a shift that is not a foreman's list of his crew:
«Моя явка сьогодні» (the person about themselves) and the manager's
«Перезаписати явку» for somebody no shift of the date holds yet. Both used to
call `get_or_insert_shift` for the writer's own shift and then argue with what
they found there, each in its own words. The owner, 29.10.2026, with four
toasts on the screen: his own mark must simply be saved, not send him to hand
in a draft in the foreman panel. So there is one rule, here, for both:

* **No shift of the writer's for the date** — it is created `closed` with the
  row, so the 17:40 export takes it.
* **`closed` or `exported`** — the row is written into it. An exported day is
  the caller's business before it gets here (`services/exported_day.py`).
* **A draft holding only untouched prefills** — the nine-hour rows the panel
  writes on a look, nothing anybody decided (`edited_by_id IS NULL`, unlocked,
  the prefill's own values) and no output — is collapsed: the prefills go, the
  row is written, the shift is `closed`, and one «Зміна» line in the journal
  says so in the words the «ДФ-1» repair used (`self_mark_repair.py`), marked
  as applied live.
* **A draft with a real crew in it** — for the self-mark the row stays in the
  draft, and the card says the mark goes with the crew after the handover,
  «Зберегти зміну» (`crew_count`). For a manager's override of a person nobody holds it
  goes into the date's MANAGEMENT shift instead: no foreman, `closed`, never
  a draft, one per date (`uq_shifts_management_date`). Its rows are locked
  overrides, which the merge already treats as settled (core/timesheet.py).

`get_or_insert_shift` never opens the management shift: it looks a shift up by
`foreman_id`, and NULL matches nobody.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import ColumnElement, and_, delete, func, not_, or_, select, true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.timeutils import now_kyiv
from database.models import AdminActionLog, Attendance, Shift, Worker, WorkLog

# The journal the «ДФ-1» repair writes to, so a reader finds both in one place.
JOURNAL = "Зміна"


@dataclass
class TargetShift:
    """Where the row goes, and what the writer's card should say about it."""

    shift: Shift
    # How many people somebody actually marked in the draft the row stayed
    # in; 0 everywhere else. «Ви ведете зміну з бригадою (N відмічено)».
    crew_count: int = 0
    # How many prefills a collapse removed, for the caller's own log line.
    collapsed: int = 0


def _touched() -> ColumnElement[bool]:
    """A row somebody decided, as opposed to a prefill the panel wrote on a look.

    The prefill's own values are part of the test, not only `edited_by_id`:
    rows marked before 29.10.2026 carry no author (the foreman panel did not
    stamp one), and a row that says «absent», «4 hours» or carries a note was
    somebody's answer whoever wrote it. A row whose worker was deleted
    (NULL) is somebody too — never read as nothing.
    """
    return or_(
        Attendance.worker_id.is_(None),
        Attendance.edited_by_id.isnot(None),
        Attendance.locked_at.isnot(None),
        Attendance.is_auto_self.is_(True),
        Attendance.is_present.isnot(True),
        Attendance.hours != 9,
        Attendance.minutes != 0,
        Attendance.absence_reason.isnot(None),
        Attendance.comment.isnot(None),
    )


def _others(shift_id: int, writer_ids: list[int]) -> ColumnElement[bool]:
    """Every row of the shift except the writer's and the person written about."""
    return and_(
        Attendance.shift_id == shift_id,
        or_(Attendance.worker_id.is_(None), Attendance.worker_id.notin_(writer_ids)),
    )


async def crew_count(db: AsyncSession, shift_id: int, writer_ids: list[int]) -> int:
    """How many people somebody marked in this shift, the writers aside."""
    res = await db.execute(
        select(func.count())
        .select_from(Attendance)
        .where(_others(shift_id, writer_ids), _touched())
    )
    return int(res.scalar_one())


async def _has_output(db: AsyncSession, shift_id: int) -> bool:
    res = await db.execute(select(WorkLog.id).where(WorkLog.shift_id == shift_id).limit(1))
    return res.scalar_one_or_none() is not None


async def _reopened_stamp(db: AsyncSession, shift: Shift, work_date: date) -> None:
    """Carry the date's unlock stamp onto a shift this rule just made or closed.

    A day unlocked for a correction carries `reopened_at` on its shifts, and the
    hourly catch-up exports any date with a closed shift that does not: without
    the stamp a new shift would ship a correction nobody asked for, mid-fix.
    """
    if shift.reopened_at is not None:
        return
    res = await db.execute(select(func.max(Shift.reopened_at)).where(Shift.date == work_date))
    shift.reopened_at = res.scalar_one_or_none()


async def _own_shift(db: AsyncSession, writer_id: int, work_date: date) -> Shift:
    """The writer's own shift of the date, created `closed` when there is none.

    Locked FOR UPDATE: a foreman pressing «Зберегти зміну» on the same shift in
    the same second must either see the collapse or be seen by it, never both
    write over each other's status.
    """
    await db.execute(
        pg_insert(Shift)
        .values(date=work_date, foreman_id=writer_id, status="closed")
        .on_conflict_do_nothing(constraint="uq_shifts_foreman_date")
    )
    res = await db.execute(
        select(Shift)
        .where(Shift.date == work_date, Shift.foreman_id == writer_id)
        .with_for_update()
    )
    return res.scalar_one()


async def management_shift(db: AsyncSession, work_date: date) -> Shift:
    """The date's management correction, created on first use. No commit."""
    await db.execute(
        pg_insert(Shift)
        .values(date=work_date, foreman_id=None, status="closed", is_management=True)
        .on_conflict_do_nothing(
            index_elements=["date"], index_where=Shift.__table__.c.is_management
        )
    )
    res = await db.execute(
        select(Shift).where(Shift.date == work_date, Shift.is_management.is_(true()))
    )
    shift = res.scalar_one()
    await _reopened_stamp(db, shift, work_date)
    shift.last_activity_at = now_kyiv()
    return shift


async def _collapse(db: AsyncSession, shift: Shift, writer: Worker, writer_ids: list[int]) -> int:
    """Remove the untouched prefills and close the shift. Journals; no commit."""
    res = await db.execute(
        delete(Attendance)
        .where(_others(shift.id, writer_ids), not_(_touched()))
        .returning(Attendance.id)
        .execution_options(synchronize_session=False)
    )
    removed = len(res.scalars().all())
    shift.status = "closed"
    if removed:
        db.add(
            AdminActionLog(
                admin_name=writer.full_name,
                action_type=JOURNAL,
                description=(
                    f"Ремонт ДФ-1 (наживо, при відмітці): зміна #{shift.id} закрита з "
                    f"однією відміткою, знято {removed} типових рядків"
                ),
            )
        )
    return removed


async def target_shift_for(
    db: AsyncSession,
    writer: Worker,
    work_date: date,
    *,
    subject_id: int,
    for_override: bool,
) -> TargetShift:
    """Where a mark of `subject_id` written by `writer` goes. No commit.

    `for_override` is the manager's «Перезаписати явку» for a person no shift
    holds; False is «Моя явка» (subject == writer). The caller writes the row.
    """
    writer_ids = sorted({writer.id, subject_id})
    shift = await _own_shift(db, writer.id, work_date)
    target = TargetShift(shift=shift)

    if shift.status == "draft":
        crew = await crew_count(db, shift.id, writer_ids)
        if crew == 0 and not await _has_output(db, shift.id):
            target.collapsed = await _collapse(db, shift, writer, writer_ids)
        elif for_override:
            target.shift = await management_shift(db, work_date)
            return target
        else:
            target.crew_count = crew

    shift.last_activity_at = now_kyiv()
    await _reopened_stamp(db, shift, work_date)
    return target
