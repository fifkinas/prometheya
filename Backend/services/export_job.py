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
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core import http
from core.defects import summarise_reasons, summarise_stages
from core.logger import logger
from core.observability import report
from core.output import consolidate_output, defect_rate
from core.permissions import Permission
from core.quarantine import is_quarantined
from core.schemas import post_label
from core.timesheet import consolidate_attendance, records_disagree
from core.timeutils import EPOCH, as_aware, today_kyiv
from database.config import AsyncSessionLocal
from database.models import Attendance, DayExport, ProductionOrder, Shift, Worker, WorkLog
from services import export_settings, merge_settings, norm_balance
from services.director_common import MANAGEMENT_SHIFT_LABEL
from services.employment_dates import had_left_before
from services.excel_service import (
    ROW_WORKER_ID,
    generate_corporate_worklog_buffer,
    generate_shift_report_buffer,
)
from services.gdrive_service import NO_UPLOAD, mark_file_superseded, upload_excel_to_drive
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission
from services.spec_order import spec_priority_map
from services.telegram_service import escape_html, notify_chats

GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")
GDRIVE_WORKLOG_FOLDER_ID = os.getenv("GDRIVE_WORKLOG_FOLDER_ID")
# Base URL of the office Windows box that prints the paper copy of the report.
# The default is the machine in use today, so production needs no new variable.
PRINT_AGENT_URL = os.getenv("PRINT_AGENT_URL", "http://192.168.0.208:8001")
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

            chat_ids = await filter_chats(db, "draft_reminder", draft_foremen)
            msg = "⏰ <b>Скоро кінець зміни, не забудьте здати звіти!</b>"
            await notify_chats(chat_ids, msg)

        except Exception as e:
            # Re-raised (invariant 22): a swallowed exception here defeats
            # job_guard, and a silently dead reminder looks like a quiet day.
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка у draft_reminder: {e}", exc_info=True)
            raise


async def _consolidate_shift_attendance(db, shift_ids, work_date: date):
    """Merge every foreman's attendance rows into one record per worker.

    Returns (consolidated_att, conflict_flag) — the merged per-worker payroll
    data and whether any foremen disagreed about the same person.

    `work_date` is here for `had_left_before` alone: a leaver has no line in
    the sheet for a day they were already gone before.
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
    shift_foreman_map = {
        # «Х-10»: the management correction has no foreman, and says what it is.
        s.id: (
            MANAGEMENT_SHIFT_LABEL
            if s.is_management
            else foreman_names.get(s.foreman_id, "Невідомо")
        )
        for s in closed_shifts
    }

    worker_attendances = {}
    for att, worker in attendances:
        # Somebody who left before this date is not in this date's sheet. The
        # rosters already refuse to draw them, so the row can only be a mark
        # that outlived the person's employment — a draft nobody submitted, a
        # tablet that had them cached. The day they left is still theirs.
        if had_left_before(worker, work_date):
            continue
        # Deleted workers pool into one row: SET NULL erases which worker it
        # was, the same convention consolidate_shift_logs uses for work_logs.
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
                # The director's «Перезаписати явку в усіх бригадирів» stamp.
                # Carried, not interpreted: whether it settles the day is
                # core.timesheet's decision and only its decision.
                "locked_at": getattr(att, "locked_at", None),
            }
        )

    consolidated_att = {}
    conflict_flag = False
    # The director's rule («Р-22»), once per export: the admin's download reads
    # the same row, so the two documents settle a disputed day alike.
    rule = await merge_settings.load_rule(db)

    # The rule lives in core.timesheet, shared with the admin's on-demand
    # export. Both produce the same day's payroll figures, and each used to
    # carry its own copy of the logic.
    for wid, w_data in worker_attendances.items():
        records = w_data["records"]
        if records_disagree(records):
            conflict_flag = True

        paid = consolidate_attendance(records, rule)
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


async def consolidate_shift_logs(db: AsyncSession, shift_ids: list[int]) -> list[dict]:
    """Merge the day's output per (worker, order, task) into report rows.

    The merge rule is core/output.py and nothing here: rows add up inside a
    shift and are minimised across shifts, and defects come out of the total
    instead of counting as production. This function's job is to fetch and to
    shape, exactly as _consolidate_shift_attendance defers to core/timesheet.
    """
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

    rows = []
    # {(key, shift_id): [defect entries]} -- kept per shift so the causes
    # printed beside a merged figure come from the shift that figure came from.
    details: dict[tuple, list[dict]] = {}
    for log, worker, order in work_logs:
        task_name = log.task_type.value if hasattr(log.task_type, "value") else log.task_type
        # The battery first, the order number only if there is no battery.
        # This column used to be headed «Замовлення» and hold a battery name in
        # every row the plant has ever produced: the foreman panel sends
        # order_id: null and identifies work by battery, so the join above finds
        # nothing to join. Owner decision, 22.08.2026: name the column after
        # what is in it. If orders are ever finished — a real order to pick in
        # the panel — the header comes back for discussion; the outer join and
        # this fallback are what make that possible without a migration.
        label = (
            getattr(log, "battery_name", None)
            or (order.order_number if order else None)
            or "Без назви"
        )
        worker_key = worker.id if worker else f"deleted:{log.worker_id}"
        worker_name = worker.full_name if worker else "Видалений працівник"
        key = (worker_key, label, task_name)
        rows.append(
            {
                "key": key,
                "shift_id": log.shift_id,
                "amount": log.amount,
                "is_defect": log.is_defect,
                "Працівник": worker_name,
                "Виріб (Батарея)": label,
                "Тип роботи": task_name,
            }
        )
        if log.is_defect is True:
            details.setdefault((key, log.shift_id), []).append(
                {
                    "amount": int(log.amount or 0),
                    "reason": getattr(log, "defect_reason", None),
                    "stage": getattr(log, "defect_stage", None),
                }
            )

    out = []
    for key, merged in consolidate_output(rows).items():
        entries = details.get((key, merged["defect_shift_id"]), [])
        out.append(
            {
                "Працівник": merged["Працівник"],
                "Виріб (Батарея)": merged["Виріб (Батарея)"],
                "Тип роботи": merged["Тип роботи"],
                # «Придатних», not «Кількість»: the old single column silently
                # included defect rows, so the shop counted its own scrap as output.
                "Придатних (шт)": merged["net"],
                "Брак (шт)": merged["defect"],
                "% браку": defect_rate(merged["net"], merged["defect"]),
                "Причина браку": summarise_reasons(entries),
                "Етап виявлення": summarise_stages(entries),
            }
        )
    return out


def _attendance_rows(consolidated_att):
    """Turn merged attendance into the rows the Excel sheet prints."""
    att_data = []
    reason_map = {
        "sick": "Лікарняний",
        "vacation": "Відпустка",
        "personal": "Відгул",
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

        worker = data.get("worker_obj")
        att_data.append(
            {
                # Not printed: the last key of «посада → прізвище → id».
                ROW_WORKER_ID: worker.id if worker is not None else 0,
                "Працівник": data["Працівник"],
                "Спеціалізація": post_label(data["Спеціалізація"]),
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

    Not sent under `QUARANTINE=1` («И-2a»): the standby stands on the plant's
    LAN, and the default address is the office machine itself -- a stale
    report on paper on the director's desk is the export sent twice.
    """
    if is_quarantined():
        logger.warning(f"[КАРАНТИН] Паперову копію «{file_name}» не надіслано: QUARANTINE=1")
        return
    try:
        windows_agent_url = f"{PRINT_AGENT_URL}/print_excel"
        output_buffer.seek(0)
        files = {
            "file": (
                file_name,
                output_buffer.read(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        }
        await http.get_client().post(windows_agent_url, files=files, timeout=20.0)
        logger.info(
            f"[АВТО-ДРУК] Звіт успішно відправлено на Windows комп'ютер ({PRINT_AGENT_URL})!"
        )
    except Exception as e:
        logger.error(f"[АВТО-ДРУК ERROR] Не вдалося відправити звіт на Windows: {e}")


def report_file_names(target_date: date, revision: int) -> tuple[str, str]:
    """The two workbook names for a date's nth export.

    Revision 1 keeps exactly the historic names, so an ordinary evening export
    puts the same file in the same folder it always has. A correction adds its
    number: the point of the whole feature is that it lands *beside* the file
    it replaces rather than on top of it.
    """
    suffix = "" if revision <= 1 else f"_Корекція_{revision}"
    return (
        f"Глобальний_Звіт_{target_date}{suffix}.xlsx",
        f"Виробіток_Цеху_{target_date}{suffix}.xlsx",
    )


async def _upload_reports_to_drive(
    db, output_buffer, file_name, log_data, target_date, worklog_file_name, revision, force
):
    """Upload the global report and, if there is output, the worklog report.

    Returns (report_upload, worklog_upload, skipped_reason). Either upload may
    be empty when the matching folder id is unset, there is nothing to upload,
    or Drive refused — and `skipped_reason` is what tells those apart from the
    plant having asked for a quiet folder today (batch «Д9»).

    `force` is the manual «Зробити зведення зараз»: somebody pressing a button
    for one date has said what they want more precisely than any standing rule,
    so the schedule does not overrule them.
    """
    if not force:
        reason = await export_settings.upload_blocked_reason(db, target_date)
        if reason:
            logger.info(f"[ЕКСПОРТ] Вивантаження за {target_date} пропущено: {reason}")
            return NO_UPLOAD, NO_UPLOAD, reason

    report_upload = NO_UPLOAD
    if GDRIVE_FOLDER_ID:
        report_upload = await asyncio.to_thread(
            upload_excel_to_drive,
            io.BytesIO(output_buffer.getvalue()),
            file_name,
            GDRIVE_FOLDER_ID,
        )

    worklog_upload = NO_UPLOAD
    if log_data and GDRIVE_WORKLOG_FOLDER_ID:
        # The worklog sheet has no title row of its own to stamp, so the
        # correction number rides in on the header this argument fills.
        title = "Об'єднаний звіт" if revision <= 1 else f"Об'єднаний звіт · Корекція №{revision}"
        worklog_buffer = await asyncio.to_thread(
            generate_corporate_worklog_buffer, log_data, target_date, title
        )
        worklog_upload = await asyncio.to_thread(
            upload_excel_to_drive,
            io.BytesIO(worklog_buffer.getvalue()),
            worklog_file_name,
            GDRIVE_WORKLOG_FOLDER_ID,
        )

    return report_upload, worklog_upload, None


async def _supersede_previous(previous: tuple[str | None, str | None, str | None, str | None]):
    """Rename the files of the revision this one replaces.

    Only ids this application recorded when it uploaded are used, so the rename
    cannot wander onto a file somebody else put in the folder. The backfilled
    revision 1 of a date exported before `day_exports` existed carries no ids —
    nothing to rename, and that is expected, not a failure.

    Returns whether anything was actually renamed; the Telegram message says so.
    """
    file_id, file_name, worklog_id, worklog_name = previous
    renamed = False
    for target_id, target_name in ((file_id, file_name), (worklog_id, worklog_name)):
        if target_id and target_name:
            renamed |= await asyncio.to_thread(mark_file_superseded, target_id, target_name)
    return renamed


async def _admin_chat_ids(db):
    """Chat ids for the export notice and, separately, for the export alarm.

    Chosen by the right, not by the role code (audit 26.08.2026, M-7 -- this
    site was found while fixing the four the audit named, and it is the same
    defect: a hand-kept pair of codes cannot see a bundle a director builds at
    runtime, and it also told people who had left the plant).

    SUBMIT_REPORTS is «runs a brigade» — «Директор», «Програміст»,
    «Керівник зміни», «Бригадир» and «Старший» today, plus every post bundle
    cloned from one of them. The list is derived and not maintained, which is
    why «Ж-1b» (05.09.2026) added a bundle to it and this file did not have to
    be opened: the new shift lead's phone joined the notice because the bundle
    holds the right, not because anybody remembered this line.

    `skip_hidden` stays at its default: the day's export landing on Drive is
    an ordinary mailing about the plant's paperwork, not an alarm somebody in
    stealth has to be pulled out of.

    TWO sets come back, because `_notify_export_result` sends two different
    messages and they must not share one preference («К-N17», 12.09.2026).
    «Табель дня вивантажено» is routine and may be switched off. The branches
    that say the upload did NOT happen carry the only copy of the day's
    paperwork that exists off Drive, so they are important and travel as
    «export_failed» — otherwise switching off the routine notice, or merely
    choosing «Лише важливі», would take the alarm down with it. Both filters
    run here, on the near side of the commit below; the sending happens after.
    """
    recipients = await workers_with_permission(db, Permission.SUBMIT_REPORTS)
    return (
        await filter_chats(db, "export_done", recipients),
        await filter_chats(db, "export_failed", recipients),
    )


async def _notify_export_result(
    chat_ids,
    alarm_chat_ids,
    target_date,
    output_buffer,
    file_name,
    drive_link,
    worklog_drive_link,
    conflict_flag,
    is_catchup,
    revision=1,
    superseded=False,
    skipped_reason=None,
    triggered_by=None,
    drive_reason=None,
    report_reason=None,
    worklog_reason=None,
    below_norm=None,
):
    """Tell management how the export went; attach the file if Drive failed.

    `drive_reason` is the upload's own sentence when Drive refused («И-7a»):
    a dead key or a folder nobody can find, named with its repair, on its own
    line under «Помилка Google Drive!» -- before it, the cause was in the log.
    `report_reason` / `worklog_reason` are each upload's own sentence for the
    evening when one file went up and the other was refused: the success
    message names the one that is missing instead of leaving it out.

    `chat_ids` gets «вивантажено»; `alarm_chat_ids` gets the two branches that
    could not put the file on Drive and therefore carry it themselves. They are
    two audiences because they are two messages: declining the routine evening
    notice is not declining the alarm («К-N17»).

    `below_norm` is one line of «КЯ-5» — the people who scanned the day under
    100 % — added to the two messages that report the day as merged; None, and
    the message is as it was. The Drive alarm carries the file and its cause,
    and nothing else.
    """
    norm_line = f"\n\n{escape_html(below_norm)}" if below_norm else ""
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
    is_correction = revision > 1
    # A correction must not read like the evening report: whoever gets it has
    # the previous file open and needs to be told, in the first line, that the
    # figures they are looking at have been replaced.
    if is_correction:
        catchup_warn = (
            f"✏️ <b>КОРЕКЦІЯ №{revision}:</b> Табель за {target_date} було виправлено "
            "та вивантажено заново.\n\n"
        )
    # «Р-23»: who ran it. A correction pressed at 17:22 and the evening job at
    # 17:40 used to read the same, and «хто зводив» was a question for the chat.
    actor_line = (
        f"\nЗапустив(ла): {escape_html(triggered_by)}"
        if triggered_by
        else "\nЗапущено автоматично."
    )
    supersede_note = (
        "\n\n📁 Попередній файл у теці перейменовано на «(застаріло)» — актуальний саме цей."
        if is_correction and superseded
        else (
            "\n\n⚠️ Попередній файл у теці перейменувати не вдалося — звертайте увагу на назву файлу."
            if is_correction
            else ""
        )
    )

    if drive_link or worklog_drive_link:
        headline = (
            "✏️ <b>КОРЕКЦІЮ ВИВАНТАЖЕНО!</b>" if is_correction else "🟢 <b>ЗЛИТТЯ УСПІШНЕ!</b>"
        )
        msg = f"{catchup_warn}{headline}\n\nФінальні звіти за {target_date} вивантажено на Google Drive:{conflict_warn}\n"

        if drive_link:
            msg += f"\n📊 <a href='{drive_link}'>Глобальний звіт (Явка + Друк)</a>"
        elif report_reason:
            msg += f"\nГлобальний звіт не завантажено: {escape_html(report_reason)}"
        if worklog_drive_link:
            msg += f"\n⚙️ <a href='{worklog_drive_link}'>Звіт Виробництва (Строгий)</a>"
        elif worklog_reason:
            msg += f"\nВиробіток не завантажено: {escape_html(worklog_reason)}"

        await notify_chats(chat_ids, msg + supersede_note + norm_line + "\n" + actor_line)
    elif skipped_reason:
        # Not a failure, and it must not read like one. Before batch «Д9» any
        # missing link fell into the branch below, so a folder the plant asked
        # to leave alone would have announced «Помилка Google Drive!» to every
        # foreman every evening — and taught them to ignore the message that
        # means the upload really did break. The file rides along, because the
        # day's paperwork exists and nobody is going to find it on Drive.
        output_buffer.seek(0)
        await notify_chats(
            alarm_chat_ids,
            f"{catchup_warn}📁 <b>ЗЛИТТЯ УСПІШНЕ, БЕЗ ВИВАНТАЖЕННЯ</b>\n\n"
            f"Звіт за {target_date} сформовано. Вивантаження на Google Диск пропущено: "
            f"{skipped_reason}. Файл ⬇️{conflict_warn}{norm_line}\n{actor_line}",
            document=(
                file_name,
                output_buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
        )
    else:
        output_buffer.seek(0)
        keep_file = (
            f"\nПричина: {escape_html(drive_reason)}\nТримай файл ⬇️"
            if drive_reason
            else " Тримай файл ⬇️"
        )
        await notify_chats(
            alarm_chat_ids,
            f"{catchup_warn}⚠️ <b>Помилка Google Drive!</b>\n\nЗвіт за {target_date} сформовано, але не вдалося завантажити на диск.{keep_file}{conflict_warn}\n{actor_line}",
            document=(
                file_name,
                output_buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
        )


async def _next_revision(db, target_date):
    """The number this export will carry, and the files it replaces.

    Returns (revision, previous) where previous is None for a day's first
    export and otherwise (file_id, file_name, worklog_id, worklog_name) — plain
    values rather than the row, because they are read after the commit.
    """
    res = await db.execute(
        select(
            DayExport.revision,
            DayExport.file_name,
            DayExport.drive_file_id,
            DayExport.worklog_file_name,
            DayExport.worklog_file_id,
        )
        .where(DayExport.work_date == target_date)
        .order_by(DayExport.revision.desc())
        .limit(1)
    )
    row = res.first()
    if row is None:
        return 1, None
    return row.revision + 1, (
        row.drive_file_id,
        row.file_name,
        row.worklog_file_id,
        row.worklog_file_name,
    )


async def execute_export_for_date(
    target_date: date,
    is_catchup: bool = False,
    force_upload: bool = False,
    triggered_by: str | None = None,
) -> bool:
    """Merge the day, write the workbooks, and — unless the plant said not to —
    put them on Google Drive.

    `force_upload` is the manual run from «Закриття дня». Everything automatic
    (the 17:40 job, the hourly catch-up) leaves it False and obeys the schedule
    in `export_settings`; a person pressing a button for one named date has
    already said what they want.

    `triggered_by` is that person's name («Р-23»), stored on the revision and
    said in the notice; None is the scheduler. Returns whether this call
    exported anything — False when another runner had already claimed the day.
    """
    async with AsyncSessionLocal() as db:
        try:
            # Claim first, export second. The 17:40 job and the hourly catch-up
            # could both read status=='closed' before either committed, and each
            # would upload its own copy of the report (Drive duplicates names).
            # UPDATE ... RETURNING takes the row locks: a concurrent runner
            # blocks here until this transaction finishes, then claims zero rows
            # and leaves. On any failure the session rolls back and the shifts
            # return to 'closed' for the next catch-up (ledger A-10).
            #
            # reopened_at is cleared in the same statement: a shift pulled back
            # for a correction has been re-exported the moment this succeeds,
            # and leaving the mark would keep the catch-up away from the date
            # for good.
            claimed = await db.execute(
                update(Shift)
                .where(Shift.date == target_date, Shift.status == "closed")
                .values(status="exported", reopened_at=None)
                .returning(Shift.id)
            )
            if not claimed.all():
                return False

            # Every shift the day holds, not only the ones this run claimed. A
            # correction re-exports a day whose remaining shifts are already
            # 'exported' — consolidating the claim alone would build a partial
            # timesheet and then mark the complete file superseded with it.
            res_ids = await db.execute(
                select(Shift.id).where(Shift.date == target_date, Shift.status == "exported")
            )
            shift_ids = [row[0] for row in res_ids.all()]

            revision, previous = await _next_revision(db, target_date)
            file_name, worklog_file_name = report_file_names(target_date, revision)

            consolidated_att, conflict_flag = await _consolidate_shift_attendance(
                db, shift_ids, target_date
            )
            log_data = await consolidate_shift_logs(db, shift_ids)
            att_data = _attendance_rows(consolidated_att)

            # to_thread: pandas and xlsxwriter are synchronous and occupy the thread fully.
            # Calling them straight from an async function stopped the entire event loop at
            # 17:40 -- exactly when foremen submit shifts and the tablets are printing
            # labels. The server stopped answering anyone for several seconds.
            spec_priority = await spec_priority_map(db)
            output_buffer = await asyncio.to_thread(
                generate_shift_report_buffer,
                att_data,
                log_data,
                target_date,
                spec_priority,
                revision,
            )

            # A correction always prints (owner decision): the paper copy on the
            # office desk is the one being corrected, and it has to be replaced
            # by hand. Only a plain catch-up stays silent — that report is days
            # old and nobody is waiting at the printer for it.
            if revision > 1 or not is_catchup:
                await _send_print_copy(output_buffer, file_name)

            report_upload, worklog_upload, skipped_reason = await _upload_reports_to_drive(
                db,
                output_buffer,
                file_name,
                log_data,
                target_date,
                worklog_file_name,
                revision,
                force_upload,
            )

            db.add(
                DayExport(
                    work_date=target_date,
                    revision=revision,
                    file_name=file_name,
                    drive_link=report_upload.link,
                    drive_file_id=report_upload.file_id,
                    # Recorded only when a worklog file actually reached Drive:
                    # this name is what a later correction renames, and a name
                    # with no file behind it is a rename that cannot work.
                    worklog_file_name=worklog_file_name if worklog_upload.file_id else None,
                    worklog_link=worklog_upload.link,
                    worklog_file_id=worklog_upload.file_id,
                    triggered_by_name=triggered_by,
                )
            )

            chat_ids, alarm_chat_ids = await _admin_chat_ids(db)
            # «КЯ-5»: who scanned the day and came in under the norm. A read,
            # before the commit like the recipients above, inside a savepoint so
            # a failed read rolls back alone and never stops the export.
            below_norm = None
            try:
                async with db.begin_nested():
                    below_norm = norm_balance.below_norm_line(
                        await norm_balance.below_norm_today(db, target_date)
                    )
            except Exception as e:
                logger.warning(f"[EXPORT] The below-norm line for {target_date} was not read: {e}")

            # The status flip already happened in the claim above; this commit
            # makes it durable together with everything the export produced.
            await db.commit()

            # After the commit: the new file is on Drive and recorded, so a
            # failure here costs a stale name in a folder, not an export.
            superseded = await _supersede_previous(previous) if previous else False

            await _notify_export_result(
                chat_ids,
                alarm_chat_ids,
                target_date,
                output_buffer,
                file_name,
                report_upload.link,
                worklog_upload.link,
                conflict_flag,
                is_catchup,
                revision,
                superseded,
                skipped_reason,
                triggered_by,
                drive_reason=report_upload.reason or worklog_upload.reason,
                report_reason=report_upload.reason,
                worklog_reason=worklog_upload.reason,
                below_norm=below_norm,
            )
            return True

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
        # reopened_at IS NULL: a day pulled back for a correction is closed
        # again but must never re-export on its own. The hourly catch-up would
        # otherwise ship a file in the middle of the fix, from whatever state
        # the timesheet happened to be in, and nobody asked it to.
        res = await db.execute(
            select(Shift.date)
            .where(Shift.status == "closed", Shift.reopened_at.is_(None))
            .distinct()
        )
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
