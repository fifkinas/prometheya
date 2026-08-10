# services/scheduler_service.py
import asyncio
import functools
import html
import io
import os
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import case, delete, func
from sqlalchemy.future import select

from core.logger import logger
from core.observability import report
from core.schemas import ROLE_TRANSLATIONS
from core.timesheet import consolidate_attendance, records_disagree
from core.timeutils import EPOCH, as_aware, today_kyiv
from database.config import AsyncSessionLocal
from database.models import Attendance, ProductionOrder, Shift, Worker, WorkLog
from services.excel_service import generate_corporate_worklog_buffer, generate_shift_report_buffer
from services.gdrive_service import upload_excel_to_drive
from services.telegram_service import send_message

BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")
GDRIVE_WORKLOG_FOLDER_ID = os.getenv("GDRIVE_WORKLOG_FOLDER_ID")

# A separate folder for database dumps. They used to land next to the daily
# attendance report, which meant everyone the reports folder was shared with
# (the bookkeeper, a manager) also received the full dump: names, phones, emails,
# tg_chat_id, password hashes and every worker's hourly rate.
# If the variable is unset the old behaviour remains, so the backup does not vanish entirely.
GDRIVE_BACKUP_FOLDER_ID = os.getenv("GDRIVE_BACKUP_FOLDER_ID") or GDRIVE_FOLDER_ID

# How many days the nightly copies are kept, and how many always survive.
BACKUP_KEEP_DAYS = int(os.getenv("BACKUP_KEEP_DAYS", 30))
BACKUP_KEEP_MINIMUM = int(os.getenv("BACKUP_KEEP_MINIMUM", 7))

# How long a shift stays in the database. Only ever applied to shifts that have
# been exported -- see cleanup_old_shifts. Note that this outlives
# BACKUP_KEEP_DAYS by design: the day a shift is deleted here, the newest backup
# still holding it is long gone, so whatever is deleted must already exist
# somewhere else.
SHIFT_RETENTION_DAYS = int(os.getenv("SHIFT_RETENTION_DAYS", 60))

# Passphrase for the nightly dump. Deliberately has no default: without it the
# backup job refuses to run rather than shipping the personnel file in the
# clear. Removing the public 'anyone' share left the Drive folder ACL as the
# only protection, and an ACL is one mis-click wide.
BACKUP_ENCRYPTION_KEY = os.getenv("BACKUP_ENCRYPTION_KEY")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

scheduler = AsyncIOScheduler(timezone=KYIV_TZ)


async def _notify_foremen(chat_ids: set, text: str, document: tuple | None = None):
    """
    Fan a scheduled notification out to a set of chats.

    Delegates to telegram_service.send_message rather than calling httpx here.
    This used to be its own single-attempt POST: no retry, no backoff, and a bare
    `except Exception` -- so every scheduled notification, including the evening
    export sent as a file when Google Drive is down, had exactly one chance and a
    log line if it missed. Which is the opposite of the priority: these are the
    messages nobody is waiting at a screen for.
    """
    if not chat_ids:
        return

    for chat_id in chat_ids:
        await send_message(chat_id, text, document=document, context="ПЛАНУВАЛЬНИК")


# 🔥 ONE REMINDER ONLY (17:30), TO WHOEVER HAS A DRAFT
async def draft_reminder_to_foremen():
    """17:30 -- a reminder ONLY for those with an active draft"""
    async with AsyncSessionLocal() as db:
        try:
            target_date = today_kyiv()

            res_shifts = await db.execute(
                select(Shift).where(Shift.date == target_date, Shift.status == "draft")
            )
            draft_shifts = res_shifts.scalars().all()

            if not draft_shifts:
                return  # Nobody is disturbed if there are no drafts

            foreman_ids = [s.foreman_id for s in draft_shifts]

            res_workers = await db.execute(
                select(Worker).where(Worker.id.in_(foreman_ids), Worker.tg_chat_id.isnot(None))
            )
            draft_foremen = res_workers.scalars().all()

            if not draft_foremen:
                return

            chat_ids = {f.tg_chat_id for f in draft_foremen}
            msg = "⏰ <b>Скоро кінець зміни, не забудьте здати звіти!</b>"
            await _notify_foremen(chat_ids, msg)

        except Exception as e:
            # Re-raised (invariant 22): a swallowed exception here defeats
            # job_guard, and a silently dead reminder looks like a quiet day.
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка у draft_reminder: {e}", exc_info=True)
            raise


async def check_and_spam_conflicts():
    """Discrepancy detector. Runs strictly between 17:00 and 18:00."""
    now = datetime.now(KYIV_TZ)
    if now.hour != 17:
        return

    async with AsyncSessionLocal() as db:
        try:
            target_date = now.date()
            res_shifts = await db.execute(
                select(Shift).where(Shift.date == target_date, Shift.status == "closed")
            )
            closed_shifts = res_shifts.scalars().all()
            if len(closed_shifts) < 2:
                return

            shift_ids = [s.id for s in closed_shifts]
            foreman_ids = [s.foreman_id for s in closed_shifts]

            res_foremen = await db.execute(select(Worker).where(Worker.id.in_(foreman_ids)))
            foremen = res_foremen.scalars().all()
            foreman_dict = {f.id: f.full_name for f in foremen}

            res_att = await db.execute(
                select(Attendance, Worker)
                .join(Worker, Attendance.worker_id == Worker.id)
                .where(Attendance.shift_id.in_(shift_ids))
            )
            attendances = res_att.all()

            worker_records = {}
            for att, worker in attendances:
                shift = next((s for s in closed_shifts if s.id == att.shift_id), None)
                if not shift:
                    continue

                if worker.id not in worker_records:
                    worker_records[worker.id] = {"name": worker.full_name, "marks": {}}

                minutes = getattr(att, "minutes", 0)
                worker_records[worker.id]["marks"][shift.foreman_id] = {
                    "is_present": att.is_present,
                    "hours": att.hours,
                    "minutes": minutes,
                    "absence_reason": getattr(att, "absence_reason", None),
                    "foreman_name": foreman_dict.get(shift.foreman_id, "Невідомий бригадир"),
                }

            conflict_messages = []
            involved_foreman_ids = set()

            for data in worker_records.values():
                marks = list(data["marks"].values())
                unique_marks = set()
                for mark in marks:
                    if mark["is_present"]:
                        unique_marks.add((True, mark["hours"], mark["minutes"], None))
                    else:
                        unique_marks.add((False, 0, 0, mark["absence_reason"]))

                if len(unique_marks) > 1:
                    variants = {}
                    for mark in marks:
                        val = (
                            mark["is_present"],
                            mark["hours"],
                            mark["minutes"],
                            mark["absence_reason"],
                        )
                        if val not in variants:
                            variants[val] = []
                        variants[val].append(mark["foreman_name"])

                    if len(variants) > 1:
                        details = f"👷 <b>{data['name']}</b>:\n"
                        for val, f_names in variants.items():
                            if val[0]:  # is_present == True
                                status_str = f"Присутній ({val[1]}г {val[2]}хв)"
                            else:
                                reason_map = {
                                    "sick": "🏥 Лікарняний",
                                    "vacation": "🌴 Відпустка",
                                    "personal": "🏠 Відгул",
                                    "truancy": "🚫 Прогул",
                                }
                                status_str = f"Відсутній ({reason_map.get(val[3], 'Невідомо')})"
                            details += f"  ➖ {status_str} → {', '.join(f_names)}\n"

                        conflict_messages.append(details)
                        involved_foreman_ids.update(data["marks"].keys())

            if conflict_messages:
                res_warn = await db.execute(
                    select(Worker).where(Worker.id.in_(involved_foreman_ids))
                )
                foremen_to_notify = res_warn.scalars().all()
                chat_ids = {f.tg_chat_id for f in foremen_to_notify if f.tg_chat_id}
                chunk_size = 15
                for i in range(0, len(conflict_messages), chunk_size):
                    chunk = conflict_messages[i : i + chunk_size]
                    msg = "🚨 <b>КРИТИЧНА УВАГА! РОЗБІЖНОСТІ У ЗВІТАХ!</b>\n\nОсь хто і як проголосував:\n\n"
                    msg += "\n".join(chunk)
                    msg += "\n\n❗️ <b>ЧАС ВИЧЕРПУЄТЬСЯ! НЕГАЙНО узгодьте дані до 18:00!</b>"
                    await _notify_foremen(chat_ids, msg)

        except Exception as e:
            # Re-raised (invariant 22). This job is the last warning foremen get
            # before 18:00 conflicts are auto-resolved against them; if it dies,
            # somebody must hear about it, not find out at payroll.
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка детектора конфліктів: {e}", exc_info=True)
            raise


async def execute_export_for_date(target_date: date, is_catchup: bool = False):
    async with AsyncSessionLocal() as db:
        try:
            res_shifts = await db.execute(
                select(Shift).where(Shift.date == target_date, Shift.status == "closed")
            )
            closed_shifts = res_shifts.scalars().all()
            if not closed_shifts:
                return

            shift_ids = [s.id for s in closed_shifts]
            res_att = await db.execute(
                select(Attendance, Worker)
                .join(Worker, Attendance.worker_id == Worker.id)
                .where(Attendance.shift_id.in_(shift_ids))
            )
            attendances = res_att.all()
            # as_aware: a naive datetime.min next to a timestamptz crashed the sort below.
            shift_time_map = {s.id: as_aware(s.submitted_at) for s in closed_shifts}

            worker_attendances = {}
            for att, worker in attendances:
                if worker.id not in worker_attendances:
                    worker_attendances[worker.id] = {
                        "Працівник": worker.full_name,
                        "Спеціалізація": worker.specialization or worker.system_role,
                        "worker_obj": worker,
                        "records": [],
                    }
                worker_attendances[worker.id]["records"].append(
                    {
                        "is_present": att.is_present,
                        "hours": att.hours,
                        "minutes": getattr(att, "minutes", 0),
                        "absence_reason": getattr(att, "absence_reason", None),
                        # EPOCH rather than datetime.min: the values below are sorted alongside
                        # timestamptz, and a naive bound crashed sorted() with a TypeError.
                        "submitted_at": shift_time_map.get(att.shift_id, EPOCH),
                    }
                )

            consolidated_att = {}
            conflict_flag = False

            # The rule lives in core.timesheet, shared with the admin's on-demand
            # export. Both produce the same day's payroll figures, and each used to
            # carry its own copy of the logic.
            for wid, w_data in worker_attendances.items():
                records = w_data["records"]
                if records_disagree(records):
                    conflict_flag = True

                paid = consolidate_attendance(records)
                if not paid:
                    continue

                consolidated_att[wid] = {
                    "Працівник": w_data["Працівник"],
                    "Спеціалізація": w_data["Спеціалізація"],
                    "worker_obj": w_data["worker_obj"],
                    **paid,
                }

            # Both joins are outer joins.
            # ProductionOrder: order_id is mostly empty, and an inner join
            # threw all output out of the daily report.
            # Worker: workers are deleted permanently while their output remains.
            # An inner join silently hid what people who had left had produced --
            # the shop's daily total came out understated with no error at all.
            res_logs = await db.execute(
                select(WorkLog, Worker, ProductionOrder)
                .outerjoin(Worker, WorkLog.worker_id == Worker.id)
                .outerjoin(ProductionOrder, WorkLog.order_id == ProductionOrder.id)
                .where(WorkLog.shift_id.in_(shift_ids))
            )
            work_logs = res_logs.all()

            consolidated_logs = {}
            for log, worker, order in work_logs:
                task_name = (
                    log.task_type.value if hasattr(log.task_type, "value") else log.task_type
                )
                label = (
                    order.order_number
                    if order
                    else (getattr(log, "battery_name", None) or "Без замовлення")
                )
                worker_key = worker.id if worker else f"deleted:{log.worker_id}"
                worker_name = worker.full_name if worker else "Видалений працівник"
                key = (worker_key, label, task_name)
                if key not in consolidated_logs:
                    consolidated_logs[key] = {
                        "Працівник": worker_name,
                        "Замовлення": label,
                        "Тип роботи": task_name,
                        "Кількість (шт)": log.amount,
                    }
                else:
                    consolidated_logs[key]["Кількість (шт)"] += log.amount

            log_data = list(consolidated_logs.values())

            att_data = []
            reason_map = {
                "sick": "Лікарняний",
                "vacation": "Відпустка",
                "personal": "Відгул / За свій рахунок",
                "truancy": "Прогул",
            }
            for data in consolidated_att.values():
                time_str = f"{data['hours']} год"
                if data["minutes"] > 0:
                    time_str += f" {data['minutes']} хв"
                if not data["is_present"]:
                    time_str = "-"

                if data["is_present"]:
                    presence_status = "Так"
                else:
                    db_reason = data.get("absence_reason")
                    presence_status = reason_map.get(db_reason, "Прогул")

                att_data.append(
                    {
                        "Працівник": data["Працівник"],
                        "Спеціалізація": ROLE_TRANSLATIONS.get(
                            data["Спеціалізація"], data["Спеціалізація"]
                        ),
                        "Явка": presence_status,
                        "Відпрацьований час": time_str,
                    }
                )

            # to_thread: pandas and xlsxwriter are synchronous and occupy the thread fully.
            # Calling them straight from an async function stopped the entire event loop at
            # 17:40 -- exactly when foremen submit shifts and the tablets are printing
            # labels. The server stopped answering anyone for several seconds.
            output_buffer = await asyncio.to_thread(
                generate_shift_report_buffer, att_data, log_data, target_date
            )
            file_name = f"Глобальний_Звіт_{target_date}.xlsx"

            if not is_catchup:
                try:
                    windows_agent_url = "http://192.168.0.208:8001/print_excel"
                    output_buffer.seek(0)
                    async with httpx.AsyncClient() as client:
                        files = {
                            "file": (
                                file_name,
                                output_buffer.read(),
                                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            )
                        }
                        await client.post(windows_agent_url, files=files, timeout=20.0)
                    logger.info(
                        "[АВТО-ДРУК] Звіт успішно відправлено на Windows комп'ютер (192.168.0.208)!"
                    )
                except Exception as e:
                    logger.error(f"[АВТО-ДРУК ERROR] Не вдалося відправити звіт на Windows: {e}")

            drive_link = None
            if GDRIVE_FOLDER_ID:
                drive_link = await asyncio.to_thread(
                    upload_excel_to_drive,
                    io.BytesIO(output_buffer.getvalue()),
                    file_name,
                    GDRIVE_FOLDER_ID,
                )

            worklog_drive_link = None
            if log_data and GDRIVE_WORKLOG_FOLDER_ID:
                worklog_buffer = await asyncio.to_thread(
                    generate_corporate_worklog_buffer, log_data, target_date, "Об'єднаний звіт"
                )
                worklog_filename = f"Виробіток_Цеху_{target_date}.xlsx"
                worklog_drive_link = await asyncio.to_thread(
                    upload_excel_to_drive,
                    io.BytesIO(worklog_buffer.getvalue()),
                    worklog_filename,
                    GDRIVE_WORKLOG_FOLDER_ID,
                )

            res_admins = await db.execute(
                select(Worker).where(
                    Worker.system_role.in_(["sub_admin", "super_admin"]),
                    Worker.tg_chat_id.isnot(None),
                )
            )
            admins = res_admins.scalars().all()
            chat_ids = {a.tg_chat_id for a in admins}

            conflict_warn = (
                "\n\n⚠️ <b>Увага:</b> Під час злиття були зафіксовані нерозв'язані конфлікти! Система автоматично обрала статус із <b>найсвіжішого звіту</b>, застосувавши мінімальні відмічені години."
                if conflict_flag
                else ""
            )
            catchup_warn = (
                "🔄 <b>ВІДНОВЛЕННЯ ДАНИХ:</b> Це пропущений звіт, який не був вивантажений раніше.\n\n"
                if is_catchup
                else ""
            )

            for s in closed_shifts:
                s.status = "exported"
            await db.commit()

            if drive_link or worklog_drive_link:
                msg = f"{catchup_warn}🟢 <b>ЗЛИТТЯ УСПІШНЕ!</b>\n\nФінальні звіти за {target_date} вивантажено на Google Drive:{conflict_warn}\n"

                if drive_link:
                    msg += f"\n📊 <a href='{drive_link}'>Глобальний звіт (Явка + Друк)</a>"
                if worklog_drive_link:
                    msg += f"\n⚙️ <a href='{worklog_drive_link}'>Звіт Виробництва (Строгий)</a>"

                await _notify_foremen(chat_ids, msg)
            else:
                output_buffer.seek(0)
                await _notify_foremen(
                    chat_ids,
                    f"{catchup_warn}⚠️ <b>Помилка Google Drive!</b>\n\nЗвіт за {target_date} сформовано, але не вдалося завантажити на диск. Тримай файл ⬇️{conflict_warn}",
                    document=(
                        file_name,
                        output_buffer.getvalue(),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ),
                )

        except Exception as e:
            # Re-raise: job_guard sits above and reports the failure to Telegram.
            # The error used to end right here -- as a line in a log file
            # that nobody reads.
            logger.error(f"[ЕКСПОРТ] Помилка злиття за {target_date}: {e}", exc_info=True)
            raise


async def scheduled_daily_export():
    await execute_export_for_date(datetime.now(KYIV_TZ).date(), is_catchup=False)


async def catch_up_missed_exports():
    # No boot delay here: the first run is deferred by next_run_time in
    # start_scheduler, which is the scheduler's job, not this function's.
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(Shift.date).where(Shift.status == "closed").distinct())
        unexported_dates = res.all()
        now = datetime.now(KYIV_TZ)

    failed = []
    for (d,) in unexported_dates:
        if d == now.date() and now.hour < 18:
            continue
        try:
            await execute_export_for_date(d, is_catchup=True)
        except Exception as e:
            # One broken day must not stop the catch-up for the rest.
            logger.error(f"[НАДОЛУЖЕННЯ] Дата {d} не експортувалася: {e}", exc_info=True)
            report(e, job="catch_up_missed_exports", target_date=d)
            failed.append(d)

    if failed:
        raise RuntimeError(f"Не вдалося експортувати дати: {', '.join(str(d) for d in failed)}")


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
    """
    async with AsyncSessionLocal() as db:
        try:
            cutoff_date = today_kyiv() - timedelta(days=SHIFT_RETENTION_DAYS)

            # Anything old and unexported: reported, never deleted.
            res_stuck = await db.execute(
                select(Shift.date, Shift.status)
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
                dates = ", ".join(sorted({str(d) for d, _ in stuck})[:5])
                more = "" if len(stuck) <= 5 else f" (та інші, всього {len(stuck)})"
                logger.warning(
                    f"[ОЧИЩЕННЯ] Kept {len(stuck)} shift(s) older than {SHIFT_RETENTION_DAYS} "
                    f"days that were never exported: {dates}"
                )
                res_adm = await db.execute(
                    select(Worker).where(
                        Worker.system_role == "super_admin", Worker.tg_chat_id.isnot(None)
                    )
                )
                chat_ids = {a.tg_chat_id for a in res_adm.scalars().all()}
                await _notify_foremen(
                    chat_ids,
                    f"🗄 <b>СТАРІ ЗМІНИ БЕЗ ВИВАНТАЖЕННЯ</b>\n\n"
                    f"Знайдено змін, старших за {SHIFT_RETENTION_DAYS} дн., які так і не "
                    f"потрапили у звіт: <b>{len(stuck)}</b>{more}.\nДати: {dates}\n\n"
                    f"<i>Їх не видалено — у них зберігаються явка та виробіток. "
                    f"Закрийте зміну, щоб вона потрапила у звіт.</i>",
                )
        except Exception:
            await db.rollback()
            # Re-raised: job_guard reports it to Telegram and Sentry. A cleanup
            # that swallowed its own exception failed silently every night, and
            # silence is what a working cleanup looks like too.
            logger.error("[ОЧИЩЕННЯ] Retention pass failed", exc_info=True)
            raise


async def analyze_stock_and_predict():
    """🤖 AI analytics: works out how many days the materials will last and warns the director."""
    from sqlalchemy import func

    from database.models import Material, MaterialTransaction

    async with AsyncSessionLocal() as db:
        try:
            res_mat = await db.execute(select(Material))
            materials = res_mat.scalars().all()
            if not materials:
                return

            alerts = []
            seven_days_ago = datetime.now(KYIV_TZ) - timedelta(days=7)

            # One aggregate for all materials instead of a query per material.
            # This used to be a textbook N+1: a warehouse of 40 items meant 41 queries every
            # morning, each of them reading material_transactions with no index.
            res_usage = await db.execute(
                select(
                    MaterialTransaction.material_id,
                    func.sum(MaterialTransaction.amount),
                )
                .where(
                    MaterialTransaction.amount < 0,
                    MaterialTransaction.timestamp >= seven_days_ago,
                )
                .group_by(MaterialTransaction.material_id)
            )
            usage_by_material = {mid: abs(total or 0) for mid, total in res_usage.all()}

            for mat in materials:
                # Decimal(7), not 7.0: the quantities are Numeric now, and
                # Decimal / float is a TypeError rather than a rounding question.
                avg_daily_usage = usage_by_material.get(mat.id, Decimal(0)) / Decimal(7)

                if avg_daily_usage > 0:
                    days_left = mat.current_stock / avg_daily_usage
                    if days_left <= 3.0:
                        alerts.append(
                            f"⚠️ <b>{mat.name}</b>: Залишок {mat.current_stock:.1f} {mat.unit}.\n"
                            f"📉 Вистачить на <b>{days_left:.1f} днів</b> (Витрата: {avg_daily_usage:.1f} {mat.unit}/день)."
                        )
                elif mat.current_stock <= 0:
                    alerts.append(f"🚨 <b>{mat.name}</b>: ПОВНІСТЮ ЗАКІНЧИВСЯ НА СКЛАДІ!")

            if alerts:
                res_dir = await db.execute(
                    select(Worker).where(
                        Worker.system_role == "super_admin", Worker.tg_chat_id.isnot(None)
                    )
                )
                directors = res_dir.scalars().all()
                chat_ids = {d.tg_chat_id for d in directors}

                msg = "🤖 <b>AI ПРОГНОЗ СКЛАДУ</b> 🤖\n\nЧас робити закупівлі! Наступні матеріали критично закінчуються:\n\n"
                msg += "\n\n".join(alerts)
                msg += (
                    "\n\n<i>Згенеровано автоматично на основі аналізу витрат за останні 7 днів.</i>"
                )

                await _notify_foremen(chat_ids, msg)

        except Exception as e:
            # Re-raised, like the export and the backup. job_guard turns an
            # escaping exception into a Sentry event and a Telegram message to
            # the director; a job that swallows its own defeats that, and a
            # silent failure of the stock forecast is indistinguishable from
            # "nothing is running low".
            logger.error(f"[AI ПРЕДИКТОР] Помилка аналітики складу: {e}", exc_info=True)
            raise


# Every one of these was proven necessary by restoring a dump into an empty
# database, which is the only target a real recovery ever has:
#
#   --clean --if-exists  `--clean` alone emits bare `DROP TABLE public.work_logs;`.
#                        On a database that was just created nothing exists yet,
#                        so the first DROP is an error: a restore run properly
#                        (ON_ERROR_STOP=1) stopped on line 21 with nothing
#                        restored, and one run without it printed 103 errors and
#                        exited 0 -- which is worse, because the operator cannot
#                        tell the expected noise from the failure that matters.
#   --no-owner           the dump otherwise carries `ALTER TABLE ... OWNER TO admin`
#   --no-privileges      and the matching GRANTs. Restoring anywhere that role
#                        does not exist -- a rented box, a colleague's laptop, a
#                        fresh compose stack -- then fails on every object.
#
# tests/test_backup_restore.py fails if any of them is dropped again.
PG_DUMP_FLAGS = ("--clean", "--if-exists", "--no-owner", "--no-privileges")

# Throwaway database used to prove the backup restores. Created and dropped by
# the job; never the live one (see the guard in _verify_backup_restores).
RESTORE_CHECK_DB = "prometheya_restore_check"

# Verification restores the whole dump, so it costs roughly what the dump cost.
# It can be turned off, loudly, for an installation where that is too much.
BACKUP_VERIFY = os.getenv("BACKUP_VERIFY", "1").lower() not in ("0", "false", "no")


def _pg_conn_args(parsed) -> list:
    """Host/port/user for the postgres client tools, from the SQLAlchemy URL."""
    return [
        "-h",
        parsed.hostname or "db",
        "-p",
        str(parsed.port or 5432),
        "-U",
        unquote(parsed.username or "postgres"),
    ]


def _pg_dbname(parsed) -> str:
    return (parsed.path or "/postgres").lstrip("/")


def build_pg_dump_command(parsed, dump_path: str) -> list:
    """The exact pg_dump invocation the backup uses. Separate so a test can read it."""
    return [
        "pg_dump",
        *_pg_conn_args(parsed),
        "-d",
        _pg_dbname(parsed),
        *PG_DUMP_FLAGS,
        "-f",
        dump_path,
    ]


async def _run(args: list, env: dict) -> tuple:
    """Runs a postgres client tool and returns (returncode, stderr)."""
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    stdout, stderr = await proc.communicate()
    return proc.returncode, stdout.decode(errors="replace"), stderr.decode(errors="replace")


async def _table_counts(parsed, env: dict, dbname: str) -> dict:
    """Row count per public table, read with psql so it works on any database."""
    names_sql = (
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name"
    )
    code, out, err = await _run(
        ["psql", *_pg_conn_args(parsed), "-d", dbname, "-tAc", names_sql], env
    )
    if code != 0:
        raise RuntimeError(f"psql не зміг прочитати список таблиць у {dbname}: {err[:200]}")

    tables = [t.strip() for t in out.splitlines() if t.strip()]
    if not tables:
        return {}

    union = " UNION ALL ".join(f"SELECT '{t}' AS t, count(*) FROM \"{t}\"" for t in tables)
    code, out, err = await _run(
        ["psql", *_pg_conn_args(parsed), "-d", dbname, "-tAF", "|", "-c", union], env
    )
    if code != 0:
        raise RuntimeError(f"psql не зміг порахувати рядки у {dbname}: {err[:200]}")

    counts = {}
    for line in out.splitlines():
        if "|" in line:
            name, _, value = line.partition("|")
            counts[name.strip()] = int(value.strip())
    return counts


async def _verify_backup_restores(parsed, env: dict, enc_path: str) -> str:
    """
    Restores the file that is about to be (or has just been) uploaded, into a
    throwaway database, and checks the factory comes back out of it.

    This exists because the two things that made the backup unrestorable were
    both invisible to any amount of looking at the file: it was the right size,
    it decrypted to the right bytes, and it restored nothing. A backup is not a
    backup until it has been restored, so the job restores it -- from the
    ciphertext, so what gets proven is the whole chain the disaster will use:
    decrypt, then psql with ON_ERROR_STOP=1, the way a careful person does it.

    Returns a one-line Ukrainian summary for the success message. Raises if the
    dump does not restore, which reaches the director through job_guard.
    """
    from core.backup_crypto import decrypt_file

    source_db = _pg_dbname(parsed)
    if source_db == RESTORE_CHECK_DB:
        raise RuntimeError(
            f"Перевірочна база не може збігатися з робочою ({source_db}). Перевірку скасовано."
        )

    plain_path = f"/tmp/{RESTORE_CHECK_DB}.sql"
    try:
        await asyncio.to_thread(decrypt_file, enc_path, plain_path, BACKUP_ENCRYPTION_KEY)

        await _run(["dropdb", *_pg_conn_args(parsed), "--if-exists", RESTORE_CHECK_DB], env)
        code, _, err = await _run(["createdb", *_pg_conn_args(parsed), RESTORE_CHECK_DB], env)
        if code != 0:
            raise RuntimeError(f"Не вдалося створити перевірочну базу: {err[:200]}")

        # ON_ERROR_STOP is the whole point. Without it psql walks past a fatal
        # error and exits 0, leaving a half-restored database that looks fine.
        code, _, err = await _run(
            [
                "psql",
                *_pg_conn_args(parsed),
                "-d",
                RESTORE_CHECK_DB,
                "-q",
                "-v",
                "ON_ERROR_STOP=1",
                "-f",
                plain_path,
            ],
            env,
        )
        if code != 0:
            last = err.strip().splitlines()[-1] if err.strip() else "?"
            raise RuntimeError(f"Дамп не відновлюється: {last[:300]}")

        before = await _table_counts(parsed, env, source_db)
        after = await _table_counts(parsed, env, RESTORE_CHECK_DB)

        missing = sorted(set(before) - set(after))
        if missing:
            raise RuntimeError(f"Після відновлення бракує таблиць: {', '.join(missing)}")

        # The live database keeps working while the dump is restored, so a row
        # added in between is expected. Fewer rows than the dump held is not.
        short = {t: (before[t], after[t]) for t in before if after[t] < before[t]}
        if short:
            detail = ", ".join(f"{t}: {b}->{a}" for t, (b, a) in sorted(short.items()))
            raise RuntimeError(f"Після відновлення бракує рядків ({detail})")

        total = sum(after.values())
        logger.info(f"[BACKUP] Restore check passed: {len(after)} tables, {total} rows.")
        return f"✅ Копію перевірено відновленням: {len(after)} таблиць, {total} рядків."
    finally:
        await _run(["dropdb", *_pg_conn_args(parsed), "--if-exists", RESTORE_CHECK_DB], env)
        Path(plain_path).unlink(missing_ok=True)


async def auto_backup_database():
    """Automatic PostgreSQL backup at 04:00"""
    logger.info("[BACKUP] Запуск автоматичного резервного копіювання БД...")
    try:
        db_url = os.getenv("DATABASE_URL")
        if not db_url:
            logger.error("[BACKUP] DATABASE_URL не знайдено, бекап скасовано!")
            return

        # Checked before pg_dump runs, not after: there is no point spending
        # minutes dumping a database we have already decided not to upload.
        if not BACKUP_ENCRYPTION_KEY:
            raise RuntimeError(
                "BACKUP_ENCRYPTION_KEY не задано. Бекап скасовано: без ключа дамп "
                "з ПІБ, телефонами, хешами PIN і ставками поїхав би на Google Drive "
                "у відкритому вигляді."
            )

        date_str = datetime.now(KYIV_TZ).strftime("%Y-%m-%d_%H-%M")
        base_name = f"prometheya_db_backup_{date_str}.sql"
        file_name = f"{base_name}.enc"
        dump_path = f"/tmp/{base_name}"
        enc_path = f"/tmp/{file_name}"

        # pg_dump does not understand the SQLAlchemy scheme (postgresql+psycopg://) --
        # which is exactly why the nightly backup failed every night, with the error only
        # written to the log. The password goes through PGPASSWORD, not the command line:
        # process arguments are visible to anyone who runs ps in the same container.
        parsed = urlparse(db_url.replace("+psycopg", "").replace("+asyncpg", ""))
        dump_env = {**os.environ}
        if parsed.password:
            dump_env["PGPASSWORD"] = unquote(parsed.password)

        code, _, stderr = await _run(build_pg_dump_command(parsed, dump_path), dump_env)

        if code != 0:
            # There used to be a quiet return here: the backup failed and management received
            # nothing. Silence became indistinguishable from success.
            raise RuntimeError(f"pg_dump завершився з кодом {code}: {stderr[:400]}")

        # An empty or suspiciously small dump is worse than none:
        # it looks like a backup but will restore nothing.
        dump_path_p = Path(dump_path)
        dump_size = dump_path_p.stat().st_size if dump_path_p.exists() else 0
        if dump_size < 1024:
            raise RuntimeError(
                f"Дамп підозріло малий ({dump_size} байт) — вважаємо його непридатним."
            )

        from core.backup_crypto import encrypt_file
        from services.gdrive_service import prune_old_backups, upload_backup_to_drive

        try:
            # AES-256-GCM, key derived from the passphrase with scrypt. Runs in a
            # worker thread: it is CPU-bound file I/O, and blocking the event loop
            # here would stall every request for the length of the backup.
            enc_size = await asyncio.to_thread(
                encrypt_file, dump_path, enc_path, BACKUP_ENCRYPTION_KEY
            )
            logger.info(f"[BACKUP] Дамп зашифровано: {dump_size} Б -> {enc_size} Б ({file_name})")

            # The plaintext dump dies here, before anything leaves the process --
            # not in a cleanup step that an upload failure could skip.
            Path(dump_path).unlink()

            # Streamed straight from disk instead of io.BytesIO(f.read()): the
            # dump only grows, and there is no reason to hold a second copy of it
            # in the container's memory while Google is uploading the first.
            with Path(enc_path).open("rb") as f:
                link = await asyncio.to_thread(
                    upload_backup_to_drive, f, file_name, GDRIVE_BACKUP_FOLDER_ID
                )

            # Verified after the upload, deliberately. If the copy turns out not
            # to restore we want it on Drive anyway -- an unverified copy still
            # beats no copy -- and the job to fail loudly rather than the file to
            # be withheld. What must not happen is the message saying the backup
            # succeeded when nobody has established that it can be restored.
            if BACKUP_VERIFY:
                verify_note = await _verify_backup_restores(parsed, dump_env, enc_path)
            else:
                verify_note = "⚠️ Перевірку відновлення вимкнено (BACKUP_VERIFY=0)."
                logger.warning(
                    "[BACKUP] BACKUP_VERIFY is off: this copy has not been restored, "
                    "so nothing here establishes that it can be."
                )
        finally:
            for path in (dump_path, enc_path):
                Path(path).unlink(missing_ok=True)

        if not link:
            raise RuntimeError("Дамп створено, але завантажити його на Google Диск не вдалося.")

        # Old copies are pruned only after the new one has uploaded successfully.
        removed = await asyncio.to_thread(
            prune_old_backups, GDRIVE_BACKUP_FOLDER_ID, BACKUP_KEEP_DAYS, BACKUP_KEEP_MINIMUM
        )

        async with AsyncSessionLocal() as db:
            res_adm = await db.execute(
                select(Worker).where(
                    Worker.system_role == "super_admin", Worker.tg_chat_id.isnot(None)
                )
            )
            admins = res_adm.scalars().all()
            chat_ids = {a.tg_chat_id for a in admins}

            size_mb = dump_size / (1024 * 1024)
            msg = (
                f"💾 <b>БЕКАП СИСТЕМИ УСПІШНИЙ!</b>\n\n"
                f"База даних збережена ({size_mb:.1f} МБ), файл зашифровано.\n"
                f"{verify_note}\n"
                f"🔗 <a href='{link}'>Завантажити копію (.sql.enc)</a>"
            )
            if removed:
                msg += f"\n\n🧹 Прибрано застарілих копій: {removed}"

            await _notify_foremen(chat_ids, msg)

    except Exception as e:
        # A silent backup failure is the worst case of all: the absence of copies is
        # discovered at exactly the moment they are needed.
        logger.error(f"[BACKUP CRITICAL] КРИТИЧНА ПОМИЛКА: {e}", exc_info=True)
        raise


async def weekly_defect_report():
    """Defect analytics: sent every Friday at 18:30"""
    logger.info("[АНАЛІТИКА] Запуск щотижневого аналізу браку...")
    async with AsyncSessionLocal() as db:
        try:
            seven_days_ago = today_kyiv() - timedelta(days=7)

            res_stats = await db.execute(
                select(
                    Worker.full_name,
                    # isnot(True), not == False: is_defect is nullable, and in SQL
                    # `NULL = false` is NULL — a row never marked either way fell
                    # out of BOTH buckets, understating the totals silently.
                    func.sum(case((WorkLog.is_defect.isnot(True), WorkLog.amount), else_=0)).label(
                        "good"
                    ),
                    func.sum(case((WorkLog.is_defect.is_(True), WorkLog.amount), else_=0)).label(
                        "bad"
                    ),
                )
                .join(WorkLog, Worker.id == WorkLog.worker_id)
                .join(Shift, WorkLog.shift_id == Shift.id)
                .where(Shift.date >= seven_days_ago)
                .group_by(Worker.id)
            )
            stats = res_stats.all()

            alerts = []
            for full_name, good, bad in stats:
                good = good or 0
                bad = bad or 0
                total = good + bad

                if total > 0:
                    defect_rate = (bad / total) * 100
                    if defect_rate >= 5.0 and bad > 0:
                        alerts.append(
                            f"⚠️ <b>{full_name}</b>: {defect_rate:.1f}% браку ({bad} шт. зіпсовано)"
                        )

            if alerts:
                msg = "📉 <b>ЩОТИЖНЕВА АНАЛІТИКА БРАКУ</b>\n\nСпівробітники з найвищим відсотком браку за тиждень:\n\n"
                msg += "\n".join(alerts)
                msg += "\n\n<i>Зверніть увагу на ці показники при нарахуванні премій.</i>"

                res_adm = await db.execute(
                    select(Worker).where(
                        Worker.system_role == "super_admin", Worker.tg_chat_id.isnot(None)
                    )
                )
                admins = res_adm.scalars().all()
                chat_ids = {a.tg_chat_id for a in admins}
                await _notify_foremen(chat_ids, msg)

        except Exception as e:
            # Re-raised (invariant 22): a silent failure of the defect report is
            # indistinguishable from a week with no defects.
            logger.error(f"[АНАЛІТИКА CRITICAL] Помилка аналізу браку: {e}", exc_info=True)
            raise


async def _alert_admins_job_failed(job_name: str, error: Exception):
    """Tell management that a nightly job did not run."""
    try:
        async with AsyncSessionLocal() as db:
            res = await db.execute(
                select(Worker).where(
                    Worker.system_role.in_(["super_admin", "director"]),
                    Worker.tg_chat_id.isnot(None),
                )
            )
            chat_ids = {a.tg_chat_id for a in res.scalars().all()}

        if not chat_ids:
            return

        await _notify_foremen(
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
    scheduler.add_job(
        job_guard("Щоденний експорт 17:40")(scheduled_daily_export), CronTrigger(hour=17, minute=40)
    )
    scheduler.add_job(
        job_guard("Очищення старих змін")(cleanup_old_shifts), CronTrigger(hour=3, minute=0)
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
    scheduler.add_job(
        job_guard("Резервна копія БД 04:00")(auto_backup_database), CronTrigger(hour=4, minute=0)
    )
    # A second copy, taken right after the evening export when the day's data is
    # complete. With only one nightly copy, a failure at 17:00 would cost a whole
    # shift: attendance and output for the entire shop, i.e. a day's pay.
    scheduler.add_job(
        job_guard("Резервна копія БД після зміни")(auto_backup_database),
        CronTrigger(hour=18, minute=10),
    )
    scheduler.add_job(
        job_guard("Щотижневий звіт по браку")(weekly_defect_report),
        CronTrigger(day_of_week="fri", hour=18, minute=30),
    )

    scheduler.start()
    logger.info("[СИСТЕМА] APScheduler успішно запущено. Таймзона: Europe/Kyiv")
