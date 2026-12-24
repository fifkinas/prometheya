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

«И-14» (P-172, 27.11.2026): at 18:10 a tablet was told «не на зв'язку з 18:05»
while the server itself had been off its Wi-Fi 18:05:13 → 18:10:23. A device is
now told only with proof that the hall could reach the server meanwhile:

* two witnesses, kept in the process and updated every minute, also outside the
  watch hours -- the ear (`_heard_since`: since when some device has reached
  the server without a gap over `EAR_GAP_SECONDS`) and the uplink
  (`uplink.uplink_since`: since when the server reaches the outside). After a
  restart both start «now», which gives every device three quiet minutes;
* proof A -- somebody is heard and the ear is `SETTLE_SECONDS` old (every
  device had its chance to return); proof B -- nobody is heard and the uplink
  has answered for the whole silence plus `SETTLE_SECONDS`; and in both the
  uplink answers this minute, so the message can leave. Otherwise nothing is
  stamped and the next minute looks again;
* devices whose last contacts lie within `GROUP_WINDOW_SECONDS` of each other
  are one event and one message; a single device keeps its two sentences;
* the stamp follows the send (`deliver_now`): a message no chat took leaves the
  devices unstamped, and the next minute tries again.
"""

import html
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.permissions import Permission
from core.plural import plural
from core.timeutils import KYIV_TZ, now_kyiv, to_kyiv

# «ПГ-1»: the helper moved to `core.timeutils` so the printer sentences can read
# it; the old name stays importable for the callers and tests that use it.
from core.timeutils import kyiv_day_clock as silent_since
from database.config import AsyncSessionLocal
from database.models import PrintAgent, StationTablet, Workplace
from services import tablet_screen, uplink
from services.device_inventory import Notice, deliver_now, tables_of
from services.print_agent_service import pc_name
from services.station_tablets import tablet_name

# Five minutes: twelve missed polls. A PC rebooting after an update is back in
# two; one that is still silent after five is somebody's errand.
STATION_OFFLINE_AFTER_SECONDS = 300
# Kyiv hours, [start, end): 06:00 up to 18:59.
STATION_WATCH_HOURS = (6, 19)
# Monday..Saturday by `datetime.weekday()`; Sunday the plant does not work.
STATION_WATCH_WEEKDAYS = range(0, 6)

# «И-14», P-172 D3. A tablet beats every 60 s and a PC polls every 25 s
# (backoff at most 30 s): a hall whose newest contact is older than 90 s is
# not being heard.
EAR_GAP_SECONDS = 90
# Three tablet beats, seven PC polls: after the hall has been heard this long,
# every device that could return has returned.
SETTLE_SECONDS = 180
# P-172 D4: devices whose last contacts lie this close fell silent together.
GROUP_WINDOW_SECONDS = 120
# The group message names this many devices, then «і ще {k}».
GROUP_LIST_MAX = 6

# Since when the hall has reached the server without a gap over EAR_GAP_SECONDS;
# None while nobody is heard and before this process's first look.
_heard_since: datetime | None = None


def _reset_witness() -> None:
    """For tests: forget what this process has heard."""
    global _heard_since
    _heard_since = None


def heard_since() -> datetime | None:
    return _heard_since


def in_watch_hours(now: datetime) -> bool:
    local = now.astimezone(KYIV_TZ)
    start, end = STATION_WATCH_HOURS
    return local.weekday() in STATION_WATCH_WEEKDAYS and start <= local.hour < end


def _listen(newest: datetime | None, now: datetime) -> bool:
    """Update the ear from the hall's newest contact; True while somebody is heard."""
    global _heard_since
    heard = newest is not None and (now - to_kyiv(newest)).total_seconds() <= EAR_GAP_SECONDS
    if not heard:
        _heard_since = None
    elif _heard_since is None:
        _heard_since = now
    return heard


def _may_tell(heard: bool, now: datetime) -> bool:
    """P-172 D3: proof that the hall could reach the server, and the message can leave."""
    if not uplink.is_up():
        return False
    settle = timedelta(seconds=SETTLE_SECONDS)
    if heard:
        return _heard_since is not None and now - _heard_since >= settle
    since = uplink.uplink_since()
    silence = timedelta(seconds=STATION_OFFLINE_AFTER_SECONDS)
    return since is not None and now - since >= silence + settle


class _Silent:
    """One device the watch would tell about: its row, its words, its last contact."""

    def __init__(self, row: PrintAgent | StationTablet, seen: datetime, single: str, item: str):
        self.row = row
        self.seen = seen
        self.single = single
        self.item = item


def _groups(silent: list[_Silent]) -> list[list[_Silent]]:
    """P-172 D4: oldest first, each group anchored at its first device's last contact."""
    window = timedelta(seconds=GROUP_WINDOW_SECONDS)
    groups: list[list[_Silent]] = []
    for device in sorted(silent, key=lambda d: d.seen):
        if groups and device.seen - groups[-1][0].seen <= window:
            groups[-1].append(device)
        else:
            groups.append([device])
    return groups


def _group_text(group: list[_Silent], now: datetime) -> str:
    n = len(group)
    named = ", ".join(d.item for d in group[:GROUP_LIST_MAX])
    if n > GROUP_LIST_MAX:
        named += f" і ще {n - GROUP_LIST_MAX}"
    seen = to_kyiv(group[0].seen)
    at = f"о {seen:%H:%M}" if seen.date() == to_kyiv(now).date() else silent_since(seen, now)
    # The plan's «{n} пристроїв» agrees with its number: «2 пристрої», «5 пристроїв».
    devices = plural(n, "пристрій", "пристрої", "пристроїв")
    return (
        f"Одночасно замовкли {n} {devices} ({at}): {named}. Схоже на спільну причину - "
        "Wi-Fi цеху, роутер або живлення. Перевірте їх, а не кожен пристрій окремо."
    )


async def watch_stations(now: datetime | None = None) -> int:
    """Tell the floor about every PC and tablet that has just gone silent. Returns how many."""
    now = to_kyiv(now) if now is not None else now_kyiv()
    cutoff = now - timedelta(seconds=STATION_OFFLINE_AFTER_SECONDS)
    async with AsyncSessionLocal() as db:
        # The ear is read every minute, also outside the watch hours: the
        # first minute of the day must not start it from nothing.
        newest_pc = (
            await db.execute(
                select(func.max(PrintAgent.last_seen_at)).where(
                    PrintAgent.key_hash.is_not(None), PrintAgent.revoked_at.is_(None)
                )
            )
        ).scalar()
        newest_tablet = (await db.execute(select(func.max(StationTablet.last_seen_at)))).scalar()
        contacts = [to_kyiv(t) for t in (newest_pc, newest_tablet) if t is not None]
        heard = _listen(max(contacts) if contacts else None, now)
        if not in_watch_hours(now):
            return 0
        # «Т-13a», P-143 D8: a tablet told to be dark is not «не на зв'язку».
        # Nothing is stamped while the floor is dark, so a tablet still silent
        # five minutes after its screen lit is told then.
        tablets = (
            []
            if await tablet_screen.told_dark(db, now)
            else list(
                (
                    await db.execute(
                        select(StationTablet)
                        .where(
                            StationTablet.offline_notified_at.is_(None),
                            StationTablet.last_seen_at < cutoff,
                        )
                        .order_by(StationTablet.id)
                    )
                ).scalars()
            )
        )
        # P-143a: a manual «on» outside the hours reaches no unproven Fully
        # tablet -- it stays dark until its own clock and is not silent.
        if tablets and await tablet_screen.schedule_dark(db, now):
            tablets = [t for t in tablets if tablet_screen.can_light(t)]
        pcs = list(
            (
                await db.execute(
                    # By id: devices silent since the same second are named in
                    # one order, not in whatever order the rows lie on disk.
                    select(PrintAgent)
                    .where(
                        PrintAgent.key_hash.is_not(None),
                        PrintAgent.revoked_at.is_(None),
                        PrintAgent.offline_notified_at.is_(None),
                        PrintAgent.last_seen_at.is_not(None),
                        PrintAgent.last_seen_at < cutoff,
                    )
                    .order_by(PrintAgent.id)
                )
            ).scalars()
        )
        if not pcs and not tablets:
            return 0
        if not _may_tell(heard, now):
            logger.info(
                "[ПРИСТРОЇ] Not telling %s silent device(s): no proof the hall reached the server",
                len(pcs) + len(tablets),
            )
            return 0

        silent: list[_Silent] = []
        for agent in pcs:
            tables = await tables_of(db, agent)
            labels = ", ".join(f"«{html.escape(t.label_uk)}»" for t in tables)
            table_note = f" (стіл {labels})" if tables else ""
            name = html.escape(pc_name(agent))
            seen = silent_since(agent.last_seen_at or now, now)
            silent.append(
                _Silent(
                    agent,
                    to_kyiv(agent.last_seen_at or now),
                    f"<b>ПК «{name}»{table_note} не на зв'язку "
                    f"з {seen}</b>\nПеревірте живлення і мережу.",
                    f"ПК «{name}»{table_note}",
                )
            )
        for tablet in tablets:
            table = (
                await db.get(Workplace, tablet.workplace_id)
                if tablet.workplace_id is not None
                else None
            )
            table_note = f" (стіл «{html.escape(table.label_uk)}»)" if table is not None else ""
            name = html.escape(tablet_name(tablet))
            seen = silent_since(tablet.last_seen_at, now)
            silent.append(
                _Silent(
                    tablet,
                    to_kyiv(tablet.last_seen_at),
                    f"<b>Планшет «{name}»{table_note} не на "
                    f"зв'язку з {seen}</b>\nПеревірте живлення і Wi-Fi.",
                    f"планшет «{name}»{table_note}",
                )
            )

        # A device still on its way to the threshold, whose last contact lies
        # within the window of a silent one, holds that one back: it joins the
        # group when it crosses, or the silent one is told alone if it returns.
        # Bounded by the window: at most two minutes of waiting.
        settling = await _settling(db, now, cutoff)
        told = 0
        for group in _groups(silent):
            window = timedelta(seconds=GROUP_WINDOW_SECONDS)
            if any(s - group[0].seen <= window for s in settling):
                continue
            text = group[0].single if len(group) == 1 else _group_text(group, now)
            notice = Notice(code="station_offline", audience=Permission.MANAGE_SYSTEM, text=text)
            if not await deliver_now(db, notice):
                logger.warning("[ПРИСТРОЇ] No chat took the message; the next minute tries again")
                continue
            for device in group:
                device.row.offline_notified_at = now
            told += len(group)
        await db.commit()
    if not told:
        return 0
    logger.warning("[ПРИСТРОЇ] Не на зв'язку: пристроїв %s", told)
    from services.ws_manager import manager

    await manager.notify_dashboard("devices")
    return told


async def _settling(db: AsyncSession, now: datetime, cutoff: datetime) -> list[datetime]:
    """Last contacts of the devices silent past the ear's gap but not yet past the threshold."""
    gap = now - timedelta(seconds=EAR_GAP_SECONDS)
    pcs = (
        await db.execute(
            select(PrintAgent.last_seen_at).where(
                PrintAgent.key_hash.is_not(None),
                PrintAgent.revoked_at.is_(None),
                PrintAgent.offline_notified_at.is_(None),
                PrintAgent.last_seen_at >= cutoff,
                PrintAgent.last_seen_at < gap,
            )
        )
    ).scalars()
    tablets = (
        await db.execute(
            select(StationTablet.last_seen_at).where(
                StationTablet.offline_notified_at.is_(None),
                StationTablet.last_seen_at >= cutoff,
                StationTablet.last_seen_at < gap,
            )
        )
    ).scalars()
    return [to_kyiv(t) for t in (*pcs, *tablets) if t is not None]
