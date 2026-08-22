import asyncio
import io
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

import pandas as pd
import xlsxwriter.utility
from fastapi import HTTPException
from sqlalchemy import case, delete, desc, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from core.errors import ShiftStateError
from core.output import consolidate_output, defect_rate
from core.role_registry import management_roles, supervisor_roles
from core.schemas import ROLE_TRANSLATIONS
from core.timesheet import (
    consolidate_attendance,
    locked_record,
    manual_records,
    records_disagree,
)
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    AttendanceAudit,
    AttendanceHistory,
    AttendanceReset,
    BatteryConfig,
    BatteryLabelLine,
    BatterySpec,
    DayExport,
    PrintLog,
    Shift,
    Specialization,
    Worker,
    WorkLog,
)
from services.spec_order import UNKNOWN_ORDER, name_sort_key, spec_priority_map
from services.telegram_service import notify_chats

KYIV_TZ = ZoneInfo("Europe/Kyiv")

# Sort floor for shifts not yet submitted: an aware value, so a naive
# datetime.min is never mixed with a timestamptz from the database (otherwise
# sorted() crashes with a TypeError the moment one shift has no submitted_at).
_EPOCH = datetime.min.replace(tzinfo=ZoneInfo("UTC"))

# The hardcoded label-keyed ROLE_PRIORITY dict that lived here is retired:
# roster/report order now comes from the dictionary the director drag-orders
# («Довідник посад») via services/spec_order.spec_priority_map.


async def _assert_day_not_exported(db: AsyncSession, work_date: date) -> None:
    """Refuse a timesheet write against a day that has already been exported.

    The 17:40 export uploads the merged report and marks its shifts
    `exported`; from that moment the numbers are a document someone was paid
    from. Every other writer honours this (assert_can_edit_shift, the offline
    replay, close_shift_and_notify) — the three director attendance paths did
    not look at Shift.status at all, and they are gated on VIEW_ALL_LOGS,
    which every foreman holds. Correcting a `closed` day is still fine: that
    is what the override is for, and the export has not run yet.
    """
    res = await db.execute(
        select(Shift.id).where(Shift.date == work_date, Shift.status == "exported").limit(1)
    )
    if res.scalar_one_or_none() is not None:
        raise ShiftStateError(
            f"Табель за {work_date.strftime('%d.%m.%Y')} вже експортовано — зміни неможливі"
        )


def _to_kyiv_time(dt: datetime) -> datetime:
    if not dt:
        return None
    return (
        dt.astimezone(KYIV_TZ)
        if dt.tzinfo
        else dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)
    )


async def get_live_shifts_status(db: AsyncSession):
    target_date = datetime.now(KYIV_TZ).date()

    # shift_supervisor appears both as a system_role and as a specialization --
    # check both fields, or the shift supervisor disappears from the summary.
    # is_hidden.isnot(True) rather than == False: in SQL `NULL = false` yields NULL,
    # so rows with is_hidden unset (the column is in no migration, and old rows leave
    # it empty) silently dropped out of the foreman list.
    res_admins = await db.execute(
        select(Worker).where(
            or_(
                Worker.system_role.in_(
                    ["sub_admin", "super_admin", "director", "shift_supervisor"]
                ),
                Worker.specialization.in_(["shift_supervisor", "director"]),
            ),
            # Stealth level 2 is the single carve-out from is_hidden: hidden
            # everywhere else, but still on THIS board. `.is_(True)` on the new
            # flag is deliberate — only an explicit True un-hides.
            or_(
                Worker.is_hidden.isnot(True),
                Worker.show_in_status_when_hidden.is_(True),
            ),
            # Stealth level 1: hidden from this board only, still present in
            # rosters and reports. Same NULL-safe idiom as is_hidden.
            Worker.is_hidden_from_status.isnot(True),
            # A foreman who no longer works here has no shift to be in the
            # middle of. Unlike the stealth flags, there is no carve-out: the
            # archive is a fact about employment, not a visibility setting.
            Worker.archived_at.is_(None),
        )
    )
    admins = res_admins.scalars().all()

    res_shifts = await db.execute(select(Shift).where(Shift.date == target_date))
    shifts = res_shifts.scalars().all()
    shift_map = {s.foreman_id: s for s in shifts}

    result = []
    for admin in admins:
        s = shift_map.get(admin.id)
        status = s.status if s else "not_started"
        time_str = "-"
        activity_str = "-"

        if s and s.submitted_at:
            local_time = _to_kyiv_time(s.submitted_at)
            time_str = local_time.strftime("%H:%M")
        # The autosave stamp: lets the panel say «Бригадир в процесі» with the
        # time of the last tablet edit, instead of just «Відкрито».
        if s and s.last_activity_at:
            activity_str = _to_kyiv_time(s.last_activity_at).strftime("%H:%M")

        result.append(
            {
                "foreman_id": admin.id,
                "foreman_name": admin.full_name,
                "shift_id": s.id if s else None,
                "status": status,
                "submitted_at": time_str,
                "last_activity": activity_str,
            }
        )

    result.sort(key=lambda x: x["foreman_name"])
    return result


async def get_live_attendance_board(
    db: AsyncSession, target_date: date, include_drafts: bool = False
):
    """The management board for one day. Submitted statements only, by default.

    Drafts used to be included unconditionally, so the board showed a foreman's
    marks as he typed them, badged «Попередньо». The owner reversed that: a
    draft belongs to the foreman until he presses «Зберегти зміну», and until
    then management has no business reading it — the numbers moved under the
    director's eyes and the submit button decided nothing. Do not restore the
    old default; `include_drafts` is how someone asks for the draft on purpose,
    and the UI exposes it as «Показати чернетки».

    The same split already governs the day merge (admin_service._day_shifts)
    and the salary report — both read `closed`/`exported` only.

    Note what falls out with the drafts: a director override on a draft row
    used to lose a race against the foreman's very next autosave PUT. By
    default that row is no longer visible to override in the first place.
    """
    statuses = ["draft", "closed", "exported"] if include_drafts else ["closed", "exported"]
    res_shifts = await db.execute(
        select(Shift).where(Shift.date == target_date, Shift.status.in_(statuses))
    )
    day_shifts = res_shifts.scalars().all()
    if not day_shifts:
        return True, []

    shift_ids = [s.id for s in day_shifts]
    shift_map = {s.id: s for s in day_shifts}

    res_foremen = await db.execute(select(Worker.id, Worker.full_name))
    foremen_dict = {f.id: f.full_name for f in res_foremen.all()}

    res_att = await db.execute(
        select(Attendance, Worker)
        # Deliberately an INNER join, unlike the exports: worker_id goes
        # SET NULL on deletion (D-3), and the live board keys its cards by a
        # numeric worker_id the frontend contract requires. A just-deleted
        # worker has nothing actionable on a LIVE board; their hours still
        # reach payroll through the export's outer join.
        .join(Worker, Attendance.worker_id == Worker.id)
        .where(Attendance.shift_id.in_(shift_ids))
    )
    attendances = res_att.all()

    worker_data = {}
    now = datetime.now(KYIV_TZ)
    is_today = target_date == now.date()
    shift_start = now.replace(hour=8, minute=45, second=0, microsecond=0)

    # Board order follows the director's drag-order of «Довідник посад».
    spec_priority = await spec_priority_map(db)

    for att, worker in attendances:
        shift = shift_map.get(att.shift_id)
        if not shift:
            continue

        if worker.id not in worker_data:
            spec_ua = (
                ROLE_TRANSLATIONS.get(worker.specialization, worker.specialization)
                if worker.specialization
                else "Різноробочий"
            )
            worker_data[worker.id] = {
                # The id is what the dashboard keys its maps by — matching on
                # full_name collapsed two same-named workers into one card.
                "worker_id": worker.id,
                "worker_name": worker.full_name,
                "specialization": spec_ua,
                "marks": [],
                "has_conflict": False,
                "_priority": spec_priority.get(spec_ua, UNKNOWN_ORDER),
            }

        foreman_name = foremen_dict.get(shift.foreman_id, "Невідомий адміністратор")
        # Ordering stamp for the marks: a closed statement carries submitted_at;
        # a draft falls back to its last autosave. Closed statements therefore
        # always outrank drafts only via the merge's pool rule, not this sort --
        # this is purely "which mark is freshest" for the board.
        stamp = shift.submitted_at or shift.last_activity_at
        submitted_timestamp = stamp.timestamp() if stamp else 0

        live_hours = att.hours
        live_minutes = getattr(att, "minutes", 0)

        if is_today and att.is_present:
            if now < shift_start:
                live_hours, live_minutes = 0, 0
            else:
                elapsed_seconds = (now - shift_start).total_seconds()
                elapsed_h = int(elapsed_seconds // 3600)
                if att.hours > elapsed_h or (att.hours == elapsed_h and live_minutes > 0):
                    live_hours = elapsed_h
                    live_minutes = 0

        worker_data[worker.id]["marks"].append(
            {
                "att_id": att.id,
                "foreman": foreman_name,
                "is_present": att.is_present,
                "hours": att.hours,
                "minutes": getattr(att, "minutes", 0),
                "live_hours": live_hours,
                "live_minutes": live_minutes,
                "absence_reason": getattr(att, "absence_reason", None),
                "comment": getattr(att, "comment", None),
                "submitted_at": submitted_timestamp,
                # When this person was decided about, as opposed to when the
                # statement holding them was handed in. The HR calendar reports
                # it as «Відмітив: Бражник С. · 09:14»; NULL for the rows that
                # predate the column, and the card then simply says who.
                "marked_at": _to_kyiv_time(att.marked_at).isoformat() if att.marked_at else None,
                # A foreman's own auto row (written by his submit) -- shown with
                # an «Авто» badge, and outranked by manual marks in the merge.
                "is_auto": att.is_auto_self,
                # From a shift still in draft: the foreman has not submitted,
                # so the mark is a work in progress, badged «Попередньо».
                "is_preliminary": shift.status == "draft",
                # Set by «Перезаписати явку в усіх бригадирів». The dossier
                # badges it «Закріплено» so the director can see the button
                # took, which is the whole complaint it was written to answer.
                "locked_at": _to_kyiv_time(att.locked_at) if att.locked_at else None,
                "locked_by_id": att.locked_by_id,
            }
        )

    for w_info in worker_data.values():
        w_info["marks"].sort(key=lambda x: x["submitted_at"], reverse=True)
        # core.timesheet.records_disagree, not a fourth hand-rolled copy of the
        # same set-of-tuples comparison. This one had already drifted: it did
        # not know about the director's lock, so a day he had settled kept
        # showing «Бригадири не згодні» on his own board.
        w_info["has_conflict"] = records_disagree(w_info["marks"])
        # The badge and the read-only marks on the foreman's tablet both hang
        # off this one flag, so it is computed where the marks are.
        w_info["is_locked"] = locked_record(manual_records(w_info["marks"])) is not None

    # name_sort_key, not the bare name: Python compares strings by code point,
    # so «Іваненко» sorted below «Яременко» on the board the whole plant reads.
    sorted_data = sorted(
        worker_data.values(), key=lambda x: (x["_priority"], name_sort_key(x["worker_name"]))
    )
    for item in sorted_data:
        del item["_priority"]

    return False, sorted_data


# ==========================================
# PRINT ANALYTICS
# ==========================================


async def get_print_analytics(db: AsyncSession) -> dict:
    """
    Summary for the director's dashboard:
      - global_trends -- how many labels were printed today / over 3 / over 7 days;
      - worker_totals -- how many were printed for each worker (broken down by role);
      - print_matrix  -- who actually pressed the button and who they printed for.
    """
    now = datetime.now(KYIV_TZ)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    d3_start = today_start - timedelta(days=2)  # today plus the two preceding days
    d7_start = today_start - timedelta(days=6)

    res_trends = await db.execute(
        select(
            func.coalesce(
                func.sum(case((PrintLog.timestamp >= today_start, PrintLog.amount), else_=0)), 0
            ),
            func.coalesce(
                func.sum(case((PrintLog.timestamp >= d3_start, PrintLog.amount), else_=0)), 0
            ),
            func.coalesce(func.sum(PrintLog.amount), 0),
        ).where(PrintLog.timestamp >= d7_start)
    )
    today_sum, d3_sum, d7_sum = res_trends.one()

    # Two separate roles for the workers table: who was printed for, and who printed.
    Target = aliased(Worker)  # noqa: N806 — a mapper alias is a class, PascalCase is the convention
    Author = aliased(Worker)  # noqa: N806

    res_logs = await db.execute(
        select(
            PrintLog.role,
            PrintLog.amount,
            PrintLog.trainee_code,
            Target.full_name,
            Author.full_name,
        )
        # outerjoin, not join (invariant 3). Labels for a trainee are printed for
        # nobody -- worker_id stays NULL -- and an inner join dropped that row
        # entirely, hiding from the director the one kind of print they cannot
        # check any other way. A deleted worker's prints used to vanish here too.
        .outerjoin(Target, PrintLog.worker_id == Target.id)
        .outerjoin(Author, PrintLog.printed_by_id == Author.id)
        .where(PrintLog.timestamp >= today_start)
    )

    worker_totals: dict = {}
    matrix: dict = {}

    for role, amount, code, target_name, author_name in res_logs.all():
        amount = amount or 0
        role = role or "—"
        # A trainee has no worker card, so there is no name to fall back to: the
        # number IS the identity, and the row reads «Стажер 021».
        target_name = target_name or (f"Стажер {code}" if code else "Невідомий")
        # A print from the tablet has no author -- show it as a self-service print.
        author_name = author_name or target_name

        entry = worker_totals.setdefault(target_name, {"total": 0, "roles": {}})
        entry["total"] += amount
        entry["roles"][role] = entry["roles"].get(role, 0) + amount

        author_entry = matrix.setdefault(author_name, {"targets": {}, "total": 0})
        author_entry["targets"][target_name] = author_entry["targets"].get(target_name, 0) + amount
        author_entry["total"] += amount

    print_matrix = [
        {
            "author": author,
            "printed_for": sorted(
                [{"target": t, "amount": a} for t, a in data["targets"].items()],
                key=lambda x: x["amount"],
                reverse=True,
            ),
            "total_by_author": data["total"],
        }
        for author, data in matrix.items()
    ]
    print_matrix.sort(key=lambda x: x["total_by_author"], reverse=True)

    return {
        "global_trends": {
            "today": int(today_sum or 0),
            "last_3_days": int(d3_sum or 0),
            "last_7_days": int(d7_sum or 0),
        },
        "worker_totals": worker_totals,
        "print_matrix": print_matrix,
    }


async def get_phases_analytics(db: AsyncSession) -> list[dict]:
    """How many units of output were made today, broken down by phase ("Паяння"/"Зварювання"/"Збірка")."""
    target_date = datetime.now(KYIV_TZ).date()

    # SUM in SQL is what this used to be, and it counted the same worker's day
    # once per foreman who recorded it -- the identical `+=` the evening export
    # carried, so the chart and the report inflated together and agreed. The
    # rows are merged per (worker, item, task) in core/output.py first and only
    # then added up by phase, so this chart and the export now say the same
    # thing because they are the same arithmetic.
    res = await db.execute(
        select(
            WorkLog.task_type,
            WorkLog.worker_id,
            WorkLog.battery_name,
            WorkLog.shift_id,
            WorkLog.amount,
            WorkLog.is_defect,
        )
        .join(Shift, WorkLog.shift_id == Shift.id)
        .where(Shift.date == target_date)
    )

    rows = [
        {
            "key": (worker_id, battery_name, task_type),
            "shift_id": shift_id,
            "amount": amount,
            "is_defect": is_defect,
            "task_type": task_type,
        }
        for task_type, worker_id, battery_name, shift_id, amount, is_defect in res.all()
    ]

    totals: dict[str, int] = {}
    for merged in consolidate_output(rows).values():
        task_type = merged["task_type"]
        name = task_type.value if hasattr(task_type, "value") else str(task_type or "—")
        totals[name] = totals.get(name, 0) + merged["net"]

    data = [{"name": name, "Кількість": total} for name, total in totals.items()]
    data.sort(key=lambda x: x["Кількість"], reverse=True)
    return data


async def get_worker_output(db: AsyncSession, target_date: date) -> list[dict]:
    """Who made how much today — the question the control panel could not answer.

    The panel had the phase chart and nothing else: three bars totalling the
    shop, with no way to see that one person built ninety of them and another
    none. This is that list, and it is deliberately built from the same
    core/output.py merge the evening export uses, so a figure the director reads
    here is the figure that will be in the file — the previous arrangement, where
    each screen summed the rows its own way, is exactly how a doubled total
    stayed invisible for as long as it did.

    Only workers with output are returned (owner: «коли він є»). outerjoin
    (invariant 3) so a worker deleted mid-day still accounts for what they made.
    """
    res = await db.execute(
        select(
            WorkLog.worker_id,
            WorkLog.battery_name,
            WorkLog.task_type,
            WorkLog.shift_id,
            WorkLog.amount,
            WorkLog.is_defect,
            Worker.full_name,
            Worker.specialization,
            Worker.system_role,
        )
        .select_from(WorkLog)
        .outerjoin(Worker, Worker.id == WorkLog.worker_id)
        .join(Shift, WorkLog.shift_id == Shift.id)
        .where(Shift.date == target_date)
    )

    rows = []
    for wid, battery, task, shift_id, amount, is_defect, name, spec, role in res.all():
        # Deleted workers pool into one row, the same convention the export uses:
        # SET NULL erased which of them it was.
        worker_key = wid if wid is not None else "deleted"
        rows.append(
            {
                "key": (worker_key, battery, task),
                "shift_id": shift_id,
                "amount": amount,
                "is_defect": is_defect,
                "worker_key": worker_key,
                "worker_name": name or "Видалений працівник",
                "specialization": ROLE_TRANSLATIONS.get(spec or role, spec or role or "—"),
            }
        )

    # Merged per job first, then added up per person: a worker's soldering and
    # welding are two jobs, and each is minimised against the foremen separately
    # before either counts towards their day.
    by_worker: dict = {}
    for merged in consolidate_output(rows).values():
        wk = merged["worker_key"]
        if wk not in by_worker:
            by_worker[wk] = {
                "worker_id": None if wk == "deleted" else wk,
                "full_name": merged["worker_name"],
                "specialization": merged["specialization"],
                "good": 0,
                "defect": 0,
            }
        by_worker[wk]["good"] += merged["net"]
        by_worker[wk]["defect"] += merged["defect"]

    data = [
        {**row, "defect_rate": defect_rate(row["good"], row["defect"])}
        for row in by_worker.values()
        if row["good"] or row["defect"]
    ]
    data.sort(key=lambda x: (-x["good"], x["full_name"]))
    return data


async def worker_output_totals(db: AsyncSession, target_date: date) -> dict[int, dict[str, int]]:
    """`{worker_id: {"good", "defect"}}` for one day — recorded work, not labels.

    Built on get_worker_output rather than beside it, so the figure the roster
    shows and the figure the export writes cannot drift apart. That is not
    caution for its own sake: the whole reason this function exists is that the
    plant reads two different counts of one person's day as if they were one
    number, and a third way of summing them would make it worse.

    Deleted workers pool into a "deleted" key upstream and are dropped here —
    a roster row belongs to somebody who still has an id.
    """
    return {
        row["worker_id"]: {"good": row["good"], "defect": row["defect"]}
        for row in await get_worker_output(db, target_date)
        if row["worker_id"] is not None
    }


# ==========================================
# TIMESHEET OVERRIDE BY THE DIRECTOR (audited)
# ==========================================

# What the dossier history calls each absence reason. The export builds its
# own copy inside admin_service._attendance_sheet_rows; Phase 6 (comments)
# touches both export sites and is the moment to consolidate.
_REASON_LABELS = {
    "sick": "Лікарняний",
    "vacation": "Відпустка",
    "personal": "Відгул",
    "truancy": "Прогул",
}


def _describe_mark(is_present: bool, hours: int, minutes: int, reason: str | None) -> str:
    """The mark as the history entry says it: «присутній 9 год» / «відсутній (Прогул)»."""
    if is_present:
        desc = f"присутній {hours} год"
        if minutes:
            desc += f" {minutes} хв"
        return desc
    return f"відсутній ({_REASON_LABELS.get(reason or 'truancy', 'Прогул')})"


async def override_day_attendance(
    db: AsyncSession, worker_id: int, work_date: date, data, director: Worker
) -> int:
    """
    «Перезаписати явку в усіх бригадирів»: the director's mark lands in EVERY
    shift of the date, existing row or not.

    The single-row override left the other foremen's marks standing, and the
    payroll merge read the day as a disagreement the director had already
    settled. pg_insert per shift writes rows that exist and rows that don't
    alike (invariant: never select-then-insert), so a foreman who had not
    marked the person still ends up with the director's mark. Clears the
    reset tombstone — an explicit override says the day has a value again.
    Returns how many shifts now carry the mark.

    The mark is also LOCKED. Writing it was never the part that failed: the
    foreman panel autosaves through /sync-shift, that payload carries his own
    mark for the same worker, and the write went straight back over this one —
    then the merge handed the day to whoever submitted last. `locked_at` makes
    both foreman writers skip the row and tells core/timesheet.py the dispute is
    settled, so «перезаписати» finally means what it says.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    await _assert_day_not_exported(db, work_date)

    shifts_res = await db.execute(select(Shift.id).where(Shift.date == work_date))
    shift_ids = list(shifts_res.scalars().all())
    if not shift_ids:
        raise HTTPException(status_code=409, detail="Немає змін за цю дату")

    new_hours = data.hours if data.is_present else 0
    new_minutes = data.minutes if data.is_present else 0
    new_reason = None if data.is_present else (data.absence_reason or "truancy")
    # Absent = leave every foreman's note alone; "" = clear them all; text =
    # the director's note replaces them (same boundary convention as the
    # foreman PUT).
    comment = getattr(data, "comment", None)

    row_template = {
        "worker_id": worker_id,
        "is_present": data.is_present,
        "hours": new_hours,
        "minutes": new_minutes,
        "absence_reason": new_reason,
        "edited_by_id": director.id,
        # A director's override is the most deliberate mark there is.
        "is_auto_self": False,
        # The same instant as the lock below, and for the same reason: one
        # override is one decision, however many shifts it lands in.
        "marked_at": now_kyiv(),
        # The lock, stamped here and nowhere else. now_kyiv() rather than
        # func.now() so every row of one override carries the identical
        # instant — locked_record() breaks ties on it, and a per-row clock
        # would make that tie-break depend on statement ordering.
        "locked_at": now_kyiv(),
        "locked_by_id": director.id,
    }
    if comment is not None:
        row_template["comment"] = comment.strip() or None

    stmt = pg_insert(Attendance).values([{"shift_id": sid, **row_template} for sid in shift_ids])
    set_ = {
        "is_present": stmt.excluded.is_present,
        "hours": stmt.excluded.hours,
        "minutes": stmt.excluded.minutes,
        "absence_reason": stmt.excluded.absence_reason,
        "edited_by_id": stmt.excluded.edited_by_id,
        "is_auto_self": stmt.excluded.is_auto_self,
        "locked_at": stmt.excluded.locked_at,
        "locked_by_id": stmt.excluded.locked_by_id,
        # DO UPDATE skips the column default; without this an overridden row
        # would still report the time the foreman first marked the person.
        "marked_at": stmt.excluded.marked_at,
    }
    if comment is not None:
        set_["comment"] = stmt.excluded.comment
    await db.execute(
        stmt.on_conflict_do_update(constraint="uq_attendances_shift_worker", set_=set_)
    )

    # The override states the day's value; a lingering tombstone would tell
    # the panels to keep suppressing rows the director just wrote.
    await db.execute(
        delete(AttendanceReset).where(
            AttendanceReset.worker_id == worker_id,
            AttendanceReset.work_date == work_date,
        )
    )

    desc = _describe_mark(data.is_present, new_hours, new_minutes, new_reason)
    db.add(
        AttendanceHistory(
            worker_id=worker_id,
            work_date=work_date,
            actor_name=director.full_name,
            action="override_all",
            details=f"перезаписав явку всіх бригадирів: {desc}",
        )
    )
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Явка",
            description=(
                f"Перезаписав явку всім бригадирам: {worker.full_name} за "
                f"{work_date.strftime('%d.%m.%Y')} — {desc} (змін: {len(shift_ids)})"
            ),
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return len(shift_ids)


async def get_worker_attendance_history(
    db: AsyncSession, worker_id: int, limit: int = 20
) -> list[dict]:
    """The dossier's «Історія змін явки», newest first."""
    res = await db.execute(
        select(AttendanceHistory)
        .where(AttendanceHistory.worker_id == worker_id)
        .order_by(desc(AttendanceHistory.created_at), desc(AttendanceHistory.id))
        .limit(limit)
    )
    return [
        {
            "id": h.id,
            "work_date": h.work_date.isoformat(),
            "actor_name": h.actor_name,
            "action": h.action,
            "details": h.details,
            "created_at": _to_kyiv_time(h.created_at).isoformat() if h.created_at else None,
        }
        for h in res.scalars().all()
    ]


async def override_attendance(db: AsyncSession, att_id: int, data, director: Worker) -> None:
    res = await db.execute(select(Attendance).where(Attendance.id == att_id))
    att = res.scalar_one_or_none()
    if not att:
        raise HTTPException(status_code=404, detail="Відмітку не знайдено")

    shift_res = await db.execute(select(Shift).where(Shift.id == att.shift_id))
    shift = shift_res.scalar_one_or_none()
    if shift is not None:
        await _assert_day_not_exported(db, shift.date)

    new_hours = data.hours if data.is_present else 0
    new_minutes = data.minutes if data.is_present else 0
    new_reason = None if data.is_present else (data.absence_reason or "truancy")

    # Record what is changing first -- otherwise the old values are lost.
    db.add(
        AttendanceAudit(
            attendance_id=att.id,
            director_id=director.id,
            old_is_present=att.is_present,
            new_is_present=data.is_present,
            old_hours=att.hours,
            new_hours=new_hours,
            old_reason=att.absence_reason,
            new_reason=new_reason,
        )
    )

    att.is_present = data.is_present
    att.hours = new_hours
    att.minutes = new_minutes
    att.absence_reason = new_reason
    att.edited_by_id = director.id
    # A director's override is the most deliberate mark there is.
    att.is_auto_self = False
    # Whoever decided last is who the calendar reports, and when.
    att.marked_at = now_kyiv()

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Редагування",
            description=f"Перезаписав табель (відмітка #{att.id}): присутній={data.is_present}, {new_hours} год {new_minutes} хв",
        )
    )

    # The dossier's «Історія змін явки» is keyed by worker, and reads
    # AttendanceHistory alone. The day-wide override and the reset both write
    # here; this one did not, so a single-row correction was invisible on the
    # very screen the director opens to ask who changed this person's day.
    # AttendanceAudit keeps the before/after, but nothing renders it.
    if shift is not None and att.worker_id is not None:
        db.add(
            AttendanceHistory(
                worker_id=att.worker_id,
                work_date=shift.date,
                actor_name=director.full_name,
                action="override",
                details=(
                    "перезаписав відмітку бригадира: "
                    + (
                        f"присутній, {new_hours} год {new_minutes} хв"
                        if data.is_present
                        else f"відсутній ({new_reason})"
                    )
                ),
            )
        )

    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise


# ==========================================
# ATTENDANCE RESET (tombstoned — see database/models.py AttendanceReset)
# ==========================================


async def reset_worker_attendance(
    db: AsyncSession, worker_id: int, work_date: date, director: Worker
) -> int:
    """
    «Скинути явку» for one person: every mark for the date, across every
    foreman's shift, is deleted and a tombstone left in attendance_resets.

    Without the tombstone the reset undoes itself: the next foreman panel to
    open re-inserts the present-9h default row (get_or_create_shift), and the
    shift submit re-inserts the auto-self row. Returns how many marks died.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    await _assert_day_not_exported(db, work_date)

    result = await db.execute(
        delete(Attendance)
        .where(
            Attendance.worker_id == worker_id,
            Attendance.shift_id.in_(select(Shift.id).where(Shift.date == work_date)),
        )
        .execution_options(synchronize_session=False)
    )
    removed = result.rowcount or 0

    stmt = pg_insert(AttendanceReset).values(
        worker_id=worker_id, work_date=work_date, reset_by_name=director.full_name
    )
    await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_attendance_resets_worker_date",
            set_={"reset_by_name": stmt.excluded.reset_by_name, "created_at": func.now()},
        )
    )

    db.add(
        AttendanceHistory(
            worker_id=worker_id,
            work_date=work_date,
            actor_name=director.full_name,
            action="reset",
            details=f"скинув явку (видалено відміток: {removed})",
        )
    )
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Явка",
            description=(
                f"Скинув явку: {worker.full_name} за {work_date.strftime('%d.%m.%Y')} "
                f"(видалено відміток: {removed})"
            ),
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return removed


async def reset_day_attendance(db: AsyncSession, work_date: date, director: Worker) -> int:
    """
    «Скинути явку всім за день»: every mark of every worker for the date dies
    and the whole line-worker roster is tombstoned, so each foreman starts
    the day's marking again from a clean sheet.
    """
    await _assert_day_not_exported(db, work_date)

    marked_res = await db.execute(
        select(Attendance.worker_id)
        .where(
            Attendance.shift_id.in_(select(Shift.id).where(Shift.date == work_date)),
            Attendance.worker_id.isnot(None),
        )
        .distinct()
    )
    marked_ids = set(marked_res.scalars().all())
    if not marked_ids:
        raise HTTPException(status_code=409, detail="За цю дату немає жодної відмітки")

    # Tombstone the marked AND everyone eligible for the auto default row:
    # without the second group, a worker whose row had not been created yet
    # would pop back up auto-present the moment a foreman reloads the panel.
    eligible_res = await db.execute(
        select(Worker.id).where(Worker.system_role.notin_(management_roles()))
    )
    tombstone_ids = sorted(marked_ids | set(eligible_res.scalars().all()))

    result = await db.execute(
        delete(Attendance)
        .where(Attendance.shift_id.in_(select(Shift.id).where(Shift.date == work_date)))
        .execution_options(synchronize_session=False)
    )
    removed = result.rowcount or 0

    stmt = pg_insert(AttendanceReset).values(
        [
            {"worker_id": wid, "work_date": work_date, "reset_by_name": director.full_name}
            for wid in tombstone_ids
        ]
    )
    await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_attendance_resets_worker_date",
            set_={"reset_by_name": stmt.excluded.reset_by_name, "created_at": func.now()},
        )
    )

    # One history entry per worker whose day was erased — the dossier reads
    # per worker, and «всім» must be findable from any of them. Only the
    # marked: tombstoning the unmarked prevents auto rows, but nothing about
    # their day was rewritten.
    db.add_all(
        AttendanceHistory(
            worker_id=wid,
            work_date=work_date,
            actor_name=director.full_name,
            action="reset_day",
            details=f"скинув явку всім за день (видалено відміток: {removed})",
        )
        for wid in sorted(marked_ids)
    )
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Явка",
            description=(
                f"Скинув явку ВСІМ за {work_date.strftime('%d.%m.%Y')} "
                f"(видалено відміток: {removed})"
            ),
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return removed


# ==========================================
# EXPORT UNLOCK AND HISTORY
# ==========================================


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
                "created_at": _to_kyiv_time(row.created_at),
            }
            for row in exports
        ],
    }


async def reopen_exported_day(
    db: AsyncSession, work_date: date, reason: str, director: Worker
) -> int:
    """Unfreeze a whole exported day so the timesheet can be corrected.

    Until this existed an exported day was final: `_assert_day_not_exported`
    refused every director write path and reopen_shift refused the foremen, so
    a mistake spotted after 17:40 could only be undone with an UPDATE typed
    into the database by hand. It is not a small act — the figures have already
    been paid from — hence MANAGE_SYSTEM, a written reason, an entry in the
    action log and a message to the other supervisors.

    Back to `closed`, not `draft`: the data was submitted and only needs
    correcting through the director's own paths, and those ask for nothing more
    than a day that is not exported. Demoting to `draft` would additionally
    demand that every foreman resubmit a shift he had already finished.
    """
    result = await db.execute(
        update(Shift)
        .where(Shift.date == work_date, Shift.status == "exported")
        .values(status="closed", reopened_at=now_kyiv())
        .execution_options(synchronize_session=False)
    )
    unlocked = result.rowcount or 0
    if not unlocked:
        raise HTTPException(status_code=409, detail="За цю дату немає вивантажених змін")

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Табель",
            description=(
                f"Розблокував вивантажений табель за {work_date.strftime('%d.%m.%Y')} "
                f"(змін: {unlocked}). Причина: {reason}"
            ),
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    res_chats = await db.execute(
        select(Worker.tg_chat_id).where(
            # Every bundle at or above SUPERVISOR_RANK, not management_roles():
            # that one includes every sub_admin, and a foreman on another
            # brigade has nothing to do with an unlocked day.
            Worker.system_role.in_(supervisor_roles()),
            Worker.id != director.id,
            Worker.tg_chat_id.isnot(None),
        )
    )
    await notify_chats(
        {row[0] for row in res_chats.all()},
        f"🔓 <b>ТАБЕЛЬ РОЗБЛОКОВАНО</b>\n\n"
        f"<b>{director.full_name}</b> відкрив для виправлення табель за "
        f"{work_date.strftime('%d.%m.%Y')} (змін: {unlocked}).\n"
        f"Причина: {reason}\n\n"
        f"<i>Після правок натисніть «Фінальне зведення дня» — буде створено новий файл "
        f"(корекцію), а попередній у теці позначено застарілим.</i>",
    )
    return unlocked


# ==========================================
# BATTERY CATALOGUE
# ==========================================


def _battery_dict(bat: BatteryConfig, lines: list[BatteryLabelLine]) -> dict:
    return {
        "id": bat.id,
        "name": bat.name,
        "norm": bat.norm,
        "weight": bat.weight,
        "is_active": bat.is_active,
        "units_per_box": bat.units_per_box,
        "label_lines": [{"label": ln.label, "value": ln.value} for ln in lines],
    }


async def _replace_label_lines(db: AsyncSession, battery_id: int, payload_lines) -> None:
    """Rewrite one battery's label lines from the list the screen sent.

    Wholesale, and flushed between the delete and the inserts: the rows carry
    uq(battery_id, position), so a reorder that reuses a position would collide
    with the row still holding it if both statements reached the database in one
    flush. Replacing also makes «I deleted the third line» expressible at all —
    a per-row PATCH would need a separate delete call the screen has no reason
    to make.
    """
    await db.execute(delete(BatteryLabelLine).where(BatteryLabelLine.battery_id == battery_id))
    await db.flush()
    for position, line in enumerate(payload_lines, start=1):
        db.add(
            BatteryLabelLine(
                battery_id=battery_id,
                position=position,
                label=line.label.strip(),
                value=line.value.strip(),
            )
        )


async def list_battery_configs(db: AsyncSession) -> list[dict]:
    res = await db.execute(select(BatteryConfig).order_by(BatteryConfig.name))
    batteries = list(res.scalars().all())

    # One query for every battery's lines rather than one per battery: the print
    # screen loads this list on open, and the catalogue is not small.
    grouped: dict[int, list[BatteryLabelLine]] = {}
    if batteries:
        lines = await db.execute(
            select(BatteryLabelLine)
            .where(BatteryLabelLine.battery_id.in_([b.id for b in batteries]))
            .order_by(BatteryLabelLine.battery_id, BatteryLabelLine.position)
        )
        for line in lines.scalars().all():
            grouped.setdefault(line.battery_id, []).append(line)

    return [_battery_dict(b, grouped.get(b.id, [])) for b in batteries]


async def create_battery_config(db: AsyncSession, data, director: Worker) -> dict:
    exists = await db.execute(select(BatteryConfig).where(BatteryConfig.name == data.name))
    if exists.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"Батарея «{data.name}» вже існує")

    bat = BatteryConfig(
        name=data.name,
        norm=data.norm,
        weight=data.weight,
        is_active=data.is_active,
        units_per_box=data.units_per_box,
    )
    db.add(bat)
    # The lines need the battery's id, which only exists after a flush.
    await db.flush()
    await _replace_label_lines(db, bat.id, data.label_lines)

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Створення",
            description=f"Додав батарею «{data.name}» (норма {data.norm} шт.)",
        )
    )
    try:
        await db.commit()
        await db.refresh(bat)
    except Exception:
        await db.rollback()
        raise
    return _battery_dict(bat, await _read_label_lines(db, bat.id))


async def _read_label_lines(db: AsyncSession, battery_id: int) -> list[BatteryLabelLine]:
    res = await db.execute(
        select(BatteryLabelLine)
        .where(BatteryLabelLine.battery_id == battery_id)
        .order_by(BatteryLabelLine.position)
    )
    return list(res.scalars().all())


async def update_battery_config(db: AsyncSession, battery_id: int, data, director: Worker) -> None:
    res = await db.execute(select(BatteryConfig).where(BatteryConfig.id == battery_id))
    bat = res.scalar_one_or_none()
    if not bat:
        raise HTTPException(status_code=404, detail="Батарею не знайдено")

    clash = await db.execute(
        select(BatteryConfig).where(BatteryConfig.name == data.name, BatteryConfig.id != battery_id)
    )
    if clash.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"Назва «{data.name}» вже зайнята")

    bat.name = data.name
    bat.norm = data.norm
    bat.weight = data.weight
    bat.is_active = data.is_active
    bat.units_per_box = data.units_per_box
    await _replace_label_lines(db, battery_id, data.label_lines)

    box_note = (
        f", у коробці {data.units_per_box} шт."
        if data.units_per_box
        else ", кількість у коробці не вказана"
    )
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Редагування",
            description=f"Змінив батарею «{bat.name}» (норма {data.norm} шт., "
            f"активна={data.is_active}{box_note}, рядків на наклейці: {len(data.label_lines)})",
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise


async def delete_battery_config(db: AsyncSession, battery_id: int, director: Worker) -> dict:
    """Remove a battery card outright — «а удалить ее не могу? А?» (owner).

    The card already had an on/off switch («Активна/Архів»), which is the right
    answer for a model the plant has simply stopped building. What it is not is
    a delete, and a catalogue that only ever grows is a dropdown a foreman has
    to read past every shift.

    **Past output is not touched, and cannot be.** `work_logs.battery_name` is
    a string with no foreign key behind it (models.py), so shifts already
    recorded keep the name they were recorded under, and payroll for them is
    unchanged. That is what makes deleting safe here.

    **The warehouse specification goes with it.** `battery_specs` rows are
    keyed by the same name string, so leaving them would leave a material
    write-off rule attached to a battery nothing can show — reachable by
    `_consumption_for_output` and invisible on every screen. Orphan rules are
    exactly the class of defect this repository keeps records about.

    Returns what was removed, so the confirmation the director already accepted
    can be checked against what actually happened.
    """
    res = await db.execute(select(BatteryConfig).where(BatteryConfig.id == battery_id))
    bat = res.scalar_one_or_none()
    if not bat:
        raise HTTPException(status_code=404, detail="Батарею не знайдено")

    name = str(bat.name)

    lines = await db.execute(
        select(func.count(BatteryLabelLine.id)).where(BatteryLabelLine.battery_id == battery_id)
    )
    line_count = int(lines.scalar_one() or 0)

    specs = await db.execute(
        select(func.count(BatterySpec.id)).where(BatterySpec.battery_name == name)
    )
    spec_count = int(specs.scalar_one() or 0)

    # The label lines ride the relationship's delete-orphan cascade; the
    # specification is keyed by name and has to be named explicitly.
    await db.execute(delete(BatterySpec).where(BatterySpec.battery_name == name))
    await db.delete(bat)

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Видалення",
            description=f"Видалив батарею «{name}» (рядків наклейки: {line_count}, "
            f"позицій у складській специфікації: {spec_count}). "
            f"Виробіток за минулі зміни збережено.",
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {"name": name, "label_lines": line_count, "specs": spec_count}


# ==========================================
# ADMINISTRATIVE ACTION LOG
# ==========================================


async def get_action_logs(db: AsyncSession, limit: int = 500) -> list[dict]:
    """The administrative trail, newest first.

    500 rather than 50 on the owner's instruction (21.08.2026): fifty entries
    is one busy morning, so the journal answered «what happened today» and
    nothing older. The tabs and the search box are the client's — half a
    thousand rows filter in a browser faster than a round trip, and every
    keystroke would otherwise be a query against a table that only grows.
    """
    res = await db.execute(
        select(AdminActionLog).order_by(desc(AdminActionLog.timestamp)).limit(limit)
    )
    logs = res.scalars().all()
    return [
        {
            # Included so the audit list has a stable React key — it used to be
            # keyed by array index, and the list is ordered newest-first, so
            # every new entry shifted every key.
            "id": log.id,
            "admin": log.admin_name,
            "action": log.action_type,
            "desc": log.description,
            "time": _to_kyiv_time(log.timestamp).strftime("%d.%m %H:%M") if log.timestamp else "-",
            # The same instant, machine-readable. «21.08 14:31» cannot be
            # searched by year and cannot be regrouped by day; the search box
            # the owner asked for needs both, and the screen keeps rendering
            # the short form above.
            "at": _to_kyiv_time(log.timestamp).isoformat() if log.timestamp else None,
        }
        for log in logs
    ]


def _generate_salary_excel(
    df: pd.DataFrame,
    start_date: str,
    end_date: str,
    total_hours_sum: float,
    total_salary_sum: float,
) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False, startrow=1, sheet_name="Зарплата")
        workbook = writer.book
        worksheet = writer.sheets["Зарплата"]

        title_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "font_size": 14,
                "bg_color": "#D9E1F2",
                "border": 1,
            }
        )
        header_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "fg_color": "#4CAF50",
                "font_color": "white",
                "border": 1,
            }
        )
        money_format = workbook.add_format(
            {"num_format": "#,##0.00 ₴", "align": "center", "valign": "vcenter", "border": 1}
        )
        cell_format = workbook.add_format({"align": "center", "valign": "vcenter", "border": 1})
        name_format = workbook.add_format({"align": "left", "valign": "vcenter", "border": 1})
        total_row_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "bg_color": "#FFD966",
                "border": 1,
            }
        )
        total_money_format = workbook.add_format(
            {
                "bold": True,
                "num_format": "#,##0.00 ₴",
                "align": "center",
                "valign": "vcenter",
                "bg_color": "#FFD966",
                "border": 1,
            }
        )

        max_col = len(df.columns) - 1
        last_col_letter = xlsxwriter.utility.xl_col_to_name(max_col)
        worksheet.merge_range(
            f"A1:{last_col_letter}1", f"ЗАРПЛАТА З {start_date} ПО {end_date}", title_format
        )

        worksheet.set_column("A:A", 35, name_format)
        worksheet.set_column("B:B", 25, cell_format)
        worksheet.set_column("C:D", 15, cell_format)
        worksheet.set_column("E:E", 20, money_format)

        for col_num, value in enumerate(df.columns.values):
            worksheet.write(1, col_num, value, header_format)

        # startrow=1 puts the header on row 1 and data on rows 2..len(df)+1,
        # so the totals belong on len(df)+2. At len(df)+1 they overwrote the
        # last data row — invisible with one worker (totals equal the row),
        # but every multi-worker report silently lost its last-sorted person
        # while «ВСЬОГО» still counted them.
        last_row_index = len(df) + 2
        worksheet.write(last_row_index, 0, "ВСЬОГО:", total_row_format)
        worksheet.write(last_row_index, 1, "-", total_row_format)
        worksheet.write(last_row_index, 2, round(total_hours_sum, 2), total_row_format)
        worksheet.write(last_row_index, 3, "-", total_row_format)
        worksheet.write(last_row_index, 4, round(total_salary_sum, 2), total_money_format)

        worksheet.fit_to_pages(1, 0)

    output.seek(0)
    return output


def _daily_attendance_records(shifts, attendances) -> dict:
    """Group attendance by (worker, day), each entry carrying its report time."""
    # Look a shift up by id through a dict rather than scanning linearly in a loop.
    shift_by_id = {s.id: s for s in shifts}
    shift_time_map = {s.id: s.submitted_at or _EPOCH for s in shifts}
    daily_records: dict = {}

    for att, w in attendances:
        shift = shift_by_id.get(att.shift_id)
        if not shift:
            continue

        # Deleted workers pool per day under one id (D-3): SET NULL erases
        # which worker it was. «Різноробочий» prices them at the LOW rate —
        # under-guessing pay is recoverable, over-guessing is not.
        wid = w.id if w else "deleted"
        key = f"{wid}_{shift.date}"
        if key not in daily_records:
            daily_records[key] = []

        daily_records[key].append(
            {
                "worker_id": wid,
                "hours": att.hours,
                "minutes": getattr(att, "minutes", 0),
                "is_present": att.is_present,
                # The submitting foreman's own auto row: discarded by
                # manual_records() the moment anyone marked him by hand.
                "is_auto": att.is_auto_self,
                # The director's override stamp. Payroll runs the same merge as
                # the exports now, so a settled day is paid as settled here too.
                "locked_at": att.locked_at,
                "absence_reason": getattr(att, "absence_reason", None),
                "submitted_at": shift_time_map.get(att.shift_id, _EPOCH),
                "spec": ROLE_TRANSLATIONS.get(w.specialization, w.specialization)
                if w and w.specialization
                else "Різноробочий",
                # The RAW dictionary code, kept alongside the translated label:
                # the pay rate is decided against specializations.is_high_rate,
                # which stores codes, not labels. Deleted workers price LOW.
                "spec_code": w.specialization if w and w.specialization else "",
                "name": w.full_name if w else "Видалений працівник",
            }
        )

    return daily_records


def _sum_worker_hours(daily_records: dict) -> tuple[dict, dict, dict, dict]:
    """Resolve each day to one paid figure, by the one merge rule."""
    worker_hours: dict = {}
    worker_specs: dict = {}
    worker_spec_codes: dict = {}
    worker_names: dict = {}

    # Money math in Decimal end-to-end: float accumulation drifted at the
    # kopiyka level (round(2.675, 2) is 2.67 in binary float), and payroll is
    # the one report where that difference is a person's pay.
    #
    # core.timesheet.consolidate_attendance, not a local variant. This used to
    # be deliberately different — it paid the minimum over the present marks and
    # let an absent mark be ignored — on the grounds that changing it would move
    # historic payslips. The owner decided otherwise on 18.08.2026: the smallest
    # figure wins everywhere, whoever entered it, and an absence is zero hours.
    # Payroll and the two exports now answer the same question the same way.
    for records in daily_records.values():
        pool = manual_records(records)
        if not pool:
            continue
        paid = consolidate_attendance(records)
        if not paid or not paid["is_present"]:
            continue
        hours_today = Decimal(paid["hours"]) + Decimal(paid["minutes"]) / 60

        # Identity from the most recent record, which is a different question
        # from how much is paid: a person's name and post are not minimised.
        latest = max(pool, key=lambda x: x["submitted_at"])
        wid = latest["worker_id"]
        worker_hours[wid] = worker_hours.get(wid, Decimal(0)) + hours_today
        worker_specs[wid] = latest["spec"]
        worker_spec_codes[wid] = latest["spec_code"]
        worker_names[wid] = latest["name"]

    return worker_hours, worker_specs, worker_spec_codes, worker_names


def _salary_rows(
    worker_hours: dict,
    worker_specs: dict,
    worker_spec_codes: dict,
    worker_names: dict,
    rate_high: Decimal,
    rate_low: Decimal,
    high_rate_codes: set[str],
) -> tuple[list, Decimal, Decimal]:
    """Price the totals into sheet rows; returns (rows, hours sum, salary sum)."""
    data = []
    kop = Decimal("0.01")
    total_hours_sum = Decimal(0)
    total_salary_sum = Decimal(0)

    for w_id, total_hours in worker_hours.items():
        spec = worker_specs[w_id]
        # Membership on the RAW dictionary code, never a substring on the
        # translated label — «Стажер паяльщик» contains «паяльщик» and still
        # must be paid LOW. Unknown/legacy codes price low: under-guessing pay
        # is recoverable, over-guessing is not.
        rate = rate_high if worker_spec_codes[w_id] in high_rate_codes else rate_low
        salary = (total_hours * rate).quantize(kop, rounding=ROUND_HALF_UP)

        total_hours_sum += total_hours
        total_salary_sum += salary

        # float() only at the very edge, AFTER Decimal rounding: xlsxwriter
        # writes numbers, and a float of an already-quantized value is exact.
        data.append(
            {
                "Працівник": worker_names[w_id],
                "Спеціалізація": spec,
                "Всього год": float(total_hours.quantize(kop, rounding=ROUND_HALF_UP)),
                "Ставка (грн)": float(rate),
                "Зароблено (грн)": float(salary),
            }
        )

    return data, total_hours_sum, total_salary_sum


async def generate_salary_report(
    db: AsyncSession, start_date: date, end_date: date, rate_high: Decimal, rate_low: Decimal
) -> io.BytesIO:
    # The dates arrive already parsed: FastAPI validates the format at the boundary.
    s_date, e_date = start_date, end_date

    res_shifts = await db.execute(
        select(Shift).where(
            Shift.date >= s_date, Shift.date <= e_date, Shift.status.in_(["closed", "exported"])
        )
    )
    shifts = res_shifts.scalars().all()
    if not shifts:
        raise ValueError("Немає закритих змін за цей період")

    shift_ids = [s.id for s in shifts]
    res_att = await db.execute(
        select(Attendance, Worker)
        # Outer join (invariant 3): worker_id goes SET NULL on deletion (D-3).
        # Payroll is the one report where a dropped row is somebody's pay.
        # All marks, not only present ones: an absent mark must be able to
        # outrank a foreman's auto-self presence in _sum_worker_hours -- with
        # the SQL pre-filter it never even reached the pool, and a foreman
        # everyone marked absent was still paid his submit-generated 9 hours.
        .outerjoin(Worker, Attendance.worker_id == Worker.id)
        .where(Attendance.shift_id.in_(shift_ids))
    )
    attendances = res_att.all()

    # The high-rate set comes from the dictionary the director manages, not
    # from a hardcoded marker list — flipping «Висока ставка» in the panel is
    # all it takes to change how a post is priced.
    res_rates = await db.execute(
        select(Specialization.code).where(Specialization.is_high_rate.is_(True))
    )
    high_rate_codes = set(res_rates.scalars().all())

    daily_records = _daily_attendance_records(shifts, attendances)
    worker_hours, worker_specs, worker_spec_codes, worker_names = _sum_worker_hours(daily_records)
    data, total_hours_sum, total_salary_sum = _salary_rows(
        worker_hours,
        worker_specs,
        worker_spec_codes,
        worker_names,
        rate_high,
        rate_low,
        high_rate_codes,
    )
    kop = Decimal("0.01")

    df = pd.DataFrame(data)
    spec_priority = await spec_priority_map(db)
    df["Пріоритет"] = df["Спеціалізація"].map(lambda x: spec_priority.get(x, UNKNOWN_ORDER))
    # The sheet is read next to the screen, so it has to agree with it: same
    # rank, same Ukrainian collation. Sorting by the raw name put every «І» and
    # «Ї» surname below «Я».
    df["_Прізвище"] = df["Працівник"].map(name_sort_key)
    df = df.sort_values(by=["Пріоритет", "_Прізвище"]).drop(columns=["Пріоритет", "_Прізвище"])

    output = await asyncio.to_thread(
        _generate_salary_excel,
        df,
        start_date,
        end_date,
        # Quantized Decimals converted at the edge — the Excel layer writes
        # plain numbers, the arithmetic above never touched float.
        float(total_hours_sum.quantize(kop, rounding=ROUND_HALF_UP)),
        float(total_salary_sum),
    )
    return output
