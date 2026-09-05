"""The 03:00 retention pass (split out of scheduler_service).

Deletes only exported shifts; anything old and unexported is a signal, not
garbage, and is reported instead. Registered in scheduler_service under
job_guard.
"""

import os
from datetime import timedelta

from sqlalchemy import delete
from sqlalchemy.future import select

from core.logger import logger
from core.role_registry import supervisor_roles
from core.timeutils import today_kyiv
from database.config import AsyncSessionLocal
from database.models import Attendance, Shift, Worker, WorkLog
from services.telegram_service import notify_chats

# How long a shift stays in the database. Only ever applied to shifts that have
# been exported -- see cleanup_old_shifts. Note that this outlives
# BACKUP_KEEP_DAYS by design: the day a shift is deleted here, the newest backup
# still holding it is long gone, so whatever is deleted must already exist
# somewhere else.
SHIFT_RETENTION_DAYS = int(os.getenv("SHIFT_RETENTION_DAYS", 60))


async def cleanup_old_shifts():
    """
    Deletes shifts older than SHIFT_RETENTION_DAYS -- but only ones that have
    been exported.

    This used to delete by date alone, and a shift carries the day's attendance
    (which is payroll) and its output (which is piece rate), plus an
    attendance_audit trail that cascades away with it. For an *exported* shift
    there is at least an Excel report on Drive. For a shift still in `draft`
    there is nothing: the 17:40 export takes `status == 'closed'` only, and so
    does catch_up_missed_exports. So a shift a foreman never closed -- tablet
    died, or the close 500'd, which Phase 12 found a live cause of -- was never
    exported, dropped out of the backup rotation at BACKUP_KEEP_DAYS (30), and
    was deleted here at day 60. After that it existed nowhere.

    A shift old enough to delete but not exported is a signal, not garbage, so
    it is reported to the admins instead of being shredded.

    A shift reopened for a correction is `closed`, so it lands in that report
    rather than in the deletion — which is what we want, since its corrected
    figures exist in no file yet. It needs different advice, though: closing it
    is not what is missing, re-exporting the day is.
    """
    async with AsyncSessionLocal() as db:
        try:
            cutoff_date = today_kyiv() - timedelta(days=SHIFT_RETENTION_DAYS)

            # Anything old and unexported: reported, never deleted.
            res_stuck = await db.execute(
                select(Shift.date, Shift.status, Shift.reopened_at)
                .where(Shift.date <= cutoff_date, Shift.status != "exported")
                .order_by(Shift.date)
            )
            stuck = res_stuck.all()

            res = await db.execute(
                select(Shift.id).where(Shift.date <= cutoff_date, Shift.status == "exported")
            )
            old_ids = list(res.scalars().all())

            if old_ids:
                # Deleted explicitly rather than left to ON DELETE CASCADE, so
                # what goes is what this job intends to go, whatever the FKs say
                # today. material_transactions.shift_id is ON DELETE SET NULL:
                # the warehouse ledger keeps its rows and loses only the link.
                await db.execute(delete(WorkLog).where(WorkLog.shift_id.in_(old_ids)))
                await db.execute(delete(Attendance).where(Attendance.shift_id.in_(old_ids)))
                await db.execute(delete(Shift).where(Shift.id.in_(old_ids)))
                await db.commit()
                logger.info(
                    f"[ОЧИЩЕННЯ] Deleted {len(old_ids)} exported shift(s) older than {cutoff_date}"
                )

            if stuck:
                dates = ", ".join(sorted({str(d) for d, _, _ in stuck})[:5])
                more = "" if len(stuck) <= 5 else f" (та інші, всього {len(stuck)})"
                reopened = sum(1 for _, _, reopened_at in stuck if reopened_at is not None)
                correction_note = (
                    f"\n\n<i>З них {reopened} відкрито для виправлення — таку зміну треба "
                    f"вивантажити заново кнопкою «Фінальне зведення дня».</i>"
                    if reopened
                    else ""
                )
                logger.warning(
                    f"[ОЧИЩЕННЯ] Kept {len(stuck)} shift(s) older than {SHIFT_RETENTION_DAYS} "
                    f"days that were never exported: {dates}"
                )
                # Every bundle at or above SUPERVISOR_RANK, the same audience
                # the recall-after-export alert and «табель розблоковано» use
                # (`foreman_service`, `director_day_export`). This message is
                # shift paperwork and its instruction is «закрийте зміну», so
                # the reader has to be somebody who may close another
                # brigade's shift — which is exactly what that threshold
                # means, and it is the reason the number exists rather than a
                # list of codes.
                #
                # It read `system_role == "super_admin"` until «Ж-1b»
                # (05.09.2026). That literal named two phones only because two
                # people wore the top bundle — the director and the shift
                # supervisor — and «Ж-1b» moved the shift supervisor onto
                # «Керівник зміни» at rank 5. He is the man this message is
                # for, and the literal would have dropped him without a word.
                # Today the ladder answers «Директор», «Програміст»,
                # «Керівник зміни», plus any post bundle standing that high.
                res_adm = await db.execute(
                    select(Worker).where(
                        Worker.system_role.in_(supervisor_roles()),
                        Worker.tg_chat_id.isnot(None),
                    )
                )
                chat_ids = {a.tg_chat_id for a in res_adm.scalars().all()}
                await notify_chats(
                    chat_ids,
                    f"🗄 <b>СТАРІ ЗМІНИ БЕЗ ВИВАНТАЖЕННЯ</b>\n\n"
                    f"Знайдено змін, старших за {SHIFT_RETENTION_DAYS} дн., які так і не "
                    f"потрапили у звіт: <b>{len(stuck)}</b>{more}.\nДати: {dates}\n\n"
                    f"<i>Їх не видалено — у них зберігаються явка та виробіток. "
                    f"Закрийте зміну, щоб вона потрапила у звіт.</i>{correction_note}",
                )
        except Exception:
            await db.rollback()
            # Re-raised: job_guard reports it to Telegram and Sentry. A cleanup
            # that swallowed its own exception failed silently every night, and
            # silence is what a working cleanup looks like too.
            logger.error("[ОЧИЩЕННЯ] Retention pass failed", exc_info=True)
            raise
