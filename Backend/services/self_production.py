"""What a person may know about their own day on the scanned floor («М-5», 17.09.2026).

Until this, everything the scans knew about a person was behind
`VIEW_ALL_LOGS`: the board, the norm percent, the defects, the per-article
split. A worker could see a badge counter and the foreman's `pieces`, and
nothing of the book their own labels were writing. The owner's sentence was
that after the scan the person lands in their profile «with the maximum
information» — this is that, read under their own identity and nobody else's.

Self-scoped by construction, like everything else under `/profile`: there is
no worker id in the signature at all, so no request can ask for another
person's day, and no reviewer has to check whether one could.

Two books, and the phone labels them as two. `stats_service` answers what the
foreman filed («за табелем бригадира»); this answers what the scanners and the
mint recorded («за сканами»). They are allowed to differ — the whole point of
«Звірка» is that they do, until the floor's habits settle — and a screen that
silently added them would hide the very gap the pilot exists to measure.

What is left out, and why:

* `pass_no` and `source` on an event — the floor's bookkeeping. A person needs
  to know a pack came back for a second weld; the pass number is how the
  system counts it, not how they read it.
* The day's `threshold` — the clock already counts «до премії ще N шт» to it.
  The piece bonus the task blocks once priced is retired («ПР-4»); the
  premium the plant pays is the period's, read on the phone from
  `services/premium.py` under «Норма за період», never on the station's wall.
* Anybody else's name. `worker_day` carries the person's own name on every
  event because management reads it that way; here it is the caller's, and
  the caller knows it.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.stealth import stealth_mask
from core.timeutils import now_kyiv
from database.models import BatteryConfig, BatteryUnit, Worker
from services import (
    credit_reads,
    norm_balance,
    norms_service,
    premium,
    production_reads,
    production_service,
)

# What a scan says to the person who made it.
EVENT_FIELDS = (
    "serial",
    "battery_name",
    "stage",
    "workplace_code",
    "scanned_at",
    "defect_reason",
    "defect_stage",
    # «КЯ-15»: what «Мій день» draws -- the tick's id and article, the time a
    # pack took, the break and the pile it opens, whether it counts.
    "id",
    "family",
    "workplace_label",
    "battery_id",
    "battery_color",
    "interval_seconds",
    "is_break",
    "batch_size",
    "batch_head",
    "counted",
)

# The day's frame «Мій день» is drawn against, as management's day read
# carries it («КЯ-15»): the plant's breaks, the norms, the mark.
FRAME_FIELDS = ("breaks_schedule", "family_norms", "norm_articles", "day_norm", "attendance")

# What a norm says to them: the percent the people board draws and the
# articles behind it.
ARTICLE_FIELDS = ("battery_name", "count", "norm", "percent")
TASK_FIELDS = ("task", "percent", "without_norm")


def _norm_view(norm_day: norms_service.NormDay, at_table: bool) -> dict[str, Any]:
    percent, without_norm = norms_service.day_percent(norm_day)
    clock = norm_day["clock"]
    if clock is not None and at_table:
        clock = norms_service.clock_without_money(clock)
    return {
        "percent": percent,
        "without_norm": without_norm,
        "source": norm_day["source"],
        # «У-5»: «до норми ≈ 1 год 05 хв — ≈ о 16:40», the day in segments.
        "clock": clock,
        "tasks": [
            {
                **{field: task[field] for field in TASK_FIELDS},  # type: ignore[literal-required]
                "articles": [
                    {field: article[field] for field in ARTICLE_FIELDS}  # type: ignore[literal-required]
                    for article in task["articles"]
                ],
            }
            for task in norm_day["tasks"]
        ],
    }


async def _latest_card(db: AsyncSession, events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The person's newest scan of the day with the card of its article («У-4», 02.10.2026).

    The «Стіл» tab draws it the way the station does — the model and
    «Перевірте: той самий виріб?» — for a phone that is open at the bench. A
    reprint is a label, not a pack, and is passed over. `events` comes newest
    first.
    """
    newest = next((event for event in events if event["stage"] != "reprint"), None)
    if newest is None:
        return None
    battery = (
        await db.execute(
            select(BatteryConfig)
            .join(BatteryUnit, BatteryUnit.battery_id == BatteryConfig.id)
            .where(BatteryUnit.serial == newest["serial"])
        )
    ).scalar_one_or_none()
    if battery is None:
        return None
    card = (await production_service.battery_cards(db, [battery]))[battery.id]
    return {
        "serial": newest["serial"],
        "stage": newest["stage"],
        "scanned_at": newest["scanned_at"],
        "battery": card,
    }


async def own_production(
    db: AsyncSession, worker: Worker, day: date, at_table: bool = False
) -> dict[str, Any]:
    """One person's own scanned day — and, beside it, the paper their own labels became.

    `counts` is what the scanners recorded for them, `assembled` among them
    since «П-1» (20.09.2026): a pack scanned on a filled holder at the assembly
    bench is work, and it is credited by the binding like every other scan.

    `labels` is the other book, separate on purpose. It counts PAPER — the
    person's own labels of the day, sliced by what became of each: scanned onto
    a pack, thrown in the bin, erased for good, or still lying unused. The owner
    read the old word «зібрано» over printed stickers on 19.09.2026 and said
    what it was, so the phone draws the two as two cards and one screen never
    says «зібрано» twice about two different things. `unused_serials` is the
    list the person ticks to bin what is left at the end of a shift («П-8»); it
    mirrors that button's own WHERE, so the list and the sweep cannot disagree.

    Neither book carries a norm or a premium for the labels: printing is not a
    paid figure until the owner says it is.

    `at_table` is a session opened at a table by the PIN or the badge («Т-1»):
    the clock comes without its premium, as the station's wall reads it.

    `credit` («КЯ-3») is why the norm's count is not the scan count: each pack
    of theirs found faulty on the day, −1 and the day it was found, and each
    pack they redid, +1 (`core/credit.py`). The ordinary first scan is not
    listed — it is the tiles above.
    """
    # The person is the viewer: their own door time is theirs to read
    # (`_sees_door`), and the stealth mask never hides a reader from himself.
    day_view = await production_reads.worker_day(db, worker.id, day, viewer=worker)
    bounds = norms_service.day_bounds(day)
    lines = await credit_reads.window_lines(db, *bounds, [worker.id])
    assert day_view is not None  # noqa: S101 — the caller's own card, just read by the session
    return {
        "date": day.isoformat(),
        "counts": day_view["counts"],
        "printed_by_battery": day_view["printed_by_battery"],
        "labels": day_view["labels"],
        "events": [{field: event[field] for field in EVENT_FIELDS} for event in day_view["events"]],
        "norm": _norm_view(
            (await norms_service.day_norms(db, day, [worker.id], now_kyiv(), lines))[worker.id],
            at_table,
        ),
        "credit": await credit_reads.adjustments(db, lines),
        # «П-5»: the defects this person MADE that were found on the day — not
        # the ones they found, which `counts.tested_defect` already carries.
        "defects_made": await production_reads.defects_made_by(db, worker.id, *bounds),
        # «П-6»: the median between their own scans, or None under two intervals.
        "tempo": day_view["tempo"],
        "batch_sizes": day_view["batch_sizes"],
        **{field: day_view[field] for field in FRAME_FIELDS},
        "latest": await _latest_card(db, day_view["events"]),
        # «КЯ-5»: the unpaid days of the last month, a short day made up on a
        # good one; None when no such day had a norm, and the phone says nothing.
        "norm_balance": await norm_balance.own_balance(
            db, worker.id, day, await stealth_mask(db, worker)
        ),
        # «ПР-3»: the premium's lines under the balance; money, so never on a
        # session opened at a table, and None while «Премія діє з» is empty.
        "premium": None if at_table else await premium.own_lines(db, worker),
    }


async def own_scan_days(db: AsyncSession, worker: Worker, first: date, last: date) -> list[Any]:
    """The caller's own days with scans in `[first, last]` -- «Мій день»'s ‹ and › («КЯ-15»)."""
    days = await production_reads.worker_scan_days(db, worker.id, first, last)
    assert days is not None  # noqa: S101 — the caller's own card, just read by the session
    return days
