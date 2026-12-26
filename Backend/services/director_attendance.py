"""Correcting somebody's day after a foreman has recorded it.

Two kinds of correction, and they are not the same act:

- an **override** rewrites what a day says — the hours, the reason, the mark
  itself — and every one leaves an audited row saying who changed what;
- a **reset** removes the marks so the day can be recorded again from scratch,
  which is why it is tombstoned rather than simply deleted (see
  `AttendanceReset` in database/models.py). Since «Ш-6» the marks it removes
  are copied first, with their audit trail, into `voided_attendances` — the
  owner's rule of 16.10.2026 is that nothing is deleted from history.

Both refuse a day that has already gone to Drive unless the caller holds
CORRECT_EXPORTED_DAY and confirmed: that is `exported_day.pass_exported_day`
(«Х-9»), which the routes run first with the confirmation.
"""

from datetime import date, timedelta
from typing import Any, cast

from fastapi import HTTPException
from sqlalchemy import (
    ColumnElement,
    CursorResult,
    delete,
    desc,
    func,
    literal,
    literal_column,
    select,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from core.role_registry import management_roles
from core.stealth import stealth_mask
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    AttendanceAudit,
    AttendanceHistory,
    AttendanceReset,
    Shift,
    VoidedAttendance,
    Worker,
)
from services.day_post import posts_on
from services.exported_day import pass_exported_day
from services.own_shift import target_shift_for
from services.worked_days import CLOSED
from services.worker_journal import JournalSubjects

OVERRIDE_FUTURE_REFUSAL = (
    "Явку на майбутню дату перезаписати не можна - відмітьте її в той день, коли він настане"
)

# «Р-27m»: the card reads a day the panel chose, and a day still ahead has
# nothing to read — the history and the journal refuse it in one sentence.
DAY_AHEAD_REFUSAL = "Цей день ще не настав - оберіть сьогодні або раніший день."

# A chosen day's changes are all of them, not the last twenty: a day is short.
DAY_HISTORY_LIMIT = 50

# What the dossier history calls each absence reason. The export builds its
# own copy inside admin_service._attendance_sheet_rows; Phase 6 (comments)
# touches both export sites and is the moment to consolidate.
_REASON_LABELS = {
    "sick": "Лікарняний",
    "vacation": "Відпустка",
    "personal": "Відгул",
    "truancy": "Прогул",
}


def _describe_mark(is_present: bool, hours: int, minutes: int, reason: str | None) -> str:
    """The mark as the history entry says it: «присутній 9 год» / «відсутній (Прогул)»."""
    if is_present:
        desc = f"присутній {hours} год"
        if minutes:
            desc += f" {minutes} хв"
        return desc
    return f"відсутній ({_REASON_LABELS.get(reason or 'truancy', 'Прогул')})"


# How many marks a reset's history line names before it counts the rest.
_LISTED_MARKS = 5

# The columns a voided copy carries over, read off the live table so that a
# column added to `attendances` is copied the day it is added (the structural
# test in test_voided_history.py makes the voided table follow it).
_COPIED = tuple(c.name for c in Attendance.__table__.columns if c.name != "id")


def _audit_of_row() -> ColumnElement[Any]:
    """The row's `attendance_audit` lines as one JSONB list, oldest first."""
    audit = AttendanceAudit.__table__
    line = func.jsonb_build_object(
        "id",
        audit.c.id,
        "director_id",
        audit.c.director_id,
        "old_is_present",
        audit.c.old_is_present,
        "new_is_present",
        audit.c.new_is_present,
        "old_hours",
        audit.c.old_hours,
        "new_hours",
        audit.c.new_hours,
        "old_reason",
        audit.c.old_reason,
        "new_reason",
        audit.c.new_reason,
        "changed_at",
        audit.c.changed_at,
    )
    return (
        select(
            func.coalesce(
                func.jsonb_agg(aggregate_order_by(line, audit.c.changed_at, audit.c.id)),
                literal_column("'[]'::jsonb"),
            )
        )
        .where(audit.c.attendance_id == Attendance.id)
        .scalar_subquery()
    )


async def _void_marks(
    db: AsyncSession,
    work_date: date,
    director: Worker,
    reason: str,
    worker_id: int | None = None,
) -> list[Any]:
    """Copy the date's marks (one person's, or everybody's) into `voided_attendances`.

    One INSERT … SELECT, before the caller's DELETE and in its transaction, so
    a reset either keeps every mark it removes or removes none. Returns what
    was copied — worker, foreman, the mark — for the history lines.
    """
    foreman = aliased(Worker)
    copied = select(
        *(getattr(Attendance, name) for name in _COPIED),
        Attendance.id,
        Shift.date,
        func.coalesce(foreman.full_name, ""),
        _audit_of_row(),
        literal(director.id),
        literal(director.full_name),
        literal(reason),
    ).select_from(Attendance)
    copied = (
        copied.join(Shift, Shift.id == Attendance.shift_id)
        .outerjoin(foreman, foreman.id == Shift.foreman_id)
        .where(Shift.date == work_date)
        .order_by(Attendance.worker_id, Attendance.id)
    )
    if worker_id is not None:
        copied = copied.where(Attendance.worker_id == worker_id)
    stmt = (
        pg_insert(VoidedAttendance)
        .from_select(
            [
                *_COPIED,
                "original_id",
                "work_date",
                "shift_foreman_name",
                "audit",
                "voided_by_id",
                "voided_by_name",
                "reason",
            ],
            copied,
        )
        .returning(
            VoidedAttendance.worker_id,
            VoidedAttendance.shift_foreman_name,
            VoidedAttendance.is_present,
            VoidedAttendance.hours,
            VoidedAttendance.minutes,
            VoidedAttendance.absence_reason,
            VoidedAttendance.original_id,
        )
    )
    rows = (await db.execute(stmt)).all()
    return sorted(rows, key=lambda r: r.original_id)


async def void_marks_by_id(
    db: AsyncSession,
    attendance_ids: list[int],
    actor: Worker,
    reason: str,
    beside_worker_id: int | None = None,
) -> int:
    """Copy the named marks into `voided_attendances`; the caller deletes them after.

    «ДЛ-1b» (P-159 D6, D11): a merge voids the losing mark of a shift both
    cards were marked on, and the empty-card removal voids the card's absence
    marks and prefills. `beside_worker_id` files the copy under another card —
    the merge keeps the voided mark beside the card that stays, because the
    card it was written for is about to be deleted. Same INSERT … SELECT as the
    director's resets, so a column added to `attendances` is copied too.
    Returns how many rows were copied.
    """
    if not attendance_ids:
        return 0
    foreman = aliased(Worker)
    columns: list[Any] = [
        (
            literal(beside_worker_id).label("worker_id")
            if name == "worker_id" and beside_worker_id is not None
            else getattr(Attendance, name)
        )
        for name in _COPIED
    ]
    # An OUTER join: a mark without a shift (`shift_id` NULL — the column allows
    # it) is copied like any other, never lost to the join and then deleted
    # by the caller. Its day is the Kyiv day it was marked, else today.
    work_date = func.coalesce(
        Shift.date,
        func.date(func.timezone("Europe/Kyiv", Attendance.marked_at)),
        literal(today_kyiv()),
    )
    copied = (
        select(
            *columns,
            Attendance.id,
            work_date,
            func.coalesce(foreman.full_name, ""),
            _audit_of_row(),
            literal(actor.id),
            literal(actor.full_name),
            literal(reason),
        )
        .select_from(Attendance)
        .outerjoin(Shift, Shift.id == Attendance.shift_id)
        .outerjoin(foreman, foreman.id == Shift.foreman_id)
        .where(Attendance.id.in_(attendance_ids))
        .order_by(Attendance.id)
    )
    stmt = pg_insert(VoidedAttendance).from_select(
        [
            *_COPIED,
            "original_id",
            "work_date",
            "shift_foreman_name",
            "audit",
            "voided_by_id",
            "voided_by_name",
            "reason",
        ],
        copied,
    )
    result = await db.execute(stmt)
    return int(getattr(result, "rowcount", 0) or 0)


def _what_was_there(rows: list[Any]) -> str:
    """«було: Бригадир: присутній 9 год; …» — the first five marks, then the count."""
    if not rows:
        return "відміток не було"
    shown = "; ".join(
        f"{r.shift_foreman_name or 'бригадир невідомий'}: "
        f"{_describe_mark(r.is_present, r.hours, r.minutes, r.absence_reason)}"
        for r in rows[:_LISTED_MARKS]
    )
    rest = len(rows) - _LISTED_MARKS
    return f"було: {shown}" + (f" та ще {rest}" if rest > 0 else "")


async def _actor_shift_for(
    db: AsyncSession, actor: Worker, worker_id: int, work_date: date
) -> Shift:
    """The shift a mark for a person no shift holds yet goes into.

    One rule with «Моя явка сьогодні» since «Х-10» (29.10.2026),
    `own_shift.target_shift_for`: the actor's own shift, created closed when
    there is none; a look-draft of untouched prefills collapsed; and — the
    override's own case — the date's management correction when the actor's
    draft has a crew in it, so a locked row never waits for somebody else's
    «Зберегти зміну». Stamps `reopened_at` on a day unlocked for a correction.
    """
    target = await target_shift_for(db, actor, work_date, subject_id=worker_id, for_override=True)
    return target.shift


async def override_day_attendance(
    db: AsyncSession, worker_id: int, work_date: date, data, director: Worker
) -> int:
    """
    «Перезаписати явку»: the director's mark lands in every shift of the date
    that already holds a row for the person — and, when none does, in the
    actor's own shift of that date («Х-8», 07.10.2026).

    It used to land in EVERY shift of the date, row or not. The single-row
    override before that left the other foremen's marks standing and the
    payroll merge read a settled day as a disagreement; writing everywhere
    fixed that and put the director's mark into shifts that had never seen
    the person — the owner found his own override as six «Прогул» rows, three
    of them in seniors' shifts, and the card listed six foremen for one click.
    The dispute the lock settles is between the marks that exist, so a shift
    that never held the person is now left alone. A person nobody marked
    still gets the mark, through `_actor_shift_for`.

    A held row only counts as landed when its shift is handed in («Х-11»,
    29.10.2026): the timesheet, the pay day and the export read `CLOSED`
    shifts alone, so the owner's confirmed correction of 28.10, written into
    his own unsubmitted draft and nowhere else, left the day «не відмічено».
    When every held row sits in a draft, the mark also goes where
    `_actor_shift_for` puts it; the drafts keep their locked copy, so a later
    «Зберегти зміну» agrees with it.

    pg_insert per shift (invariant: never select-then-insert). Clears the
    reset tombstone — an explicit override says the day has a value again.
    A future date is refused: nobody can say yet how that day went, and the
    lock would keep every foreman's real mark out of it. Returns how many
    shifts now carry the mark.

    The mark is also LOCKED. Writing it was never the part that failed: the
    foreman panel autosaves through /sync-shift, that payload carries his own
    mark for the same worker, and the write went straight back over this one —
    then the merge handed the day to whoever submitted last. `locked_at` makes
    both foreman writers skip the row and tells core/timesheet.py the dispute is
    settled, so «перезаписати» finally means what it says.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    if work_date > today_kyiv():
        raise HTTPException(status_code=409, detail=OVERRIDE_FUTURE_REFUSAL)

    # «Х-9»: the route has already run the gate with the caller's confirmation
    # and unlocked the day if it was asked to; reached directly, it refuses.
    await pass_exported_day(db, work_date, director)

    held_res = await db.execute(
        select(Attendance.shift_id, Shift.status, Worker.full_name)
        .select_from(Attendance)
        .join(Shift, Shift.id == Attendance.shift_id)
        .outerjoin(Worker, Worker.id == Shift.foreman_id)
        .where(Shift.date == work_date, Attendance.worker_id == worker_id)
        .order_by(Attendance.shift_id)
    )
    held = held_res.all()
    shift_ids = [row.shift_id for row in held]
    overwritten = [row.full_name for row in held if row.full_name]
    # «Х-11»: a draft holds the row, but nobody reads it until it is handed in.
    # Only drafts hold the person, or nothing does: the «Х-10» rule picks the
    # shift the timesheet sees.
    own: Shift | None = None
    if not any(row.status in CLOSED for row in held):
        own = await _actor_shift_for(db, director, worker_id, work_date)
        # The same shift comes back when the actor's own look-draft was the
        # holder and has just been collapsed into a closed one.
        if own.id not in shift_ids:
            shift_ids.append(own.id)

    new_hours = data.hours if data.is_present else 0
    new_minutes = data.minutes if data.is_present else 0
    new_reason = None if data.is_present else (data.absence_reason or "truancy")
    # Absent = leave every foreman's note alone; "" = clear them all; text =
    # the director's note replaces them (same boundary convention as the
    # foreman PUT).
    comment = getattr(data, "comment", None)

    row_template = {
        "worker_id": worker_id,
        # The post held ON THE DATE, stamped on the mark: payroll prices the
        # day by it (H-2). Not the live post: correcting the hours of an old
        # day must not re-price it at a post the person reached later («Х-12»).
        "spec_code": (await posts_on(db, [worker_id], work_date))[worker_id],
        "is_present": data.is_present,
        "hours": new_hours,
        "minutes": new_minutes,
        "absence_reason": new_reason,
        "edited_by_id": director.id,
        # A director's override is the most deliberate mark there is.
        "is_auto_self": False,
        # The same instant as the lock below, and for the same reason: one
        # override is one decision, however many shifts it lands in.
        "marked_at": now_kyiv(),
        # The lock, stamped here and nowhere else. now_kyiv() rather than
        # func.now() so every row of one override carries the identical
        # instant — locked_record() breaks ties on it, and a per-row clock
        # would make that tie-break depend on statement ordering.
        "locked_at": now_kyiv(),
        "locked_by_id": director.id,
    }
    if comment is not None:
        row_template["comment"] = comment.strip() or None

    stmt = pg_insert(Attendance).values([{"shift_id": sid, **row_template} for sid in shift_ids])
    set_ = {
        "spec_code": stmt.excluded.spec_code,
        "is_present": stmt.excluded.is_present,
        "hours": stmt.excluded.hours,
        "minutes": stmt.excluded.minutes,
        "absence_reason": stmt.excluded.absence_reason,
        "edited_by_id": stmt.excluded.edited_by_id,
        "is_auto_self": stmt.excluded.is_auto_self,
        "locked_at": stmt.excluded.locked_at,
        "locked_by_id": stmt.excluded.locked_by_id,
        # DO UPDATE skips the column default; without this an overridden row
        # would still report the time the foreman first marked the person.
        "marked_at": stmt.excluded.marked_at,
    }
    if comment is not None:
        set_["comment"] = stmt.excluded.comment
    await db.execute(
        stmt.on_conflict_do_update(constraint="uq_attendances_shift_worker", set_=set_)
    )

    # The override states the day's value; a lingering tombstone would tell
    # the panels to keep suppressing rows the director just wrote.
    await db.execute(
        delete(AttendanceReset).where(
            AttendanceReset.worker_id == worker_id,
            AttendanceReset.work_date == work_date,
        )
    )

    desc = _describe_mark(data.is_present, new_hours, new_minutes, new_reason)
    # Whose marks the lock now stands over — or, when nobody had marked the
    # person, the plain fact that the row went into the actor's own shift.
    if not held:
        where = (
            "у корекції керівництва - ніхто не відмічав"
            if own is not None and own.is_management
            else "у своїй зміні - ніхто не відмічав"
        )
    else:
        where = f"у бригадирів: {', '.join(overwritten) or 'бригадир невідомий'}"
        if own is not None:
            # Held in drafts only: say where the mark the timesheet reads went.
            if own.is_management:
                also = "також у корекції керівництва"
            elif any(row.shift_id == own.id for row in held):
                also = "свою чернетку закрито"
            else:
                also = "також у своїй зміні"
            where += f" - зміни не здані, {also}"
    db.add(
        AttendanceHistory(
            worker_id=worker_id,
            work_date=work_date,
            actor_name=director.full_name,
            action="override_all",
            details=f"перезаписав явку ({where}): {desc}",
        )
    )
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Явка",
            description=(
                f"Перезаписав явку: {worker.full_name} за "
                f"{work_date.strftime('%d.%m.%Y')} - {desc} ({where}; змін: {len(shift_ids)})"
            ),
            subject_worker_id=worker_id,
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return len(shift_ids)


async def get_worker_attendance_history(
    db: AsyncSession,
    worker_id: int,
    limit: int = 20,
    day: date | None = None,
    *,
    subjects: JournalSubjects,
) -> list[dict]:
    """The dossier's «Історія змін явки», newest first — the last day of it.

    With `day` («Р-27m», the panel's chosen day): every change whose
    `work_date` is that day, whenever it was made — a correction typed today
    about last Thursday answers last Thursday, not today.

    One day on the card, the rest in the dossier's «Журнал» tab (owner,
    03.09.2026). The block sits under today's marks and answers one question,
    «хто щойно це переписав» — and a month of corrections turned that answer
    into a list to scroll, in which the older lines were the ones a reader had
    to scroll past. Nothing is lost: «Журнал» merges this whole table with the
    per-person journal and keeps both for sixty days, so the long view has a
    home of its own and this block goes back to being the short one.

    now_kyiv(), never datetime.now() (invariant 2): `created_at` is
    timestamptz, and a naive cutoff would compare wrong twice a year.

    `subjects` («Ж-15b») is the journal's own predicate, with no default for
    the reason `worker_journal.worker_journal` has none: a hidden person's
    history reaches only a reader who sees hidden people, so below the gate
    this answers exactly what a person with no lines answers, in the same one
    query; a hidden author reads «приховано» there; and one's own lines are
    one's own to read whatever the flag. A hidden person named in a line's
    `details` («у бригадира: …») reads «приховано», as in the journal beside it.
    """
    which: ColumnElement[bool] = (
        AttendanceHistory.work_date == day
        if day is not None
        else AttendanceHistory.created_at >= now_kyiv() - timedelta(hours=24)
    )
    query = (
        select(AttendanceHistory, subjects.actor_hidden(AttendanceHistory.actor_name))
        .outerjoin(Worker, Worker.id == AttendanceHistory.worker_id)
        .where(AttendanceHistory.worker_id == worker_id, which)
    )
    admitted = subjects.history_clause()
    if admitted is not None:
        query = query.where(admitted)
    rows = await db.execute(
        query.order_by(desc(AttendanceHistory.created_at), desc(AttendanceHistory.id)).limit(limit)
    )
    mask = await stealth_mask(db, subjects.reader)
    return [
        {
            "id": h.id,
            "work_date": h.work_date.isoformat(),
            "actor_name": subjects.history_actor(h.actor_name, hidden),
            "action": h.action,
            "details": mask.scrub(h.details),
            "created_at": to_kyiv(h.created_at).isoformat() if h.created_at else None,
        }
        for h, hidden in rows.all()
    ]


async def override_attendance(db: AsyncSession, att_id: int, data, director: Worker) -> None:
    res = await db.execute(select(Attendance).where(Attendance.id == att_id))
    att = res.scalar_one_or_none()
    if not att:
        raise HTTPException(status_code=404, detail="Відмітку не знайдено")

    shift_res = await db.execute(select(Shift).where(Shift.id == att.shift_id))
    shift = shift_res.scalar_one_or_none()
    if shift is not None:
        await pass_exported_day(db, shift.date, director)

    new_hours = data.hours if data.is_present else 0
    new_minutes = data.minutes if data.is_present else 0
    new_reason = None if data.is_present else (data.absence_reason or "truancy")

    # Record what is changing first -- otherwise the old values are lost.
    db.add(
        AttendanceAudit(
            attendance_id=att.id,
            director_id=director.id,
            old_is_present=att.is_present,
            new_is_present=data.is_present,
            old_hours=att.hours,
            new_hours=new_hours,
            old_reason=att.absence_reason,
            new_reason=new_reason,
        )
    )

    att.is_present = data.is_present
    att.hours = new_hours
    att.minutes = new_minutes
    att.absence_reason = new_reason
    att.edited_by_id = director.id
    # A director's override is the most deliberate mark there is.
    att.is_auto_self = False
    # Whoever decided last is who the calendar reports, and when.
    att.marked_at = now_kyiv()

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Редагування",
            description=f"Перезаписав табель (відмітка #{att.id}): присутній={data.is_present}, {new_hours} год {new_minutes} хв",
            subject_worker_id=att.worker_id,
        )
    )

    # The dossier's «Історія змін явки» is keyed by worker, and reads
    # AttendanceHistory alone. The day-wide override and the reset both write
    # here; this one did not, so a single-row correction was invisible on the
    # very screen the director opens to ask who changed this person's day.
    # AttendanceAudit keeps the before/after, but nothing renders it.
    if shift is not None and att.worker_id is not None:
        db.add(
            AttendanceHistory(
                worker_id=att.worker_id,
                work_date=shift.date,
                actor_name=director.full_name,
                action="override",
                details=(
                    "перезаписав відмітку бригадира: "
                    + (
                        f"присутній, {new_hours} год {new_minutes} хв"
                        if data.is_present
                        else f"відсутній ({new_reason})"
                    )
                ),
            )
        )

    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise


async def reset_worker_attendance(
    db: AsyncSession, worker_id: int, work_date: date, director: Worker
) -> int:
    """
    «Скинути явку» for one person: every mark for the date, across every
    foreman's shift, is deleted and a tombstone left in attendance_resets.

    Without the tombstone the reset undoes itself: the next foreman panel to
    open re-inserts the present-9h default row (get_or_create_shift), and the
    shift submit re-inserts the auto-self row. Returns how many marks died.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    await pass_exported_day(db, work_date, director)

    # «Ш-6»: kept before it goes — the marks, their audit, who and when.
    voided = await _void_marks(db, work_date, director, "reset_worker", worker_id=worker_id)

    result = await db.execute(
        delete(Attendance)
        .where(
            Attendance.worker_id == worker_id,
            Attendance.shift_id.in_(select(Shift.id).where(Shift.date == work_date)),
        )
        .execution_options(synchronize_session=False)
    )
    # A DELETE always comes back as a CursorResult; the base `Result` the
    # session is declared to return is the one that has no rowcount.
    removed = cast("CursorResult[Any]", result).rowcount or 0

    stmt = pg_insert(AttendanceReset).values(
        worker_id=worker_id, work_date=work_date, reset_by_name=director.full_name
    )
    await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_attendance_resets_worker_date",
            set_={"reset_by_name": stmt.excluded.reset_by_name, "created_at": func.now()},
        )
    )

    db.add(
        AttendanceHistory(
            worker_id=worker_id,
            work_date=work_date,
            actor_name=director.full_name,
            action="reset",
            # The dossier's «Журнал» is where the removed marks are read back,
            # so the line names them rather than counting them.
            details=f"скинув явку - {_what_was_there(voided)}",
        )
    )
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Явка",
            description=(
                f"Скинув явку: {worker.full_name} за {work_date.strftime('%d.%m.%Y')} "
                f"(видалено відміток: {removed})"
            ),
            subject_worker_id=worker_id,
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return removed


async def reset_day_attendance(db: AsyncSession, work_date: date, director: Worker) -> int:
    """
    «Скинути явку всім за день»: every mark of every worker for the date dies
    and the whole line-worker roster is tombstoned, so each foreman starts
    the day's marking again from a clean sheet.
    """
    await pass_exported_day(db, work_date, director)

    marked_res = await db.execute(
        select(Attendance.worker_id)
        .where(
            Attendance.shift_id.in_(select(Shift.id).where(Shift.date == work_date)),
            Attendance.worker_id.isnot(None),
        )
        .distinct()
    )
    # The query already excludes a NULL worker_id (SET NULL on a deleted
    # worker); the comprehension is what says so to the type checker.
    marked_ids = {wid for wid in marked_res.scalars().all() if wid is not None}
    if not marked_ids:
        raise HTTPException(status_code=409, detail="За цю дату немає жодної відмітки")

    # Tombstone the marked AND everyone eligible for the auto default row:
    # without the second group, a worker whose row had not been created yet
    # would pop back up auto-present the moment a foreman reloads the panel.
    eligible_res = await db.execute(
        select(Worker.id).where(Worker.system_role.notin_(management_roles()))
    )
    tombstone_ids = sorted(marked_ids | set(eligible_res.scalars().all()))

    # «Ш-6»: every mark of the date kept before it goes.
    voided = await _void_marks(db, work_date, director, "reset_day")
    voided_by_worker: dict[int, list[Any]] = {}
    for row in voided:
        if row.worker_id is not None:
            voided_by_worker.setdefault(row.worker_id, []).append(row)

    result = await db.execute(
        delete(Attendance)
        .where(Attendance.shift_id.in_(select(Shift.id).where(Shift.date == work_date)))
        .execution_options(synchronize_session=False)
    )
    # A DELETE always comes back as a CursorResult; the base `Result` the
    # session is declared to return is the one that has no rowcount.
    removed = cast("CursorResult[Any]", result).rowcount or 0

    stmt = pg_insert(AttendanceReset).values(
        [
            {"worker_id": wid, "work_date": work_date, "reset_by_name": director.full_name}
            for wid in tombstone_ids
        ]
    )
    await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_attendance_resets_worker_date",
            set_={"reset_by_name": stmt.excluded.reset_by_name, "created_at": func.now()},
        )
    )

    # One history entry per worker whose day was erased — the dossier reads
    # per worker, and «всім» must be findable from any of them. Only the
    # marked: tombstoning the unmarked prevents auto rows, but nothing about
    # their day was rewritten.
    db.add_all(
        AttendanceHistory(
            worker_id=wid,
            work_date=work_date,
            actor_name=director.full_name,
            action="reset_day",
            details=(
                f"скинув явку всім за день - {_what_was_there(voided_by_worker.get(wid, []))}"
            ),
        )
        for wid in sorted(marked_ids)
    )
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Явка",
            description=(
                f"Скинув явку ВСІМ за {work_date.strftime('%d.%m.%Y')} "
                f"(видалено відміток: {removed})"
            ),
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return removed
