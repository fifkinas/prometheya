"""«Ваш стіл на сьогодні»: one Telegram message naming today's table («ТГ-1», P-65).

A person with a linked chat and a seat in today's plan is told the table once,
`seat_notice_minutes` before `shift_start`, and again when the plan moves them.
No seat, no message; no chat, no message; there is no way to switch it off
(the owner's answer to «В-85», 05.11.2026). `tg_chat_id` alone decides who has a
chat: `tg_bound_device_id` is NULL for every chat from before that column, so
requiring it would silence the plant.

**The pass.** Every minute, and it asks one question per person: is the table in
today's plan the table this person was last told? So the time is a threshold and
not a moment: a seat saved after `start − N` is told by the next pass as a first
message, and a backend that was restarting at 08:15 tells everybody at 08:16.

**What is remembered.** `tg:seat:{worker}:{date}` holds the table last told. The
key is written before the send and handed back if the send fails, so a restart
in the middle of a pass repeats nothing, which the design asks for; what that
costs is one message that may be lost if the process dies inside that one send.

**A failed send** is not told, and is tried `MAX_SEND_TRIES` times per person and
table, `RETRY_PAUSE_SECONDS` apart (`tg:seat:try:{worker}:{date}:{table}`), and
then given up for that table: a chat Telegram refuses would otherwise be asked
every minute of the day. A chat that blocked the bot unbinds itself in
`telegram_service`, so it leaves the list on its own.

**A change settles first** («ТГ-1b», P-73). A person dragged across the board
used to get one message a minute. A changed table is told only when two passes
in a row see it: `tg:seat:seen:{worker}:{date}` holds the table the last pass
saw, written for everybody on the list every pass, and the change goes when it
equals this pass's table. The first message of the day waits for nothing, and a
person taken off the board mid-drag is never told the table they passed through.

**Absent today, not told** (P-73). A row of today's attendance with
`is_present = false` silences the first message and the change alike, whoever
wrote it: the foreman's mark or the person's own. A future day cannot be marked
(`director_attendance`), so a person on leave hears the morning message until
somebody marks the day; an absence calendar would cure that and is not designed.

**Unseated after being told:** nothing is sent, and the key keeps the table. A
re-seat at that table says nothing, because the person already knows it; a seat
at another table is «змінено», because the table they know is no longer theirs.

**When.** `station_watch.in_watch_hours` is the plant's one rule for its working
time, and both limits come from it: Monday to Saturday (the repo has no holiday
calendar) and 06:00 to 18:59, past which a plan saved late tells nobody. Redis
down sends nothing at all, as `idle_watch` does: without the key every pass would
repeat the whole list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.logger import logger
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ, now_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    AdminActionLog,
    Attendance,
    ProductionSettings,
    Shift,
    Worker,
    Workplace,
)
from services import day_plan, telegram_service
from services.production_service import JOURNAL_ACTION, ensure_settings
from services.station_watch import STATION_WATCH_HOURS, in_watch_hours

KEY_PREFIX = "tg:seat"
# The key outlives its day by a margin; its date ends its use at midnight.
KEY_SECONDS = 2 * 86_400

MAX_SEND_TRIES = 3
# Three tries ten minutes apart: an outage of a few minutes loses nobody, and a
# 08:15 message that cannot go is given up by 08:35, before the shift it is about.
RETRY_PAUSE_SECONDS = 600

# The same numbers as `ck_production_settings_seat_notice`.
NOTICE_MIN_MINUTES = 5
NOTICE_MAX_MINUTES = 240
# The same times as `ck_production_settings_shift_start`: the working window of
# `in_watch_hours`, with the message's own time inside it.
EARLIEST = time(STATION_WATCH_HOURS[0], 0)
LATEST_START = time(STATION_WATCH_HOURS[1] - 1, 59)

_HH_MM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")

BAD_TIME = "Початок зміни - час у форматі ГГ:ХХ, наприклад 08:45."
START_OUT_OF_RANGE = "Початок зміни - від 06:00 до 18:59."
MINUTES_OUT_OF_RANGE = (
    f"Повідомляти про стіл можна за {NOTICE_MIN_MINUTES}-{NOTICE_MAX_MINUTES} хвилин "
    "до початку зміни."
)
TOO_EARLY = (
    "За {minutes} хв до {start} - це раніше 06:00, а раніше повідомлення не йдуть. "
    "Зменшіть хвилини або змініть початок зміни."
)


def notice_time(start: time, minutes: int) -> time:
    """The moment of the day the message goes: `start − N`, on the same day by the CHECK."""
    return (datetime.combine(date.min, start) - timedelta(minutes=minutes)).time()


def _clock(moment: time) -> str:
    return moment.strftime("%H:%M")


def schedule_view(settings: ProductionSettings) -> dict[str, Any]:
    """The card on «Система»: the two settings and the time they come to."""
    return {
        "shift_start": _clock(settings.shift_start),
        "seat_notice_minutes": settings.seat_notice_minutes,
        "notice_at": _clock(notice_time(settings.shift_start, settings.seat_notice_minutes)),
    }


async def read_schedule(db: AsyncSession) -> dict[str, Any]:
    return schedule_view(await ensure_settings(db))


async def set_schedule(
    db: AsyncSession, shift_start: str, minutes: int, actor: Worker
) -> dict[str, Any]:
    """Save both settings at once: the window check needs them together.

    The same values saved twice write nothing, as `set_idle_threshold` does.
    """
    if not _HH_MM.fullmatch(shift_start):
        raise ValidationError(BAD_TIME)
    start = time.fromisoformat(shift_start)
    if not EARLIEST <= start <= LATEST_START:
        raise ValidationError(START_OUT_OF_RANGE)
    if not NOTICE_MIN_MINUTES <= minutes <= NOTICE_MAX_MINUTES:
        raise ValidationError(MINUTES_OUT_OF_RANGE)
    if notice_time(start, minutes) < EARLIEST:
        raise ValidationError(TOO_EARLY.format(minutes=minutes, start=shift_start))
    settings = await ensure_settings(db)
    if settings.shift_start != start or settings.seat_notice_minutes != minutes:
        words = (
            f"Початок зміни: {_clock(settings.shift_start)} → {shift_start}; "
            f"повідомлення про стіл: за {settings.seat_notice_minutes} → {minutes} хв"
        )
        settings.shift_start = start
        settings.seat_notice_minutes = minutes
        db.add(
            AdminActionLog(
                admin_name=actor.full_name, action_type=JOURNAL_ACTION, description=words
            )
        )
        await db.commit()
    return schedule_view(settings)


@dataclass(frozen=True)
class Notice:
    """One person's seat, ready to send: the two sentences differ only by the table's news."""

    worker_id: int
    workplace_id: int
    chat_id: str
    first: str
    changed: str


def given_name(full_name: str) -> str:
    """The second word of «Прізвище Ім'я»; a card with one word says that word."""
    words = full_name.split()
    return words[1] if len(words) > 1 else "".join(words)


def _place(label: str, seat: day_plan.Seat, author: str | None) -> str:
    """The table, its zone and room, and who seated the person; a part nobody knows is left out."""
    escape = telegram_service.escape_html
    around = ", ".join(escape(word) for word in (seat.zone, seat.room) if word)
    where = f"«{escape(label)}»" + (f" ({around})" if around else "")
    who = f" Посадив(ла): {escape(author)}." if author else ""
    return f"{where}.{who}"


def first_message(name: str, label: str, seat: day_plan.Seat, author: str | None) -> str:
    escape = telegram_service.escape_html
    return f"{escape(name)}, сьогодні ваш стіл - {_place(label, seat, author)}"


def changed_message(label: str, seat: day_plan.Seat, author: str | None) -> str:
    return f"Ваш стіл змінено: тепер {_place(label, seat, author)}"


async def _absent_today(db: AsyncSession, today: date, people: set[int]) -> set[int]:
    """Who of `people` today's attendance marks absent, in any foreman's shift, by any reason.

    One mark is enough, as in the payroll merge's default (`core/timesheet`): one
    foreman's «Відгул» settles the day whatever another one says. No row, or a
    row that says present, is not an absence.
    """
    if not people:
        return set()
    rows = await db.execute(
        select(Attendance.worker_id)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(
            Shift.date == today,
            Attendance.worker_id.in_(people),
            Attendance.is_present.is_(False),
        )
        .distinct()
    )
    return {worker_id for worker_id in rows.scalars().all() if worker_id is not None}


async def _notices(db: AsyncSession, today: date) -> list[Notice]:
    """Today's plan as messages: only people on the floor, with a chat, at a table that is on."""
    _key, items, scheme = await day_plan.effective_plan(db, today)
    named = day_plan.named_people(items)
    if not named:
        return []
    people = (
        await db.execute(
            select(Worker.id, Worker.full_name, Worker.tg_chat_id).where(
                Worker.id.in_(named), Worker.tg_chat_id.isnot(None), *day_plan.on_the_floor()
            )
        )
    ).all()
    chats = {row.id: row for row in people if row.tg_chat_id}
    absent = await _absent_today(db, today, set(chats))
    seats = day_plan.seats_of(items, scheme, set(chats) - absent)
    if not seats:
        return []
    tables = {
        row.id: row.label_uk
        for row in (
            await db.execute(
                select(Workplace.id, Workplace.label_uk).where(
                    Workplace.id.in_({seat.workplace_id for seat in seats}),
                    Workplace.is_active.is_(True),
                )
            )
        ).all()
    }
    # On the floor, so a hidden or archived saver is never named to a worker.
    author_ids = {seat.assigned_by_id for seat in seats if seat.assigned_by_id is not None}
    authors = {
        row.id: row.full_name
        for row in (
            await db.execute(
                select(Worker.id, Worker.full_name).where(
                    Worker.id.in_(author_ids), *day_plan.on_the_floor()
                )
            )
        ).all()
    }
    notices = []
    for seat in seats:
        label = tables.get(seat.workplace_id)
        if label is None:
            continue
        person = chats[seat.worker_id]
        author = authors.get(seat.assigned_by_id) if seat.assigned_by_id is not None else None
        notices.append(
            Notice(
                worker_id=seat.worker_id,
                workplace_id=seat.workplace_id,
                chat_id=person.tg_chat_id,
                first=first_message(given_name(person.full_name), label, seat, author),
                changed=changed_message(label, seat, author),
            )
        )
    return notices


def seat_key(worker_id: int, day: date) -> str:
    return f"{KEY_PREFIX}:{worker_id}:{day.isoformat()}"


def seen_key(worker_id: int, day: date) -> str:
    """The table the last pass saw for this person: a change is told once it is seen twice."""
    return f"{KEY_PREFIX}:seen:{worker_id}:{day.isoformat()}"


def _tries_key(notice: Notice, day: date) -> str:
    return f"{KEY_PREFIX}:try:{notice.worker_id}:{day.isoformat()}:{notice.workplace_id}"


def _word(value: Any) -> str | None:
    return value.decode() if isinstance(value, bytes) else value


def _tries_of(stored: str | None) -> tuple[int, int]:
    """(tries made, the moment the next may go), from `count:epoch`; unreadable counts as none."""
    try:
        count, not_before = (stored or "").split(":")
        return int(count), int(not_before)
    except ValueError:
        return 0, 0


async def _tell(notice: Notice, day: date, tries: int, moment: int) -> bool:
    """Claim the key, send, and hand the key back if the message did not go."""
    key = seat_key(notice.worker_id, day)
    table = str(notice.workplace_id)
    try:
        # SET ... GET: the claim and the previous value are one step, so a second
        # scheduler alive across a deploy cannot send the same message.
        previous = _word(await redis_client.set(key, table, ex=KEY_SECONDS, get=True))
    except Exception as exc:
        logger.warning("[SEAT NOTICE] Redis failed, worker %s not told: %s", notice.worker_id, exc)
        return False
    if previous == table:
        return False
    text = notice.changed if previous else notice.first
    try:
        delivered = await telegram_service.send_message(notice.chat_id, text, context="СТІЛ")
    except Exception as exc:
        logger.error("[SEAT NOTICE] Sending to worker %s raised: %s", notice.worker_id, exc)
        delivered = False
    if delivered:
        return True
    logger.warning(
        "[SEAT NOTICE] Worker %s not told (try %s of %s)",
        notice.worker_id,
        tries + 1,
        MAX_SEND_TRIES,
    )
    try:
        if previous is None:
            await redis_client.delete(key)
        else:
            await redis_client.set(key, previous, ex=KEY_SECONDS)
        await redis_client.set(
            _tries_key(notice, day),
            f"{tries + 1}:{moment + RETRY_PAUSE_SECONDS}",
            ex=KEY_SECONDS,
        )
    except Exception as exc:
        logger.warning("[SEAT NOTICE] Redis failed after a failed send: %s", exc)
    return False


async def _tell_all(notices: list[Notice], day: date, moment: int) -> int:
    if not notices:
        return 0
    try:
        told = await redis_client.mget([seat_key(n.worker_id, day) for n in notices])
        tried = await redis_client.mget([_tries_key(n, day) for n in notices])
        seen = await redis_client.mget([seen_key(n.worker_id, day) for n in notices])
        # Everybody on the list, told or not: a person moved back to the told
        # table and then away again must be seen at the new one twice as well.
        pipe = redis_client.pipeline(transaction=False)
        for notice in notices:
            pipe.set(seen_key(notice.worker_id, day), str(notice.workplace_id), ex=KEY_SECONDS)
        await pipe.execute()
    except Exception as exc:
        logger.warning("[SEAT NOTICE] Redis unavailable, nothing sent this pass: %s", exc)
        return 0
    sent = 0
    for notice, was, try_word, last_seen in zip(notices, told, tried, seen, strict=True):
        table = str(notice.workplace_id)
        if _word(was) == table:
            continue
        # A change waits for the pass that sees the same table again; the first
        # message of the day goes on first sight.
        if was is not None and _word(last_seen) != table:
            continue
        tries, not_before = _tries_of(_word(try_word))
        if tries >= MAX_SEND_TRIES or moment < not_before:
            continue
        if await _tell(notice, day, tries, moment):
            sent += 1
    return sent


async def _due(db: AsyncSession, local: datetime) -> list[Notice]:
    """The pass's list, or nothing before today's `start − N`."""
    settings = await ensure_settings(db)
    if local.time() < notice_time(settings.shift_start, settings.seat_notice_minutes):
        return []
    return await _notices(db, local.date())


async def notify_seats(db: AsyncSession | None = None, now: datetime | None = None) -> int:
    """The minute pass. Returns how many messages went out.

    Re-raises after logging (invariant 22): a pass that dies quietly reads, on the
    floor, exactly like a morning when nobody has a table. The sends run past the
    session: a Telegram outage must not hold a database connection for its retries.
    """
    moment = now or now_kyiv()
    local = moment.astimezone(KYIV_TZ)
    if not in_watch_hours(local):
        return 0
    try:
        if db is not None:
            notices = await _due(db, local)
        else:
            async with AsyncSessionLocal() as session:
                notices = await _due(session, local)
        return await _tell_all(notices, local.date(), int(local.timestamp()))
    except Exception as exc:
        logger.error("[SEAT NOTICE] The pass failed: %s", exc, exc_info=True)
        raise
