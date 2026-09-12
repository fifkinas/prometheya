"""Pre-18:00 conflict detection and the Friday defect analytics.

Both jobs read what several foremen wrote about the same people and warn the
humans while there is still time to fix it. Split out of scheduler_service;
registered there under job_guard.
"""

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.future import select

from core.logger import logger
from core.permissions import Permission
from core.timesheet import locked_record
from core.timeutils import today_kyiv
from database.config import AsyncSessionLocal
from database.models import Attendance, Shift, Worker
from services import defect_service
from services.notification_prefs import filter_chat_ids, filter_chats
from services.role_service import permission_predicate
from services.telegram_service import escape_html, notify_chats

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
        .where(
            Attendance.shift_id.in_(shift_ids),
            # And an archived person is the same case as a deleted one, for the
            # same reason: they are gone from every roster a foreman can open,
            # so «НЕГАЙНО узгодьте дані до 18:00» asks for something that cannot
            # be done. Four archived people spammed the foremen every evening
            # over a disagreement nobody could reach (owner, 27.08.2026).
            Worker.archived_at.is_(None),
        )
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
            variants: dict[tuple[Any, ...], list[str]] = {}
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
                # Names are escaped, the <b> around them is not: this goes out
                # with parse_mode="HTML", where a «<» somebody typed into a name
                # costs an unretryable 400 and the foremen never hear that they
                # disagree. Hours and minutes are CHECK-bounded integers and the
                # absence reason is only ever a dict key here, so neither needs it.
                details = f"👷 <b>{escape_html(data['name'])}</b>:\n"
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
                    named = ", ".join(escape_html(n) for n in f_names)
                    details += f"  ➖ {status_str} → {named}\n"

                conflict_messages.append(details)
                involved_foreman_ids.update(counted_marks.keys())

    return conflict_messages, involved_foreman_ids


async def _warn_involved_foremen(db, conflict_messages: list[str], involved_foreman_ids: set[int]):
    """Send the summaries to exactly the foremen who disagree, 15 per message."""
    res_warn = await db.execute(select(Worker).where(Worker.id.in_(involved_foreman_ids)))
    foremen_to_notify = res_warn.scalars().all()
    chat_ids = await filter_chats(db, "conflict_warning", foremen_to_notify)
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
            today = today_kyiv()
            seven_days_ago = today - timedelta(days=7)

            # This was a GROUP BY with SUM(), which counted the same scrap once
            # per foreman who wrote it down -- the identical defect the daily
            # report carried, in the one message whose whole job is to report
            # quality honestly. It now reads through defect_service, so the
            # Friday figure and the panel's «Якість» tab are the same figure.
            analytics = await defect_service.get_quality_analytics(db, seven_days_ago, today)

            # The name is escaped; the percentage and the count are the server's
            # own arithmetic and stay bare.
            alerts = [
                f"⚠️ <b>{escape_html(row['full_name'])}</b>: {row['defect_rate']:.1f}% браку "
                f"({row['defect']} шт. зіпсовано)"
                for row in analytics["by_worker"]
                if row["defect"] > 0 and row["defect_rate"] >= 5.0
            ]

            if alerts:
                msg = "📉 <b>ЩОТИЖНЕВА АНАЛІТИКА БРАКУ</b>\n\nСпівробітники з найвищим відсотком браку за тиждень:\n\n"
                msg += "\n".join(alerts)

                # The cause, when the shop named one. This is the line the
                # analytics exist for: a percentage tells a manager to worry,
                # and «Погана пайка» tells them where to walk.
                top = next(
                    (
                        row
                        for row in analytics["by_reason"]
                        if row["reason"] != defect_service.UNSPECIFIED and row["defect"] > 0
                    ),
                    None,
                )
                if top:
                    # The reason IS free text the director typed — it is its own
                    # primary key in `defect_reasons`, not a code from a
                    # vocabulary — so «Тріщина <2 мм>» would lose this whole
                    # report to a 400 that is never retried.
                    msg += (
                        f"\n\n🔎 Головна причина тижня: <b>{escape_html(top['reason'])}</b> "
                        f"({top['defect']} шт.)"
                    )

                msg += "\n\n<i>Зверніть увагу на ці показники при нарахуванні премій.</i>"

                # This message is the panel's «Якість» tab in a Telegram
                # message — the comment above says so, and it is the reason
                # the figure is read through defect_service — so the audience
                # is whoever can open that tab. Two rights, because the tab
                # takes two: ACCESS_CONTROL_PANEL opens «Панель керування» at
                # all and VIEW_ALL_LOGS is what the section and the route
                # behind it are gated on (`nav.ts`, `director.py`). Somebody
                # who cannot open it would be reading named people's scrap
                # rates in a message and unable to check a single one.
                #
                # It read `system_role == "super_admin"` until «Ж-1b»
                # (05.09.2026), and that literal named two phones only because
                # the director and the shift supervisor both wore the top
                # bundle. Both still get it: today the pair of rights answers
                # «Директор», «Програміст», «Керівник зміни», and any person
                # handed the panel by name.
                #
                # Not VIEW_ALL_LOGS alone, which would put every brigade's
                # scrap on every foreman's phone on a Friday evening — the
                # same thing `_warn_involved_foremen` above refuses to do when
                # it writes to exactly the foremen who disagree. Not
                # EXPORT_SALARY either, although the last line is about
                # bonuses: the subject of the message is the week's quality,
                # and the payroll right would hand it to HR and drop the one
                # person who runs the floor it happened on.
                res_adm = await db.execute(
                    select(Worker.tg_chat_id).where(
                        permission_predicate(Permission.ACCESS_CONTROL_PANEL),
                        permission_predicate(Permission.VIEW_ALL_LOGS),
                        Worker.tg_chat_id.isnot(None),
                        Worker.archived_at.is_(None),
                    )
                )
                chat_ids = await filter_chat_ids(
                    db, "defect_weekly", {row[0] for row in res_adm.all()}
                )
                await notify_chats(chat_ids, msg)

        except Exception as e:
            # Re-raised (invariant 22): a silent failure of the defect report is
            # indistinguishable from a week with no defects.
            logger.error(f"[АНАЛІТИКА CRITICAL] Помилка аналізу браку: {e}", exc_info=True)
            raise
