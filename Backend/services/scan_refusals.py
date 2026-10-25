"""Refusals counted («СК-2», 05.10.2026): how often a table's scan was turned away, and why.

A refused scan leaves nothing behind: `record_scan` writes no event, the
station shows the sentence for ten seconds, and a headless PC shows it to
nobody. So a scanner that misreads every third label, a rack of packs brought
to the wrong stage, or a badge that stopped working were all invisible unless
somebody stood at the bench. This module keeps the count.

**What is counted.** Every 4xx of the three station doors -- `/production/scan`,
`/production/test-result` and `/auth/station-badge` -- that the route itself or
its rate limiter gave, per table and per day, under one of eight classes:
`duplicate`, `stage`, `defect`, `label`, `table`, `badge`, `rate`, `other`.
The class, never the sentence: the sentences carry the serial, the time and a
person's name, and none of that belongs in a counter. No badge token and no
serial goes into a key; the key holds the date, the table's code and the class.

**What is not.** The STATION gate's refusals (off the plant network, a locked
kiosk) come before the counter on purpose: they are about the device, not the
table, and a phone poking the route from the car park is no bench's number. A
malformed body (422 from the schema) is a bug in the page, not a refusal. A
table code nobody created («Стіл … не знайдено») has no card to show a count
on. A 5xx is the server's fault and the error tracker's business.

**Where it lives.** Redis, one counter per (day, table, class), kept seven
days -- what «Пристрої» and «Звірка» show is today, and a week is enough to
compare. Redis down: the scan answers exactly as it would, and the panel says
the count is unavailable rather than showing zeros.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ
from database.models import Workplace
from services import production_service as production
from services.worker_badges import BADGE_REFUSED

# A week: «сьогодні» on the panel, and the same days of last week on «Звірка».
KEEP_SECONDS = 7 * 86_400

# The table codes the counter keys by -- `production_service._WORKPLACE_CODE_RE`.
# Anything else in the body is not a table and is not counted.
CODE_RE = re.compile(r"[0-9a-z_]{1,16}")

DUPLICATE = "duplicate"
STAGE = "stage"
DEFECT = "defect"
LABEL = "label"
TABLE = "table"
BADGE = "badge"
RATE = "rate"
OTHER = "other"
# The order the panel names them in when two counts are equal.
REASONS = (DUPLICATE, STAGE, DEFECT, LABEL, TABLE, BADGE, RATE, OTHER)

_SENTENCES: dict[str, tuple[str, ...]] = {
    DUPLICATE: (
        production.DUPLICATE_SCAN,
        production.ASSEMBLED_ALREADY,
        production.ALREADY_PASSED,
    ),
    STAGE: (
        production.NOT_WELDED,
        production.NOT_SOLDERED,
        production.NOT_ASSEMBLED,
        production.PAST_ASSEMBLY,
        production.ALREADY_READY,
        production.NO_STAGES_HERE,
        production.TESTING_NEEDS_VERDICT,
        production.VERDICT_ONLY_AT_TESTING,
        production.TABLE_KIND_UNSET_UNBOUND,
        production.POST_HAS_NO_STAGE,
        production.DEFECT_ON_A_BLANK,
        # «КЯ-1»: «Брак» pressed at the testing bench, a stage the table could
        # not have received the pack from, a pack already past the table, or a
        # stage the pack has not reached yet.
        production.FLOOR_DEFECT_AT_TESTING,
        production.FLOOR_DEFECT_STAGE,
        production.FLOOR_DEFECT_PAST_TABLE,
        production.FLOOR_DEFECT_NOT_REACHED,
    ),
    DEFECT: (production.IN_DEFECT, production.DEFECT_AT_ASSEMBLY, production.SCRAPPED),
    LABEL: (
        production.MALFORMED_SERIAL,
        production.BAD_CHECK_DIGIT,
        production.UNKNOWN_SERIAL,
        production.DISCARDED_SERIAL,
        production.ERASED_SERIAL,
    ),
    TABLE: (production.INACTIVE_WORKPLACE, production.TABLE_RESTRICTED),
    BADGE: (BADGE_REFUSED,),
}

_PLACEHOLDER = re.compile(r"\\\{[a-z_]+\\\}")


def _pattern(template: str) -> re.Pattern[str]:
    """A sentence template as a regex: the text exact, each `{field}` anything."""
    return re.compile(_PLACEHOLDER.sub(".*?", re.escape(template)), re.DOTALL)


_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (_pattern(sentence), reason)
    for reason, sentences in _SENTENCES.items()
    for sentence in sentences
)
_NOT_COUNTED = _pattern(production.UNKNOWN_WORKPLACE)


def classify(status: int, detail: object) -> str | None:
    """The class of one refusal, or None when it is not a table's refusal to count."""
    if not 400 <= status < 500:
        return None
    if status == 429:
        return RATE
    if not isinstance(detail, str):
        return OTHER
    if _NOT_COUNTED.fullmatch(detail):
        return None
    for pattern, reason in _PATTERNS:
        if pattern.fullmatch(detail):
            return reason
    return OTHER


def _day(now: datetime | None) -> date:
    return (now or datetime.now(UTC)).astimezone(KYIV_TZ).date()


def _key(day: date, code: str, reason: str) -> str:
    return f"scan_refusals:{day.isoformat()}:{code}:{reason}"


async def count(code: str, reason: str, now: datetime | None = None) -> None:
    """Add one refusal to the table's day. Never raises -- the scan's answer comes first."""
    if not CODE_RE.fullmatch(code) or reason not in REASONS:
        return
    key = _key(_day(now), code, reason)
    try:
        pipe = redis_client.pipeline(transaction=False)
        pipe.incr(key)
        pipe.expire(key, KEEP_SECONDS)
        await pipe.execute()
    except Exception as exc:
        logger.warning(f"[ВІДМОВИ] Redis недоступний, відмову столу «{code}» не пораховано: {exc}")


def summarise(values: Iterable[object]) -> dict:
    """One table's eight counters as the panel reads them: the total and the non-zero classes."""
    by_reason = {}
    for reason, raw in zip(REASONS, values, strict=True):
        try:
            n = int(raw) if raw is not None else 0  # type: ignore[call-overload]
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            by_reason[reason] = n
    return {"available": True, "total": sum(by_reason.values()), "by_reason": by_reason}


async def read(codes: Iterable[str], day: date | None = None) -> dict[str, dict]:
    """The day's refusals per table; `{"available": False}` for each when Redis cannot say."""
    tables = sorted({c for c in codes if isinstance(c, str) and CODE_RE.fullmatch(c)})
    if not tables:
        return {}
    day = day or _day(None)
    keys = [_key(day, code, reason) for code in tables for reason in REASONS]
    try:
        values = await redis_client.mget(keys)
    except Exception as exc:
        logger.warning(f"[ВІДМОВИ] Redis недоступний, відмови столів не прочитано: {exc}")
        return {code: {"available": False} for code in tables}
    width = len(REASONS)
    return {
        code: summarise(values[index * width : (index + 1) * width])
        for index, code in enumerate(tables)
    }


def readable(day: date, now: datetime | None = None) -> bool:
    """Whether a day's counters can still exist: today and the six days before it."""
    delta = (_day(now) - day).days
    return 0 <= delta < KEEP_SECONDS // 86_400


async def for_day(db: AsyncSession, day: date, now: datetime | None = None) -> dict:
    """«Звірка»'s block: every table refused that day, the most refused first.

    `kept` is false for a day the counters no longer reach (older than a week,
    or not yet come), `available` false when Redis cannot say; either way
    `tables` is empty and the panel says which, never «0».
    """
    if not readable(day, now):
        return {"kept": False, "available": True, "tables": []}
    rows = (await db.execute(select(Workplace.code, Workplace.label_uk))).all()
    labels = {row.code: row.label_uk for row in rows}
    counts = await read(labels, day)
    if any(not entry["available"] for entry in counts.values()):
        return {"kept": True, "available": False, "tables": []}
    tables = [
        {
            "code": code,
            "label_uk": labels[code],
            "total": entry["total"],
            "by_reason": entry["by_reason"],
        }
        for code, entry in counts.items()
        if entry["total"] > 0
    ]
    tables.sort(key=lambda t: (-t["total"], t["code"]))
    return {"kept": True, "available": True, "tables": tables}
