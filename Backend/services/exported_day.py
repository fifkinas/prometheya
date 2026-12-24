"""A mark rewritten on a day that has already gone to Drive («Х-9», 29.10.2026).

Until today a day exported at 17:40 refused every attendance writer with one
sentence, and the way past it was three acts on two screens: unlock the day in
«Закриття дня», come back to the person's card, rewrite the mark, go back and
press «Сформувати корекцію». The owner met that refusal four times on one
screen (one toast per shift) and asked for the opposite: the programmer, the
director and the shift lead may change everything — with the consequences
written out and a confirmation asked.

So every director attendance writer, and the supervisor branch of
`foreman_service.assert_can_edit_shift`, asks `pass_exported_day` first:

1. The day is not exported — nothing to say, the write goes ahead.
2. The caller lacks CORRECT_EXPORTED_DAY — 409, one sentence naming who can.
3. The caller holds it and has not confirmed — 409 with `code: day_exported`
   and the facts the screen renders as its confirmation: when and by whom the
   day was shipped, the revision now and the one this press will make, the
   files, the person's merged mark before and after, and the day's pay before
   and after when the person has a rate.
4. Confirmed with a reason — the day is unlocked inside the caller's
   transaction (`unlock_exported_day`), the caller writes its mark and commits,
   and `after_commit` tells the other supervisors and starts the re-export in
   the background under `job_guard`: a failure reaches Telegram and leaves the
   day in «Не зведено — сформуйте корекцію», where the button still works.
"""

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, ShiftStateError, ValidationError
from core.logger import logger
from core.permissions import Permission
from core.security import permissions_for
from core.stealth import authors_for
from core.timeutils import to_kyiv
from database.models import DayExport, Shift, Worker
from services.director_day_export import (
    day_unlocked_notice,
    get_day_export_state,
    notify_day_unlocked,
    unlock_exported_day,
)

MIN_REASON = 5

REASON_REFUSAL = "Вкажіть причину зміни після зведення"


def no_right_refusal(work_date: date) -> str:
    """The sentence for somebody who cannot correct a shipped day."""
    return (
        f"Табель за {work_date:%d.%m.%Y} вже зведено. Зміну після зведення вносить "
        "директор, керівник зміни або програміст з картки людини"
    )


class DayExportedError(ShiftStateError):
    """A holder of CORRECT_EXPORTED_DAY asked to write without confirming.

    The body carries the consequences (`extra`, merged by main.py beside
    `detail` and `code`); the screen renders them inline as the confirmation.
    """

    def __init__(self, detail: str, extra: dict[str, Any]) -> None:
        super().__init__(detail, code="day_exported")
        self.extra = extra


@dataclass
class Correction:
    """A day this request unlocked; `after_commit` finishes it."""

    work_date: date
    reason: str
    unlocked: int
    revision: int

    def message(self) -> str:
        """What the screen says once the press went through."""
        return (
            f"Явку перезаписано; корекція №{self.revision} формується - файл з’явиться "
            "на Drive за хвилину, керівники отримають повідомлення"
        )


@dataclass
class Mark:
    """A mark as the confirmation states it: present for so long, or absent."""

    is_present: bool
    hours: int = 0
    minutes: int = 0

    def view(self) -> dict[str, Any]:
        return {"is_present": self.is_present, "hours": self.hours, "minutes": self.minutes}

    @property
    def decimal_hours(self) -> Decimal:
        if not self.is_present:
            return Decimal(0)
        return Decimal(self.hours) + Decimal(self.minutes) / 60


async def day_is_exported(db: AsyncSession, work_date: date) -> bool:
    res = await db.execute(
        select(Shift.id).where(Shift.date == work_date, Shift.status == "exported").limit(1)
    )
    return res.scalar_one_or_none() is not None


def may_correct(actor: Worker) -> bool:
    return Permission.CORRECT_EXPORTED_DAY in permissions_for(actor)


async def shipped_days(db: AsyncSession, dates: Iterable[date]) -> dict[date, dict[str, Any]]:
    """Which of `dates` are on Drive now, each with what its confirmation says first.

    «Р-27y» (P-228 D3): the pay calendar opens a shipped day with the «Х-9» block
    already standing, so the reason is asked in the same window and one press
    writes, instead of a refused press and a second one. Two queries for any
    number of dates (a person's whole unpaid history can be hundreds): the
    exported dates, then the latest export row of each. The gate is unchanged:
    the write still goes through `pass_exported_day`, which decides.
    """
    wanted = set(dates)
    if not wanted:
        return {}
    exported = set(
        (
            await db.execute(
                select(Shift.date)
                .where(Shift.date.in_(wanted), Shift.status == "exported")
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    if not exported:
        return {}
    rows = (
        await db.execute(
            select(DayExport)
            .where(DayExport.work_date.in_(exported))
            .order_by(DayExport.work_date, DayExport.revision.desc())
        )
    ).scalars()
    latest: dict[date, DayExport] = {}
    for row in rows:
        latest.setdefault(row.work_date, row)
    facts: dict[date, dict[str, Any]] = {}
    for day in sorted(exported):
        last = latest.get(day)
        facts[day] = {
            "exported_at": (
                to_kyiv(last.created_at).isoformat()
                if last is not None and last.created_at is not None
                else None
            ),
            "triggered_by_name": last.triggered_by_name if last is not None else None,
            "revision": last.revision if last is not None else None,
            "next_revision": (last.revision + 1) if last is not None else 1,
            "file_name": last.file_name if last is not None else None,
        }
    return facts


async def merged_mark(db: AsyncSession, worker_id: int, work_date: date) -> Mark | None:
    """The person's day as the payroll merge settles it now. None: nobody marked."""
    from services.worked_days import load_absent_days, load_worked_days

    worked = await load_worked_days(db, work_date, work_date, worker_ids=[worker_id])
    if worked:
        total = int((worked[0].hours * 60).to_integral_value())
        return Mark(True, total // 60, total % 60)
    if await load_absent_days(db, work_date, work_date, worker_ids=[worker_id]):
        return Mark(False)
    return None


async def _pay(
    db: AsyncSession, worker: Worker, work_date: date, mark: Mark | None, post: str | None
) -> Any:
    """One day's price for a mark, by the payroll's own day function.

    `post` is the one the write will stamp (`day_post.posts_on`), so «before»
    and «after» are priced as the payments read prices the day once it is
    written («Х-12»), not at a post the person reached later.

    None when the plant has no amount for the person's rate (`amount_of`
    refuses), so the screen leaves the money line out rather than show zero.
    """
    from services.pay_rates import load_pricing
    from services.worked_days import WorkedDay, day_amount

    if mark is None or not mark.is_present:
        return Decimal(0)
    pricing = await load_pricing(db, [worker.id], last=work_date)
    day = WorkedDay(
        worker_id=worker.id,
        work_date=work_date,
        hours=mark.decimal_hours,
        spec_code=post or "",
        spec_label="",
        worker_name=worker.full_name,
    )
    return day_amount(day, pricing)


async def consequences(
    db: AsyncSession,
    work_date: date,
    *,
    subject: Worker | None = None,
    after: Mark | None = None,
    include_pay: bool = False,
) -> dict[str, Any]:
    """What a confirmed press would do, as data for the confirmation.

    `include_pay`: the day's pay before and after, for a caller who holds
    `export_salary`. `correct_exported_day` does not imply it, and the rights
    matrix can hand out the one without the other («Р-27m» review).
    """
    state = await get_day_export_state(db, work_date)
    exports = state["exports"]
    latest = exports[0] if exports else None
    facts: dict[str, Any] = {
        "work_date": work_date.isoformat(),
        "exported_at": (
            to_kyiv(latest["created_at"]).isoformat()
            if latest and latest["created_at"] is not None
            else None
        ),
        "triggered_by_name": latest["triggered_by_name"] if latest else None,
        "revision": state["last_revision"],
        "next_revision": state["next_revision"],
        "files": (
            [
                {"name": latest["file_name"], "link": latest["drive_link"]},
                *(
                    [{"name": latest["worklog_file_name"], "link": latest["worklog_link"]}]
                    if latest["worklog_file_name"]
                    else []
                ),
            ]
            if latest
            else []
        ),
    }
    if subject is not None:
        before = await merged_mark(db, subject.id, work_date)
        facts["worker_name"] = subject.full_name
        facts["before"] = before.view() if before else None
        facts["after"] = after.view() if after else None
    if subject is not None and include_pay:
        from services.day_post import posts_on

        post = (await posts_on(db, [subject.id], work_date))[subject.id]
        try:
            pay_before = await _pay(db, subject, work_date, before, post)
            pay_after = await _pay(db, subject, work_date, after, post)
        except ConflictError:
            pass
        else:
            facts["pay_before"] = float(pay_before)
            facts["pay_after"] = float(pay_after)
    return facts


async def refuse_exported_day(db: AsyncSession, work_date: date, actor: Worker) -> None:
    """The gate for a writer that has no confirmation to offer.

    «Моя явка» and the foreman panel cannot show the consequences, so a holder
    of the right is sent to the screen that can — the person's card — and
    everybody else is told who can make the change.
    """
    if not await day_is_exported(db, work_date):
        return
    if not may_correct(actor):
        raise ShiftStateError(no_right_refusal(work_date))
    raise ShiftStateError(
        f"Табель за {work_date:%d.%m.%Y} вже зведено. Змініть явку з картки людини в "
        "панелі керування - там зміну після зведення підтверджують одним натисканням"
    )


async def pass_exported_day(
    db: AsyncSession,
    work_date: date,
    actor: Worker,
    *,
    confirm: bool = False,
    reason: str | None = None,
    subject: Worker | None = None,
    after: Mark | None = None,
) -> Correction | None:
    """The gate in front of a timesheet write. No commit.

    None: the day is not exported, write as usual. A `Correction`: the day is
    unlocked in this transaction — write, commit, then `after_commit`.
    """
    if not await day_is_exported(db, work_date):
        return None
    if not may_correct(actor):
        raise ShiftStateError(no_right_refusal(work_date))
    if not confirm:
        facts = await consequences(
            db,
            work_date,
            subject=subject,
            after=after,
            include_pay=Permission.EXPORT_SALARY in permissions_for(actor),
        )
        facts = await authors_for(db, actor, facts)
        raise DayExportedError(
            f"Табель за {work_date:%d.%m.%Y} вже зведено. Підтвердіть зміну: день "
            f"розблокується, явку буде перезаписано і сформовано корекцію "
            f"№{facts['next_revision']}",
            facts,
        )
    cleaned = (reason or "").strip()
    if len(cleaned) < MIN_REASON:
        raise ValidationError(REASON_REFUSAL)
    return await mark_changed_after_export(db, work_date, actor, cleaned)


async def mark_changed_after_export(
    db: AsyncSession, work_date: date, by: Worker | None, reason: str
) -> Correction:
    """Mark a shipped day «змінено після вивантаження»: unlocked for correction №N. No commit.

    The one mark there is, set by «Х-9»'s confirmed press (`pass_exported_day`,
    after its rights and its reason) and by a queued scan whose trusted bench
    time fell on the date («СК-20c», `by` None = «Система») -- which is set
    regardless of anybody's rights: the scan happened, and the office must see
    that the shipped file no longer tells the whole day. The day's shifts go
    back to `closed` with `reopened_at` and a «Табель» journal line
    (`unlock_exported_day`), which «Закриття дня» reads as a correction waiting.
    Raises the unlock's 409 when nothing on the date is exported any more.
    """
    revision = (await get_day_export_state(db, work_date))["next_revision"]
    unlocked = await unlock_exported_day(db, work_date, reason, by)
    return Correction(work_date=work_date, reason=reason, unlocked=unlocked, revision=revision)


# Strong references to the running re-exports: the event loop keeps only a
# weak one, and a task nobody holds can be collected half-way through.
_RUNNING: set[asyncio.Task] = set()


async def _reexport(work_date: date, actor_name: str, revision: int) -> None:
    """The «Сформувати корекцію №N» press, made by the system for the actor."""
    from database.config import AsyncSessionLocal
    from database.models import AdminActionLog
    from services import export_job
    from services.ws_manager import manager

    exported = await export_job.execute_export_for_date(
        work_date, force_upload=True, triggered_by=actor_name
    )
    if not exported:
        logger.warning("[TIMESHEET] Correction for %s: already exported by another run", work_date)
        return
    async with AsyncSessionLocal() as db:
        db.add(
            AdminActionLog(
                admin_name=actor_name,
                action_type="Табель",
                description=(
                    f"Сформував фінальне зведення за {work_date.strftime('%d.%m.%Y')} "
                    f"(корекція №{revision}) - після зміни явки"
                ),
            )
        )
        await db.commit()
    await manager.notify_dashboard("daily_export")


def start_correction_export(work_date: date, actor_name: str, revision: int) -> None:
    """Start the re-export without waiting for it, under `job_guard`."""
    from services.scheduler_service import job_guard

    guarded = job_guard(f"Корекція табеля за {work_date:%d.%m.%Y}")(_reexport)
    task = asyncio.get_running_loop().create_task(guarded(work_date, actor_name, revision))
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)


async def tell_day_marked(db: AsyncSession, correction: Correction) -> None:
    """The supervisors' Telegram for a day a queued scan marked («СК-20c»). After the commit.

    The audience and the text are read in the caller's session; the send is
    detached, so the scan's answer never waits on Telegram. No correction is
    started: a flushing queue may land several scans on the date, and one
    correction after them is the office's press in «Закриття дня».
    """
    from services.telegram_service import notify_chats

    try:
        chats, text = await day_unlocked_notice(
            db, correction.work_date, correction.reason, None, correction.unlocked
        )
    except Exception:
        logger.exception(
            "[TIMESHEET] Day %s marked by a scan: notice not read", correction.work_date
        )
        return
    if not chats:
        return

    async def send() -> None:
        try:
            await notify_chats(chats, text)
        except Exception:
            logger.exception(
                "[TIMESHEET] Day %s marked by a scan: notice not sent", correction.work_date
            )

    task = asyncio.get_running_loop().create_task(send())
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)


async def after_commit(db: AsyncSession, correction: Correction, actor: Worker) -> None:
    """Tell the other supervisors, then start the correction. After the commit."""
    await notify_day_unlocked(
        db,
        correction.work_date,
        correction.reason,
        actor,
        correction.unlocked,
        correction_started=True,
    )
    start_correction_export(correction.work_date, actor.full_name, correction.revision)
