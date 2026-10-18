"""The plant's breaks as a dictionary of dated rows («ХК-7», design §5).

A break is added and retired, never edited in place and never deleted
(decision D5): a past day's net time must keep the breaks that were in force on
it. So both acts take effect from today or later -- a change never rewrites a
day already lived -- and after either one today's days are recomputed (a target,
invariant 7).

The journal line names the break the way the card prints it:
`Перерву 10:20–10:25 «Перерва» додано (щодня)`.
"""

from __future__ import annotations

from datetime import date, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import NotFoundError, ValidationError
from core.timeutils import today_kyiv
from database.models import AdminActionLog, WorkBreak
from services import presence

JOURNAL_ACTION = "Перерви заводу"
EVERY_DAY = 127
WORKDAYS_SIX = 63  # Mon … Sat
WORKDAYS_FIVE = 31  # Mon … Fri
DAY_NAMES = ("пн", "вт", "ср", "чт", "пт", "сб", "нд")
NAME_LIMIT = 40


def days_label(mask: int) -> str:
    """«щодня», «пн–сб», «пн–пт», else the days by name: «пн, ср, пт»."""
    if mask == EVERY_DAY:
        return "щодня"
    if mask == WORKDAYS_SIX:
        return "пн–сб"
    if mask == WORKDAYS_FIVE:
        return "пн–пт"
    return ", ".join(name for bit, name in enumerate(DAY_NAMES) if mask & (1 << bit))


def clock(value: time) -> str:
    return value.strftime("%H:%M")


def span_label(row: WorkBreak) -> str:
    return f"{clock(row.starts)}–{clock(row.ends)}"


def as_dict(row: WorkBreak, today: date) -> dict[str, Any]:
    rule = presence.break_rule(row)
    return {
        "id": row.id,
        "name": row.name,
        "starts": clock(row.starts),
        "ends": clock(row.ends),
        "minutes": rule.minutes,
        "days_mask": int(row.days_mask),
        "days_label": days_label(int(row.days_mask)),
        "deducted": bool(row.deducted),
        "valid_from": row.valid_from.isoformat(),
        "retired_on": row.retired_on.isoformat() if row.retired_on else None,
        # Still the plant's: not retired, or retired from a later date.
        "current": row.retired_on is None or row.retired_on > today,
    }


async def list_breaks(db: AsyncSession) -> dict[str, Any]:
    """Every break, sorted by start, and today's totals for the line under the list."""
    today = today_kyiv()
    rows = list(
        (await db.execute(select(WorkBreak).order_by(WorkBreak.starts, WorkBreak.id))).scalars()
    )
    total, deducted = presence.breaks_of_day([presence.break_rule(r) for r in rows], today)
    return {
        "today": today.isoformat(),
        "breaks": [as_dict(r, today) for r in rows],
        "total_minutes": total,
        "deducted_minutes": deducted,
    }


def _check_from(day: date, today: date) -> None:
    if day < today:
        raise ValidationError(
            "Зміна перерв діє від сьогодні або пізніше — минулі дні не переписуються"
        )


async def add_break(
    db: AsyncSession,
    *,
    name: str,
    starts: time,
    ends: time,
    days_mask: int,
    deducted: bool,
    valid_from: date | None,
    actor_name: str,
) -> WorkBreak:
    today = today_kyiv()
    label = (name or "").strip()
    if not label:
        raise ValidationError("Вкажіть назву перерви, наприклад «Перерва» або «Обід»")
    if len(label) > NAME_LIMIT:
        raise ValidationError(f"Назва перерви — до {NAME_LIMIT} символів")
    if ends <= starts:
        raise ValidationError("Кінець перерви має бути пізніше за початок")
    if not 1 <= days_mask <= EVERY_DAY:
        raise ValidationError("Оберіть хоча б один день тижня")
    since = valid_from or today
    _check_from(since, today)
    row = WorkBreak(
        name=label,
        starts=starts.replace(second=0, microsecond=0),
        ends=ends.replace(second=0, microsecond=0),
        days_mask=days_mask,
        deducted=deducted,
        valid_from=since,
    )
    db.add(row)
    await db.flush()
    tail = "" if deducted else ", не віднімається"
    start_note = "" if since == today else f", діє з {since.strftime('%d.%m.%Y')}"
    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type=JOURNAL_ACTION,
            description=(
                f"Перерву {span_label(row)} «{row.name}» додано "
                f"({days_label(days_mask)}{tail}{start_note})"
            ),
        )
    )
    await presence.recompute_range(db, today, today)
    await db.commit()
    return row


async def retire_break(
    db: AsyncSession, break_id: int, retired_on: date | None, actor_name: str
) -> WorkBreak:
    today = today_kyiv()
    row = await db.get(WorkBreak, break_id)
    if row is None:
        raise NotFoundError("Перерву не знайдено")
    if row.retired_on is not None:
        raise ValidationError(f"Цю перерву вже знято з {row.retired_on.strftime('%d.%m.%Y')}")
    day = retired_on or today
    _check_from(day, today)
    if day < row.valid_from:
        raise ValidationError("Перерву не можна зняти раніше, ніж вона почала діяти")
    row.retired_on = day
    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type=JOURNAL_ACTION,
            description=(
                f"Перерву {span_label(row)} «{row.name}» знято з {day.strftime('%d.%m.%Y')}"
            ),
        )
    )
    await db.flush()
    await presence.recompute_range(db, today, today)
    await db.commit()
    return row
