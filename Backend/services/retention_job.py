"""The 03:10 pass: every kind with a window is purged by it («Ш-5», 16.10.2026).

One loop over the registry in `retention_windows`, in place of the three
business jobs «Ш-1» removed and the sessions pass that was left:

  * «назавжди» -- the kind is skipped without a query; with every business kind
    at its default the job deletes nothing business and writes nothing;
  * a window -- the kind's own purge, by the predicate its count on the card
    reads, in its own transaction: a failure in one kind is logged with its
    name, the others still run, and the job re-raises at the end so `job_guard`
    reports it (invariant 22);
  * afterwards, when any BUSINESS kind removed anything, ONE journal line under
    «Система» says what went and up to when. The technical kinds go to the log
    only, as the sessions pass always did.

The 03:00 reminder about unexported days is not a window and is untouched.
"""

from datetime import UTC, date, datetime

from core.logger import logger
from core.plural import plural
from database.config import AsyncSessionLocal
from database.models import AdminActionLog
from services.retention_windows import (
    BUSINESS,
    JOURNAL_ACTION,
    RETENTION_KINDS,
    RetentionKind,
    effective_windows,
    until_of,
)

NIGHT_LINE = "Нічне очищення за вікнами зберігання: {parts}"


class RetentionJobError(RuntimeError):
    """One kind or more could not be purged; the others were."""


def _part(kind: RetentionKind, removed: int, until: date) -> str:
    return f"{removed} {plural(removed, *kind.counted)} до {until:%d.%m.%Y}{kind.tail}"


async def apply_retention_windows(now: datetime | None = None) -> dict[str, int]:
    """Purge every kind by its window; returns what each kind removed, for the log and tests."""
    moment = now or datetime.now(UTC)
    async with AsyncSessionLocal() as db:
        windows = await effective_windows(db)

    removed: dict[str, int] = {}
    parts: list[str] = []
    failed: list[tuple[RetentionKind, Exception]] = []
    for kind in RETENTION_KINDS:
        days = windows[kind.code].days
        if days is None:
            continue
        cutoff = kind.cutoff(days, moment)
        try:
            async with AsyncSessionLocal() as db:
                count = await kind.purge(db, cutoff)
                await db.commit()
        except Exception as error:
            logger.exception(f"[ЗБЕРІГАННЯ] Не вдалося очистити «{kind.label_uk}»")
            failed.append((kind, error))
            continue
        removed[kind.code] = count
        if not count:
            continue
        logger.info(f"[ЗБЕРІГАННЯ] «{kind.label_uk}»: видалено {count} (вікно {days} дн.)")
        if kind.group == BUSINESS:
            parts.append(_part(kind, count, until_of(cutoff)))

    if parts:
        async with AsyncSessionLocal() as db:
            db.add(
                AdminActionLog(
                    admin_name="Система",
                    action_type=JOURNAL_ACTION,
                    description=NIGHT_LINE.format(parts=", ".join(parts)),
                )
            )
            await db.commit()

    if failed:
        names = ", ".join(f"«{kind.label_uk}»" for kind, _ in failed)
        first = failed[0][1]
        raise RetentionJobError(f"Не вдалося очистити за вікнами зберігання: {names}") from first
    return removed
