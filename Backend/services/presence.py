"""A person's day at the plant from the door's events («ХК-6», design §2 and §4).

**The arithmetic** -- `compute_day(events, breaks, today)`, pure:

  * the day is the Kyiv calendar date of the events (decision D2; the plant has
    no night shift -- a 04:00 cut would be one constant here);
  * `first_in` is the earliest event, `last_out` the latest when the day has two
    or more, whatever their directions (D3: no in/out pairing in v1 -- one
    missed scan would flip every pair after it; the directions are stored and
    shown, and pairing becomes «ХК-6b» once the terminal is known to report them);
  * the span in whole minutes; the breaks in force that date and weekday and
    `deducted`, each counted for its overlap with [first in, last out];
    `net = max(0, span − breaks)`;
  * one event: no span, `at_work` while the day is today, `no_exit` once it has
    passed; two or more: `closed`, except today when the last event is
    known to be an entry.

**The record** -- `presence_days`, recomputed as a target (invariant 7), never
incremented: `recompute_days(db, pairs)` upserts with ON CONFLICT (worker, day)
DO UPDATE; `recompute_range(db, since, until)` serves the nightly job
`presence_recompute` (00:25, the last three days: late events and the
`no_exit` flip) and a breaks change (today onward only -- a break retired today
never rewrites yesterday).

**The reads** -- the «Прохідна» tab, the dossier's days, the board's card line
and the Hik card's `door_summary`.

The door never writes `attendances.hours` (D6): the net time stands beside the
foreman's mark, read-only.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Protocol, TypeVar

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.observability import report as report_exception
from core.redis_client import redis_get_str
from core.schemas import post_label
from core.timesheet import consolidate_attendance
from core.timeutils import EPOCH, KYIV_TZ, as_aware, now_kyiv, start_of_day_kyiv, today_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    Attendance,
    DoorEvent,
    PresenceDay,
    Shift,
    WorkBreak,
    Worker,
)
from services import merge_settings
from services.spec_order import spec_priority_map, spec_rank, worker_sort_key

AT_WORK = "at_work"
CLOSED = "closed"
NO_EXIT = "no_exit"
STATUSES = (AT_WORK, CLOSED, NO_EXIT)

# How many days back the nightly job recomputes.
NIGHTLY_DAYS = 3
# The upsert and the event read go in chunks of this many.
CHUNK = 500
# The webhook's secret, read for «налаштовано» only -- never its value.
WEBHOOK_SECRET_ENV = "HIK_WEBHOOK_SECRET"  # noqa: S105 — the variable's name
# Where the poll job leaves its last state (`door_ingest.POLL_STATE_KEY`).
POLL_STATE_KEY = "hik:events:poll"
# The day line's events, at most this many per person.
EVENTS_PER_ROW = 50


# ===========================================================================
# The arithmetic
# ===========================================================================


@dataclass(frozen=True)
class EventPoint:
    """One event as the arithmetic sees it: when, and which way when known."""

    occurred_at: datetime
    direction: str = "unknown"


@dataclass(frozen=True)
class BreakRule:
    """One row of `work_breaks`, as the arithmetic reads it."""

    starts: time
    ends: time
    days_mask: int = 127
    deducted: bool = True
    valid_from: date = date(2000, 1, 1)
    retired_on: date | None = None
    name: str = ""

    def in_force(self, day: date) -> bool:
        """In force on that date and that weekday (Mon = bit 1 … Sun = bit 64)."""
        return (
            self.valid_from <= day
            and (self.retired_on is None or self.retired_on > day)
            and bool(self.days_mask & weekday_bit(day))
        )

    @property
    def minutes(self) -> int:
        return (self.ends.hour * 60 + self.ends.minute) - (
            self.starts.hour * 60 + self.starts.minute
        )


@dataclass(frozen=True)
class Day:
    """What one person's day comes to -- a `presence_days` row before it is one."""

    day: date
    first_in: datetime
    last_out: datetime | None
    events_count: int
    span_minutes: int | None
    break_minutes: int | None
    net_minutes: int | None
    status: str


def weekday_bit(day: date) -> int:
    return 1 << day.weekday()


def kyiv_day(moment: datetime) -> date:
    return as_aware(moment).astimezone(KYIV_TZ).date()


def break_rule(row: WorkBreak) -> BreakRule:
    return BreakRule(
        starts=row.starts,
        ends=row.ends,
        days_mask=int(row.days_mask),
        deducted=bool(row.deducted),
        valid_from=row.valid_from,
        retired_on=row.retired_on,
        name=row.name,
    )


def merged_spans(
    breaks: Iterable[BreakRule], day: date, *, deducted_only: bool
) -> list[tuple[time, time]]:
    """The breaks in force that day as disjoint spans, overlaps and duplicates merged.

    Two rows covering the same minutes (a duplicate, or 12:00–12:40 beside
    12:30–12:50) take those minutes once: the «ХК-7» review found them taken
    twice.
    """
    spans = sorted(
        (rule.starts, rule.ends)
        for rule in breaks
        if rule.in_force(day) and (rule.deducted or not deducted_only)
    )
    merged: list[tuple[time, time]] = []
    for starts, ends in spans:
        if merged and starts <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], ends))
        else:
            merged.append((starts, ends))
    return merged


def _span_minutes(starts: time, ends: time) -> int:
    return (ends.hour * 60 + ends.minute) - (starts.hour * 60 + starts.minute)


def _overlap_seconds(lo: datetime, hi: datetime, span: tuple[time, time], day: date) -> float:
    start = datetime.combine(day, span[0], tzinfo=KYIV_TZ)
    end = datetime.combine(day, span[1], tzinfo=KYIV_TZ)
    return max(0.0, (min(hi, end) - max(lo, start)).total_seconds())


def seconds_in_breaks(lo: datetime, hi: datetime, breaks: Sequence[BreakRule]) -> float:
    """The seconds of `[lo, hi)` that fall inside a break, every break («АВ-2»).

    Deducted or not: a paid break pauses the idle clock as surely as lunch does,
    because nobody is expected to scan in it. Each Kyiv day the range touches is
    cut by that day's own merged spans, so a weekday-only break pauses only its
    weekdays and two overlapping rows take their minutes once.
    """
    if hi <= lo:
        return 0.0
    total = 0.0
    day, last = kyiv_day(lo), kyiv_day(hi)
    while day <= last:
        for span in merged_spans(breaks, day, deducted_only=False):
            total += _overlap_seconds(lo, hi, span, day)
        day += timedelta(days=1)
    return total


def _second_of(moment: datetime) -> datetime:
    return as_aware(moment).replace(microsecond=0)


# Two rows this close are one pass: nobody passes two doors inside a second.
SAME_PASS_WITHIN = timedelta(seconds=1)


class _Pass(Protocol):
    @property
    def occurred_at(self) -> datetime: ...

    @property
    def direction(self) -> str: ...


PassT = TypeVar("PassT", bound=_Pass)


def dedupe_points(events: Iterable[PassT]) -> list[PassT]:
    """One pass per person per instant, in time order -- the day and the tab alike.

    The unique key is per door (`source`, `external_id`), so a pass the webhook
    and the poll both bring -- or an import and the poll -- is two rows. They
    are one pass: a doubled single pass must stay «виходу немає», not become a
    closed day of zero minutes. A row within `SAME_PASS_WITHIN` (to the second)
    of the previous KEPT pass is the same pass -- one door rounding and another
    truncating lands one pass a second apart. The anchor is the kept pass, so a
    chain of rows a second apart cannot swallow a real second pass. Of a
    group, the first row with a known direction is kept over `unknown`.
    """
    ordered = sorted(events, key=lambda e: as_aware(e.occurred_at))
    groups: list[tuple[datetime, PassT]] = []
    for event in ordered:
        second = _second_of(event.occurred_at)
        if groups and second - groups[-1][0] <= SAME_PASS_WITHIN:
            anchor, kept = groups[-1]
            if kept.direction == "unknown" and event.direction != "unknown":
                groups[-1] = (anchor, event)
            continue
        groups.append((second, event))
    return [kept for _, kept in groups]


def compute_day(events: Sequence[EventPoint], breaks: Iterable[BreakRule], today: date) -> Day:
    """One person's events of one Kyiv day → the day (design §2). Pure."""
    if not events:
        raise ValueError("a day needs at least one event")
    ordered = dedupe_points(events)
    first = as_aware(ordered[0].occurred_at)
    day = kyiv_day(first)
    if len(ordered) == 1:
        return Day(
            day=day,
            first_in=first,
            last_out=None,
            events_count=1,
            span_minutes=None,
            break_minutes=None,
            net_minutes=None,
            status=AT_WORK if day >= today else NO_EXIT,
        )
    last_event = ordered[-1]
    last = as_aware(last_event.occurred_at)
    span = int((last - first).total_seconds() // 60)
    seconds = sum(
        _overlap_seconds(first, last, span, day)
        for span in merged_spans(breaks, day, deducted_only=True)
    )
    break_minutes = int(seconds // 60)
    status = AT_WORK if day >= today and last_event.direction == "in" else CLOSED
    return Day(
        day=day,
        first_in=first,
        last_out=last,
        events_count=len(ordered),
        span_minutes=span,
        break_minutes=break_minutes,
        net_minutes=max(0, span - break_minutes),
        status=status,
    )


def breaks_of_day(breaks: Iterable[BreakRule], day: date) -> tuple[int, int]:
    """(all the breaks of that day, the deducted ones) in minutes -- the card's total.

    Overlaps counted once, as the day's arithmetic counts them.
    """
    rules = list(breaks)
    total = sum(_span_minutes(*span) for span in merged_spans(rules, day, deducted_only=False))
    deducted = sum(_span_minutes(*span) for span in merged_spans(rules, day, deducted_only=True))
    return total, deducted


# ===========================================================================
# The recompute
# ===========================================================================


async def load_breaks(db: AsyncSession) -> list[BreakRule]:
    rows = (await db.execute(select(WorkBreak).order_by(WorkBreak.starts, WorkBreak.id))).scalars()
    return [break_rule(row) for row in rows]


def _bounds(lo: date, hi: date) -> tuple[datetime, datetime]:
    return start_of_day_kyiv(lo), start_of_day_kyiv(hi + timedelta(days=1))


async def recompute_days(db: AsyncSession, pairs: Iterable[tuple[int, date]]) -> int:
    """Upsert `presence_days` for these (worker, day) pairs, as a target.

    The events are read once per chunk of people over the pairs' date range,
    the breaks once; a pair without a parsed event is left alone (an event is
    never deleted, so a day once computed always has one). No commit -- the
    caller commits with whatever else it wrote.
    """
    wanted = {(int(w), d) for w, d in pairs if w is not None}
    if not wanted:
        return 0
    breaks = await load_breaks(db)
    today = today_kyiv()
    people = sorted({w for w, _ in wanted})
    lo = min(d for _, d in wanted)
    hi = max(d for _, d in wanted)
    start, end = _bounds(lo, hi)
    written = 0
    for offset in range(0, len(people), CHUNK):
        group = people[offset : offset + CHUNK]
        rows = await db.execute(
            select(DoorEvent.worker_id, DoorEvent.occurred_at, DoorEvent.direction).where(
                DoorEvent.worker_id.in_(group),
                DoorEvent.occurred_at >= start,
                DoorEvent.occurred_at < end,
                DoorEvent.parsed.is_(True),
            )
        )
        grouped: dict[tuple[int, date], list[EventPoint]] = defaultdict(list)
        for worker_id, occurred_at, direction in rows.all():
            key = (int(worker_id), kyiv_day(occurred_at))
            if key in wanted:
                grouped[key].append(EventPoint(occurred_at, direction))
        values = []
        computed = now_kyiv()
        for (worker_id, _), points in grouped.items():
            day = compute_day(points, breaks, today)
            values.append(
                {
                    "worker_id": worker_id,
                    "day": day.day,
                    "first_in": day.first_in,
                    "last_out": day.last_out,
                    "events_count": day.events_count,
                    "span_minutes": day.span_minutes,
                    "break_minutes": day.break_minutes,
                    "net_minutes": day.net_minutes,
                    "status": day.status,
                    "computed_at": computed,
                }
            )
        for chunk_at in range(0, len(values), CHUNK):
            chunk = values[chunk_at : chunk_at + CHUNK]
            statement = pg_insert(PresenceDay).values(chunk)
            excluded = statement.excluded
            await db.execute(
                statement.on_conflict_do_update(
                    index_elements=[PresenceDay.worker_id, PresenceDay.day],
                    set_={
                        "first_in": excluded.first_in,
                        "last_out": excluded.last_out,
                        "events_count": excluded.events_count,
                        "span_minutes": excluded.span_minutes,
                        "break_minutes": excluded.break_minutes,
                        "net_minutes": excluded.net_minutes,
                        "status": excluded.status,
                        "computed_at": excluded.computed_at,
                    },
                )
            )
            written += len(chunk)
    return written


def _kyiv_date_of_event():  # type: ignore[no-untyped-def]
    return func.date(func.timezone("Europe/Kyiv", DoorEvent.occurred_at))


async def recompute_range(db: AsyncSession, since: date, until: date) -> int:
    """Recompute every person's days from `since` to `until`, both included."""
    start, end = _bounds(since, until)
    rows = await db.execute(
        select(DoorEvent.worker_id, _kyiv_date_of_event())
        .where(
            DoorEvent.worker_id.isnot(None),
            DoorEvent.parsed.is_(True),
            DoorEvent.occurred_at >= start,
            DoorEvent.occurred_at < end,
        )
        .distinct()
    )
    return await recompute_days(db, [(int(w), d) for w, d in rows.all()])


async def recompute_detached(pairs: Iterable[tuple[int, date]]) -> None:
    """The webhook's after-commit step: its own session, and never a raise out.

    A failure here is the log and Sentry, not a refused event -- the event is
    already stored, and the nightly job recomputes its day anyway.
    """
    wanted = list(pairs)
    if not wanted:
        return
    try:
        async with AsyncSessionLocal() as db:
            await recompute_days(db, wanted)
            await db.commit()
    except Exception as e:
        logger.exception("[ПРОХІДНА] Перерахунок днів після вебхука не вдався")
        report_exception(e, job="Прохідна: перерахунок днів")


async def nightly_recompute() -> None:
    """The job «Прохідна: перерахунок днів» (00:25): the last three days.

    Yesterday's open days become `no_exit` here, and a late event finds its day.
    A database error propagates to `job_guard` (invariant 22).
    """
    today = today_kyiv()
    try:
        async with AsyncSessionLocal() as db:
            written = await recompute_range(db, today - timedelta(days=NIGHTLY_DAYS), today)
            await db.commit()
    except Exception:
        logger.error("[ПРОХІДНА] Нічний перерахунок днів завершився помилкою")
        raise
    logger.info("[ПРОХІДНА] Перераховано днів присутності: %s", written)


# ===========================================================================
# The reads
# ===========================================================================


def _iso(moment: datetime | None) -> str | None:
    return as_aware(moment).astimezone(KYIV_TZ).isoformat() if moment else None


def day_payload(row: PresenceDay) -> dict[str, Any]:
    return {
        "day": row.day.isoformat(),
        "first_in": _iso(row.first_in),
        "last_out": _iso(row.last_out),
        "events_count": row.events_count,
        "span_minutes": row.span_minutes,
        "break_minutes": row.break_minutes,
        "net_minutes": row.net_minutes,
        "status": row.status,
    }


async def marks_of(
    db: AsyncSession, day_from: date, day_to: date, worker_ids: Sequence[int] | None = None
) -> dict[tuple[int, date], dict[str, Any]]:
    """The settled mark per (person, date), by the one merge rule (`core/timesheet`).

    Handed-in statements only (`closed`, `exported`), as the board and the
    exports read them.
    """
    query = (
        select(Attendance, Shift.date, Shift.submitted_at)
        .join(Shift, Attendance.shift_id == Shift.id)
        .where(
            Shift.date >= day_from,
            Shift.date <= day_to,
            Shift.status.in_(("closed", "exported")),
            Attendance.worker_id.isnot(None),
        )
    )
    if worker_ids is not None:
        query = query.where(Attendance.worker_id.in_(worker_ids))
    records: dict[tuple[int, date], list[dict[str, Any]]] = defaultdict(list)
    for att, shift_date, submitted_at in (await db.execute(query)).all():
        records[(int(att.worker_id), shift_date)].append(
            {
                "is_present": att.is_present,
                "hours": att.hours,
                "minutes": att.minutes,
                "absence_reason": att.absence_reason,
                "submitted_at": as_aware(submitted_at) if submitted_at else EPOCH,
                "is_auto": att.is_auto_self,
                "locked_at": att.locked_at,
            }
        )
    if not records:
        return {}
    rule = await merge_settings.load_rule(db)
    settled: dict[tuple[int, date], dict[str, Any]] = {}
    for key, marks in records.items():
        paid = consolidate_attendance(marks, rule)
        if paid is not None:
            settled[key] = paid
    return settled


def _mark_payload(mark: dict[str, Any] | None) -> dict[str, Any] | None:
    if mark is None:
        return None
    return {
        "is_present": bool(mark["is_present"]),
        "hours": int(mark["hours"] or 0),
        "minutes": int(mark["minutes"] or 0),
        "absence_reason": mark.get("absence_reason"),
    }


async def day_board(db: AsyncSession, day: date) -> dict[str, Any]:
    """The «Прохідна» tab for one day, in «посада → прізвище → id» order.

    A row for everybody with a day at the door, and for everybody marked on a
    handed-in statement that day without one -- «подій немає» beside a mark is
    the case the tab exists to show. Each row carries its events, listed and not
    interpreted.
    """
    presence = {
        row.worker_id: row
        for row in (await db.execute(select(PresenceDay).where(PresenceDay.day == day))).scalars()
    }
    marks = await marks_of(db, day, day)
    ids = set(presence) | {w for w, _ in marks}
    workers = (
        list((await db.execute(select(Worker).where(Worker.id.in_(ids)))).scalars()) if ids else []
    )
    ranks = await spec_priority_map(db)
    workers.sort(key=lambda w: worker_sort_key(ranks, w))

    start, end = _bounds(day, day)
    events_by: dict[int, list[dict[str, Any]]] = defaultdict(list)
    if presence:
        rows = await db.execute(
            select(DoorEvent)
            .where(
                DoorEvent.worker_id.in_(list(presence)),
                DoorEvent.occurred_at >= start,
                DoorEvent.occurred_at < end,
                DoorEvent.parsed.is_(True),
            )
            .order_by(DoorEvent.occurred_at, DoorEvent.id)
        )
        by_person: dict[int, list[DoorEvent]] = defaultdict(list)
        for event in rows.scalars():
            by_person[int(event.worker_id or 0)].append(event)
        # The same pass by two doors is listed once, by the rule the day counts it
        # with -- so the tab never says «невідомо» for the pass that counted as `in`.
        for worker_key, events in by_person.items():
            events_by[worker_key] = [
                {
                    "at": _iso(event.occurred_at),
                    "direction": event.direction,
                    "device": event.device_name,
                }
                for event in dedupe_points(events)[:EVENTS_PER_ROW]
            ]

    rows_out = []
    for worker in workers:
        found = presence.get(worker.id)
        rows_out.append(
            {
                "worker_id": worker.id,
                "full_name": worker.full_name,
                "specialization": worker.specialization,
                "post": post_label(worker.specialization) or "",
                "spec_order": spec_rank(ranks, worker),
                "presence": day_payload(found) if found else None,
                "mark": _mark_payload(marks.get((worker.id, day))),
                "events": events_by.get(worker.id, []),
            }
        )
    return {
        "day": day.isoformat(),
        "is_today": day == today_kyiv(),
        "rows": rows_out,
        "unknown": await unknown_persons(db),
    }


async def unknown_persons(db: AsyncSession, limit: int = 200) -> list[dict[str, Any]]:
    """«Невідомі особи»: portal ids with events and no person, ids only -- never a face."""
    count = func.count().label("n")
    rows = await db.execute(
        select(
            DoorEvent.hik_person_id,
            count,
            func.min(DoorEvent.occurred_at),
            func.max(DoorEvent.occurred_at),
        )
        .where(
            DoorEvent.worker_id.is_(None),
            DoorEvent.parsed.is_(True),
            DoorEvent.hik_person_id.isnot(None),
        )
        .group_by(DoorEvent.hik_person_id)
        .order_by(func.max(DoorEvent.occurred_at).desc())
        .limit(limit)
    )
    return [
        {"hik_person_id": person, "events": int(n), "first_at": _iso(lo), "last_at": _iso(hi)}
        for person, n, lo, hi in rows.all()
    ]


async def worker_days(
    db: AsyncSession, worker_id: int, since: date, until: date
) -> list[dict[str, Any]]:
    """One person's days at the door, newest first, with the mark beside each."""
    rows = (
        await db.execute(
            select(PresenceDay)
            .where(
                PresenceDay.worker_id == worker_id,
                PresenceDay.day >= since,
                PresenceDay.day <= until,
            )
            .order_by(PresenceDay.day.desc())
        )
    ).scalars()
    marks = await marks_of(db, since, until, [worker_id])
    return [
        {**day_payload(row), "mark": _mark_payload(marks.get((worker_id, row.day)))} for row in rows
    ]


async def door_summary(db: AsyncSession) -> dict[str, Any]:
    """The Hik card's line («ХК-3» draws it): today's events, the unread ones, the webhook.

    The counts come from the table; the webhook part says
    «налаштовано» or «секрет не заданий» by whether the secret is set (never
    its value); the poll's last state rides along.
    """
    import os

    start, end = _bounds(today_kyiv(), today_kyiv())
    total, unread = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(DoorEvent.parsed.is_(False)),
            ).where(DoorEvent.received_at >= start, DoorEvent.received_at < end)
        )
    ).one()
    configured = bool(os.getenv(WEBHOOK_SECRET_ENV, "").strip())
    poll: dict[str, Any] | None = None
    raw = await redis_get_str(POLL_STATE_KEY)
    if raw:
        try:
            stored = json.loads(raw)
            poll = stored if isinstance(stored, dict) else None
        except ValueError:
            poll = None
    webhook = "налаштовано" if configured else "секрет не заданий"
    return {
        "events_today": int(total),
        "unparsed_today": int(unread),
        "webhook_configured": configured,
        "poll": poll,
        "line": f"подій сьогодні: {int(total)} · не розібрано: {int(unread)} · вебхук: {webhook}",
    }


# ===========================================================================
# «Present today» -- the second gate on a phone's seat («СК-23», D3)
# ===========================================================================

# How far back a door entry still means «in the building»: 16 h and not the
# calendar day, so a night shift's 21:50 entry carries past the 06:00 turn.
ENTRY_HOLDS_FOR = timedelta(hours=16)
# A feed with no event from anybody for this long is down, not quiet.
FEED_SILENT_AFTER = timedelta(hours=2)

BY_DOOR = "door"
BY_MARK = "mark"
BY_FEED_DOWN = "feed_down"

NOT_PRESENT_REFUSAL = (
    "Вас сьогодні не відмічено на заводі - пройдіть через прохідну "
    "або попросіть бригадира відмітити явку"
)


@dataclass(frozen=True)
class Presence:
    """Whether a person counts as at the plant now, and which evidence said so."""

    ok: bool
    by: str | None = None


async def present_today(db: AsyncSession, worker: Worker, at: datetime | None = None) -> Presence:
    """Whether `worker` is at the plant today, for a phone's seat (P-11, D3).

    The fresh code proves a phone saw a table's screen within its minute; it
    cannot tell the person standing there from somebody at home sent a photo
    of it. This is the second key, in order:

      (a) the door: the person's last parsed event in the last 16 h is not an
          exit. «unknown» counts as in -- the terminal does not always say
          which way («ХК-6», D3), and an entry it could not classify is still a
          passage through the turnstile today;
      (b) the hand mark: a row of the station day (or the calendar day) with
          `is_present` -- the foreman's book or the person's own self-mark;
      (c) the feed is down -- the Hik keys are unset, or nobody at all has
          passed the door in two hours while they are set: the gate is OPEN,
          and the answer says so (`feed_down`), because a dead feed must
          never lock the whole hall out of its tables.
    """
    from core.sessions import station_day_start
    from services import hik_settings

    moment = as_aware(at) if at is not None else now_kyiv()
    last_direction = (
        await db.execute(
            select(DoorEvent.direction)
            .where(
                DoorEvent.worker_id == worker.id,
                DoorEvent.occurred_at >= moment - ENTRY_HOLDS_FOR,
                DoorEvent.occurred_at <= moment,
                DoorEvent.parsed.is_(True),
            )
            .order_by(DoorEvent.occurred_at.desc(), DoorEvent.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if last_direction is not None and last_direction != "out":
        return Presence(True, BY_DOOR)

    days = {station_day_start(moment).date(), today_kyiv()}
    marked = (
        await db.execute(
            select(Attendance.id)
            .join(Shift, Shift.id == Attendance.shift_id)
            .where(
                Attendance.worker_id == worker.id,
                Shift.date.in_(sorted(days)),
                Attendance.is_present.is_(True),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if marked is not None:
        return Presence(True, BY_MARK)

    if not hik_settings.keys_configured():
        return Presence(True, BY_FEED_DOWN)
    heard = (
        await db.execute(
            select(DoorEvent.id).where(DoorEvent.occurred_at >= moment - FEED_SILENT_AFTER).limit(1)
        )
    ).scalar_one_or_none()
    if heard is None:
        return Presence(True, BY_FEED_DOWN)
    return Presence(False, None)
