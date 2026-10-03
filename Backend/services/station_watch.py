"""The station PC that went silent in shift hours («С-2», 27.09.2026).

Run by the minute pulse (`heartbeat.pulse`). An enrolled, unrevoked PC that
has not polled for `STATION_OFFLINE_AFTER_SECONDS` is told to whoever runs the
floor -- once per silence: `offline_notified_at` is stamped here and cleared
by the PC's next poll, and the return is not a message, the panel shows it.

A table tablet («Т-2b») is watched by the same rule against its last beat, and
told by the same kind with «планшет» in the sentence: the person who goes to
look is the same, and so is the mute.

Only inside `STATION_WATCH_HOURS`, Monday to Saturday. A PC switched off at the
end of the day is not a fault, and the plant has no shift-hours setting to
read -- `production_service.SHIFT_STARTS_HOUR = 6` is the only number there is,
and 19:00 is the last shift's end with an hour of slack.
"""

import html
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from core.logger import logger
from core.permissions import Permission
from core.timeutils import KYIV_TZ
from database.config import AsyncSessionLocal
from database.models import PrintAgent, StationTablet, Workplace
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


async def watch_stations(now: datetime | None = None) -> int:
    """Tell the floor about every PC and tablet that has just gone silent. Returns how many."""
    now = now or datetime.now(UTC)
    if not in_watch_hours(now):
        return 0
    cutoff = now - timedelta(seconds=STATION_OFFLINE_AFTER_SECONDS)
    async with AsyncSessionLocal() as db:
        tablets = list(
            (
                await db.execute(
                    select(StationTablet).where(
                        StationTablet.offline_notified_at.is_(None),
                        StationTablet.last_seen_at < cutoff,
                    )
                )
            ).scalars()
        )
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
            seen = (agent.last_seen_at or now).astimezone(KYIV_TZ).strftime("%H:%M")
            notices.append(
                Notice(
                    code="station_offline",
                    audience=Permission.MANAGE_PRODUCTION,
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
            seen = tablet.last_seen_at.astimezone(KYIV_TZ).strftime("%H:%M")
            notices.append(
                Notice(
                    code="station_offline",
                    audience=Permission.MANAGE_PRODUCTION,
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
