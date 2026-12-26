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
from core.timeutils import to_kyiv, today_kyiv
from database.models import AdminActionLog, Attendance, Shift, Worker
from services import worker_journal
from services.exported_day import refuse_exported_day
from services.foreman_service import write_attendance_row
from services.own_shift import crew_count, own_mark_never_waits, own_row_home, target_shift_for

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
#
# «БХ-1» (13.11.2026): the accountant is the same case -- an office worker whose
# hours whoever runs payroll enters -- so the builtin `accountant` joins `hr`.
SELF_MARK_EXCLUDED_ROLES = frozenset({"hr", "accountant"})

# The same exclusion by post. The roles set above matches the builtin `hr`
# bundle only, and the «HR-менеджер» post points at a hidden bundle of its own
# (`post_<id>`), so a new HR registered on that post wore a bundle the set
# could not see and followed her switch like a senior. The owner, 16.10.2026
# («Никогда сам»): his rule of 28.08.2026 («кроме ейчар менеджер», migration
# `a3f7c81b5d24`) holds for the post as well — HR never marks herself, whichever
# bundle she wears.
# The «Бухгалтер» post joins it with its bundle («БХ-1»).
SELF_MARK_EXCLUDED_POSTS = frozenset({"hr_manager", "accountant"})

# The posts whose switch starts ON («Ч-1», the owner's voice note of
# 15.10.2026): the two seniors and the group leader watch their people AND
# work beside them, so their own row belongs in the list they look at from the
# first day. Everybody else starts OFF — the shift lead and HR by his words
# («изначально нельзя»), the brigadier and the line by «все остальные».
#
# Codes rather than a rank, for the reason the exclusion above is a code: the
# line the owner drew does not follow rank (the group leader sits at 4, the
# shift lead at 5, and only the first is on). A column on «Довідник посад» is
# the step if a fourth post ever joins — three rows did not earn a migration.
#
# A default, not a rule: the switch stays a per-person setting the dossier
# changes by hand, and `self_mark_is_offered` above still decides whether it
# means anything at all.
SELF_MARK_DEFAULT_POSTS = frozenset({"senior_solderer", "senior_welder", "group_leader"})


def default_can_mark_self(post_code: str | None) -> bool:
    """Whether a card on this post starts with «Може відмічати себе» on."""
    return post_code in SELF_MARK_DEFAULT_POSTS


def follow_post_default(worker: Worker, post_code: str | None) -> str | None:
    """Set the switch to the post's default. No commit.

    Returns the journal fragment — the same «може відмічати себе: Так/Ні» the
    dossier's own save writes — when the value moved, and None when it was
    already the default, so a caller journals a change and never a no-op.
    Called by every act that lands a person on a post's base: the post change,
    the trainee promotion and «Повернути права посади».
    """
    target = default_can_mark_self(post_code)
    if bool(worker.can_mark_self) == target:
        return None
    worker.can_mark_self = target
    return f"може відмічати себе: {'Так' if target else 'Ні'}"


def self_mark_is_offered(worker: Worker) -> bool:
    """Whether the per-person switch means anything on this person's card.

    The two halves above the switch: the rank floor and the named exclusion —
    by bundle (`SELF_MARK_EXCLUDED_ROLES`) and by post
    (`SELF_MARK_EXCLUDED_POSTS`, 16.10.2026).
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
        and worker.specialization not in SELF_MARK_EXCLUDED_POSTS
    )


# M2-21a, F7: the sentence every office route answers on one's own card.
OWN_HOURS_REFUSAL = "Власні години править керівник"


def own_hours_locked(actor: Worker, subject_id: int | None) -> bool:
    """Whether this is the actor's own card and the actor is barred from editing it."""
    return subject_id == actor.id and not self_mark_is_offered(actor)


def refuse_own_hours(actor: Worker, subject_id: int | None) -> None:
    """403 when the actor is the subject and is excluded from self-marking.

    The rule «HR never marks herself» (`SELF_MARK_EXCLUDED_ROLES`,
    `SELF_MARK_EXCLUDED_POSTS`) held at the self-mark's own door and nowhere
    else: the dossier's override, the reset, the payment routes and the personal
    rate all let her rewrite and settle the very hours the rule keeps from her.
    The same predicate the card reads, so a screen and a refusal cannot disagree.
    """
    if own_hours_locked(actor, subject_id):
        raise ForbiddenError(OWN_HOURS_REFUSAL)


def may_mark_self(worker: Worker) -> bool:
    """All three: the rank's default, the named exclusion, and the person's switch.

    Public because `foreman_service` asks the same question from the other side:
    it refuses to accept a shift from somebody who may mark themselves and has
    not. The two must agree exactly, or the panel demands a mark this module
    would then refuse to record — so there is one predicate and both read it.
    """
    return self_mark_is_offered(worker) and worker.can_mark_self is True


async def _own_row(db: AsyncSession, worker: Worker) -> tuple[Attendance | None, str | None, int]:
    """This person's own mark for today, where it lives, and that shift's status.

    Deliberately not «any mark for today»: a foreman who marked the director
    present wrote a row in HIS shift, and that is his statement about somebody
    else, not something this widget may edit away. Since «ДФ-3» the place is
    `own_shift.own_row_home` — a manager's locked row wherever it stands, then
    the date's management shift (where a supervisor's own mark lives), then the
    person's own shift — the same order the write follows, read with `.first()`
    because one person may hold two rows on one date.

    The status rides along because a mark inside a draft is saved and still
    absent from the board and the export until the draft is handed in («ДФ-1b»),
    and with it how many people the crew of that draft holds («Х-10»): since
    29.10.2026 a self-mark stays in a draft only when somebody runs a crew in it.
    """
    home = await own_row_home(db, worker.id, today_kyiv())
    if home is None:
        return None, None, 0
    status = home.shift.status
    crew = await crew_count(db, home.shift.id, [worker.id]) if status == "draft" else 0
    return home.row, status, crew


async def _draft_others(db: AsyncSession, worker: Worker) -> int:
    """The marks of other people in the person's own draft of today; 0 without one.

    «ДФ-3», D7: a supervisor's own mark is counted at once, the crew's marks he
    touched in «Години» are not — the card names how many still wait.
    """
    res = await db.execute(
        select(Shift.id).where(
            Shift.date == today_kyiv(),
            Shift.foreman_id == worker.id,
            Shift.status == "draft",
        )
    )
    draft_id = res.scalar_one_or_none()
    return await crew_count(db, draft_id, [worker.id]) if draft_id is not None else 0


def _state(
    worker: Worker,
    row: Attendance | None,
    shift_status: str | None,
    crew: int = 0,
    draft_others: int = 0,
) -> dict[str, Any]:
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
        # that shift is handed in. The card says so instead of «saved» alone,
        # naming how many people that crew holds («Х-10»).
        "shift_status": shift_status,
        "crew_count": crew,
        # «ДФ-3», D7: the server's answer to D1, so the page does not repeat the
        # rank rule — this person's own mark never waits in a draft.
        "own_never_waits": own_mark_never_waits(worker),
        "draft_others": draft_others,
    }


async def _read_state(db: AsyncSession, worker: Worker) -> dict[str, Any]:
    return _state(worker, *await _own_row(db, worker), draft_others=await _draft_others(db, worker))


async def own_attendance(db: AsyncSession, worker: Worker) -> dict[str, Any]:
    """Today's own mark as it stands. Readable even when marking is not allowed.

    `allowed: false` with the real state, rather than a refusal: somebody whose
    switch is off should still see what their day says, and the widget renders
    it as a sentence instead of a form.
    """
    return await _read_state(db, worker)


async def mark_own_attendance(
    db: AsyncSession, worker: Worker, data: AttendanceUpdate
) -> dict[str, Any]:
    """Record how long you were here today.

    Raises `AttendanceLockedError` (through the shared row writer) when a
    director has settled the day, and `ShiftStateError` once the date has gone
    to Drive — the same two refusals every other timesheet writer honours.
    """
    if not may_mark_self(worker):
        raise ForbiddenError("Відмічати власну явку вам не дозволено - зверніться до керівництва")

    today = today_kyiv()
    # «Х-9»: after 17:40 the day is on Drive. The card has no confirmation of
    # its own, so a holder of CORRECT_EXPORTED_DAY is sent to the person's card
    # by the refusal's sentence, and everybody else is told who can.
    await refuse_exported_day(db, today, worker)

    # «Х-10»: the one rule for where the row goes (services/own_shift.py) —
    # created closed, written into closed, a look-draft collapsed, or left in a
    # draft whose crew somebody is actually marking.
    target = await target_shift_for(db, worker, today, subject_id=worker.id, for_override=False)

    await write_attendance_row(db, target.shift.id, worker.id, data, edited_by_id=worker.id)

    # A shift holding nothing but this one mark is finished the moment it is
    # written: nobody is going to press «Здати зміну» on a director's day, and
    # the 17:40 export claims `closed` shifts only (services/export_job.py).
    # `target_shift_for` closed it already; a shift with a crew in it keeps its
    # status, and opening the foreman panel on a closed one changes nothing
    # («ДФ-1», 02.10.2026): a crew comes in only through the reopen button,
    # «Відкрити зміну для бригади» (foreman_service.reopen_shift).

    spent = f"{data.hours} год {data.minutes} хв" if data.is_present else "відсутній"
    db.add(
        AdminActionLog(
            admin_name=worker.full_name,
            action_type="Явка",
            description=(f"Відмітив(ла) власну явку за {today.strftime('%d.%m.%Y')}: {spent}"),
            subject_worker_id=worker.id,
        )
    )
    await db.commit()
    logger.info("[ЯВКА] %s відмітив(ла) себе: %s", worker.full_name, spent)

    return await _read_state(db, worker)


# Who the repair below writes as, in both journals: a script the owner ran,
# named so a reader of the card's «Журнал» does not look for a person.
DEFAULTS_REPAIR_ACTOR = "Скрипт «Ч-1»"


async def cards_below_post_default(db: AsyncSession) -> list[Worker]:
    """Live cards on a default-on post whose switch is still off. Reads only.

    The rows `default_can_mark_self` never reached: a senior or a group leader
    created or moved onto the post before «Ч-1» was deployed. Only false → true
    is a repair; a card on any other post that holds true is somebody's hand
    (or the backfill of «Х-M» for the live management, the owner's answer
    of 07.10.2026) and is not this script's business. Archived cards wait for the
    day they come back, when the post change sets them anyway.
    """
    res = await db.execute(
        select(Worker)
        .where(
            Worker.specialization.in_(SELF_MARK_DEFAULT_POSTS),
            Worker.can_mark_self.is_(False),
            Worker.archived_at.is_(None),
        )
        .order_by(Worker.id)
    )
    return list(res.scalars().all())


async def apply_post_defaults(db: AsyncSession) -> list[Worker]:
    """Turn the switch on for every card `cards_below_post_default` finds. Commits.

    One journal line per person, the same «може відмічати себе: Так» the
    dossier's own save writes, so the card's «Журнал» reads the repair the way
    it reads a hand on the switch.
    """
    cards = await cards_below_post_default(db)
    for worker in cards:
        note = follow_post_default(worker, worker.specialization)
        if note is None:
            continue
        line = f"Змінено профіль '{worker.full_name}': {note}"
        db.add(
            AdminActionLog(
                admin_name=DEFAULTS_REPAIR_ACTOR,
                action_type="Профіль",
                description=line,
                subject_worker_id=worker.id,
            )
        )
        worker_journal.record(
            db,
            worker_id=worker.id,
            actor_name=DEFAULTS_REPAIR_ACTOR,
            action_type="other",
            details=line,
        )
    await db.commit()
    return cards
