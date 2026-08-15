"""The evening export and its recovery paths (split out of scheduler_service).

The merge rule itself lives in core/timesheet.py and nowhere else; this module
owns turning a date's closed shifts into the two Drive workbooks, the print
copy, and the Telegram notification. Registered in
scheduler_service.start_scheduler() under job_guard.
"""

import asyncio
import io
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import update
from sqlalchemy.future import select

from core import http
from core.logger import logger
from core.observability import report
from core.schemas import ROLE_TRANSLATIONS
from core.timesheet import consolidate_attendance, records_disagree
from core.timeutils import EPOCH, as_aware, today_kyiv
from database.config import AsyncSessionLocal
from database.models import Attendance, ProductionOrder, Shift, Worker, WorkLog
from services.excel_service import generate_corporate_worklog_buffer, generate_shift_report_buffer
from services.gdrive_service import upload_excel_to_drive
from services.spec_order import spec_priority_map
from services.telegram_service import notify_chats

GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")
GDRIVE_WORKLOG_FOLDER_ID = os.getenv("GDRIVE_WORKLOG_FOLDER_ID")
KYIV_TZ = ZoneInfo("Europe/Kyiv")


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
            await notify_chats(chat_ids, msg)

        except Exception as e:
            # Re-raised (invariant 22): a swallowed exception here defeats
            # job_guard, and a silently dead reminder looks like a quiet day.
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка у draft_reminder: {e}", exc_info=True)
            raise


async def _consolidate_shift_attendance(db, shift_ids):
    """Merge every foreman's attendance rows into one record per worker.

    Returns (consolidated_att, conflict_flag) — the merged per-worker payroll
    data and whether any foremen disagreed about the same person.
    """
    res_shifts = await db.execute(select(Shift).where(Shift.id.in_(shift_ids)))
    closed_shifts = res_shifts.scalars().all()
    res_att = await db.execute(
        select(Attendance, Worker)
        # Outer join (invariant 3): worker_id goes SET NULL on deletion (D-3),
        # and an inner join dropped a deleted person's hours from the export.
        .outerjoin(Worker, Attendance.worker_id == Worker.id)
        .where(Attendance.shift_id.in_(shift_ids))
    )
    attendances = res_att.all()
    # as_aware: a naive datetime.min next to a timestamptz crashed the sort below.
    shift_time_map = {s.id: as_aware(s.submitted_at) for s in closed_shifts}

    # Foreman names for the «Коментарі» column: every note is prefixed with
    # who wrote it, since several foremen may comment on the same person.
    res_foremen = await db.execute(
        select(Worker.id, Worker.full_name).where(
            Worker.id.in_({s.foreman_id for s in closed_shifts if s.foreman_id})
        )
    )
    foreman_names = dict(res_foremen.all())
    shift_foreman_map = {s.id: foreman_names.get(s.foreman_id, "Невідомо") for s in closed_shifts}

    worker_attendances = {}
    for att, worker in attendances:
        # Deleted workers pool into one row: SET NULL erases which worker it
        # was, the same convention _consolidate_shift_logs uses for work_logs.
        wid = worker.id if worker else f"deleted:{att.worker_id}"
        if wid not in worker_attendances:
            worker_attendances[wid] = {
                "Працівник": worker.full_name if worker else "Видалений працівник",
                "Спеціалізація": (worker.specialization or worker.system_role) if worker else "-",
                "worker_obj": worker,
                "records": [],
                "comments": [],
            }
        att_comment = getattr(att, "comment", None)
        if att_comment:
            worker_attendances[wid]["comments"].append(
                f"{shift_foreman_map.get(att.shift_id, 'Невідомо')}: {att_comment}"
            )
        worker_attendances[wid]["records"].append(
            {
                "is_present": att.is_present,
                "hours": att.hours,
                "minutes": getattr(att, "minutes", 0),
                "absence_reason": getattr(att, "absence_reason", None),
                # EPOCH rather than datetime.min: the values below are sorted alongside
                # timestamptz, and a naive bound crashed sorted() with a TypeError.
                "submitted_at": shift_time_map.get(att.shift_id, EPOCH),
                # The submitting foreman's own auto row -- outranked by any
                # manual mark inside core.timesheet, not here.
                "is_auto": att.is_auto_self,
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
            "comments": w_data["comments"],
            **paid,
        }

    return consolidated_att, conflict_flag


async def _consolidate_shift_logs(db, shift_ids):
    """Sum the day's output per (worker, order, task) into report rows."""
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
        task_name = log.task_type.value if hasattr(log.task_type, "value") else log.task_type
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

    return list(consolidated_logs.values())


def _attendance_rows(consolidated_att):
    """Turn merged attendance into the rows the Excel sheet prints."""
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
                # Every foreman's note, each prefixed with its author. Appended
                # last so the sheet's positional styling (status colours on C,
                # hours warning on D) keeps pointing at the same columns.
                "Коментарі": "; ".join(data.get("comments", [])),
            }
        )
    return att_data


async def _send_print_copy(output_buffer, file_name):
    """Push the workbook to the office Windows box for a paper copy.

    Failures are logged and swallowed: a dead office printer must not stop
    the Drive upload or the Telegram notification.
    """
    try:
        windows_agent_url = "http://192.168.0.208:8001/print_excel"
        output_buffer.seek(0)
        files = {
            "file": (
                file_name,
                output_buffer.read(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        }
        await http.get_client().post(windows_agent_url, files=files, timeout=20.0)
        logger.info("[АВТО-ДРУК] Звіт успішно відправлено на Windows комп'ютер (192.168.0.208)!")
    except Exception as e:
        logger.error(f"[АВТО-ДРУК ERROR] Не вдалося відправити звіт на Windows: {e}")


async def _upload_reports_to_drive(output_buffer, file_name, log_data, target_date):
    """Upload the global report and, if there is output, the worklog report.

    Returns (drive_link, worklog_drive_link); either may be None when the
    matching folder id is unset or there is nothing to upload.
    """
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

    return drive_link, worklog_drive_link


async def _admin_chat_ids(db):
    """Chat ids of everyone who receives the export notification."""
    res_admins = await db.execute(
        select(Worker).where(
            Worker.system_role.in_(["sub_admin", "super_admin"]),
            Worker.tg_chat_id.isnot(None),
        )
    )
    return {a.tg_chat_id for a in res_admins.scalars().all()}


async def _notify_export_result(
    chat_ids,
    target_date,
    output_buffer,
    file_name,
    drive_link,
    worklog_drive_link,
    conflict_flag,
    is_catchup,
):
    """Tell management how the export went; attach the file if Drive failed."""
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

    if drive_link or worklog_drive_link:
        msg = f"{catchup_warn}🟢 <b>ЗЛИТТЯ УСПІШНЕ!</b>\n\nФінальні звіти за {target_date} вивантажено на Google Drive:{conflict_warn}\n"

        if drive_link:
            msg += f"\n📊 <a href='{drive_link}'>Глобальний звіт (Явка + Друк)</a>"
        if worklog_drive_link:
            msg += f"\n⚙️ <a href='{worklog_drive_link}'>Звіт Виробництва (Строгий)</a>"

        await notify_chats(chat_ids, msg)
    else:
        output_buffer.seek(0)
        await notify_chats(
            chat_ids,
            f"{catchup_warn}⚠️ <b>Помилка Google Drive!</b>\n\nЗвіт за {target_date} сформовано, але не вдалося завантажити на диск. Тримай файл ⬇️{conflict_warn}",
            document=(
                file_name,
                output_buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
        )


async def execute_export_for_date(target_date: date, is_catchup: bool = False):
    async with AsyncSessionLocal() as db:
        try:
            # Claim first, export second. The 17:40 job and the hourly catch-up
            # could both read status=='closed' before either committed, and each
            # would upload its own copy of the report (Drive duplicates names).
            # UPDATE ... RETURNING takes the row locks: a concurrent runner
            # blocks here until this transaction finishes, then claims zero rows
            # and leaves. On any failure the session rolls back and the shifts
            # return to 'closed' for the next catch-up (ledger A-10).
            claimed = await db.execute(
                update(Shift)
                .where(Shift.date == target_date, Shift.status == "closed")
                .values(status="exported")
                .returning(Shift.id)
            )
            shift_ids = [row[0] for row in claimed.all()]
            if not shift_ids:
                return

            consolidated_att, conflict_flag = await _consolidate_shift_attendance(db, shift_ids)
            log_data = await _consolidate_shift_logs(db, shift_ids)
            att_data = _attendance_rows(consolidated_att)

            # to_thread: pandas and xlsxwriter are synchronous and occupy the thread fully.
            # Calling them straight from an async function stopped the entire event loop at
            # 17:40 -- exactly when foremen submit shifts and the tablets are printing
            # labels. The server stopped answering anyone for several seconds.
            spec_priority = await spec_priority_map(db)
            output_buffer = await asyncio.to_thread(
                generate_shift_report_buffer, att_data, log_data, target_date, spec_priority
            )
            file_name = f"Глобальний_Звіт_{target_date}.xlsx"

            if not is_catchup:
                await _send_print_copy(output_buffer, file_name)

            drive_link, worklog_drive_link = await _upload_reports_to_drive(
                output_buffer, file_name, log_data, target_date
            )

            chat_ids = await _admin_chat_ids(db)

            # The status flip already happened in the claim above; this commit
            # makes it durable together with everything the export produced.
            await db.commit()

            await _notify_export_result(
                chat_ids,
                target_date,
                output_buffer,
                file_name,
                drive_link,
                worklog_drive_link,
                conflict_flag,
                is_catchup,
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
