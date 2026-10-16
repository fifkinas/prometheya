"""The 03:00 reminder about old days that never reached a report.

It reminds and deletes nothing. Until «Ш-1» (owner, 16.10.2026) this slot was
`cleanup_old_shifts`, which deleted every EXPORTED shift older than
`retention_settings.shift_days` together with its work logs and attendance,
and reported the unexported ones instead. The owner's rule of 16.10.2026 is
that the site keeps everything for all time, in his words
«журнал на сайті повний, абсолютно повний; нічого не видаляється» —
so the delete half is gone and the
report half is what is left. Registered in scheduler_service under job_guard.

«Ш-5» (the same day) made the exported-shift purge a choice again — a window
in «Зберігання даних», «назавжди» by default, applied at 03:10 by
`retention_job`. That is not this job: the reminder is not a window and stays
a constant.
"""

from datetime import timedelta

from sqlalchemy.future import select

from core.logger import logger
from core.role_registry import supervisor_roles
from core.timeutils import today_kyiv
from database.config import AsyncSessionLocal
from database.models import Shift, Worker
from services.notification_prefs import filter_chats
from services.telegram_service import notify_chats

# How old an unexported day must be before the supervisors are reminded of it.
# Inherited from the window the deleting job ran on (60 days, the seed of
# `retention_settings.shift_days`), so the reminder reaches the same days it
# reached before «Ш-1». It is no longer a setting: `retention_settings.shift_days`
# is unread from «Ш-1» on, and a reminder threshold is not a retention window.
UNEXPORTED_REMINDER_DAYS = 60


async def remind_unexported_shifts() -> None:
    """
    Tells the supervisors about shifts older than UNEXPORTED_REMINDER_DAYS
    that never reached a report.

    A shift carries the day's attendance (which is payroll) and its output
    (which is piece rate). For a shift still in `draft` there is no Excel
    report on Drive: the 17:40 export takes `status == 'closed'` only, and so
    does catch_up_missed_exports. So a shift a foreman never closed -- tablet
    died, or the close 500'd, which Phase 12 found a live cause of -- is a
    payroll day nobody reconciled, and the person who can fix it does not read
    the container log.

    A shift reopened for a correction is `closed`, so it lands in this report
    too. It needs different advice, though: closing it is not what is missing,
    re-exporting the day is.

    Nothing is deleted, exported or not («Ш-1», 16.10.2026).
    """
    async with AsyncSessionLocal() as db:
        try:
            cutoff_date = today_kyiv() - timedelta(days=UNEXPORTED_REMINDER_DAYS)

            res_stuck = await db.execute(
                select(Shift.date, Shift.status, Shift.reopened_at)
                .where(Shift.date <= cutoff_date, Shift.status != "exported")
                .order_by(Shift.date)
            )
            stuck = res_stuck.all()
            if not stuck:
                return

            days = UNEXPORTED_REMINDER_DAYS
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
                f"[НАГАДУВАННЯ] {len(stuck)} shift(s) older than {days} "
                f"days were never exported: {dates}"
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
            chat_ids = await filter_chats(db, "stale_shifts", res_adm.scalars().all())
            await notify_chats(
                chat_ids,
                f"🗄 <b>СТАРІ ЗМІНИ БЕЗ ВИВАНТАЖЕННЯ</b>\n\n"
                f"Знайдено змін, старших за {days} дн., які так і не "
                f"потрапили у звіт: <b>{len(stuck)}</b>{more}.\nДати: {dates}\n\n"
                f"<i>Їх не видалено — у них зберігаються явка та виробіток. "
                f"Закрийте зміну, щоб вона потрапила у звіт.</i>{correction_note}",
            )
        except Exception:
            await db.rollback()
            # Re-raised: job_guard reports it to Telegram and Sentry. A job
            # that swallowed its own exception failed silently every night, and
            # silence is what a quiet night looks like too.
            logger.error("[НАГАДУВАННЯ] Unexported-shift reminder failed", exc_info=True)
            raise
