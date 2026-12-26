"""The two morning passes over the office columns on `workers`.

Both exist because the answer changes with the calendar rather than with
anything a person does, so somebody has to look every day.

`unarchive_started` is the second half of «дата виходу». A hire entered before
their first day waits in the archive (owner's choice of variant, 27.08.2026):
`starts_on` alone had already hidden them from the foremen, but they still sat
in «Штат», in the HR calendar and in every export as a blank row three weeks
early. The archive keeps them out of all of it, and this job is what lets them
back in on the morning the date names.

`stamp_employed_since` is the going-forward half of «Працює з». The column was
backfilled once by `a3d7f1c9e582` from the earliest shift somebody was marked
present on; this repeats exactly that rule, once a day, so a new hire's first
day is filled in from the evidence rather than from anybody's memory. Doing it
here rather than in the four code paths that write an attendance mark is
deliberate: one rule, one statement, no chance of the paths drifting apart.

Both are registered in scheduler_service under job_guard, and both re-raise
(invariant 22) — a hire who quietly failed to come out of the archive is a
person nobody can mark present, on their first day at work.
"""

from datetime import date
from typing import Any, cast

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.engine import CursorResult

from core.logger import logger
from core.permissions import Permission
from core.timeutils import to_kyiv, today_kyiv
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, Attendance, Role, Shift, Worker
from services import worker_journal
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission
from services.telegram_service import escape_html, notify_chats


def not_yet_started() -> ColumnElement[bool]:
    """«В архіві, бо ще не вийшов» — as opposed to «в архіві, бо пішов».

    Both are the same two columns, and telling them apart is the whole cost of
    variant 2. A hire entered for next Monday is archived exactly like somebody
    who left the plant, and every list that says «архів» would otherwise call
    them a leaver three weeks before their first shift.

    A reason says the opposite («Ш-6»): a pre-registered card archived on
    purpose — a duplicate, or a hire who never came — is in the archive
    because somebody decided so, not because the date is still ahead. The
    reason is NULL on every card that is not archived (the CHECK), so this
    changes nothing for the live roster.
    """
    return and_(
        Worker.starts_on.isnot(None),
        Worker.starts_on > today_kyiv(),
        Worker.archive_reason.is_(None),
    )


def had_left_before(worker: Worker | None, work_date: date) -> bool:
    """Was this person already out of the plant before that day started?

    Not `archived_at IS NOT NULL`. The owner's rule is that the days before
    the archive are paid (27.08.2026), so somebody archived at lunchtime still
    belongs in the morning they worked — and in no day's sheet after it. The
    archive is a fact with a date on it, and this is the only reading of it
    that does not either pay a leaver for March or unpay somebody for the
    morning of the day they left.

    `None` is a deleted worker, and invariant 3 keeps those rows: `SET NULL`
    erased who it was, so there is nothing here to judge.
    """
    if worker is None or worker.archived_at is None:
        return False
    return to_kyiv(worker.archived_at).date() < work_date


def on_the_books() -> ColumnElement[bool]:
    """Everyone the office still has a card for: working, or about to be.

    `archived_at IS NULL` alone stopped being that test on 27.08.2026. Before
    variant 2 a future hire was an ordinary un-archived row that the rosters
    hid by date; now they are archived, and a plain archive filter would drop
    them out of «Штат» — the very list HR entered them into — the moment they
    were saved.
    """
    return or_(Worker.archived_at.is_(None), not_yet_started())


def on_the_staff() -> ColumnElement[bool]:
    """Everybody whose bundle is not an outside partner's («У-1», 02.10.2026).

    The order partner from Dnipro has a card -- he signs in, and the programmer
    has to find him -- but he is not on the plant's books: no attendance, no
    table, no roster, no TV, no roster sheet. Every list of the floor adds this
    beside its own filters; HR «Люди» does not, and groups him last instead.
    `system_role` is NOT NULL and `roles.code` is the key, so NOT IN is safe.
    """
    return Worker.system_role.not_in(select(Role.code).where(Role.is_external.is_(True)))


def hik_desired() -> ColumnElement[bool]:
    """Who should be able to open the door: the people the portal must hold with access.

    «ХК-1». Not archived, already started (`starts_on` NULL or not after today),
    and on the staff -- not the order partner from Dnipro, who signs in to the
    site and never walks through the plant's door.

    **The hidden are included** (the owner's fork of 17.10.2026:
    «весь штат, включно з прихованими»). `foreman_service.on_the_floor_today()` is the
    nearest predicate and drops them on purpose: stealth keeps somebody off the
    rosters, the TV and the boards, which are lists other people read. The door
    is not a list -- it is a lock in front of a person who works here, and a
    hidden director locked out of the building would be stealth turned into a
    dismissal. So this is `on_the_floor_today()` without its first condition,
    and it lives here beside `on_the_books()` rather than there.

    A hire entered for a future date sits in the archive until the 00:05 job
    releases them, so `archived_at IS NULL` already keeps them out; the date
    test is the second half for a card un-archived by hand before its date.
    """
    return and_(
        Worker.archived_at.is_(None),
        or_(Worker.starts_on.is_(None), Worker.starts_on <= today_kyiv()),
        on_the_staff(),
    )


async def unarchive_started() -> None:
    """Takes today's starters out of the archive and tells HR."""
    async with AsyncSessionLocal() as db:
        try:
            today = today_kyiv()
            # `<=`, not `==`: a day the server was off is a day nobody was let
            # out, and «щось пішло не так учора» must not cost somebody their
            # first morning. The whole backlog comes out at once.
            #
            # `archived_at IS NOT NULL` on purpose — somebody HR already
            # un-archived by hand is not this job's business, and the log line
            # would be a second announcement of the same event.
            #
            # `archive_reason IS NULL` («Ш-6»): a card archived with a reason
            # was archived on purpose — a duplicate, a hire who never came —
            # and the date it carries must not undo that. It stays, and its
            # journal says why.
            due = (
                await db.execute(
                    select(Worker.id, Worker.full_name, Worker.starts_on).where(
                        Worker.starts_on.isnot(None),
                        Worker.starts_on <= today,
                        Worker.archived_at.isnot(None),
                        Worker.archive_reason.is_(None),
                    )
                )
            ).all()
            if not due:
                return

            for worker_id, full_name, starts_on in due:
                released = (
                    f"'{full_name}' вийшов з архіву: настала дата виходу "
                    f"{starts_on.strftime('%d.%m.%Y')}"
                )
                db.add(
                    AdminActionLog(
                        admin_name="Система",
                        action_type="Архів",
                        description=released,
                        subject_worker_id=worker_id,
                    )
                )
                # «Архів», not «Профіль»: the person left the archive, which is
                # the same event the two manual doors write, and a reader
                # scanning for it must find the automatic release beside them.
                # The actor is «Система» because nobody decided this morning —
                # the date did, three weeks ago.
                worker_journal.record(
                    db,
                    worker_id=worker_id,
                    actor_name="Система",
                    action_type="archive",
                    details=released,
                )

            # `starts_on` is cleared with the archive stamp. It described a day
            # in the future and that day is today, so leaving it set would put
            # «вийде 27.08» on the card of somebody standing in the shop.
            await db.execute(
                update(Worker)
                .where(Worker.id.in_([worker_id for worker_id, _, _ in due]))
                # `archive_reason` goes with the stamp for the same reason
                # `restore_worker` clears it («К-N16»), and here it is not only
                # tidiness: `ck_workers_archive_reason_archived` forbids a
                # reason on somebody who is not archived, so a row that carries
                # one — a leaver whose card was later given a return date —
                # would fail this single UPDATE and roll back the whole batch,
                # leaving EVERYBODY due that morning in the archive.
                .values(
                    archived_at=None,
                    archived_by_id=None,
                    starts_on=None,
                    archive_reason=None,
                )
                .execution_options(synchronize_session=False)
            )
            await db.commit()
            logger.info("[ШТАТ] Released %d starter(s) from the archive", len(due))

            # Told to whoever registers people, because that is who has to
            # finish the card: the post, the photograph, the paperwork. By the
            # right rather than the role code, like every other audience since
            # the audit of 26.08.2026.
            recipients = await workers_with_permission(db, Permission.REGISTER_WORKERS)
            chat_ids = await filter_chats(db, "worker_starts_today", recipients)
            if not chat_ids:
                return
            # Escaped for the same reason as everywhere else a typed name meets
            # parse_mode="HTML" — see `escape_html`.
            listed = "\n".join(f"• {escape_html(name)}" for _, name, _ in due)
            await notify_chats(
                chat_ids,
                "🗓 <b>СЬОГОДНІ ВИХОДЯТЬ НА РОБОТУ</b>\n\n"
                f"Ці працівники повернулися зі стану «вийде пізніше» "
                f"і вже є в усіх списках:\n{listed}",
            )
        except Exception:
            await db.rollback()
            logger.exception("[ШТАТ] Failed to release today's starters")
            raise


async def stamp_employed_since() -> int:
    """Fills «Працює з» from the earliest shift each person was present on.

    The same rule `a3d7f1c9e582` backfilled once, run again nightly: only rows
    where the column is still empty, only `is_present` marks, and the working
    day taken from `shifts.date` rather than from when the mark was typed.

    Whoever has never been marked present stays NULL and stays on the
    «До заповнення» worklist — which is right, because for them the database
    genuinely does not know, and the tab exists so HR can say. Whoever already has a date is
    left alone: a rehire, or a month worked before the plant had this system,
    is something a person typed and this job does not know better.

    Returns how many rows the statement touched, for the log.
    """
    async with AsyncSessionLocal() as db:
        try:
            first_day = (
                select(func.min(Shift.date))
                .select_from(Attendance)
                .join(Shift, Shift.id == Attendance.shift_id)
                .where(
                    Attendance.worker_id == Worker.id,
                    Attendance.is_present.is_(True),
                )
                .correlate(Worker)
                .scalar_subquery()
            )
            # `IS NOT NULL` on the subquery rather than an EXISTS beside it:
            # one correlated scan instead of two, and — the reason it is here
            # at all — without it every never-marked person would be "updated"
            # from NULL to NULL and the rowcount in the log would be the whole
            # plant every single night.
            result = await db.execute(
                update(Worker)
                .where(Worker.employed_since.is_(None), first_day.isnot(None))
                .values(employed_since=first_day)
                .execution_options(synchronize_session=False)
            )
            # `Result` has no rowcount in the type stubs; `CursorResult` does,
            # and an UPDATE always returns one.
            filled = int(cast("CursorResult[Any]", result).rowcount)
            await db.commit()
            if filled:
                logger.info("[ШТАТ] Stamped «Працює з» on %d worker(s)", filled)
            return filled
        except Exception:
            await db.rollback()
            logger.exception("[ШТАТ] Failed to stamp «Працює з»")
            raise
