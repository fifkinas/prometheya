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
* `bonus_kopecks`, `bonus_enabled`, `threshold` — money the payroll does not
  yet pay (`payroll_settings.piece_bonus_enabled` is off, and «З-7» ships the
  line last on purpose). A figure on a phone is read as a promise, and the
  M-6 lesson is that a number the screen never draws has no business in its
  payload either.
* Anybody else's name. `worker_day` carries the person's own name on every
  event because management reads it that way; here it is the caller's, and
  the caller knows it.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Worker
from services import norms_service, production_reads

# What a scan says to the person who made it.
EVENT_FIELDS = (
    "serial",
    "battery_name",
    "stage",
    "workplace_code",
    "scanned_at",
    "defect_reason",
    "defect_stage",
)

# What a norm says to them: the percent the people board draws, the articles
# behind it, and never the premium the plant does not pay yet.
ARTICLE_FIELDS = ("battery_name", "count", "norm", "percent")
TASK_FIELDS = ("task", "percent", "without_norm", "over_norm_units")


def _norm_view(norm_day: norms_service.NormDay) -> dict[str, Any]:
    percent, without_norm = norms_service.day_percent(norm_day)
    return {
        "percent": percent,
        "without_norm": without_norm,
        "source": norm_day["source"],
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


async def own_production(db: AsyncSession, worker: Worker, day: date) -> dict[str, Any]:
    """One person's own scanned day: the five counts, the articles, the scans, the norm.

    `printed` is the count that did not exist anywhere before this batch: a
    pack is minted, not scanned, so the person who fills the holders had no
    figure under any read path. It counts LABELS, not packs — the owner read
    the old word «зібрано» over printed stickers on 19.09.2026 and said what
    it was: printing is not assembly until somebody scans a filled holder
    («П-1»). It carries no norm and no pay, and the split by article beside it
    is the owner's «which models», which is all it claims.
    """
    day_view = await production_reads.worker_day(db, worker.id, day)
    assert day_view is not None  # noqa: S101 — the caller's own card, just read by the session
    return {
        "date": day.isoformat(),
        "counts": day_view["counts"],
        "printed_by_battery": day_view["printed_by_battery"],
        "events": [{field: event[field] for field in EVENT_FIELDS} for event in day_view["events"]],
        "norm": _norm_view(await norms_service.worker_norms(db, worker.id, day)),
    }
