# services/scheduler_service.py
"""Job registration only.

The jobs themselves live in cohesive modules — export_job, conflict_watch,
unexported_shifts, stock_prediction, backup_job — each of which re-raises after
logging (invariant 22) so job_guard here can report the failure to Telegram
and Sentry. This module owns the scheduler object, the guard, and nothing
else; it was an 1100-line file holding every job body until Phase C.
"""

import asyncio
import functools
import html
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from core.log_context import log_context
from core.logger import logger
from core.observability import report
from core.role_registry import ROLE_CACHE_TTL_SECONDS
from services.announce_service import announce_due_slots
from services.assistant import purge_old_conversations, sweep_stale_answers
from services.assistant_upgrade import check_new_models
from services.backup_job import (
    BACKUP_SCHEDULE,
    auto_backup_database,
    retry_kept_copies_job,
    sweep_sealed_copies_job,
)
from services.conflict_watch import check_and_spam_conflicts, weekly_defect_report
from services.day_digest import send_day_digest, send_week_digest
from services.door_ingest import run_poll as run_door_events_poll
from services.employment_dates import stamp_employed_since, unarchive_started
from services.export_job import (
    catch_up_missed_exports,
    draft_reminder_to_foremen,
    scheduled_daily_export,
)
from services.heartbeat import pulse
from services.hik_sync import run_scheduled as run_hik_reconcile
from services.idle_watch import notify_idle_workers
from services.kiosk_service import reload_kiosk_settings
from services.label_run import close_undecided as close_undecided_label_runs
from services.offboarding import remind_overdue as remind_overdue_offboarding
from services.presence import nightly_recompute as run_presence_recompute
from services.production_service import close_open_bindings
from services.retention_job import apply_retention_windows
from services.role_service import reload_role_registry
from services.seat_notice import notify_seats
from services.stealth_expiry import expire_stealth
from services.stock_prediction import analyze_stock_and_predict
from services.telegram_service import management_chat_ids, notify_chats
from services.trainee_promotions import open_promotions
from services.unexported_shifts import remind_unexported_shifts

KYIV_TZ = ZoneInfo("Europe/Kyiv")

scheduler = AsyncIOScheduler(timezone=KYIV_TZ)


async def _alert_admins_job_failed(job_name: str, error: Exception):
    """Tell management that a nightly job did not run."""
    try:
        chat_ids = await management_chat_ids("job_failed")
        if not chat_ids:
            return

        await notify_chats(
            chat_ids,
            (
                f"🔴 <b>ЗБІЙ ФОНОВОЇ ЗАДАЧІ</b>\n\n"
                f"Задача: <b>{html.escape(job_name)}</b>\n"
                f"Причина: <code>{html.escape(str(error)[:300])}</code>\n\n"
                f"<i>Дані за цей період могли не сформуватися. Перевірте вручну.</i>"
            ),
        )
    except Exception as e:
        logger.error(f"[ПЛАНУВАЛЬНИК] Не вдалося навіть попередити про збій: {e}")


def job_guard(job_name: str):
    """
    Wrapper for scheduler jobs.

    Every nightly job used to catch its exception and write a line to a log file
    inside the container. A failure of the 17:40 export or the 04:00 backup looked
    exactly like success -- a broken night was found days later, when a report did
    not add up. Now it shows up in Telegram immediately.
    """

    def decorator(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            # Every line the job logs carries its name (F-2) — at 04:00 the
            # backup's lines and a conflict check's no longer read as one flow.
            token = log_context.set(f"job:{job_name}")
            try:
                return await fn(*args, **kwargs)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(
                    f"[ПЛАНУВАЛЬНИК] Задача '{job_name}' завершилася аварійно: {e}", exc_info=True
                )
                report(e, job=job_name)
                await _alert_admins_job_failed(job_name, e)
            finally:
                log_context.reset(token)

        return wrapper

    return decorator


def start_scheduler():
    # Every job gets wrapped: any exception that slipped past the inner handlers
    # reaches Telegram and Sentry instead of being lost.
    scheduler.add_job(
        job_guard("Нагадування про чернетки")(draft_reminder_to_foremen),
        CronTrigger(hour=17, minute=30),
    )
    scheduler.add_job(
        job_guard("Детектор конфліктів")(check_and_spam_conflicts), CronTrigger(minute="*/10")
    )
    # «ХК-1»: the net under the HR hooks -- the failed trial, the 00:05 release,
    # stealth and the portal's own drift reach the door within ten minutes. A
    # portal failure is the run's report; a database error re-raises to here.
    scheduler.add_job(
        job_guard("Hik-Connect: звірка")(run_hik_reconcile), CronTrigger(minute="*/10")
    )
    # «ХК-6»: the door's events by the poll (pending until the guide is read --
    # one line a day, no alert) and the nightly recompute of the last three days
    # (late events, yesterday's open days become «без виходу»).
    scheduler.add_job(
        job_guard("Hik-Connect: події прохідної")(run_door_events_poll),
        CronTrigger(minute="*/5"),
    )
    scheduler.add_job(
        job_guard("Прохідна: перерахунок днів")(run_presence_recompute),
        CronTrigger(hour=0, minute=25),
    )
    scheduler.add_job(
        job_guard("Щоденний експорт 17:40")(scheduled_daily_export), CronTrigger(hour=17, minute=40)
    )
    # The 03:00 slot was the retention pass over exported shifts until «Ш-1»
    # (owner, 16.10.2026: nothing on the site is deleted). The reminder about
    # old unexported days it also sent is what stays here; no job in this file
    # deletes a shift, an attendance mark, an output line or a journal line.
    scheduler.add_job(
        job_guard("Нагадування про невивантажені зміни")(remind_unexported_shifts),
        CronTrigger(hour=3, minute=0),
    )
    # Five minutes after the reminder rather than alongside it: both are
    # night work nobody watches, and interleaved log lines from two jobs are
    # exactly what log_context was introduced to stop.
    scheduler.add_job(
        job_guard("Закінчення терміну стелсу")(expire_stealth), CronTrigger(hour=3, minute=5)
    )
    # Same reasoning again, five minutes further on: night work, one job at a
    # time, so a failure in the log belongs to exactly one of them. Since «Ш-5»
    # (16.10.2026) the slot purges every kind of record by its window in
    # «Зберігання даних» -- the sessions and absent devices it always did, and a
    # business kind only once somebody at rank 5 or above has chosen a window
    # for it (their default is «назавжди»). `NIGHT_AT` in
    # `services/retention_windows.py` is this time as the card prints it.
    scheduler.add_job(
        job_guard("Очищення за вікнами зберігання")(apply_retention_windows),
        CronTrigger(hour=3, minute=10),
    )
    # «ПМ-1a»: conversations with the assistant older than «Зберігати розмови»
    # (90 days by default) -- the owner's words of 11.11.2026, the one named
    # exception to batch «Ш»: a help desk's chat is not a business record. Its
    # own slot, five minutes after the windows, one job at a time.
    scheduler.add_job(
        job_guard("Очищення розмов з асистентом")(purge_old_conversations),
        CronTrigger(hour=3, minute=15),
    )
    # «ПМ-1a»: an answer whose process died under it (a deploy, a restart)
    # stays «pending» and blocks its thread. The start-up sweep cannot catch
    # one younger than two answer timeouts -- a deploy swap is quicker than
    # that -- so the sweep runs again every five minutes, not only at 03:15.
    scheduler.add_job(
        job_guard("Завершення завислих відповідей асистента")(sweep_stale_answers),
        IntervalTrigger(minutes=5),
    )
    # «ПМ-3d»: once a day, one free request to the Models API; a newer model
    # of a preset's family waits on the «Система» card without prices, and
    # the programmer gets one line. Nothing moves until somebody presses
    # «Перевірити і перейти». A quiet minute of the morning.
    scheduler.add_job(
        job_guard("Асистент: нові моделі")(check_new_models),
        CronTrigger(hour=7, minute=20),
    )
    # 00:05, not 03:00 with the rest: this one has a deadline the others do
    # not. Somebody whose first day is today has to be out of the archive
    # before anybody can mark them present, and the earliest shift opens well
    # before three in the morning is not a risk worth taking for tidiness.
    scheduler.add_job(
        job_guard("Вихід з архіву за датою")(unarchive_started), CronTrigger(hour=0, minute=5)
    )
    # And five minutes after it, so a hire released a moment ago is already in
    # the roster when their first working day is looked for. Both read
    # `workers`, and one job at a time keeps the log readable.
    scheduler.add_job(
        job_guard("Заповнення «Працює з»")(stamp_employed_since), CronTrigger(hour=0, minute=10)
    )
    # And five minutes after THAT, last of the three midnight passes over the
    # people. It has to be night work: the owner's rule is «on the sixth day
    # the period is over», so the question must already be on the tablet when
    # the first foreman unlocks one — asking mid-shift would put a blocking
    # modal in front of somebody halfway through marking a roster.
    #
    # After `stamp_employed_since` and not before it for the same reason that
    # one runs after `unarchive_started`: one job at a time over `workers`,
    # and a log that reads in order.
    scheduler.add_job(
        job_guard("Закінчення стажувань")(open_promotions), CronTrigger(hour=0, minute=15)
    )
    # The permission bundles, every minute. The API already refreshes its own
    # registry after each edit, so this is a safety net rather than the path:
    # it catches a row changed straight in the database, and it bounds how long
    # a restarted worker process can run on the shipped fallback map.
    scheduler.add_job(
        job_guard("Оновлення наборів прав")(reload_role_registry),
        IntervalTrigger(seconds=ROLE_CACHE_TTL_SECONDS),
    )
    # The kiosk password row on the same clock (M2-21a, F18). With no password in
    # force every gate is locked, so a startup read that failed must not lock the
    # plant until the next restart.
    scheduler.add_job(
        job_guard("Оновлення пароля планшетів")(reload_kiosk_settings),
        IntervalTrigger(seconds=ROLE_CACHE_TTL_SECONDS),
    )
    # Hourly, not only at boot. The 17:40 export takes what is closed at 17:40;
    # a shift closed minutes later used to wait for the next redeploy to reach
    # the report -- silently, for days. The job itself skips today before 18:00
    # (so it never front-runs the 17:40 export), ':20' keeps it clear of the
    # 18:10 backup, and one job registration means APScheduler's max_instances=1
    # stops a boot run and an hourly run overlapping. The first run stays right
    # after startup -- the boot recovery this job was born as.
    scheduler.add_job(
        job_guard("Надолуження пропущених експортів")(catch_up_missed_exports),
        CronTrigger(minute=20),
        next_run_time=datetime.now(KYIV_TZ) + timedelta(seconds=20),
    )
    scheduler.add_job(
        job_guard("Прогноз запасів")(analyze_stock_and_predict), CronTrigger(hour=8, minute=45)
    )
    # «И-5b» (decision 7): the leavers' overdue steps, once a morning — the
    # settled Hik doors closed first, then one message per assignee and one
    # summary to whoever holds MANAGE_ACCESSES. 09:00 was a free minute.
    scheduler.add_job(
        job_guard("Нагадування про офбординг")(remind_overdue_offboarding),
        CronTrigger(hour=9, minute=0),
    )
    # A pulse out of the plant, once a minute. Everything else here reports a
    # failure it can see; this one exists for the failures nobody inside can
    # see, because the machine that would report them is the machine that is
    # gone. The watchdog outside alarms on the pings stopping. Does nothing
    # until HEARTBEAT_URL is set — see services/heartbeat.py.
    scheduler.add_job(job_guard("Пульс і самоперевірка")(pulse), IntervalTrigger(seconds=60))
    # The two times live in backup_job.BACKUP_SCHEDULE, which the «Система»
    # card reads too («И-1»): the panel cannot name a time this does not keep.
    (night_hour, night_minute), (evening_hour, evening_minute) = BACKUP_SCHEDULE
    scheduler.add_job(
        job_guard("Резервна копія БД 04:00")(auto_backup_database),
        CronTrigger(hour=night_hour, minute=night_minute),
    )
    # A second copy, taken right after the evening export when the day's data is
    # complete. With only one nightly copy, a failure at 17:00 would cost a whole
    # shift: attendance and output for the entire shop, i.e. a day's pay.
    scheduler.add_job(
        job_guard("Резервна копія БД після зміни")(auto_backup_database),
        CronTrigger(hour=evening_hour, minute=evening_minute),
    )
    # The panel's sealed copies nobody fetched («И-1»): ten minutes after the
    # seal they are swept, and this keeps «after» within five more minutes
    # instead of «at the next press or the next deploy».
    scheduler.add_job(
        job_guard("Прибирання незавантажених копій бази")(sweep_sealed_copies_job),
        IntervalTrigger(minutes=5),
    )
    # «И-13»: a sealed copy Drive did not take waits in the `backup_spool`
    # volume and is tried again at 2, 5, 10, 20, 40, 60 minutes, then hourly.
    # Every minute because an empty spool costs one scandir; the alarm of a
    # copy still not up after 20 minutes is this job's raise.
    scheduler.add_job(
        job_guard("Довантаження копії бази")(retry_kept_copies_job),
        IntervalTrigger(minutes=1),
    )
    scheduler.add_job(
        job_guard("Щотижневий звіт по браку")(weekly_defect_report),
        CronTrigger(day_of_week="fri", hour=18, minute=30),
    )
    # The shop floor's spoken breaks, checked once a minute all day. This is
    # the systemd unit that used to read a JSON file on the server; the times
    # are rows now, edited in the panel, so the trigger cannot be a set of
    # cron entries -- it has to ask the database what this minute holds.
    #
    # `misfire_grace_time` is 30 s and deliberately short: an announcement is
    # about a moment. A backend that was restarting at 10:20 should not tell
    # everyone to go on a break at 10:23, when half of them are already back.
    scheduler.add_job(
        job_guard("Оголошення за розкладом")(announce_due_slots),
        CronTrigger(second=0),
        misfire_grace_time=30,
    )
    # «ТГ-1»: the table told before the shift and when it changes. Every minute,
    # because a changed plan is told within the minute; the job itself reads the
    # settings and the plan, and sleeps outside the plant's hours. A pass that
    # is missed loses nothing: the next one finds the same people untold.
    scheduler.add_job(
        job_guard("Повідомлення про стіл")(notify_seats),
        CronTrigger(second=0),
        misfire_grace_time=30,
    )
    # Every table binding still open at 23:50 is released `shift_end` (batch
    # «З»). A worker who went home bound would otherwise be credited tomorrow
    # morning for whoever scans at his table before he binds again. After the
    # last shift and before midnight, so the release lands on the same Kyiv
    # day as the scans it closes.
    #
    # An hour of misfire grace, against APScheduler's default of one second
    # («О-9», 19.09.2026): a backend restarting across 23:50 would otherwise
    # skip the close entirely and hand tomorrow's first scans to yesterday's
    # occupants. Unlike an announcement, this is not about a moment — released
    # at 23:52 or at 00:40 it means the same thing, and `released_at` is read
    # by nothing that scopes it to a day. A server that was off all night has
    # no misfire to catch; `close_stale_bindings` at boot is that half.
    # «ДР-1» (P-166 D6): a label run stopped and decided by nobody is closed
    # at night the way «Не друкувати решту» closes it -- the labels that never
    # reached the printer are dropped and their units erased, a label that may
    # have paper keeps its unit -- with one line per run in the job's Telegram
    # report. Ten minutes before the bindings close, so the table's holder is
    # still the one the run was printed for; an hour of grace for a restart.
    scheduler.add_job(
        job_guard("Закриття зупинених запусків друку")(close_undecided_label_runs),
        CronTrigger(hour=23, minute=40),
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        job_guard("Звільнення столів у кінці зміни")(close_open_bindings),
        CronTrigger(hour=23, minute=50),
        misfire_grace_time=3600,
    )

    # «Р-18»: who has sat at a table past the idle threshold without a scan.
    # Every quarter hour through the working day only -- a binding left open
    # at night is the 23:50 job's to close, not a notice at 02:00. The watch
    # tells each crossing once (a Redis key per binding and last scan), so the
    # quarter hour sets how late a notice can be, not how often it repeats.
    scheduler.add_job(
        job_guard("Перевірка простою за столами")(notify_idle_workers),
        CronTrigger(hour="6-22", minute="*/15"),
        misfire_grace_time=300,
    )

    # «АВ-3»: the director's digest. 18:00 Monday to Saturday, twenty minutes
    # after the 17:40 export, which may still be running and sends its own
    # message then; the week on Monday at 08:00, about Monday to Saturday
    # before it. Ten minutes of misfire grace: a backend restarting across
    # 18:00 still sends the evening's figures, and a Redis key per period and
    # day keeps a pass inside the grace from sending them twice.
    scheduler.add_job(
        job_guard("Підсумок дня")(send_day_digest),
        CronTrigger(day_of_week="mon-sat", hour=18, minute=0),
        misfire_grace_time=600,
    )
    scheduler.add_job(
        job_guard("Підсумок тижня")(send_week_digest),
        CronTrigger(day_of_week="mon", hour=8, minute=0),
        misfire_grace_time=600,
    )

    scheduler.start()
    logger.info("[СИСТЕМА] APScheduler успішно запущено. Таймзона: Europe/Kyiv")
