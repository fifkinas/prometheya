"""«Мій день» on the table's screen: the seated person's day as rows («Р-27w-1», P-217 W8).

The owner (15.12.2026): the person block shows what the person did last, and a
touch opens «the whole history of what he did today». This is that history,
one read-only route behind the kiosk cookie (`GET /production/station/{code}/day`),
and it answers for one person only: whoever holds THIS table now. Nobody
seated is an empty answer, never another person's day.

Rows of the person's whole Kyiv day, at every table, newest first:

- `run`: a numbered label run the person printed (`label_runs` since «ДР-1»,
  `state` set; a single-label reprint is no run), with its count, the article
  and the first and last label number. A run that kept no label is left out.
- `scans`: the person's «Зібрано» scans grouped by table, article and clock
  hour, through `production_reads.assembly_scans_of`, the filter the people
  board counts by, so the rows add up to the figure on the screen.
- `defect`: a `tested_defect` the person recorded, with the reason as stored
  (the dictionary's own words) and the pack's number.
- `break`: a break of the plant that has passed since the person's first row
  of the day. A break belongs to no table: it carries this table's code.
- `seat_in` / `seat_out`: the person's `workplace_bindings` opening and closing.

No money and no refused scans: the station is a shared screen («Т-1»). A row
from another table says so (`other_table`). Each source is read for today
only, newest first, under a cap, along the index its WHERE starts with
(invariant 20); a person's day is tens of rows, so the merge and the page are
cut here, not in SQL.

`before` pages back: rows strictly older than it. Rows sharing one moment (a
move closes one seat and opens the next at the same instant) are never split
across two pages, or the second page would lose them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import NotFoundError, ValidationError
from core.printer_registry import UNIT_QR_KIND
from core.stealth import mask_person
from core.timeutils import KYIV_TZ, now_kyiv, to_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    LabelRun,
    LabelRunItem,
    StageEvent,
    Worker,
    Workplace,
    WorkplaceBinding,
)
from services import label_run, presence, production_reads
from services.norms_service import day_bounds

FEED_LIMIT_DEFAULT = 8
FEED_LIMIT_MAX = 20

# How many rows each source may bring. A day of the hall is tens of runs and
# seats per person; the cap only keeps a runaway day bounded.
SOURCE_CAP = 300

# A screen bound to another table (or a cookie with no table claim) asks for
# a day that is not its own: the photo route's rule («Р-27n»), its own words.
STATION_DAY_REFUSAL = "Історію дня показує лише екран цього столу"
UNKNOWN_TABLE = "Стіл «{code}» не знайдено. Перевірте QR на столі."
BEFORE_UNREADABLE = "Не вдалося прочитати, з якого часу показувати історію. Оновіть екран."

Kind = Literal["run", "scans", "defect", "break", "seat_in", "seat_out"]

# Rows at one moment, in the order they are listed (newest first): the seat
# taken stands above the seat left, as it happened after it.
_TIE_ORDER: dict[str, int] = {
    "seat_in": 0,
    "run": 1,
    "scans": 2,
    "defect": 3,
    "break": 4,
    "seat_out": 5,
}

# «2026-12-17T10:00:00 02:00»: a query string whose «+» was not encoded
# arrives with a space there. Read it as the offset it was.
_SPACED_OFFSET = re.compile(r" (\d{2}:?\d{2})$")


@dataclass(frozen=True)
class FeedRow:
    """One row of the day before it is written out."""

    at: datetime
    kind: Kind
    workplace_id: int | None
    until: datetime | None = None
    count: int | None = None
    battery_id: int | None = None
    first_number: str | None = None
    last_number: str | None = None
    reason: str | None = None


def clamp_limit(limit: int | None) -> int:
    """`limit` within 1..20; none is the default. Out of range is clamped, not refused."""
    if limit is None:
        return FEED_LIMIT_DEFAULT
    return max(1, min(FEED_LIMIT_MAX, limit))


def parse_before(raw: str | None) -> datetime | None:
    """The `before` cursor as an aware moment; a time with no zone is Kyiv's."""
    if raw is None or not raw.strip():
        return None
    text = _SPACED_OFFSET.sub(r"+\1", raw.strip())
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValidationError(BEFORE_UNREADABLE) from None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=KYIV_TZ)


def _sort_key(row: FeedRow) -> tuple[float, int, int]:
    """Newest first; one moment in `_TIE_ORDER`, then by table, so a page is stable."""
    return (-row.at.timestamp(), _TIE_ORDER[row.kind], row.workplace_id or 0)


def page_of(rows: list[FeedRow], before: datetime | None, limit: int) -> tuple[list[FeedRow], bool]:
    """The page strictly older than `before`, and whether older rows remain.

    A page never ends inside a group of rows sharing one moment: the next
    page asks for rows older than the last one shown, and a tie split there
    would be lost. The group moves to the next page whole, unless it alone
    is the page; then it is shown whole, a row or two over the limit.
    """
    older = sorted((row for row in rows if before is None or row.at < before), key=_sort_key)
    if len(older) <= limit:
        return older, False
    page = older[:limit]
    cut = older[limit].at
    if page[-1].at == cut:
        kept = [row for row in page if row.at != cut]
        page = kept or [row for row in older if row.at == cut]
    return page, len(older) > len(page)


async def _runs(db: AsyncSession, worker_id: int, start: datetime, end: datetime) -> list[FeedRow]:
    """The person's numbered unit runs today, each with its kept labels' count and range."""
    runs = (
        await db.execute(
            select(
                LabelRun.id,
                LabelRun.created_at,
                LabelRun.finished_at,
                LabelRun.workplace_id,
                LabelRun.battery_id,
            )
            .where(
                LabelRun.actor_worker_id == worker_id,
                LabelRun.created_at >= start,
                LabelRun.created_at < end,
                LabelRun.label_kind == UNIT_QR_KIND,
                LabelRun.state.isnot(None),
            )
            .order_by(LabelRun.created_at.desc(), LabelRun.id.desc())
            .limit(SOURCE_CAP)
        )
    ).all()
    if not runs:
        return []
    ids = [int(run.id) for run in runs]
    # A label dropped when the run was closed never came out; the rest did,
    # or are coming, or may have.
    spans = {
        int(run_id): (int(count), int(low), int(high))
        for run_id, count, low, high in (
            await db.execute(
                select(
                    LabelRunItem.run_id,
                    func.count(),
                    func.min(LabelRunItem.position),
                    func.max(LabelRunItem.position),
                )
                .where(LabelRunItem.run_id.in_(ids), LabelRunItem.state != label_run.DROPPED)
                .group_by(LabelRunItem.run_id)
            )
        ).tuples()
    }
    ends = [
        (run_id, position) for run_id, (_, low, high) in spans.items() for position in (low, high)
    ]
    serials: dict[tuple[int, int], str] = {}
    if ends:
        for run_id, position, serial in (
            await db.execute(
                select(LabelRunItem.run_id, LabelRunItem.position, LabelRunItem.serial).where(
                    tuple_(LabelRunItem.run_id, LabelRunItem.position).in_(ends)
                )
            )
        ).tuples():
            serials[(int(run_id), int(position))] = str(serial)
    out: list[FeedRow] = []
    for run in runs:
        span = spans.get(int(run.id))
        if span is None:
            continue
        count, low, high = span
        out.append(
            FeedRow(
                at=run.created_at,
                until=run.finished_at,
                kind="run",
                workplace_id=run.workplace_id,
                count=count,
                battery_id=run.battery_id,
                first_number=serials.get((int(run.id), low)),
                last_number=serials.get((int(run.id), high)),
            )
        )
    return out


async def _scans(db: AsyncSession, worker_id: int, start: datetime, end: datetime) -> list[FeedRow]:
    """The person's «Зібрано» scans today by Kyiv clock hour, table and article."""
    hour = func.date_trunc("hour", func.timezone(KYIV_TZ.key, StageEvent.scanned_at))
    first = func.min(StageEvent.scanned_at)
    rows = (
        await db.execute(
            select(
                first,
                func.max(StageEvent.scanned_at),
                func.count(StageEvent.id),
                StageEvent.workplace_id,
                BatteryUnit.battery_id,
            )
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .where(*production_reads.assembly_scans_of(worker_id, start, end))
            .group_by(hour, StageEvent.workplace_id, BatteryUnit.battery_id)
            .order_by(first.desc())
            .limit(SOURCE_CAP)
        )
    ).tuples()
    return [
        FeedRow(
            at=at,
            until=until,
            kind="scans",
            workplace_id=workplace_id,
            count=int(count),
            battery_id=int(battery_id),
        )
        for at, until, count, workplace_id, battery_id in rows
    ]


async def _defects(
    db: AsyncSession, worker_id: int, start: datetime, end: datetime
) -> list[FeedRow]:
    """Every defect the person recorded today: the pack, its article and the reason."""
    rows = (
        await db.execute(
            select(
                StageEvent.scanned_at,
                StageEvent.workplace_id,
                StageEvent.defect_reason,
                BatteryUnit.serial,
                BatteryUnit.battery_id,
            )
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .where(
                StageEvent.worker_id == worker_id,
                StageEvent.scanned_at >= start,
                StageEvent.scanned_at < end,
                StageEvent.stage == "tested_defect",
            )
            .order_by(StageEvent.scanned_at.desc(), StageEvent.id.desc())
            .limit(SOURCE_CAP)
        )
    ).tuples()
    return [
        FeedRow(
            at=at,
            kind="defect",
            workplace_id=workplace_id,
            battery_id=int(battery_id),
            first_number=str(serial),
            reason=reason,
        )
        for at, workplace_id, reason, serial, battery_id in rows
    ]


async def _seats(db: AsyncSession, worker_id: int, start: datetime, end: datetime) -> list[FeedRow]:
    """The person's seats taken and left today, at any table.

    No index leads with the person here (only the open seat's partial
    unique); the day bound keeps the read to today's rows of a small table.
    """
    rows = (
        await db.execute(
            select(
                WorkplaceBinding.bound_at,
                WorkplaceBinding.released_at,
                WorkplaceBinding.workplace_id,
            )
            .where(
                WorkplaceBinding.worker_id == worker_id,
                or_(WorkplaceBinding.bound_at >= start, WorkplaceBinding.released_at >= start),
            )
            .order_by(WorkplaceBinding.bound_at.desc(), WorkplaceBinding.id.desc())
            .limit(SOURCE_CAP)
        )
    ).tuples()
    out: list[FeedRow] = []
    for bound_at, released_at, workplace_id in rows:
        if start <= bound_at < end:
            out.append(FeedRow(at=bound_at, kind="seat_in", workplace_id=workplace_id))
        if released_at is not None and start <= released_at < end:
            out.append(FeedRow(at=released_at, kind="seat_out", workplace_id=workplace_id))
    return out


def passed_breaks(
    rules: list[presence.BreakRule], now: datetime, since: datetime, workplace_id: int
) -> list[FeedRow]:
    """Today's breaks that have ended by `now` and ended after `since`.

    `since` is the person's first row of the day: a break before he came is
    not part of his day. Overlapping rules are one break, as on the header's
    line (`presence.merged_spans`).
    """
    local = now.astimezone(KYIV_TZ)
    day = local.date()
    out: list[FeedRow] = []
    for starts, ends in presence.merged_spans(rules, day, deducted_only=False):
        began = datetime.combine(day, starts, tzinfo=KYIV_TZ)
        ended = datetime.combine(day, ends, tzinfo=KYIV_TZ)
        if ended <= local and ended > since:
            out.append(FeedRow(at=began, until=ended, kind="break", workplace_id=workplace_id))
    return out


async def _names(db: AsyncSession, ids: set[int]) -> dict[int, tuple[str, str | None]]:
    if not ids:
        return {}
    rows = await db.execute(
        select(BatteryConfig.id, BatteryConfig.name, BatteryConfig.display_name).where(
            BatteryConfig.id.in_(ids)
        )
    )
    return {int(battery_id): (name, display) for battery_id, name, display in rows.tuples()}


async def _codes(db: AsyncSession, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = await db.execute(select(Workplace.id, Workplace.code).where(Workplace.id.in_(ids)))
    return {int(workplace_id): str(code) for workplace_id, code in rows.tuples()}


def _iso(moment: datetime | None) -> str | None:
    return to_kyiv(moment).isoformat() if moment is not None else None


async def day_feed(
    db: AsyncSession,
    code: str,
    *,
    bound_table: str | None,
    before: str | None,
    limit: int | None,
) -> dict[str, Any]:
    """`{seat_id, person_id, rows, has_more}` for the person seated at this table now.

    `seat_id` is the sitting the page is of, the `seat_id` of the station's
    `binding` («Ж-15c»): one sitting's page is never drawn for the next. The
    wall has no reader, so `person_id` is null for whom it calls «приховано»;
    the rows are his day all the same.

    `bound_table` is the kiosk cookie's table claim («СК-28»): only a screen
    bound to THIS table reads its person's day, and a cookie with no claim
    fails closed, as the station's person photo does.
    """
    wanted = (code or "").strip().lower()
    if bound_table is None or bound_table != wanted:
        raise NotFoundError(STATION_DAY_REFUSAL)
    cursor = parse_before(before)
    size = clamp_limit(limit)
    workplace = (
        await db.execute(select(Workplace.id, Workplace.code).where(Workplace.code == wanted))
    ).first()
    if workplace is None:
        raise NotFoundError(UNKNOWN_TABLE.format(code=(code or "").strip()))
    seat = (
        await db.execute(
            select(WorkplaceBinding.id, Worker)
            .join(Worker, Worker.id == WorkplaceBinding.worker_id)
            .where(
                WorkplaceBinding.workplace_id == workplace.id,
                WorkplaceBinding.released_at.is_(None),
            )
        )
    ).one_or_none()
    # A sitting whose card was deleted (SET NULL) joins nobody: a free table.
    if seat is None:
        return {"seat_id": None, "person_id": None, "rows": [], "has_more": False}
    seat_id, person = seat
    worker_id = int(person.id)

    start, end = day_bounds(today_kyiv())
    rows = [
        *await _runs(db, worker_id, start, end),
        *await _scans(db, worker_id, start, end),
        *await _defects(db, worker_id, start, end),
        *await _seats(db, worker_id, start, end),
    ]
    if rows:
        since = min(row.at for row in rows)
        rows += passed_breaks(await presence.load_breaks(db), now_kyiv(), since, workplace.id)

    page, has_more = page_of(rows, cursor, size)
    names = await _names(db, {row.battery_id for row in page if row.battery_id is not None})
    codes = await _codes(db, {row.workplace_id for row in page if row.workplace_id is not None})
    out: list[dict[str, Any]] = []
    for row in page:
        article, display = (
            names.get(row.battery_id, (None, None)) if row.battery_id is not None else (None, None)
        )
        out.append(
            {
                "at": _iso(row.at),
                "until": _iso(row.until),
                "kind": row.kind,
                # A table since deleted has no code left to name.
                "table_code": codes.get(row.workplace_id, "") if row.workplace_id else "",
                "other_table": row.workplace_id != workplace.id,
                "count": row.count,
                "article": article,
                "battery_name": display,
                "first_number": row.first_number,
                "last_number": row.last_number,
                "reason": row.reason,
            }
        )
    return {
        "seat_id": int(seat_id),
        "person_id": mask_person(None, person)["worker_id"],
        "rows": out,
        "has_more": has_more,
    }
