"""The table tablets' screens follow one plan kept on the site («Т-13a», P-143, P-143a).

The owner, 16.11.2026: the screens light at 7 and go dark at 19, the hours
are set from the site, and one button lights or darkens them all. The plan is
one row, `tablet_screen_settings`; the beat's answer carries it to every
tablet as `screen` -- a **target, not a command**: nothing is acknowledged, a
missed minute heals at the next beat, and the tablet's shell keeps the last
plan so it flips by its own clock with the network down.

`target(settings, now)` is the one rule, and the shell's `ScreenClock` is its
copy in Kotlin (`kiosk-android/core/.../ScreenClock.kt`): the manual override
while it lasts (an override with no end holds until the next press); with the
schedule switched off, «on»; with no working day chosen, «off»; else by the
weekday and the hours, `until` the next boundary. Kyiv time throughout, so a
clock change moves the boundary in UTC and not on the wall.

Who carries it out: our own shell natively (`setScreenPlan`); a page under
Fully darkens its tablet and lights it only once it has proven that it beats
in the dark -- three beats in a row, the page's own count, sent as
`dark_proven` (`station_tablets.dark_beat_at`, P-143a); a bare browser cannot
touch its screen at all. `reach()` counts them, so a result line never claims
a tablet the site cannot light.

The mark (`mark()`) changes on every write in this process; the station view
carries it, and a page whose mark changes beats at once -- so a press reaches
the floor in seconds, not at the end of each tablet's minute.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.logger import logger
from core.stealth import copied_name
from core.timeutils import KYIV_TZ, as_aware, now_kyiv
from database.models import AdminActionLog, StationTablet, TabletScreenSettings, Worker, Workplace

JOURNAL = "Пристрої"

WANT_ON = "on"
WANT_OFF = "off"
DEFAULT_ON = time(7, 0)
DEFAULT_OFF = time(19, 0)
# Monday to Saturday: bit 0 = Monday ... bit 6 = Sunday.
DEFAULT_WEEKDAYS = 0b0111111
ALL_DAYS = 0b1111111
# A manual «on» outside the hours lives this long, then the plan decides (P-143 D6).
MANUAL_ON_FOR = timedelta(hours=2)
# The watch gives a tablet this long after its screen lights to be heard again.
WAKE_GRACE = timedelta(minutes=5)

DAY_WORDS = ("пн", "вт", "ср", "чт", "пт", "сб", "нд")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

BAD_TIME = "Час - у форматі ГГ:ХХ, наприклад 07:00."
BAD_HOURS = "Екрани мають вмикатися раніше, ніж вимикаються, в межах одного дня."
BAD_WEEKDAYS = "Оберіть дні тижня зі списку."
BAD_ACTION = "Невідома дія з екранами."


@dataclass(frozen=True)
class ScreenSettings:
    by_schedule: bool = True
    on_at: time = DEFAULT_ON
    off_at: time = DEFAULT_OFF
    weekdays: int = DEFAULT_WEEKDAYS
    override: str | None = None
    override_until: datetime | None = None
    updated_by_id: int | None = None
    updated_by_name: str | None = None
    updated_at: datetime | None = None


DEFAULTS = ScreenSettings()

# Changes on every write; the station view carries it («Т-13a»).
_mark = secrets.token_hex(4)


def mark() -> str:
    return _mark


def _bump() -> None:
    global _mark
    _mark = secrets.token_hex(4)


# ==========================================
# THE RULE
# ==========================================


def _workday(settings: ScreenSettings, day: date) -> bool:
    return bool(settings.weekdays & (1 << day.weekday()))


def _at(day: date, moment: time) -> datetime:
    return datetime.combine(day, moment, tzinfo=KYIV_TZ)


def by_schedule(settings: ScreenSettings, now: datetime) -> tuple[str, datetime | None]:
    """The schedule alone, with no override: what the hours say right now."""
    if not settings.by_schedule:
        return WANT_ON, None
    if settings.weekdays & ALL_DAYS == 0:
        return WANT_OFF, None
    local = as_aware(now).astimezone(KYIV_TZ)
    today = local.date()
    if _workday(settings, today):
        on = _at(today, settings.on_at)
        off = _at(today, settings.off_at)
        if on <= local < off:
            return WANT_ON, off
        if local < on:
            return WANT_OFF, on
    for ahead in range(1, 8):
        day = today + timedelta(days=ahead)
        if _workday(settings, day):
            return WANT_OFF, _at(day, settings.on_at)
    return WANT_OFF, None


def override_active(settings: ScreenSettings, now: datetime) -> bool:
    if settings.override is None:
        return False
    return settings.override_until is None or as_aware(now) < as_aware(settings.override_until)


def target(settings: ScreenSettings, now: datetime) -> tuple[str, datetime | None]:
    """What every tablet's screen should be at `now`, and until when (None: not by the clock)."""
    if override_active(settings, now):
        return settings.override or WANT_ON, settings.override_until
    return by_schedule(settings, now)


def dark_through(
    settings: ScreenSettings, start: datetime, end: datetime, lit_at_most: timedelta
) -> bool:
    """Whether the plan, as it stands now, kept the screens dark from `start` to `end` («ЗС-1a»).

    Asked of a silence, whose two ends are beats of a lit tablet: the last one
    before «Вимикати о» and the first one after «Вмикати о». So a lit piece up
    to `lit_at_most` is let through, and a longer one says «no».

    A manual override speaks from the row's `updated_at`, the press or a later
    change of the hours; before it only the schedule is known, an earlier
    override is not kept. All in UTC: two Kyiv moments subtract by the clock on
    the wall, an hour wrong over the night the clocks change.
    """
    at, end = as_aware(start).astimezone(UTC), as_aware(end).astimezone(UTC)
    pressed = as_aware(settings.updated_at).astimezone(UTC) if settings.updated_at else None
    lit_from: datetime | None = None
    while at < end:
        if settings.override is not None and pressed is not None and at < pressed:
            want, until = by_schedule(settings, at)
            until = pressed if until is None else min(until, pressed)
        else:
            want, until = target(settings, at)
        stop = end if until is None else as_aware(until).astimezone(UTC)
        # In the hour the clocks repeat a boundary may lie behind: always go on.
        stop = min(stop if stop > at else at + timedelta(minutes=1), end)
        if want == WANT_ON:
            lit_from = at if lit_from is None else lit_from
            if stop - lit_from > lit_at_most:
                return False
        else:
            lit_from = None
        at = stop
    return True


def next_on(settings: ScreenSettings, now: datetime) -> datetime | None:
    """The next «Вмикати о» strictly after `now`; None with the schedule off or no day chosen."""
    if not settings.by_schedule or settings.weekdays & ALL_DAYS == 0:
        return None
    local = as_aware(now).astimezone(KYIV_TZ)
    for ahead in range(0, 8):
        day = local.date() + timedelta(days=ahead)
        if _workday(settings, day) and _at(day, settings.on_at) > local:
            return _at(day, settings.on_at)
    return None


def _iso(moment: datetime | None) -> str | None:
    return as_aware(moment).astimezone(KYIV_TZ).isoformat() if moment is not None else None


def _hhmm(moment: time) -> str:
    return moment.strftime("%H:%M")


def wire(settings: ScreenSettings, now: datetime) -> dict:
    """The `screen` of both beat answers -- the shape the shell's `ScreenPlan.decode` reads.

    `manual` is for the page under Fully (P-143a: it darkens an unproven tablet
    only at the evening boundary or on a manual «off»); the shell ignores it.
    """
    want, until = target(settings, now)
    return {
        "want": want,
        "until": _iso(until),
        "by_schedule": settings.by_schedule,
        "on_at": _hhmm(settings.on_at),
        "off_at": _hhmm(settings.off_at),
        "weekdays": settings.weekdays,
        "server_now": _iso(now),
        "manual": settings.override if override_active(settings, now) else None,
    }


# ==========================================
# WORDS
# ==========================================


def days_words(weekdays: int) -> str:
    """«пн–сб», «пн, ср, пт», «щодня», «жодного дня»."""
    chosen = [i for i in range(7) if weekdays & (1 << i)]
    if not chosen:
        return "жодного дня"
    if len(chosen) == 7:
        return "щодня"
    runs: list[list[int]] = []
    for i in chosen:
        if runs and runs[-1][-1] == i - 1:
            runs[-1].append(i)
        else:
            runs.append([i])
    parts = []
    for run in runs:
        if len(run) >= 3:
            parts.append(f"{DAY_WORDS[run[0]]}-{DAY_WORDS[run[-1]]}")
        else:
            parts.extend(DAY_WORDS[i] for i in run)
    return ", ".join(parts)


def when_words(moment: datetime, now: datetime) -> str:
    """«19:00» today, «пн 07:00» on another day."""
    local = as_aware(moment).astimezone(KYIV_TZ)
    clock = local.strftime("%H:%M")
    if local.date() == as_aware(now).astimezone(KYIV_TZ).date():
        return clock
    return f"{DAY_WORDS[local.weekday()]} {clock}"


def state_line(settings: ScreenSettings, now: datetime) -> str:
    """The block's first line (P-143 D6): what the screens are now, in words."""
    if override_active(settings, now):
        until = settings.override_until
        if settings.override == WANT_ON:
            if until is None:
                return "Увімкнені вручну"
            return f"Увімкнені вручну до {when_words(until, now)}, далі за розкладом"
        if until is None:
            return "Вимкнені вручну - до ручного ввімкнення"
        return f"Вимкнені вручну до {when_words(until, now)}, далі за розкладом"
    if not settings.by_schedule:
        return "Увімкнені весь час - розклад вимкнено"
    want, until = by_schedule(settings, now)
    if until is None:
        return "Вимкнені - не вибрано жодного робочого дня"
    if want == WANT_ON:
        return f"Увімкнені до {when_words(until, now)}"
    return f"Вимкнені до {when_words(until, now)}"


def schedule_words(settings: ScreenSettings) -> str:
    if not settings.by_schedule:
        return "розклад вимкнено, екрани не гаснуть за годинником"
    return f"{_hhmm(settings.on_at)}-{_hhmm(settings.off_at)}, {days_words(settings.weekdays)}"


# ==========================================
# THE ROW
# ==========================================


def _from_row(row: TabletScreenSettings | None) -> ScreenSettings:
    if row is None:
        return DEFAULTS
    return ScreenSettings(
        by_schedule=row.by_schedule,
        on_at=row.on_at,
        off_at=row.off_at,
        weekdays=row.weekdays,
        override=row.override,
        override_until=row.override_until,
        updated_by_id=row.updated_by_id,
        updated_by_name=row.updated_by_name,
        updated_at=row.updated_at,
    )


async def load(db: AsyncSession) -> ScreenSettings:
    """The plan; the defaults while the row is missing (a database the migration has not seen)."""
    return _from_row(await db.get(TabletScreenSettings, 1))


async def _save(db: AsyncSession, settings: ScreenSettings, actor: Worker, now: datetime) -> None:
    values = {
        "by_schedule": settings.by_schedule,
        "on_at": settings.on_at,
        "off_at": settings.off_at,
        "weekdays": settings.weekdays,
        "override": settings.override,
        "override_until": settings.override_until,
        "updated_by_id": actor.id,
        "updated_by_name": actor.full_name[:120],
        "updated_at": now,
    }
    stmt = pg_insert(TabletScreenSettings).values(id=1, **values)
    await db.execute(stmt.on_conflict_do_update(index_elements=["id"], set_=values))


# ==========================================
# WHO CAN BE REACHED
# ==========================================

CARRIER_SHELL = "shell"
CARRIER_FULLY = "fully"
CARRIER_BROWSER = "browser"


def carrier_of(app: str | None) -> str:
    """Which program shows the page, from what the beat said («Прометея 1.0.0» / «Fully 1.61»)."""
    text = (app or "").strip()
    if text.startswith("Прометея"):
        return CARRIER_SHELL
    if text.startswith("Fully"):
        return CARRIER_FULLY
    return CARRIER_BROWSER


def can_light(tablet: StationTablet) -> bool:
    """Whether the site can light this tablet's screen (P-143a): ours, or a Fully that beat in the dark."""
    kind = carrier_of(tablet.app)
    if kind == CARRIER_SHELL:
        return True
    if kind == CARRIER_FULLY:
        return tablet.dark_beat_at is not None
    # A bare browser never darkens its screen, so there is nothing to light.
    return True


def can_darken(tablet: StationTablet) -> bool:
    return carrier_of(tablet.app) in (CARRIER_SHELL, CARRIER_FULLY)


async def _seated(db: AsyncSession) -> list[StationTablet]:
    return list(
        (
            await db.execute(select(StationTablet).where(StationTablet.workplace_id.is_not(None)))
        ).scalars()
    )


async def reach(db: AsyncSession, now: datetime | None = None) -> dict:
    """The counts the block and its result lines name: tablets at tables, and who hears."""
    from services.station_tablets import STATE_ONLINE, tablet_state

    now = now or now_kyiv()
    seated = await _seated(db)
    online = [t for t in seated if tablet_state(t, now) == STATE_ONLINE]
    return {
        "seated": len(seated),
        "online": len(online),
        "can_light": sum(1 for t in online if can_light(t)),
        "can_darken": sum(1 for t in online if can_darken(t)),
    }


async def _nudge_seated(db: AsyncSession) -> None:
    """Every seated tablet's page refetches its view, sees the new mark and beats now."""
    from services.ws_manager import manager

    codes = (
        await db.execute(
            select(Workplace.code)
            .join(StationTablet, StationTablet.workplace_id == Workplace.id)
            .distinct()
        )
    ).scalars()
    for code in codes:
        await manager.notify_topic(f"station:{code}", "tablet_screen")


async def _after_write(db: AsyncSession) -> None:
    from services.ws_manager import manager

    _bump()
    await _nudge_seated(db)
    await manager.notify_dashboard("devices")


# ==========================================
# «ПРИСТРОЇ»
# ==========================================


async def read(db: AsyncSession, now: datetime | None = None) -> dict:
    """The block «Екрани планшетів»: the plan, the state in words, the counts."""
    now = now or now_kyiv()
    settings = await load(db)
    want, until = target(settings, now)
    scheduled, _ = by_schedule(settings, now)
    return {
        "by_schedule": settings.by_schedule,
        "on_at": _hhmm(settings.on_at),
        "off_at": _hhmm(settings.off_at),
        "weekdays": settings.weekdays,
        "override": settings.override if override_active(settings, now) else None,
        "override_until": (settings.override_until if override_active(settings, now) else None),
        "want": want,
        "until": until,
        "line": state_line(settings, now),
        # The question before «Вимкнути всі екрани» is asked only in working hours.
        "working_now": settings.by_schedule and scheduled == WANT_ON,
        "updated_by_name": copied_name(settings.updated_by_name, settings.updated_by_id),
        "updated_at": settings.updated_at,
        "reach": await reach(db, now),
    }


def _parse_time(raw: object) -> time:
    match = TIME_RE.match(raw) if isinstance(raw, str) else None
    if match is None:
        raise ValidationError(BAD_TIME)
    return time(int(match.group(1)), int(match.group(2)))


async def write(
    db: AsyncSession,
    *,
    by_schedule_on: object,
    on_at: object,
    off_at: object,
    weekdays: object,
    actor: Worker,
    now: datetime | None = None,
) -> dict:
    """«Зберегти розклад»: the switch, the two times and the days, one journal line."""
    now = now or now_kyiv()
    if not isinstance(by_schedule_on, bool):
        raise ValidationError(BAD_ACTION)
    on, off = _parse_time(on_at), _parse_time(off_at)
    if not on < off:
        raise ValidationError(BAD_HOURS)
    if isinstance(weekdays, bool) or not isinstance(weekdays, int) or not 0 <= weekdays <= 127:
        raise ValidationError(BAD_WEEKDAYS)
    before = await load(db)
    after = replace(before, by_schedule=by_schedule_on, on_at=on, off_at=off, weekdays=weekdays)
    # A manual «off» with no end belongs to a switched-off schedule: the schedule
    # coming back is what ends it.
    if by_schedule_on and after.override is not None and after.override_until is None:
        after = replace(after, override=None)
    if not override_active(after, now):
        after = replace(after, override=None, override_until=None)
    if after == before:
        return await read(db, now)
    await _save(db, after, actor, now)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL,
            description=f"Змінив розклад екранів планшетів: {schedule_words(after)}",
        )
    )
    await db.commit()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name}: screens {schedule_words(after)}")
    await _after_write(db)
    return await read(db, now)


async def press(
    db: AsyncSession, action: object, actor: Worker, now: datetime | None = None
) -> dict:
    """«Увімкнути всі екрани» / «Вимкнути всі екрани» (P-143 D6) and the truthful result line."""
    now = now or now_kyiv()
    if action not in (WANT_ON, WANT_OFF):
        raise ValidationError(BAD_ACTION)
    settings = await load(db)
    if action == WANT_OFF:
        until = next_on(settings, now)
        after = replace(settings, override=WANT_OFF, override_until=until)
        journal = (
            f"Вимкнув екрани всіх планшетів до {when_words(until, now)}"
            if until is not None
            else "Вимкнув екрани всіх планшетів - до ручного ввімкнення"
        )
    else:
        scheduled, _ = by_schedule(settings, now)
        if scheduled == WANT_ON:
            # Inside the hours (or with the schedule off) «on» only cancels a manual «off».
            after = replace(settings, override=None, override_until=None)
            journal = "Скасував ручне вимкнення екранів планшетів - далі за розкладом"
        else:
            until = as_aware(now) + MANUAL_ON_FOR
            after = replace(settings, override=WANT_ON, override_until=until)
            journal = f"Увімкнув екрани всіх планшетів до {when_words(until, now)}"
    await _save(db, after, actor, now)
    db.add(AdminActionLog(admin_name=actor.full_name, action_type=JOURNAL, description=journal))
    await db.commit()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name}: screens {action}")
    await _after_write(db)
    state = await read(db, now)
    return {**state, "result": result_line(action, state, now)}


def result_line(action: str, state: dict, now: datetime) -> str:
    """What the press did, never more than it did (P-143a)."""
    counts = state["reach"]
    if action == WANT_OFF:
        until = state["until"]
        when = f" до {when_words(until, now)}" if until is not None else " до ручного ввімкнення"
        return f"Екрани гаснуть на {counts['can_darken']} з {counts['seated']} столів{when}."
    lit, seated = counts["can_light"], counts["seated"]
    # Only a tablet that hears the press lights by its own clock; a silent one is not counted.
    rest = counts["online"] - lit
    line = f"Увімкнено {lit} з {seated}."
    if rest > 0:
        line += f" Решта {rest} увімкнуться самі за годинником планшета."
    if state["override"] == WANT_ON and state["until"] is not None:
        line += f" До {when_words(state['until'], now)}, далі за розкладом."
    return line


# ==========================================
# THE WATCH
# ==========================================


async def told_dark(db: AsyncSession, now: datetime) -> bool:
    """Whether the floor is, or five minutes ago was, told to be dark (P-143 D8).

    The watch skips every tablet then: a dark tablet that does not beat is
    doing what it was told, and one that lit up gets five minutes to be heard.
    """
    settings = await load(db)
    return target(settings, now)[0] == WANT_OFF or target(settings, now - WAKE_GRACE)[0] == WANT_OFF


async def schedule_dark(db: AsyncSession, now: datetime) -> bool:
    """Whether the schedule alone, without a manual press, says «off» now (P-143a).

    A tablet the site cannot light (`can_light` false) keeps the schedule's dark
    whatever was pressed, so the watch leaves it alone then.
    """
    return by_schedule(await load(db), now)[0] == WANT_OFF
