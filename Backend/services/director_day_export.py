"""Unlocking a day that has already been sent to Drive.

An exported day used to be final, so a mistake found the next morning had
nowhere to go. Reopening one is deliberately not a quiet edit: it is recorded
as a revision, the export runs again, and the file on Drive says which revision
it is.
"""

from datetime import date
from typing import Any, cast

from fastapi import HTTPException
from sqlalchemy import ColumnElement, CursorResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.role_registry import supervisor_roles
from core.timeutils import now_kyiv, to_kyiv
from database.models import (
    AdminActionLog,
    DayExport,
    Shift,
    Worker,
)
from services.notification_prefs import filter_chat_ids
from services.telegram_service import escape_html, notify_chats

# The journal's actor when no person unlocked the day: a queued scan landing
# on an exported date («СК-20c») -- `production_service.SYSTEM_ACTOR`'s word.
SYSTEM_ACTOR = "Система"


async def get_day_export_state(db: AsyncSession, work_date: date) -> dict:
    """What has already been shipped for a date, and what state it is in now.

    One call rather than three: the panel needs the history, whether the day is
    frozen, and whether a correction is waiting to be uploaded — and all three
    have to describe the same instant, or the button offered contradicts the
    banner above it.
    """
    res_shifts = await db.execute(
        select(Shift.status, Shift.reopened_at).where(Shift.date == work_date)
    )
    shifts = res_shifts.all()

    res_exports = await db.execute(
        select(DayExport)
        .where(DayExport.work_date == work_date)
        .order_by(DayExport.revision.desc())
    )
    exports = list(res_exports.scalars().all())

    return {
        "work_date": work_date.isoformat(),
        "is_exported": any(status == "exported" for status, _ in shifts),
        # Pulled back for a correction and not yet re-uploaded. The hourly
        # catch-up leaves such a date alone, so this is also the flag that says
        # "nothing will happen here until somebody presses the button".
        "is_reopened": any(reopened_at is not None for _, reopened_at in shifts),
        "closed_shifts": sum(1 for status, _ in shifts if status == "closed"),
        "last_revision": exports[0].revision if exports else None,
        "next_revision": (exports[0].revision + 1) if exports else 1,
        "exports": [
            {
                "revision": row.revision,
                "file_name": row.file_name,
                "drive_link": row.drive_link,
                "worklog_file_name": row.worklog_file_name,
                "worklog_link": row.worklog_link,
                "created_at": to_kyiv(row.created_at),
                # «Р-23»: None is the scheduler, or a row older than the column.
                "triggered_by_name": row.triggered_by_name,
            }
            for row in exports
        ],
    }


async def unlock_exported_day(
    db: AsyncSession, work_date: date, reason: str, director: Worker | None
) -> int:
    """Flip the date's exported shifts back to `closed` and journal why. No commit.

    The half of `reopen_exported_day` that belongs inside a transaction, so the
    one-press correction («Х-9», services/exported_day.py) unlocks the day and
    writes the mark in ONE commit: a refused mark leaves the day exactly as
    frozen as it was. Raises 409 when the date holds nothing exported.

    Back to `closed`, not `draft`: the data was submitted and only needs
    correcting through the director's own paths, and those ask for nothing more
    than a day that is not exported. Demoting to `draft` would additionally
    demand that every foreman resubmit a shift he had already finished.

    `director` None is the system («СК-20c»: a queued scan whose bench time
    fell on the exported date), journalled as «Система».
    """
    result = await db.execute(
        update(Shift)
        .where(Shift.date == work_date, Shift.status == "exported")
        .values(status="closed", reopened_at=now_kyiv())
        .execution_options(synchronize_session=False)
    )
    # An UPDATE always comes back as a CursorResult; the base `Result` the
    # session is declared to return is the one that has no rowcount.
    unlocked = cast("CursorResult[Any]", result).rowcount or 0
    if not unlocked:
        raise HTTPException(status_code=409, detail="За цю дату немає вивантажених змін")

    db.add(
        AdminActionLog(
            admin_name=director.full_name if director is not None else SYSTEM_ACTOR,
            action_type="Табель",
            description=(
                f"Розблокував вивантажений табель за {work_date.strftime('%d.%m.%Y')} "
                f"(змін: {unlocked}). Причина: {reason}"
            ),
        )
    )
    return unlocked


async def notify_day_unlocked(
    db: AsyncSession,
    work_date: date,
    reason: str,
    director: Worker | None,
    unlocked: int,
    *,
    correction_started: bool = False,
) -> None:
    """Tell the other supervisors a shipped day was opened. After the commit.

    `correction_started` is the one-press path: the correction is already on
    its way, so the last line says so instead of sending them to the button.
    """
    chats, text = await day_unlocked_notice(
        db, work_date, reason, director, unlocked, correction_started=correction_started
    )
    await notify_chats(chats, text)


async def day_unlocked_notice(
    db: AsyncSession,
    work_date: date,
    reason: str,
    director: Worker | None,
    unlocked: int,
    *,
    correction_started: bool = False,
) -> tuple[set[str], str]:
    """`notify_day_unlocked`'s audience and text, read in the caller's session.

    Apart so a caller that must not wait on Telegram («СК-20c», the scan)
    reads them inside its request and sends them detached. `director` None
    is the system: every supervisor is told, and the line names «Система».
    """
    supervisors: list[ColumnElement[bool]] = [
        # Every bundle at or above SUPERVISOR_RANK, not management_roles():
        # that one includes every sub_admin, and a foreman on another
        # brigade has nothing to do with an unlocked day.
        Worker.system_role.in_(supervisor_roles()),
        Worker.tg_chat_id.isnot(None),
    ]
    if director is not None:
        supervisors.append(Worker.id != director.id)
    res_chats = await db.execute(select(Worker.tg_chat_id).where(*supervisors))
    tail = (
        "<i>Явку перезаписано, корекцію формує система: новий файл з’явиться на Drive, "
        "а попередній у теці буде позначено застарілим.</i>"
        if correction_started
        else "<i>Після правок натисніть «Фінальне зведення дня» - буде створено новий файл "
        "(корекцію), а попередній у теці позначено застарілим.</i>"
    )
    who = director.full_name if director is not None else SYSTEM_ACTOR
    return (
        await filter_chat_ids(db, "day_unlocked", {row[0] for row in res_chats.all()}),
        f"🔓 <b>ТАБЕЛЬ РОЗБЛОКОВАНО</b>\n\n"
        # The name and the reason are both typed — the reason is 300 free
        # characters explaining why a shipped day is being reopened, which is
        # exactly the text somebody writes «<8 год» into. The date and the
        # count of shifts are the server's own.
        f"<b>{escape_html(who)}</b> відкрив для виправлення табель за "
        f"{work_date.strftime('%d.%m.%Y')} (змін: {unlocked}).\n"
        f"Причина: {escape_html(reason)}\n\n" + tail,
    )


async def reopen_exported_day(
    db: AsyncSession, work_date: date, reason: str, director: Worker
) -> int:
    """Unfreeze a whole exported day so the timesheet can be corrected.

    Until this existed an exported day was final: `assert_day_not_exported`
    refused every director write path and reopen_shift refused the foremen, so
    a mistake spotted after 17:40 could only be undone with an UPDATE typed
    into the database by hand. It is not a small act — the figures have already
    been paid from — hence CORRECT_EXPORTED_DAY (MANAGE_SYSTEM until «Х-9»,
    29.10.2026), a written reason, an entry in the action log and a message to
    the other supervisors.
    """
    unlocked = await unlock_exported_day(db, work_date, reason, director)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await notify_day_unlocked(db, work_date, reason, director, unlocked)
    return unlocked
