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

**A supervisor's own mark never waits in a draft («ДФ-3», P-149, 16.11.2026).**
The programmer marks nobody but himself, and on that day his own mark sat in
an unsubmitted draft of his own book, so the 17:40 export never saw it. A supervisor (rank ≥
`SUPERVISOR_RANK` who may mark himself) hands nobody in, so wherever his own
mark would stay in a draft it goes to the date's management shift instead,
unlocked and authored by himself (`own_mark_never_waits`, the one gate). A
person's own row lives in one counted place per date, read in one order
(`own_row_home`): a locked row anywhere, then the management shift, then the
person's own shift. A foreman, a senior and a group leader keep the old rule:
their own mark in the book goes with the hand-in.
"""

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import (
    ColumnElement,
    and_,
    case,
    delete,
    func,
    literal,
    not_,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import AttendanceLockedError
from core.role_registry import SUPERVISOR_RANK, role_rank
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Attendance, Shift, Worker, WorkLog

# The journal the «ДФ-1» repair writes to, so a reader finds both in one place.
JOURNAL = "Зміна"
# The hours the panel prefills on a look (`get_or_create_shift`).
PREFILL_HOURS = 9

# What every attendance door says about a day a manager settled — the shared
# row writer (`foreman_service.write_attendance_row`) and the own-mark doors.
ATTENDANCE_LOCKED_REFUSAL = "Явку цього працівника закріпив керівник - змінити її може лише він"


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
        Attendance.hours != PREFILL_HOURS,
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
                subject_worker_id=writer.id,
            )
        )
    return removed


def own_mark_never_waits(person: Worker) -> bool:
    """Whether this person's own mark skips every draft («ДФ-3», D1).

    The owner's card «В-122», answered by its starred option: supervisors only — the director, the
    programmer and the shift lead — on top of `may_mark_self`, so a holder
    excluded from self-marking whose column is still on is never redirected.
    The one gate: an answer «b» (everybody who may mark themselves) widens it
    here and nowhere else.
    """
    from services.self_attendance import may_mark_self

    return may_mark_self(person) and role_rank(person.system_role) >= SUPERVISOR_RANK


def book_hands_in_decided_only(person: Worker) -> bool:
    """Whether this person's book hands in only the rows somebody decided («ДФ-3», D9; P-154 C1).

    The rank alone. D9 is about what a supervisor's press means for OTHER
    people's rows; whether he may mark HIMSELF (`may_mark_self`: the per-person
    switch, the HR and accountant exclusion) decides only where his own row
    lives — that is `own_mark_never_waits`, the gate of D1–D5 and D7 and of
    nothing else. A director who switched self-marking off, or an office
    bundle raised to rank 5, would otherwise hand in the whole prefilled roster.
    """
    return role_rank(person.system_role) >= SUPERVISOR_RANK


async def undecided_prefill_count(db: AsyncSession, shift: Shift, holder_id: int) -> int:
    """The other people's untouched prefills in a draft («ДФ-3», P-154 C2).

    What a supervisor's hand-in would leave out right now — the same `_others`
    / `_touched` pair `drop_untouched_prefills` deletes by. 0 outside a draft:
    a closed or exported book has nothing left to leave out.
    """
    if shift.status != "draft":
        return 0
    res = await db.execute(
        select(func.count())
        .select_from(Attendance)
        .where(_others(shift.id, [holder_id]), not_(_touched()))
    )
    return int(res.scalar_one())


async def others_rows_count(db: AsyncSession, shift_id: int, holder_id: int) -> int:
    """How many rows of other people a book holds — what its hand-in put in («ДФ-3», C2)."""
    res = await db.execute(
        select(func.count()).select_from(Attendance).where(_others(shift_id, [holder_id]))
    )
    return int(res.scalar_one())


@dataclass
class OwnRow:
    """A person's own row and the shift that holds it."""

    row: Attendance
    shift: Shift


async def own_row_home(db: AsyncSession, person_id: int, work_date: date) -> OwnRow | None:
    """Where the person's own row of the date lives («ДФ-3», D2). Reads only.

    One order for every door: a LOCKED row of the person wherever it stands (a
    manager settled the day; the lock wins), then the person's row in the date's
    management shift, then the person's row in their own shift. `.first()`, never
    `.one_or_none()`: an override writes a locked copy into every shift holding
    the person, so two rows of one person on one date are legal and must not
    raise.

    Flushes first: the production session runs with `autoflush=False`, and the
    `populate_existing` read below would otherwise overwrite a pending change
    on a loaded row or shift (a `last_activity_at` stamp) with the stored one.
    """
    await db.flush()
    res = await db.execute(
        select(Attendance, Shift)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(
            Shift.date == work_date,
            Attendance.worker_id == person_id,
            or_(
                Attendance.locked_at.isnot(None),
                Shift.is_management.is_(true()),
                Shift.foreman_id == person_id,
            ),
        )
        .order_by(
            case((Attendance.locked_at.isnot(None), 0), else_=1),
            case((Shift.is_management.is_(true()), 0), (Shift.foreman_id == person_id, 1), else_=2),
            Attendance.id,
        )
        .limit(1)
        # Fresh values, not the identity map's: the writes after a read here
        # are Core statements, and a save answered with the row it just
        # replaced would show the card the old hours.
        .execution_options(populate_existing=True)
    )
    found = res.first()
    return OwnRow(row=found[0], shift=found[1]) if found else None


async def management_row(db: AsyncSession, person_id: int, work_date: date) -> OwnRow | None:
    """The person's row in the date's management shift, if it holds one. Reads only.

    Flushes first, for the reason `own_row_home` gives.
    """
    await db.flush()
    res = await db.execute(
        select(Attendance, Shift)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(
            Shift.date == work_date,
            Shift.is_management.is_(true()),
            Attendance.worker_id == person_id,
        )
        .limit(1)
        .execution_options(populate_existing=True)
    )
    found = res.first()
    return OwnRow(row=found[0], shift=found[1]) if found else None


def _journal_move(
    db: AsyncSession,
    actor_name: str,
    person_name: str,
    draft: Shift,
    *,
    subject_worker_id: int | None = None,
) -> None:
    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type="Явка",
            description=(
                f"Власну відмітку {person_name} за {draft.date.strftime('%d.%m.%Y')} "
                f"перенесено з чернетки #{draft.id} у корекцію керівництва"
            ),
            subject_worker_id=subject_worker_id,
        )
    )


async def take_own_rows_out(db: AsyncSession, person: Worker, shift: Shift, actor_name: str) -> int:
    """Delete the person's unlocked own rows from a shift whose date the management
    shift now answers for. Journals one «Явка» line when anything went; no commit.

    A locked row stays: a manager's settlement is not this rule's to move.
    """
    res = await db.execute(
        delete(Attendance)
        .where(
            Attendance.shift_id == shift.id,
            Attendance.worker_id == person.id,
            Attendance.locked_at.is_(None),
        )
        .returning(Attendance.id)
        .execution_options(synchronize_session=False)
    )
    removed = len(res.scalars().all())
    if removed:
        _journal_move(db, actor_name, person.full_name, shift, subject_worker_id=person.id)
    return removed


async def own_mark_out_of_draft(
    db: AsyncSession, person: Worker, draft: Shift, actor_name: str
) -> Shift | None:
    """D2 (4): the management shift for a supervisor whose own shift stays a draft.

    None — the old rule holds and the row stays in the draft — for everybody
    `own_mark_never_waits` refuses, and on a day already exported (D3): nothing
    here makes a management shift or writes into an exported day by itself.
    Otherwise the unlocked own row the draft still holds goes, journaled, and the
    caller writes the mark into the returned shift. No commit.
    """
    from services.exported_day import day_is_exported

    if not own_mark_never_waits(person) or await day_is_exported(db, draft.date):
        return None
    target = await management_shift(db, draft.date)
    await take_own_rows_out(db, person, draft, actor_name)
    return target


async def move_own_row_on_reopen(
    db: AsyncSession, holder: Worker, shift: Shift, actor_name: str
) -> bool:
    """D2 (4), the third road: a recall must not take a supervisor's own day off the count.

    Only a manual own row moves — written by the holder, unlocked, not the
    submit's automatic one; a foreman's row, an auto row and a locked row stay
    where they are. Where the management shift already holds the holder, the
    draft's copy goes instead. The caller checks the exported day (D3) before it
    turns the shift back into a draft. No commit.
    """
    if not own_mark_never_waits(holder):
        return False
    # A pending change survives the reads below on the `autoflush=False` session.
    await db.flush()
    res = await db.execute(
        select(Attendance.id).where(
            Attendance.shift_id == shift.id,
            Attendance.worker_id == holder.id,
            Attendance.edited_by_id == holder.id,
            Attendance.locked_at.is_(None),
            Attendance.is_auto_self.is_(False),
        )
    )
    own_id = res.scalar_one_or_none()
    if own_id is None:
        return False
    target = await management_shift(db, shift.date)
    # Copy, then delete — never re-point `shift_id` after reading the management
    # shift (invariant 8): a card mark landing in the same second would hit
    # `uq_attendances_shift_worker` and the recall would answer 500. Whoever is
    # already there wins; the draft's copy goes either way.
    copied = [
        Attendance.worker_id,
        Attendance.spec_code,
        Attendance.is_present,
        Attendance.hours,
        Attendance.minutes,
        Attendance.absence_reason,
        Attendance.edited_by_id,
        Attendance.is_auto_self,
        Attendance.comment,
        Attendance.marked_at,
    ]
    await db.execute(
        pg_insert(Attendance)
        .from_select(
            ["shift_id", *[c.key for c in copied]],
            select(literal(target.id), *copied).where(Attendance.id == own_id),
        )
        .on_conflict_do_nothing(constraint="uq_attendances_shift_worker")
    )
    await db.execute(
        delete(Attendance)
        .where(Attendance.id == own_id)
        .execution_options(synchronize_session=False)
    )
    _journal_move(db, actor_name, holder.full_name, shift, subject_worker_id=holder.id)
    return True


def line_is_default(line: Any) -> bool:
    """Whether a payload line says only what the panel's prefill says («ДФ-3», D9).

    The payload-side mirror of the value tests in `_touched`: present, 9 hours,
    0 minutes, no note. An absent line or one with other hours is an answer
    whatever the server holds.
    """
    return (
        bool(line.is_present)
        and line.hours == PREFILL_HOURS
        and (getattr(line, "minutes", 0) or 0) == 0
        and not (getattr(line, "comment", None) or "").strip()
    )


async def undecided_default_lines(
    db: AsyncSession, shift: Shift, lines: dict[int, Any], holder_id: int
) -> set[int]:
    """The payload lines of a supervisor's hand-in that nobody decided («ДФ-3», D9).

    Decided from the server's rows BEFORE anything is written, on every status:
    the tablet's payload is the whole book, prefills included, and the upsert
    would stamp an author on each. A line drops out when it says only the
    default AND
    - the server's row for that person is an untouched prefill (`_touched`), or
    - there is no server row and the shift is NOT a draft — a replay onto a
      closed or exported shift whose prefills were already removed.
    In a draft every roster person without a management post already holds a
    prefill, so a line with no row there is a tap whose PUT failed (a manager
    marked «Присутній 9 год»): it counts as decided. The holder's own line is
    never this rule's — «ДФ-3» D2/D4 place it.
    """
    candidates = {wid for wid, line in lines.items() if wid != holder_id and line_is_default(line)}
    if not candidates:
        return set()
    res = await db.execute(
        select(Attendance.worker_id, _touched()).where(
            Attendance.shift_id == shift.id, Attendance.worker_id.in_(candidates)
        )
    )
    held = {wid: bool(touched) for wid, touched in res.all()}
    return {
        wid
        for wid in candidates
        if (wid in held and not held[wid]) or (wid not in held and shift.status != "draft")
    }


async def drop_untouched_prefills(
    db: AsyncSession, shift: Shift, holder_id: int, actor_name: str
) -> int:
    """Remove the other people's untouched prefills from a supervisor's book («ДФ-3», D9).

    Called on every road that turns his own book from draft into closed — the
    button (`close_shift_and_notify`, management submitting for him included)
    and `/sync-shift`. The same `_others` / `_touched` pair `_collapse` uses, so
    the 9 hours the panel filled in on a look never reach the day's export as
    somebody's answer. The holder's own row is not this function's: «ДФ-3» D2
    and D4 decide where it lives. One «Зміна» journal line when anything went;
    no commit.
    """
    res = await db.execute(
        delete(Attendance)
        .where(_others(shift.id, [holder_id]), not_(_touched()))
        .returning(Attendance.id)
        .execution_options(synchronize_session=False)
    )
    removed = len(res.scalars().all())
    if removed:
        db.add(
            AdminActionLog(
                admin_name=actor_name,
                action_type=JOURNAL,
                description=(
                    f"Здача зміни #{shift.id} керівником: у звіт пішли лише вирішені рядки, "
                    f"знято {removed} типових рядків"
                ),
                subject_worker_id=holder_id,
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
    if not for_override:
        # «ДФ-3», D2 (1) and (2): a settled day refuses, and a row the
        # management shift already holds is where every own mark goes.
        home = await own_row_home(db, writer.id, work_date)
        if home is not None and home.row.locked_at is not None:
            raise AttendanceLockedError(ATTENDANCE_LOCKED_REFUSAL)
        if home is not None and home.shift.is_management:
            home.shift.last_activity_at = now_kyiv()
            return TargetShift(shift=home.shift)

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
            # «ДФ-3», D2 (4): a supervisor's own mark leaves the crew's draft.
            moved = await own_mark_out_of_draft(db, writer, shift, writer.full_name)
            if moved is not None:
                return TargetShift(shift=moved)
            target.crew_count = crew

    shift.last_activity_at = now_kyiv()
    await _reopened_stamp(db, shift, work_date)
    return target
