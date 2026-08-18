"""Pre-18:00 conflict detection and the Friday defect analytics.

Both jobs read what several foremen wrote about the same people and warn the
humans while there is still time to fix it. Split out of scheduler_service;
registered there under job_guard.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import case, func
from sqlalchemy.future import select

from core.logger import logger
from core.timesheet import locked_record
from core.timeutils import today_kyiv
from database.config import AsyncSessionLocal
from database.models import Attendance, Shift, Worker, WorkLog
from services.telegram_service import notify_chats

KYIV_TZ = ZoneInfo("Europe/Kyiv")


async def _collect_worker_marks(db, closed_shifts) -> dict:
    """Each worker's marks keyed by foreman id, with the foreman's name attached."""
    shift_ids = [s.id for s in closed_shifts]
    foreman_ids = [s.foreman_id for s in closed_shifts]

    res_foremen = await db.execute(select(Worker).where(Worker.id.in_(foreman_ids)))
    foremen = res_foremen.scalars().all()
    foreman_dict = {f.id: f.full_name for f in foremen}

    res_att = await db.execute(
        select(Attendance, Worker)
        # Deliberately an INNER join: worker_id goes SET NULL on deletion
        # (D-3), and this job warns foremen about disagreements they can still
        # fix before 18:00. Nobody can re-mark a deleted worker, so their rows
        # are excluded here; the export's merge rule handles them.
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
            # A foreman's submit-generated row about himself, not a judgement.
            "is_auto": att.is_auto_self,
            # Stamped by the director's override. A settled day must stop
            # alerting: this job messages the foremen involved, and telling two
            # people to agree about a decision that has already been made over
            # their heads is noise they will learn to ignore.
            "locked_at": att.locked_at,
        }
    return worker_records


def _conflict_details(worker_records: dict) -> tuple[list[str], set[int]]:
    """
    Per-worker conflict summaries and the foremen involved.

    A conflict is two marks that differ after normalization (an absence's
    hours never count) — the same rule the director's live board uses for
    its has_conflict flag.
    """
    conflict_messages: list[str] = []
    involved_foreman_ids: set[int] = set()

    for data in worker_records.values():
        # Same pool rule as core/timesheet.manual_records: a foreman's auto-self
        # row next to a manual mark is the submit button next to a person, not
        # two people disagreeing -- warning both would spam a conflict the
        # merge already resolves. Dict-shaped here so the involved foreman ids
        # stay aligned with the marks that actually count.
        manual = {fid: m for fid, m in data["marks"].items() if not m.get("is_auto")}
        counted_marks = manual or data["marks"]
        marks = list(counted_marks.values())

        # The director settled this one by hand. The rows underneath may still
        # differ, but nobody needs to be asked to reconcile them.
        if locked_record(marks) is not None:
            continue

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
                involved_foreman_ids.update(counted_marks.keys())

    return conflict_messages, involved_foreman_ids


async def _warn_involved_foremen(db, conflict_messages: list[str], involved_foreman_ids: set[int]):
    """Send the summaries to exactly the foremen who disagree, 15 per message."""
    res_warn = await db.execute(select(Worker).where(Worker.id.in_(involved_foreman_ids)))
    foremen_to_notify = res_warn.scalars().all()
    chat_ids = {f.tg_chat_id for f in foremen_to_notify if f.tg_chat_id}
    chunk_size = 15
    for i in range(0, len(conflict_messages), chunk_size):
        chunk = conflict_messages[i : i + chunk_size]
        msg = "🚨 <b>КРИТИЧНА УВАГА! РОЗБІЖНОСТІ У ЗВІТАХ!</b>\n\nОсь хто і як проголосував:\n\n"
        msg += "\n".join(chunk)
        msg += "\n\n❗️ <b>ЧАС ВИЧЕРПУЄТЬСЯ! НЕГАЙНО узгодьте дані до 18:00!</b>"
        await notify_chats(chat_ids, msg)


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

            worker_records = await _collect_worker_marks(db, closed_shifts)
            conflict_messages, involved_foreman_ids = _conflict_details(worker_records)
            if conflict_messages:
                await _warn_involved_foremen(db, conflict_messages, involved_foreman_ids)

        except Exception as e:
            # Re-raised (invariant 22). This job is the last warning foremen get
            # before 18:00 conflicts are auto-resolved against them; if it dies,
            # somebody must hear about it, not find out at payroll.
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка детектора конфліктів: {e}", exc_info=True)
            raise


async def weekly_defect_report():
    """Defect analytics: sent every Friday at 18:30"""
    logger.info("[АНАЛІТИКА] Запуск щотижневого аналізу браку...")
    async with AsyncSessionLocal() as db:
        try:
            seven_days_ago = today_kyiv() - timedelta(days=7)

            res_stats = await db.execute(
                select(
                    # Anchored on WorkLog with an OUTER join to Worker
                    # (invariant 3): worker_id goes SET NULL on deletion, and
                    # the old inner join dropped a deleted person's defects
                    # from the analytics entirely.
                    func.coalesce(Worker.full_name, "Видалений працівник").label("full_name"),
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
                .select_from(WorkLog)
                .outerjoin(Worker, Worker.id == WorkLog.worker_id)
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
                await notify_chats(chat_ids, msg)

        except Exception as e:
            # Re-raised (invariant 22): a silent failure of the defect report is
            # indistinguishable from a week with no defects.
            logger.error(f"[АНАЛІТИКА CRITICAL] Помилка аналізу браку: {e}", exc_info=True)
            raise
