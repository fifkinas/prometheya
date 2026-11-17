"""The station PC that went silent in shift hours («С-2», 27.09.2026).

Run by the minute pulse (`heartbeat.pulse`). An enrolled, unrevoked PC that
has not polled for `STATION_OFFLINE_AFTER_SECONDS` is told to MANAGE_SYSTEM
holders, the programmer and the director («АВ-2», P-78: a dead screen is
theirs; the foreman hears of the person through the idle line) -- once per
silence: `offline_notified_at` is stamped here and cleared by the PC's next
poll, and the return is not a message, the panel shows it.

A table tablet («Т-2b») is watched by the same rule against its last beat, and
told by the same kind with «планшет» in the sentence: the person who goes to
look is the same, and so is the mute. Not while the screens' plan says «off»,
nor in the five minutes after it lit them («Т-13a», P-143 D8): a tablet under
Fully may not beat in the dark, and that is not a fault.

Only inside `STATION_WATCH_HOURS`, Monday to Saturday. A PC switched off at the
end of the day is not a fault, and the plant has no setting for when the last
shift ends to read: 06:00 is `production_service.SHIFT_STARTS_HOUR` and 19:00 is
that end with an hour of slack. «ТГ-1» reads the same window as the plant's
working hours (`seat_notice`).
"""

import html
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from core.logger import logger
from core.permissions import Permission
from core.timeutils import KYIV_TZ
from database.config import AsyncSessionLocal
from database.models import PrintAgent, StationTablet, Workplace
from services import tablet_screen
from services.device_inventory import Notice, deliver, tables_of
from services.print_agent_service import pc_name
from services.station_tablets import tablet_name

# Five minutes: twelve missed polls. A PC rebooting after an update is back in
# two; one that is still silent after five is somebody's errand.
STATION_OFFLINE_AFTER_SECONDS = 300
# Kyiv hours, [start, end): 06:00 up to 18:59.
STATION_WATCH_HOURS = (6, 19)
# Monday..Saturday by `datetime.weekday()`; Sunday the plant does not work.
STATION_WATCH_WEEKDAYS = range(0, 6)


def in_watch_hours(now: datetime) -> bool:
    local = now.astimezone(KYIV_TZ)
    start, end = STATION_WATCH_HOURS
    return local.weekday() in STATION_WATCH_WEEKDAYS and start <= local.hour < end


def silent_since(seen: datetime, now: datetime) -> str:
    """«09:53» for a silence that began today, «01.11 о 09:53» for an earlier day.

    The watch sleeps on Sunday and overnight, so its first minute of a morning
    reports what went quiet before it: on 02.11.2026 Monday's 06:00 message said
    «з 10:15» about Sunday and read as this morning's outage. The same words as
    the panel's `kyivDayClock`, so one machine is not described two ways.
    """
    local = seen.astimezone(KYIV_TZ)
    if local.date() == now.astimezone(KYIV_TZ).date():
        return local.strftime("%H:%M")
    return local.strftime("%d.%m о %H:%M")


async def watch_stations(now: datetime | None = None) -> int:
    """Tell the floor about every PC and tablet that has just gone silent. Returns how many."""
    now = now or datetime.now(UTC)
    if not in_watch_hours(now):
        return 0
    cutoff = now - timedelta(seconds=STATION_OFFLINE_AFTER_SECONDS)
    async with AsyncSessionLocal() as db:
        # «Т-13a», P-143 D8: a tablet told to be dark is not «не на зв'язку».
        # Nothing is stamped while the floor is dark, so a tablet still silent
        # five minutes after its screen lit is told then.
        tablets = (
            []
            if await tablet_screen.told_dark(db, now)
            else list(
                (
                    await db.execute(
                        select(StationTablet).where(
                            StationTablet.offline_notified_at.is_(None),
                            StationTablet.last_seen_at < cutoff,
                        )
                    )
                ).scalars()
            )
        )
        # P-143a: a manual «on» outside the hours reaches no unproven Fully
        # tablet -- it stays dark until its own clock and is not silent.
        if tablets and await tablet_screen.schedule_dark(db, now):
            tablets = [t for t in tablets if tablet_screen.can_light(t)]
        silent = list(
            (
                await db.execute(
                    select(PrintAgent).where(
                        PrintAgent.key_hash.is_not(None),
                        PrintAgent.revoked_at.is_(None),
                        PrintAgent.offline_notified_at.is_(None),
                        PrintAgent.last_seen_at.is_not(None),
                        PrintAgent.last_seen_at < cutoff,
                    )
                )
            ).scalars()
        )
        if not silent and not tablets:
            return 0
        notices: list[Notice] = []
        for agent in silent:
            agent.offline_notified_at = now
            tables = await tables_of(db, agent)
            table_note = (
                f" (стіл {', '.join(f'«{html.escape(t.label_uk)}»' for t in tables)})"
                if tables
                else ""
            )
            seen = silent_since(agent.last_seen_at or now, now)
            notices.append(
                Notice(
                    code="station_offline",
                    audience=Permission.MANAGE_SYSTEM,
                    text=(
                        f"<b>ПК «{html.escape(pc_name(agent))}»{table_note} не на зв'язку "
                        f"з {seen}</b>\nПеревірте живлення і мережу."
                    ),
                )
            )
        for tablet in tablets:
            tablet.offline_notified_at = now
            table = (
                await db.get(Workplace, tablet.workplace_id)
                if tablet.workplace_id is not None
                else None
            )
            table_note = f" (стіл «{html.escape(table.label_uk)}»)" if table is not None else ""
            seen = silent_since(tablet.last_seen_at, now)
            notices.append(
                Notice(
                    code="station_offline",
                    audience=Permission.MANAGE_SYSTEM,
                    text=(
                        f"<b>Планшет «{html.escape(tablet_name(tablet))}»{table_note} не на "
                        f"зв'язку з {seen}</b>\nПеревірте живлення і Wi-Fi."
                    ),
                )
            )
        await db.commit()
        await deliver(db, notices)
    logger.warning("[ПРИСТРОЇ] Не на зв'язку: ПК %s, планшетів %s", len(silent), len(tablets))
    from services.ws_manager import manager

    await manager.notify_dashboard("devices")
    return len(silent) + len(tablets)
