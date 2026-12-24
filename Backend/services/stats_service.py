from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.output import consolidate_output
from core.security import Permission, permissions_for
from core.stealth import stealth_mask
from core.timesheet import consolidate_attendance
from core.timeutils import as_aware, start_of_day_kyiv, to_kyiv, today_kyiv
from database.models import Attendance, PrintLog, Shift, Worker, WorkLog
from services import merge_settings


async def get_work_summary(worker: Worker, db: AsyncSession, day: date | None = None) -> dict:
    """
    Hours credited and pieces made — the two things a worker actually asks.

    The phone cabinet showed three counters and all three counted *printed
    labels*. That is a real number and it is not the question anyone at a
    machine has: «мені явку поставили?» is, and until now the answer lived
    entirely in a foreman's tablet. The dispute that follows is conducted by
    voice, from memory, days later.

    Money is still absent HERE, but no longer absent from the cabinet: the
    owner reversed the 25.08.2026 decision on 03.09.2026, and the worker's own
    pay lives on `GET /auth/profile/pay` (the «Оплата» tab), priced by
    `services/payments.py` — the same module the office reads, so the phone
    and the cash drawer cannot disagree. This summary stays hours and pieces:
    it is the «Огляд» tab's card, and the two tabs answer two questions.

    `day` is the card's «Дані за день» picker (A4): the summary is computed
    as of that day — its mark, its pieces, and its month up to it — with
    today as the default and the same code path either way.

    **Both merge rules are imported, never re-derived.** Several foremen keep
    separate shift rows for one date and one person can appear in more than
    one, so a plain SUM over attendances pays a worker twice for a day two
    people watched him, and a plain SUM over work_logs was exactly the defect
    core/output.py was written to kill. This screen has to agree with the
    payroll sheet to the minute — a phone that says nine hours next to an
    export that says eight is worse than a phone that says nothing.

    Draft shifts count. The export only reads closed ones, and rightly, but the
    question here is about today, and today's shift is open until the evening.
    """
    # «Today» below means the day on screen. The names stay because the
    # default is the actual today and the shape is one either way.
    today = day or today_kyiv()
    month_start = today.replace(day=1)

    attendances = (
        await db.execute(
            select(
                Shift.date,
                Shift.submitted_at,
                Attendance.is_present,
                Attendance.hours,
                Attendance.minutes,
                Attendance.absence_reason,
                Attendance.is_auto_self,
                Attendance.locked_at,
            )
            .join(Shift, Attendance.shift_id == Shift.id)
            .where(
                Attendance.worker_id == worker.id,
                Shift.date >= month_start,
                Shift.date <= today,
            )
        )
    ).all()

    marks: dict[date, list[dict]] = {}
    for row in attendances:
        marks.setdefault(row.date, []).append(
            {
                "is_present": row.is_present,
                "hours": row.hours,
                "minutes": row.minutes,
                "absence_reason": row.absence_reason,
                # EPOCH for a shift nobody has submitted yet, same as the
                # export: consolidate_attendance sorts on this and a naive
                # value beside a timestamptz raises TypeError.
                "submitted_at": as_aware(row.submitted_at),
                "is_auto": row.is_auto_self,
                "locked_at": row.locked_at,
            }
        )

    logs = (
        await db.execute(
            select(
                Shift.date,
                WorkLog.shift_id,
                WorkLog.amount,
                WorkLog.is_defect,
                WorkLog.battery_name,
                WorkLog.task_type,
            )
            .join(Shift, WorkLog.shift_id == Shift.id)
            .where(
                WorkLog.worker_id == worker.id,
                Shift.date >= month_start,
                Shift.date <= today,
            )
        )
    ).all()

    # The date is part of the key so two days never merge into each other, and
    # `day` rides along so the merged figures can be split back out by date --
    # consolidate_output carries through whatever it does not recognise.
    merged = consolidate_output(
        [
            {
                "key": (row.date, row.battery_name, row.task_type),
                "shift_id": row.shift_id,
                "amount": row.amount,
                "is_defect": row.is_defect,
                "day": row.date,
            }
            for row in logs
        ]
    )
    pieces: dict[date, int] = {}
    for job in merged.values():
        pieces[job["day"]] = pieces.get(job["day"], 0) + job["net"]

    month_minutes = 0
    month_days = 0
    today_mark = None
    # The director's rule («Р-22»): the cabinet's month is the same money the
    # payments grid shows, so it settles a disputed day the same way.
    rule = await merge_settings.load_rule(db)
    for day, records in marks.items():
        paid = consolidate_attendance(records, rule)
        if paid is None:
            continue
        if day == today:
            today_mark = paid
        if paid["is_present"]:
            month_minutes += (paid["hours"] or 0) * 60 + (paid["minutes"] or 0)
            month_days += 1

    # Built inside the branches rather than read back out of `state`: the mark
    # is only there to be read in two of the three cases, and saying so once is
    # what keeps the other two from reaching into it.
    if today_mark is None:
        # Not an alarm. Before the foreman fills the shift in, nobody has been
        # marked yet and this is what every morning looks like.
        today_block: dict[str, Any] = {
            "state": "unmarked",
            "hours": 0,
            "minutes": 0,
            "absence_reason": None,
        }
    elif today_mark["is_present"]:
        today_block = {
            "state": "present",
            "hours": today_mark["hours"],
            "minutes": today_mark["minutes"],
            "absence_reason": None,
        }
    else:
        today_block = {
            "state": "absent",
            "hours": 0,
            "minutes": 0,
            "absence_reason": today_mark["absence_reason"],
        }

    return {
        "today": {**today_block, "pieces": pieces.get(today, 0)},
        "month": {
            "days": month_days,
            "hours": month_minutes // 60,
            "minutes": month_minutes % 60,
            "pieces": sum(pieces.values()),
        },
    }


async def get_worker_stats_data(
    target_worker_code: str,
    db: AsyncSession,
    current_user: Worker,
    target_date: date | None = None,
) -> dict:
    """The cabinet's counters, as of `target_date` (today when omitted).

    The date is part of the query key on the phone (A4): picking another day
    refetches this in place, it never reloads the page. Every window below —
    the seven print days, the month, the trends — slides with the chosen day,
    so «показники за вівторок» are Tuesday's truth and not today's counters
    with a different label.
    """
    if current_user.unique_code != target_worker_code:
        user_permissions = permissions_for(current_user)
        if Permission.VIEW_ALL_LOGS not in user_permissions:
            raise HTTPException(status_code=403, detail="Відмова в доступі.")

    today_date = target_date or today_kyiv()
    if today_date > today_kyiv():
        raise HTTPException(status_code=422, detail="Цей день ще не настав")

    res = await db.execute(select(Worker).where(Worker.unique_code == target_worker_code))
    target_worker = res.scalar_one_or_none()
    # «Ж-15b»: the answer carries the person's own marks, so a hidden person is
    # answered as a number nobody holds below the stealth gate.
    if not target_worker or (await stealth_mask(db, current_user)).hides(target_worker.id):
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    # Aware bounds in Kyiv time: a naive value used to be compared against
    # timestamptz as if it were UTC, while the log's date was taken in UTC and
    # matched against local "today" -- the statistics drifted at the day
    # boundary. The window is the seven days ENDING on the chosen day, closed
    # on the right so yesterday's screen does not count today's printing.
    window_start = start_of_day_kyiv(today_date - timedelta(days=6))
    window_end = start_of_day_kyiv(today_date + timedelta(days=1))

    logs_res = await db.execute(
        select(PrintLog.timestamp, PrintLog.amount).where(
            PrintLog.worker_id == target_worker.id,
            PrintLog.timestamp >= window_start,
            PrintLog.timestamp < window_end,
        )
    )
    logs = logs_res.all()

    daily_totals: dict[date, int] = {}
    for timestamp, amount in logs:
        if timestamp:
            d = to_kyiv(timestamp).date()
            daily_totals[d] = daily_totals.get(d, 0) + amount

    today_total = daily_totals.get(today_date, 0)
    past_dates = sorted([d for d in daily_totals if d < today_date], reverse=True)
    last_active_total = daily_totals[past_dates[0]] if past_dates else None

    week_totals = list(daily_totals.values())
    # Two names for one figure: the arithmetic below needs a number or nothing,
    # while the phone renders «-» for an empty week. Comparing against the
    # sentinel was how `week_avg > 0` ended up being asked of a string.
    week_average = round(sum(week_totals) / len(week_totals)) if week_totals else None
    week_avg: int | str = week_average if week_average is not None else "-"

    trend_yesterday = None
    if today_total > 0 and last_active_total is not None and last_active_total > 0:
        trend_yesterday = round(((today_total - last_active_total) / last_active_total) * 100)
    elif today_total > 0 and (last_active_total is None or last_active_total == 0):
        trend_yesterday = 100

    trend_week = None
    if today_total > 0 and week_average is not None and week_average > 0:
        trend_week = round(((today_total - week_average) / week_average) * 100)
    elif today_total > 0 and (week_average is None or week_average == 0):
        trend_week = 100

    return {
        "today": today_total if today_total > 0 else "-",
        "last_active": last_active_total
        if last_active_total is not None and last_active_total > 0
        else "-",
        "week_avg": week_avg,
        "trends": {"vs_last_active": trend_yesterday, "vs_week_avg": trend_week},
        # The label counters above answer «скільки я надрукував». This answers
        # «що мені зарахували», which is the question the screen was missing.
        "work": await get_work_summary(target_worker, db, today_date),
    }
