"""Pre-18:00 conflict detection and the Friday defect analytics.

Both jobs read what several foremen wrote about the same people and warn the
humans while there is still time to fix it. Split out of scheduler_service;
registered there under job_guard.
"""

import hashlib
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import aliased

from core.errors import ConflictError, ForbiddenError, NotFoundError, TooSoonError
from core.logger import logger
from core.permissions import Permission
from core.redis_client import redis_client
from core.stealth import stealth_mask
from core.timesheet import locked_record
from core.timeutils import today_kyiv
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, Attendance, Shift, Worker
from services import defect_service
from services.notification_prefs import filter_chat_ids, filter_chats, filter_workers
from services.role_service import permission_predicate
from services.telegram_service import escape_html, notify_chats

KYIV_TZ = ZoneInfo("Europe/Kyiv")

# «Р-23»: the evening warning is sent when a set of disagreements is first seen
# and once more from this minute of the 17:00 hour if the same set still
# stands. The 20.09 design said «the 17:40 tick»; the export claims every
# closed shift at 17:40 (`scheduler_service`), after which this job finds
# nothing to warn about, so the reminder has to go out at 17:30 or not at all.
REMINDER_FROM_MINUTE = 30
# `rl:` so the suite's session fixture clears these with the rate limits: a
# send-limit is what they are.
WARNING_SEEN_PREFIX = "rl:conflict_warning"

# «Р-23»: one notice per person per shift in this window. The foreman who
# presses twice has already been heard; the one who receives it twice learns
# to mute the kind.
NOTICE_WINDOW_SECONDS = 600
NOTICE_PREFIX = "rl:conflict_notice"
# A draft is not a claim yet: only what another foreman handed in is compared.
CLAIMED_STATUSES = ("closed", "exported")

REASON_WORDS = {
    "sick": "лікарняний",
    "vacation": "відпустка",
    "personal": "відгул",
    "truancy": "прогул",
}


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
            details = _person_block(data["name"], marks)
            if details is not None:
                conflict_messages.append(details)
                involved_foreman_ids.update(counted_marks.keys())

    return conflict_messages, involved_foreman_ids


def _person_block(name: str, marks: list[dict]) -> str | None:
    """One person's versions of the day, each with the foremen who wrote it.

    None when every mark reads the same. Shared by the evening job and the
    tablet's «Повідомити про розбіжність» («Р-23»), so a foreman reads one
    shape whichever of the two told him.
    """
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

    if len(variants) <= 1:
        return None
    # Names are escaped, the <b> around them is not: this goes out with
    # parse_mode="HTML", where a «<» somebody typed into a name costs an
    # unretryable 400 and the foremen never hear that they disagree. Hours and
    # minutes are CHECK-bounded integers and the absence reason is only ever a
    # dict key here, so neither needs it.
    details = f"👷 <b>{escape_html(name)}</b>:\n"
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
    return details


def _normal(is_present: bool, hours: int, minutes: int, reason: str | None) -> tuple:
    """The comparison `_conflict_details` makes: an absence's hours never count."""
    if is_present:
        return (True, hours, minutes, None)
    return (False, 0, 0, reason)


def _plain_mark(is_present: bool, hours: int, minutes: int, reason: str | None) -> str:
    """A mark in words for the journal, where the Telegram emoji do not belong."""
    if is_present:
        return f"присутній {hours} год {minutes} хв"
    return f"відсутній, {REASON_WORDS.get(reason or '', 'причину не вказано')}"


def _seconds_to_six(now: datetime) -> int:
    six = now.replace(hour=18, minute=0, second=0, microsecond=0)
    return max(60, int((six - now).total_seconds()))


def _signature(conflict_messages: list[str], involved_foreman_ids: set[int]) -> str:
    """One evening's set of disagreements, as a key.

    The lines carry the people and the values; the foreman ids tell apart two
    sets that happen to read alike. A third foreman, a changed mark or a lock
    that settles one person makes a different set, which is sent again.
    """
    body = (
        "\n".join(sorted(conflict_messages))
        + "|"
        + ",".join(str(i) for i in sorted(involved_foreman_ids))
    )
    return hashlib.sha1(body.encode("utf-8"), usedforsecurity=False).hexdigest()


async def _warning_due(now: datetime, signature: str) -> bool:
    """Whether this tick sends the set: first sight, or the one reminder.

    The job ticks every ten minutes of the 17:00 hour and used to send the same
    set every time -- up to six identical messages, the thing a foreman mutes.
    The owner's answer of 25.09.2026: twice at most. A Redis failure sends: a
    duplicate is a nuisance, a lost last warning is a payroll dispute.
    """
    ttl = _seconds_to_six(now)
    seen_key = f"{WARNING_SEEN_PREFIX}:{now.date().isoformat()}:{signature}"
    reminder_key = f"{seen_key}:reminder"
    late = now.minute >= REMINDER_FROM_MINUTE
    try:
        if await redis_client.set(seen_key, "1", nx=True, ex=ttl):
            if late:
                # First seen at the reminder's hour: this send is also the last.
                await redis_client.set(reminder_key, "1", nx=True, ex=ttl)
            return True
        if late:
            return bool(await redis_client.set(reminder_key, "1", nx=True, ex=ttl))
        return False
    except Exception as e:
        logger.warning(
            f"[ПЛАНУВАЛЬНИК] Redis недоступний, розбіжності надсилаються без обліку: {e}"
        )
        return True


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
            if conflict_messages and await _warning_due(
                now, _signature(conflict_messages, involved_foreman_ids)
            ):
                await _warn_involved_foremen(db, conflict_messages, involved_foreman_ids)

        except Exception as e:
            # Re-raised (invariant 22). This job is the last warning foremen get
            # before 18:00 conflicts are auto-resolved against them; if it dies,
            # somebody must hear about it, not find out at payroll.
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка детектора конфліктів: {e}", exc_info=True)
            raise


async def send_conflict_notice(
    db: AsyncSession,
    shift_id: int,
    worker_id: int,
    draft: dict,
    sender: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> str:
    """«Повідомити про розбіжність» from the tablet («Р-23»).

    The second foreman sees on the row what the first one handed in and, when
    his own draft says otherwise, tells the other foremen now -- not at the
    evening job's next tick. `draft` is the sender's unsaved mark (`is_present`,
    `hours`, `minutes`, `absence_reason`): the server cannot know it, which is
    why the tablet compares and the server only checks the comparison.

    Returns the sentence the tablet shows in place of the button.
    """
    shift = await db.get(Shift, shift_id)
    if shift is None:
        raise NotFoundError("Зміну не знайдено")
    if shift.foreman_id != sender.id:
        raise ForbiddenError("Повідомити про розбіжність можна лише зі своєї зміни")
    person = await db.get(Worker, worker_id)
    # «Ж-15b»: a hidden person answers as an id nobody wears, and the answer to
    # the sender names a hidden foreman «приховано».
    mask = await stealth_mask(db, sender)
    if person is None or person.archived_at is not None or mask.hides(worker_id):
        raise NotFoundError("Працівника не знайдено")

    other_foreman = aliased(Worker)
    rows = (
        await db.execute(
            select(Attendance, other_foreman)
            .join(Shift, Attendance.shift_id == Shift.id)
            .join(other_foreman, Shift.foreman_id == other_foreman.id)
            .where(
                Shift.date == shift.date,
                Shift.id != shift.id,
                Shift.status.in_(CLAIMED_STATUSES),
                Attendance.worker_id == worker_id,
                # A foreman's submit-generated row about himself is not a
                # judgement (the pool rule of `_conflict_details`).
                Attendance.is_auto_self.is_(False),
            )
        )
    ).all()
    if not rows:
        raise ConflictError(
            "Інші бригадири ще не здали відмітку про цю людину - порівнювати нема з чим"
        )
    if any(att.locked_at is not None for att, _ in rows):
        raise ConflictError(
            "Явку цієї людини за день уже закріпив директор - повідомляти нема про що"
        )

    mine = _normal(
        draft["is_present"], draft["hours"], draft["minutes"], draft.get("absence_reason")
    )
    differing = [
        (att, foreman)
        for att, foreman in rows
        if _normal(att.is_present, att.hours, att.minutes, att.absence_reason) != mine
    ]
    if not differing:
        raise ConflictError(
            "Ваша відмітка збігається з тим, що здали інші бригадири - розбіжності немає"
        )

    key = f"{NOTICE_PREFIX}:{shift.id}:{worker_id}"
    try:
        first = await redis_client.set(key, "1", nx=True, ex=NOTICE_WINDOW_SECONDS)
        remaining = None if first else await redis_client.ttl(key)
    except Exception as e:
        logger.warning(f"[ЯВКА] Redis недоступний, повідомлення без обліку повторів: {e}")
        remaining = None
    if remaining is not None:
        elapsed = NOTICE_WINDOW_SECONDS - max(0, int(remaining))
        when = "менше хвилини тому" if elapsed < 60 else f"{elapsed // 60} хв тому"
        raise TooSoonError(f"Про цю розбіжність уже повідомлено {when}")

    day = shift.date.strftime("%d.%m.%Y")
    marks = [
        {
            "is_present": draft["is_present"],
            "hours": draft["hours"] if draft["is_present"] else 0,
            "minutes": draft["minutes"] if draft["is_present"] else 0,
            "absence_reason": None if draft["is_present"] else draft.get("absence_reason"),
            "foreman_name": sender.full_name,
        }
    ] + [
        {
            "is_present": att.is_present,
            "hours": att.hours,
            "minutes": att.minutes,
            "absence_reason": att.absence_reason,
            "foreman_name": foreman.full_name,
        }
        for att, foreman in rows
    ]
    block = _person_block(person.full_name, marks) or ""

    theirs = "; ".join(
        f"{foreman.full_name}: "
        f"{_plain_mark(att.is_present, att.hours, att.minutes, att.absence_reason)}"
        for att, foreman in differing
    )
    # Everything the send needs is read now: the commit below expires the rows.
    recipients = {foreman.id: foreman for _, foreman in differing if foreman.archived_at is None}
    kept = await filter_workers(db, "conflict_warning", recipients.values())
    told = [(mask.author(w.full_name, w.id) or "", w.tg_chat_id) for w in kept if w.tg_chat_id]
    told_ids = {w.id for w in kept if w.tg_chat_id}
    silent = [
        mask.author(w.full_name, w.id) or "" for w in recipients.values() if w.id not in told_ids
    ]
    text = (
        f"🚨 <b>{escape_html(sender.full_name)} повідомляє про розбіжність за {day}</b>\n\n"
        f"{block}\nУзгодьте відмітку між собою до вечірнього зведення."
    )
    journal = (
        f"Повідомив про розбіжність щодо {person.full_name} за {shift.date:%d.%m}: "
        f"{_plain_mark(*mine)} проти {theirs}"
    )

    db.add(
        AdminActionLog(
            admin_name=sender.full_name,
            action_type="Явка",
            description=journal,
            # Whose day it is; the foremen beside it are told by the words.
            subject_worker_id=worker_id,
        )
    )
    await db.commit()

    if told:
        chat_ids = {chat for _, chat in told}
        if background_tasks is not None:
            background_tasks.add_task(notify_chats, chat_ids, text)
        else:
            await notify_chats(chat_ids, text)

    sentence = (
        "Повідомлено: " + ", ".join(name for name, _ in told) + "."
        if told
        else "Нікому не надіслано."
    )
    if silent:
        sentence += (
            " "
            + ", ".join(silent)
            + " не отримає повідомлення: Telegram не прив'язано або ці сповіщення вимкнено."
        )
    return sentence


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
