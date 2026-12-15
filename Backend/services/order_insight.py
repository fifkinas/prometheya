"""The trend of the orders and the battery page («ЗВ-13», «ЗВ-14», P-211).

**When a pack counts.** Both reads ask «how many packs became ready for their
order in this span», and one query answers (`_ready_counts`): the first scan of
the pack at its order's last ticked stage or past it (`Route.last`, `core.route`;
a pack without an order follows the whole line, so «ВТК»). The first one only:
a pack tested again tomorrow, or packed after its «ВТК», is not a second pack.
A pack that is now spoiled (`order_made.LIVE_EXCLUDED`) is not counted at all,
as it is not counted in «готово». The desk is counted like the table, as the
board's «Готово сьогодні» counts it: the pack is ready either way.

**Like for like.** The trend sets this period against the SAME span of the
one before: today up to this minute against yesterday up to the same clock
minute, this week against last week up to the same weekday and time, the month
against the last one up to the same day and time. Today against the whole of
yesterday would read red every morning. The month before can be shorter: on
31 March the same span of February is all of February.

A Monday has an empty Sunday before it, so the day's trend also carries
`last_worked`: the latest day before today on which the plant made at least one
pack ready, at most `LAST_WORKED_DAYS` back, to the same clock time and whole.
It is one date for every order, every article and the plant, so the rows stay
comparable; after a worked yesterday it is yesterday, with the numbers of `prev`.

Counts and no percent: a percent over nothing is the screen's to word.

**Bounded.** The scans are read by `stage_events.scanned_at` inside a window of
at most two months, through `ix_stage_events_stage_scanned` (stage, scanned_at);
whether a pack was ready before the window is one probe of
`ix_stage_events_unit_scanned` per pack found.

**The battery page** is the blocks of one article, each `{data, why}`: either
the numbers, or None and the code of the cause, which the screen words. Nothing
here is stored and nothing is estimated: a block with nothing to say says why.

Read only.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any, Literal

from sqlalchemy import ColumnElement, and_, case, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from core import eta, tempo
from core.battery_colors import color_of
from core.errors import NotFoundError
from core.norms import clock_norm
from core.permissions import Permission
from core.route import FULL_ROUTE, KIND_STAGE, STAGE_RANK, stage_word
from core.schemas import post_label
from core.security import permissions_for
from core.timeutils import now_kyiv, start_of_day_kyiv, to_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    ProductionOrder,
    ProductionOrderItem,
    StageEvent,
    Worker,
)
from services import battery_norms, catalog_media_service, order_stock, productivity
from services.order_made import LIVE_EXCLUDED, stage_counts
from services.order_reads import LIST_LIMIT, article, eta_window, shelf, shipped_counts
from services.order_route import ROUTE_COLUMNS, order_route
from services.production_reads import _AT_A_TABLE
from services.quality_alerts import article_share
from services.spec_order import spec_priority_map, worker_sort_key

Period = Literal["day", "week", "month"]

BATTERY_NOT_FOUND = "Батарею не знайдено. Можливо, картку видалено, оновіть сторінку"

SCRAP_DAYS = 30
# How far back the day's trend looks for a day the plant worked.
LAST_WORKED_DAYS = 14
MADE_DAYS = 7

# A scan's stage → the rank the pack reaches by it. The log says `tested_ok`
# where the pack says `ready`; everything else is spelled alike.
EVENT_RANK: dict[str, int] = {
    "assembled": STAGE_RANK["assembled"],
    "welded": STAGE_RANK["welded"],
    "soldered": STAGE_RANK["soldered"],
    "tested_ok": STAGE_RANK["ready"],
    "packed": STAGE_RANK["packed"],
}

# The tempo's families in the line's order, each with the card's norm task; the
# card keeps a norm for welding and soldering only («У-5b»).
TEMPO_STAGES: tuple[tuple[str, battery_norms.NormedTask | None], ...] = (
    ("assembled", None),
    ("welded", "welding"),
    ("soldered", "soldering"),
    ("testing", None),
    ("packed", None),
)

# Why a block (or one figure of it) is empty. Codes: the screen words them.
NOT_ORDERED = "not_ordered"
NO_SCANS = "no_scans"
FEW_SCANS = "few_scans"
NO_NORM = "no_norm"
NORM_HIDDEN = "norm_hidden"
NO_SCRAP = "no_scrap"
NO_BOM = "no_bom"
NO_RIGHT = "no_right"


def _block(data: Any, why: str | None = None) -> dict[str, Any]:
    return {"data": data, "why": why}


# ── The spans ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Span:
    """Half-open, aware, in Kyiv time."""

    start: datetime
    end: datetime

    def view(self) -> dict[str, str]:
        return {"from": self.start.isoformat(), "to": self.end.isoformat()}


@dataclass(frozen=True)
class Spans:
    now: Span
    prev: Span
    prev_whole: Span

    def each(self) -> dict[str, Span]:
        return {"now": self.now, "prev": self.prev, "prev_whole": self.prev_whole}


def _first_day(period: Period, today: date) -> date:
    if period == "day":
        return today
    if period == "week":
        return today - timedelta(days=today.weekday())
    return today.replace(day=1)


def _day(day: date) -> Span:
    return Span(start_of_day_kyiv(day), start_of_day_kyiv(day + timedelta(days=1)))


def _at_clock(day: date, local: datetime) -> datetime:
    """That day at `local`'s clock time."""
    return start_of_day_kyiv(day).replace(
        hour=local.hour, minute=local.minute, second=local.second, microsecond=local.microsecond
    )


def spans(period: Period, now: datetime) -> Spans:
    """This period so far, the same span of the one before, and that one whole.

    Dates are counted on the calendar and joined with the clock, never by
    adding hours: across a clock change «yesterday at the same time» is the
    same hand position, not twenty-four hours back.
    """
    local = to_kyiv(now)
    today = local.date()
    first = _first_day(period, today)
    before = _first_day(period, first - timedelta(days=1))
    start, prev_start = start_of_day_kyiv(first), start_of_day_kyiv(before)
    same_day = before + (today - first)
    # The 31st of a month after a shorter one: the whole of it, never into this one.
    prev_end = _at_clock(same_day, local) if same_day < first else start
    return Spans(Span(start, local), Span(prev_start, prev_end), Span(prev_start, start))


# ── Packs that became ready ──────────────────────────────────────────────────


def _event_rank(event: Any) -> ColumnElement[int]:
    return case(EVENT_RANK, value=event.stage, else_=-1)


def _last_rank() -> ColumnElement[int]:
    """The rank of the order's last ticked stage; the whole line's for a pack without one."""
    ticks = [
        (getattr(ProductionOrder, ROUTE_COLUMNS[kind]).is_(True), STAGE_RANK[stage])
        for kind, stage in reversed(KIND_STAGE.items())
    ]
    return case(
        (ProductionOrder.id.is_(None), STAGE_RANK[FULL_ROUTE.last]),
        *ticks,
        else_=STAGE_RANK[FULL_ROUTE.last],
    )


async def _ready_counts(
    db: AsyncSession,
    windows: Sequence[Span],
    battery_id: int | None = None,
) -> dict[tuple[int | None, int], list[int]]:
    """(order id, battery id) → packs that became ready in each window, in their order.

    One statement whatever the windows: the scans between the earliest start
    and the latest end, each pack at its first qualifying scan there, less the
    packs that had one before.
    """
    since = min(window.start for window in windows)
    until = max(window.end for window in windows)
    last_rank = _last_rank()
    events = (
        select(
            BatteryUnit.id.label("unit_id"),
            BatteryUnit.order_id,
            BatteryUnit.battery_id,
            last_rank.label("last_rank"),
            func.min(StageEvent.scanned_at).label("ready_at"),
        )
        .select_from(StageEvent)
        .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
        .outerjoin(ProductionOrder, ProductionOrder.id == BatteryUnit.order_id)
        .where(
            StageEvent.stage.in_(list(EVENT_RANK)),
            StageEvent.scanned_at >= since,
            StageEvent.scanned_at < until,
            _event_rank(StageEvent) >= last_rank,
            BatteryUnit.current_stage.not_in(LIVE_EXCLUDED),
        )
        .group_by(BatteryUnit.id, ProductionOrder.id)
    )
    if battery_id is not None:
        events = events.where(BatteryUnit.battery_id == battery_id)
    first = events.subquery()
    earlier = aliased(StageEvent)
    rows = await db.execute(
        select(
            first.c.order_id,
            first.c.battery_id,
            *(
                func.count().filter(
                    and_(first.c.ready_at >= window.start, first.c.ready_at < window.end)
                )
                for window in windows
            ),
        )
        .where(
            ~exists(
                select(earlier.id).where(
                    earlier.unit_id == first.c.unit_id,
                    earlier.scanned_at < since,
                    _event_rank(earlier) >= first.c.last_rank,
                )
            )
        )
        .group_by(first.c.order_id, first.c.battery_id)
    )
    return {(row[0], int(row[1])): [int(n) for n in row[2:]] for row in rows.all()}


async def _placed_orders(db: AsyncSession, battery_id: int | None = None) -> list[ProductionOrder]:
    """The orders in work with their articles, in the board's order and within its limit."""
    query = (
        select(ProductionOrder)
        .where(ProductionOrder.status == "placed")
        .options(selectinload(ProductionOrder.items).selectinload(ProductionOrderItem.battery))
        .order_by(
            ProductionOrder.due_date.asc().nulls_last(),
            ProductionOrder.placed_at,
            ProductionOrder.id,
        )
        .limit(LIST_LIMIT)
    )
    if battery_id is not None:
        query = query.where(
            exists(
                select(ProductionOrderItem.id).where(
                    ProductionOrderItem.order_id == ProductionOrder.id,
                    ProductionOrderItem.battery_id == battery_id,
                )
            )
        )
    return list((await db.execute(query)).scalars().all())


async def trend(db: AsyncSession, period: Period) -> dict[str, Any]:
    """Packs ready now against the same span before: every order in work, its articles, the plant.

    The plant counts every pack, of orders closed since and of no order too:
    an order that closes at noon must not take its morning out of «сьогодні».
    """
    now = now_kyiv()
    local = to_kyiv(now)
    over = spans(period, now)
    names = list(over.each())
    # The day's trend only: a week and a month always hold working days. Two
    # windows a day, up to this clock time and whole, in the same one statement.
    back = [local.date() - timedelta(days=n) for n in range(1, LAST_WORKED_DAYS + 1)]
    days = back if period == "day" else []
    windows = [
        *over.each().values(),
        *(
            span
            for day in days
            for span in (Span(start_of_day_kyiv(day), _at_clock(day, local)), _day(day))
        ),
    ]
    counts = await _ready_counts(db, windows)
    nothing = [0] * len(windows)

    def total(rows: list[list[int]]) -> list[int]:
        return [sum(column) for column in zip(*rows, strict=True)] if rows else nothing

    plant = total(list(counts.values()))
    # Where the chosen day's pair of windows stands; one day for every row.
    worked = next(
        (
            (day, len(names) + 2 * index)
            for index, day in enumerate(days)
            if plant[len(names) + 2 * index + 1] > 0
        ),
        None,
    )

    def named(values: list[int]) -> dict[str, Any]:
        last = None
        if worked is not None:
            day, at = worked
            last = {"date": day.isoformat(), "count": values[at], "whole": values[at + 1]}
        return {**dict(zip(names, values, strict=False)), "last_worked": last}

    orders = []
    for order in await _placed_orders(db):
        own = [counts.get((order.id, item.battery_id), nothing) for item in order.items]
        orders.append(
            {
                "order_id": order.id,
                **named(total(own)),
                "items": [
                    {
                        "item_id": item.id,
                        "battery_id": item.battery_id,
                        "article": article(item),
                        **named(values),
                    }
                    for item, values in zip(order.items, own, strict=True)
                ],
            }
        )
    return {
        "period": period,
        "spans": {name: span.view() for name, span in over.each().items()},
        "plant": named(plant),
        "orders": orders,
    }


# ── The battery page, block by block ─────────────────────────────────────────


async def _card(db: AsyncSession, card: BatteryConfig) -> dict[str, Any]:
    versions = await catalog_media_service.versions_for(db, "battery", [card.id])
    return {
        "id": card.id,
        "article": card.name,
        "display_name": card.display_name,
        "color": color_of(card),
        "cell_code": card.cell_code,
        "is_active": card.is_active,
        # The digests the viewer and the thumbnail already take («?v=»).
        "media": catalog_media_service.media_block(versions, card.id),
    }


async def _orders(db: AsyncSession, card: BatteryConfig) -> dict[str, Any]:
    """Every order in work that holds the article, by the order page's own numbers."""
    orders = await _placed_orders(db, card.id)
    if not orders:
        return _block(None, NOT_ORDERED)
    ids = [order.id for order in orders]
    counts = await stage_counts(db, ids)
    sent = await shipped_counts(db, ids)
    rows: list[dict[str, Any]] = []
    for order in orders:
        item = next(i for i in order.items if i.battery_id == card.id)
        route = order_route(order)
        stages = counts.get(order.id, {}).get(card.id, {})
        passed = eta.passed(stages)
        ready = route.done(stages)
        derived = shelf(ready, sent.get(order.id, {}).get(item.id, 0), item.quantity)
        rows.append(
            {
                "order_id": order.id,
                "order_number": order.order_number,
                "customer": order.customer,
                "external_number": order.external_number,
                "due_date": order.due_date.isoformat() if order.due_date else None,
                "item_id": item.id,
                "ordered": item.quantity,
                # Packs past each ticked stage, as the segments of the order's bar.
                "stages": [
                    {
                        "stage": stage,
                        "word": stage_word(stage),
                        "count": passed[eta.ROUTE_STAGE[stage]],
                    }
                    for stage in route.stages
                ],
                "ready": ready,
                "sent": derived["shipped"],
                "on_shelf": derived["on_shelf"],
                # Still to make (owner, 15.12.2026), not «still to send».
                "left": max(0, derived["remaining"] - derived["on_shelf"]),
            }
        )
    totals = {
        key: sum(row[key] for row in rows)
        for key in ("ordered", "ready", "sent", "on_shelf", "left")
    }
    return _block({"orders": rows, "totals": totals})


async def _tempo(
    db: AsyncSession, card: BatteryConfig, today: date, sees_norm: bool
) -> dict[str, Any]:
    """Packs an hour of work and seconds a pack at each stage, beside the card's norm.

    The medians are the order date's own window (`order_reads.eta_window`: the
    last working days, each person's breaks left out), so the page and the
    date beside the bar never disagree about the same article. A stage needs
    `tempo.MIN_INTERVALS`, the tempo's own floor.
    """
    window = await eta_window(db, today)
    rows: list[dict[str, Any]] = []
    for stage, task in TEMPO_STAGES:
        scans = window.scans.get((stage, card.id), 0)
        if stage == "packed" and not scans:
            # Packing is scanned on the orders that ask for it; elsewhere its
            # empty line would be noise about a stage nobody works.
            continue
        seconds = window.article_seconds.get((stage, card.id), [])
        middle = median(seconds) if len(seconds) >= tempo.MIN_INTERVALS else None
        norm: int | None = None
        norm_why: str | None = NO_NORM
        if task is not None and not sees_norm:
            norm_why = NORM_HIDDEN
        elif task is not None:
            # `clock_norm`: the form's soldering 1 is a norm nobody set.
            norm = clock_norm(task, await battery_norms.norm_on(db, card.id, task, today))
            norm_why = None if norm is not None else NO_NORM
        rows.append(
            {
                "stage": stage,
                "scans": scans,
                "per_hour": None if middle is None else productivity.per_hour(middle),
                "seconds": None if middle is None else round(middle, 1),
                "why": None if middle is not None else (FEW_SCANS if scans else NO_SCANS),
                "norm": norm,
                "norm_why": norm_why,
            }
        )
    if not any(row["scans"] for row in rows):
        return _block(None, NO_SCANS)
    return _block({"days": eta.ETA_WINDOW_DAYS, "stages": rows})


async def _made(db: AsyncSession, card: BatteryConfig, now: datetime) -> dict[str, Any]:
    """Packs of the article made ready: today, yesterday by this minute, the week by day."""
    over = spans("day", now)
    today = to_kyiv(now).date()
    days = [today - timedelta(days=back) for back in range(MADE_DAYS - 1, -1, -1)]
    windows = [over.now, over.prev, *(_day(day) for day in days)]
    counts = list((await _ready_counts(db, windows, card.id)).values())
    today_count, yesterday_count, *by_day = (
        [sum(column) for column in zip(*counts, strict=True)] if counts else [0] * len(windows)
    )
    return _block(
        {
            "today": today_count,
            "yesterday_same_time": yesterday_count,
            "days": [
                {"date": day.isoformat(), "count": n} for day, n in zip(days, by_day, strict=True)
            ],
        }
    )


async def _scrap(db: AsyncSession, card: BatteryConfig, now: datetime) -> dict[str, Any]:
    """The share and the causes over the last `SCRAP_DAYS` days, by the defect alert's count."""
    today = to_kyiv(now).date()
    defects, total, share, reasons = await article_share(
        db,
        card.id,
        start_of_day_kyiv(today - timedelta(days=SCRAP_DAYS - 1)),
        start_of_day_kyiv(today + timedelta(days=1)),
    )
    if not defects:
        return _block(None, NO_SCRAP)
    return _block(
        {
            "days": SCRAP_DAYS,
            "defects": defects,
            "total": total,
            "share": share,
            "reasons": [{"reason": reason, "count": count} for reason, count in reasons],
        }
    )


async def _stock(db: AsyncSession, card: BatteryConfig) -> dict[str, Any]:
    """The components one pack needs against the shelf, as the order form checks a draft."""
    answer = await order_stock.check(db, [(card.id, 1, card.name)])
    if not answer["lines"]:
        return _block(None, NO_BOM)
    return _block(answer)


async def _people(db: AsyncSession, card: BatteryConfig, now: datetime) -> dict[str, Any]:
    """Who scanned the article today, by stage; packs, so a second scan of one adds nothing.

    A scan whose person is gone or was never bound is kept as a row without a
    name (invariant 3): the stage's packs must still add up.
    """
    today = to_kyiv(now).date()
    rows = (
        await db.execute(
            select(Worker, StageEvent.stage, StageEvent.unit_id)
            .select_from(StageEvent)
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .outerjoin(Worker, Worker.id == StageEvent.worker_id)
            .where(
                StageEvent.stage.in_([*tempo.FAMILY_OF_STAGE, "packed"]),
                StageEvent.scanned_at >= start_of_day_kyiv(today),
                StageEvent.scanned_at < start_of_day_kyiv(today + timedelta(days=1)),
                BatteryUnit.battery_id == card.id,
                Worker.is_hidden.isnot(True),
                _AT_A_TABLE,
            )
            .distinct()
        )
    ).all()
    if not rows:
        return _block(None, NO_SCANS)
    packs: dict[int | None, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    workers: dict[int, Worker] = {}
    for worker, stage, unit_id in rows:
        if worker is not None:
            workers[worker.id] = worker
        family = tempo.FAMILY_OF_STAGE.get(stage, stage)
        packs[worker.id if worker is not None else None][family].add(unit_id)

    def line(worker: Worker | None) -> dict[str, Any]:
        own = packs[worker.id if worker is not None else None]
        return {
            "worker_id": worker.id if worker is not None else None,
            "full_name": worker.full_name if worker is not None else None,
            "post_label": (post_label(worker.specialization) or None) if worker else None,
            "stages": [
                {"stage": stage, "packs": len(own[stage])}
                for stage, _ in TEMPO_STAGES
                if stage in own
            ],
        }

    ranks = await spec_priority_map(db)
    found = [line(w) for w in sorted(workers.values(), key=lambda w: worker_sort_key(ranks, w))]
    if None in packs:
        found.append(line(None))
    return _block(found)


async def battery_page(db: AsyncSession, battery_id: int, viewer: Worker) -> dict[str, Any]:
    """Everything known about one article, block by block (the module docstring)."""
    card = (
        await db.execute(select(BatteryConfig).where(BatteryConfig.id == battery_id))
    ).scalar_one_or_none()
    if card is None:
        raise NotFoundError(BATTERY_NOT_FOUND)
    now = now_kyiv()
    # The plant's own reading. The partner in Dnipro holds the orders' right
    # alone: he is named no people, and no norms, which `order_reads.articles`
    # keeps from him too.
    of_the_plant = Permission.VIEW_ALL_LOGS in permissions_for(viewer)
    return {
        "at": now.isoformat(),
        "card": await _card(db, card),
        "orders": await _orders(db, card),
        "tempo": await _tempo(db, card, to_kyiv(now).date(), of_the_plant),
        "made": await _made(db, card, now),
        "scrap": await _scrap(db, card, now),
        "stock": await _stock(db, card),
        "people": await _people(db, card, now) if of_the_plant else _block(None, NO_RIGHT),
    }
