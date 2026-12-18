"""Who has gone quiet at a table («Р-18», owner 20.09.2026).

The owner asked for a notice when somebody bound to a table stops working,
and added «может проще». This is the simplest true signal the floor already
records: a person holds a table and has scanned nothing there for longer than
`production_settings.idle_after_minutes` (two hours by default, set in
«Столи»). No norm rate, no tempo -- a slow article would fire a rate rule on
its first day, and the tempo numbers belong to «П-6» once the scans exist.

Once per crossing. A key per binding and per «since» moment -- the later of
the bind and the last scan -- is set in Redis with NX; the notice goes out only
for keys this pass created. The same person idle at 10:00 and still idle at
10:15 is told about once; the same person who scans at 11:00 and stops again
is a new crossing and is told about again. Redis down means nothing is sent
at all: without the key every quarter hour would repeat the whole list, and
a notice that arrives four times an hour teaches foremen to mute it.

**Inside the shift, outside the breaks** («АВ-2», P-78). The silence is
`production_service.idle_minutes`: every break pauses it and nothing counts
before the day's `shift_start`, so a lunch is never a line. The pass sends
nothing outside `station_watch.in_watch_hours` -- Monday to Saturday,
06:00-18:59, the plant's week -- although the cron keeps 06-22: Sunday and
the evening are silent. Each crossing told adds to the day's counter
`idle_notice:count:{day}`, which the evening digest reads («АВ-3»).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.permissions import Permission
from core.redis_client import redis_client
from core.security import permissions_for
from core.timeutils import now_kyiv, to_kyiv
from database.config import AsyncSessionLocal
from database.models import Worker
from services.foreman_service import print_reach_of, reaches
from services.notification_prefs import filter_chats
from services.production_service import IdleSeat, idle_seats
from services.role_service import workers_with_permission
from services.station_watch import in_watch_hours
from services.telegram_service import escape_html, notify_chats

KIND = "worker_idle"
# A day: a binding cannot outlive the 23:50 close, so a key never needs to.
_KEY_TTL_SECONDS = 86400
# Eight days, not seven: Monday 08:00 reads the week before, and last Monday's
# counter must still be there after its last 06:15 increment.
_COUNT_TTL_SECONDS = 8 * 86400


def count_key(day_iso: str) -> str:
    """The day's tally of crossings told -- the digest's «Простої» («АВ-3»)."""
    return f"idle_notice:count:{day_iso}"


def idle_text(minutes: int) -> str:
    """«45 хв», «2 год», «3 год 20 хв» -- how long, the way a foreman says it."""
    hours, rest = divmod(max(minutes, 0), 60)
    if hours == 0:
        return f"{rest} хв"
    return f"{hours} год {rest} хв" if rest else f"{hours} год"


def _key(seat: IdleSeat) -> str:
    return f"idle_notice:{seat.binding_id}:{int(seat.since.timestamp())}"


async def _first_time(seats: list[IdleSeat]) -> list[IdleSeat] | None:
    """The seats nobody was told about yet, or None when Redis cannot say."""
    fresh = []
    try:
        for seat in seats:
            if await redis_client.set(_key(seat), "1", nx=True, ex=_KEY_TTL_SECONDS):
                fresh.append(seat)
    except Exception as exc:
        logger.warning(f"[ПРОСТІЙ] Redis недоступний, сповіщення пропущено: {exc}")
        return None
    return fresh


async def _audience(db: AsyncSession) -> list[Worker]:
    """Whoever may submit a report or runs production, each person once."""
    people: dict[int, Worker] = {}
    for permission in (Permission.SUBMIT_REPORTS, Permission.MANAGE_PRODUCTION):
        for person in await workers_with_permission(db, permission):
            people.setdefault(person.id, person)
    return list(people.values())


async def _seats_for(db: AsyncSession, person: Worker, seats: list[IdleSeat]) -> list[IdleSeat]:
    """The idle seats this person should hear about -- never their own.

    A MANAGE_PRODUCTION holder runs the floor and hears about all of it; a
    senior hears about his trade, by the same `reaches` his print picker uses,
    so the two screens never disagree about whose people these are.
    """
    others = [seat for seat in seats if seat.worker.id != person.id]
    if not others:
        return []
    if Permission.MANAGE_PRODUCTION in permissions_for(person):
        return others
    reach, own_posts = await print_reach_of(db, person)
    return [seat for seat in others if reaches(person, seat.worker, reach, own_posts)]


def _clock(moment: datetime) -> str:
    return to_kyiv(moment).strftime("%H:%M")


def _line(seat: IdleSeat) -> str:
    """One person's line: who, which table, how long, and the last scan with its article."""
    head = (
        f"• {escape_html(seat.worker.full_name)} за столом "
        f"«{escape_html(seat.workplace.label_uk)}»: {idle_text(seat.minutes)} без сканувань "
        "(перерви не рахую)."
    )
    if seat.last_scan is None:
        return f"{head} Від посадки о {_clock(seat.since)} сканів не було."
    article = f", {escape_html(seat.article)}" if seat.article else ""
    return f"{head} Останній скан: {_clock(seat.last_scan)}{article}."


async def _count(day_iso: str, told: int) -> None:
    try:
        key = count_key(day_iso)
        await redis_client.incrby(key, told)
        await redis_client.expire(key, _COUNT_TTL_SECONDS)
    except Exception as exc:
        logger.warning(f"[ПРОСТІЙ] Лічильник дня не оновлено: {exc}")


def _message(seats: list[IdleSeat], threshold: int) -> str:
    lines = "\n".join(_line(seat) for seat in seats)
    return (
        "<b>ПРОСТІЙ ЗА СТОЛОМ</b>\n\n"
        f"{lines}\n\n"
        "Перевірте, чи людина на місці. Якщо стіл уже вільний - звільніть його "
        "в панелі: «Столи» → «Звільнити».\n"
        f"<i>Поріг простою - {idle_text(threshold)}.</i>"
    )


async def _notify(db: AsyncSession, now: datetime) -> int:
    if not in_watch_hours(now):
        return 0
    threshold, seats = await idle_seats(db, now)
    if not seats:
        return 0
    fresh = await _first_time(seats)
    if not fresh:
        return 0
    await _count(to_kyiv(now).date().isoformat(), len(fresh))
    for person in await _audience(db):
        mine = await _seats_for(db, person, fresh)
        if not mine:
            continue
        chats = await filter_chats(db, KIND, [person])
        if chats:
            await notify_chats(chats, _message(mine, threshold))
    return len(fresh)


async def notify_idle_workers(db: AsyncSession | None = None, now: datetime | None = None) -> int:
    """The quarter-hour pass. Returns how many new crossings it found.

    Re-raises after logging (invariant 22): a watch that dies quietly reads,
    on the floor, exactly like a floor where nobody is idle.
    """
    moment = now or now_kyiv()
    if db is not None:
        return await _notify(db, moment)
    async with AsyncSessionLocal() as session:
        try:
            return await _notify(session, moment)
        except Exception as exc:
            logger.error(f"[ПРОСТІЙ] Перевірка простою впала: {exc}", exc_info=True)
            raise
