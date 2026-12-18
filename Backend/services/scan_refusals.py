"""Refusals counted («СК-2», 05.10.2026): how often a table's scan was turned away, and why.

A refused scan leaves nothing behind: `record_scan` writes no event, the
station shows the sentence on a red card for eight seconds (or until a touch)
and in «Останнє сканування» until the next scan («Р-27p»), and a headless PC
shows it to nobody. The printer's test label (`0000000000`) is no refusal: it
answers 200 «Сканер працює» before the holder and stage rules and is never
counted here. So a scanner that misreads every third label, a rack of packs brought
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

**And kept («КЯ-2», 25.10.2026).** Beside the counter every refusal is a row
of `scan_refusals`, for good: the table, whoever held it at that moment, the
serial (or what the scanner typed when it was not ten digits), the door, the
class and the sentence the station showed. The owner wants to see who keeps
scanning what the line refuses, and the counter forgets the person by design.
The row is written in a session of its own -- the request's may be the one
whose transaction just failed -- and a failure to write it is a log line,
never a different answer at the station. A badge refusal keeps no badge text.

What was scanned is kept verbatim only when it is harmless: ten digits (the
serial column) or a table sticker's address (`…/w/<code>`). Anything else is
kept as its shape -- the length and two characters at each end
(«37 зн.: ab…9f») -- because a string scanned at the wrong screen may be a badge token
or a login QR, and the ERP never stores a secret value. A burst the limiter
stops (`rate`) is counted every time but kept as at most one row per table --
per address when no table is named -- per limiter window (`RATE_ROW_SECONDS`,
a Redis `SET NX EX` marker), so a flood cannot fill the table.

The row names whoever holds the table the station named, exactly as a scan
would credit them: `/scan`, `/test-result` and `/station-badge` all trust the
body's `workplace_code` behind the same STATION gate (factory LAN and a live
kiosk cookie), and nothing ties the code to the device that sent it, so the
refusal is attributed by the same rule the accepted scan is.
The read is `period` (the panel's «Відмови за період» and its workbook),
`person_summary` (the person's card) and `unit_rows` (one pack's timeline).

**Stealth («КЯ-10»).** A person in stealth (`workers.is_hidden`, read at
request time) is «приховано» with no id in every read that names people --
the rows, the totals per person, the workbook and the pack's timeline -- for
a reader below the stealth gate (`core.stealth.sees_hidden`), as the other
production reads hide them; the reader's own name is never masked from
himself. The station's sentence a row keeps may name a hidden person too
(«…о 10:14, {name}»), so their names are replaced in it as well. The totals
per person put every hidden person in one «приховано» line: a line each
would still say how many there are. `person_summary` and `for_day` name
nobody.

**Scope («КЯ-16»).** A refusal names a person, so it is the trade's own
business (`production_reads.person_scope`): a reader who does not lead the
whole plant reads the rows and the totals per person of his own people only,
plus the refusals at a free table, which name nobody. `total` and the totals
per table stay the plant's -- tables are not people -- and `rows_total` is
how many rows this reader's list holds before the cap. On a pack's timeline
a refusal outside the scope stays, its person «інша дільниця» with no id.
The station's sentence of a row names a person too
(«Цей пакет зібрали …, {name}»), so every name outside the scope is replaced
in it by «інша дільниця» (`production_reads.scope_mask`), after the stealth
mask.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import DomainError, ValidationError
from core.logger import logger
from core.redis_client import redis_client
from core.serials import SERIAL_RE
from core.stealth import HIDDEN_NAME, NO_MASK, StealthMask, stealth_mask
from core.timeutils import KYIV_TZ, start_of_day_kyiv, to_kyiv
from database.config import AsyncSessionLocal
from database.models import BatteryUnit, ScanRefusal, Worker, Workplace
from services import production_service as production
from services import quality_alerts
from services.phone_badges import PHONE_CODE_DEAD
from services.production_reads import _within, binding_at, scope_mask
from services.scan_replay import clock_of_body
from services.spec_order import name_sort_key, spec_priority_map, worker_sort_key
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
        # «СК-22»: the ready verdict twice at the testing table within ten minutes.
        production.READY_REPEAT,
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
    # «Т-11»: a dead phone code is a dead badge too, in the phone's words.
    BADGE: (BADGE_REFUSED, PHONE_CODE_DEAD),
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


# =============================================================================
# Kept for good («КЯ-2», 25.10.2026)
# =============================================================================

# The three doors a row names, by the path the station called.
ROUTE_SCAN = "scan"
ROUTE_TEST = "test-result"
ROUTE_BADGE = "station-badge"
ROUTES = (ROUTE_SCAN, ROUTE_TEST, ROUTE_BADGE)
_SOURCES = ("station", "handheld", "manual")

# A row is about a refusal, never about the station waiting: a lock held by
# somebody else's transaction makes the write give up rather than the answer.
_LOCK_TIMEOUT = "SET LOCAL lock_timeout = '2s'"

# Where the write takes its own session. A module attribute so the suite can
# hand it the test's connection: a row committed by a separate session would
# outlive the rolled-back test, and could not see the table the test made.
open_session = AsyncSessionLocal

# The window of the limiters in front of the three doors (`production_scan`,
# `production_scan_addr`, `station_badge` are all 600 s): one `rate` row per
# table, or per address, per window.
RATE_ROW_SECONDS = 600
_RATE_MARK = "scan_refusals_kept:rate:{route}:{who}"

# A table sticker's address, `<base>/w/<code>` (`services/workplace_qr.py`):
# public, printed on the bench, safe to keep as it was scanned.
_STICKER_RE = re.compile(r"https?://[A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?/w/[0-9a-z_]{1,16}/?")


def _shape(text: str) -> str:
    """What was scanned, without the value: «37 зн.: ab…9f», or the length alone when short."""
    if len(text) <= 6:
        return f"{len(text)} зн."
    return f"{len(text)} зн.: {text[:2]}…{text[-2:]}"


def route_of(path: str) -> str | None:
    """The door a request path names, or None for a path that is none of the three.

    «Брак» at a work table (`/production/defect`, «КЯ-1») is the scan's own
    door -- the same gate, counter and budget, a pack in somebody's hand at a
    table -- so its refusal is kept as a `scan` row. Without this the counter
    took it and the row did not, and the chart said 4 where «Звірка» kept 2
    («КЯ-10»). The phone's `/my-table/defect` never reaches here: it carries
    no refusal counter.
    """
    if path.endswith("/station-badge"):
        return ROUTE_BADGE
    if path.endswith("/test-result"):
        return ROUTE_TEST
    if path.endswith("/scan") or path.endswith("/production/defect"):
        return ROUTE_SCAN
    return None


def _scanned(route: str, body: dict[str, Any]) -> tuple[str | None, str | None]:
    """(serial, scanned_text): ten digits go to the first, anything else typed to the second.

    A badge refusal keeps neither: what was scanned there is a badge's token.
    """
    if route == ROUTE_BADGE:
        return None, None
    raw = body.get("serial")
    if not isinstance(raw, str):
        return None, None
    text = raw.strip()
    if SERIAL_RE.fullmatch(text):
        return text, None
    if not text:
        return None, None
    if _STICKER_RE.fullmatch(text) and len(text) <= 64:
        return None, text
    return None, _shape(text)


def _detail_text(detail: object) -> str:
    text = detail if isinstance(detail, str) else str(detail)
    return text[:400]


async def _first_rate_row(route: str, who: str) -> bool:
    """True for the first `rate` refusal of this table (or address) in the window.

    Redis that cannot answer keeps no row: the counter is the record of a
    burst, and a row per hit is what this marker exists to prevent.
    """
    try:
        marked = await redis_client.set(
            _RATE_MARK.format(route=route, who=who), "1", nx=True, ex=RATE_ROW_SECONDS
        )
    except Exception as exc:
        logger.warning(f"[ВІДМОВИ] Мітку відмови «rate» не поставлено: {exc}")
        return False
    return bool(marked)


async def keep(
    route: str,
    reason: str,
    detail: object,
    body: object,
    address: str | None = None,
    status: int | None = None,
    *,
    tid: str | None = None,
) -> None:
    """Write one refusal row. Never raises -- the station's answer comes first.

    Its own session (`open_session`): the request's session has been rolled
    back by `get_db` on the way out, and may have been the one that failed.
    The table, its holder and the pack are read here, at the moment of the
    refusal, so the row says who held the table then.

    «СК-20»: a body carrying the bench fields (`services/scan_replay.py`) is
    kept at its bench time, with the holder at that time and its `client_id`,
    so a resend of the same beep is answered with this row and its `status`.
    A `rate` refusal keeps no `client_id`: the scan behind it was never looked
    at, and its retry must be recorded, not refused again. `tid` is the
    request's kiosk cookie («СК-27»), read by the bench clock as the scan's is.
    """
    if route not in ROUTES or reason not in REASONS or not isinstance(body, dict):
        return
    raw_code = body.get("workplace_code")
    code = raw_code if isinstance(raw_code, str) and CODE_RE.fullmatch(raw_code) else None
    if reason == RATE and not await _first_rate_row(route, code or f"ip:{address}"):
        return
    serial, scanned_text = _scanned(route, body)
    clock = await clock_of_body(body, tid=tid) if route != ROUTE_BADGE else None
    source = None
    if route == ROUTE_SCAN:
        raw_source = body.get("source")
        source = raw_source if raw_source in _SOURCES else "station"
    try:
        async with open_session() as session:
            await session.execute(sa_text(_LOCK_TIMEOUT))
            workplace_id = None
            worker: Worker | None = None
            if code is not None:
                workplace_id = (
                    await session.execute(select(Workplace.id).where(Workplace.code == code))
                ).scalar_one_or_none()
                if workplace_id is not None:
                    worker = (
                        await binding_at(session, workplace_id, clock.at)
                        if clock is not None and clock.taken
                        else await production._credited_worker(session, workplace_id)
                    )
            unit_id = None
            if serial is not None:
                unit_id = (
                    await session.execute(
                        select(BatteryUnit.id).where(BatteryUnit.serial == serial)
                    )
                ).scalar_one_or_none()
            row = ScanRefusal(
                workplace_id=workplace_id,
                workplace_code=code,
                worker_id=worker.id if worker is not None else None,
                worker_name=(worker.full_name or "")[:120] if worker is not None else None,
                unit_id=unit_id,
                serial=serial,
                scanned_text=scanned_text,
                route=route,
                reason=reason,
                detail=_detail_text(detail),
                source=source,
                client_id=clock.client_id if clock is not None and reason != RATE else None,
                http_status=status if status is not None and 400 <= status < 500 else None,
            )
            if clock is not None and clock.taken:
                row.at = clock.at
            session.add(row)
            await session.commit()
    except Exception as exc:
        logger.warning(f"[ВІДМОВИ] Відмову столу «{code}» не записано в журнал відмов: {exc}")
        return
    # «АВ-1»: a table refused again and again is a foreman's errand. The scan
    # door only -- a verdict or a badge is not a pack the line turned away --
    # and never `rate`, which is the station's pace, not the pack. Detached:
    # the station's answer does not wait for the count.
    if route == ROUTE_SCAN and reason != RATE and workplace_id is not None:
        quality_alerts.schedule_streak_check(workplace_id)


# --- The reads -------------------------------------------------------------

# The panel's own bound, the one every period read here has («Ж-6», «Р-21»).
PERIOD_MAX_DAYS = production.MAX_RANGE_DAYS
PERIOD_TOO_LONG = (
    f"Період не більше {PERIOD_MAX_DAYS} днів - оберіть коротший проміжок "
    "або вивантажте кілька файлів"
)
PERIOD_REVERSED = "Початкова дата пізніша за кінцеву"
UNKNOWN_REASON = "Такого класу відмов немає - оберіть клас зі списку"
# The rows the panel draws at most; the totals always cover the whole period.
ROW_CAP = 500
# The workbook's ceiling: past it the period is too wide for one file.
EXPORT_CAP = 20_000
EXPORT_TOO_MANY = "За цей період понад {cap} відмов - оберіть коротший проміжок або звузьте фільтр"

# The class and the door in the floor's words, for the workbook. The panel
# keeps its own copy in `features/production/refusals.ts`.
REASON_WORDS = {
    DUPLICATE: "дублікат",
    STAGE: "не той етап",
    DEFECT: "у браку або списаний",
    LABEL: "хибний номер",
    TABLE: "стіл недоступний",
    BADGE: "бейдж не діє",
    RATE: "забагато сканів",
    OTHER: "інше",
}
ROUTE_WORDS = {ROUTE_SCAN: "сканування", ROUTE_TEST: "результат ВТК", ROUTE_BADGE: "бейдж"}
FREE_TABLE = "стіл вільний"


class PeriodTooWideError(DomainError):
    """A period, or a workbook, wider than one read answers (invariant 20)."""

    status_code = 413


def check_period(start: date, end: date, reason: str | None = None) -> None:
    """Refuse a reversed period (422), one past the cap (413) and an unknown class (422)."""
    if start > end:
        raise ValidationError(PERIOD_REVERSED)
    if (end - start).days + 1 > PERIOD_MAX_DAYS:
        raise PeriodTooWideError(PERIOD_TOO_LONG)
    if reason is not None and reason not in REASONS:
        raise ValidationError(UNKNOWN_REASON)


def _filters(
    start: date,
    end: date,
    worker_id: int | None,
    workplace_id: int | None,
    reason: str | None,
) -> list[Any]:
    # Column order follows `ix_scan_refusals_worker_at` / `_workplace_at` (invariant 20).
    clauses: list[Any] = []
    if worker_id is not None:
        clauses.append(ScanRefusal.worker_id == worker_id)
    if workplace_id is not None:
        clauses.append(ScanRefusal.workplace_id == workplace_id)
    clauses.append(ScanRefusal.at >= start_of_day_kyiv(start))
    clauses.append(ScanRefusal.at < start_of_day_kyiv(end + timedelta(days=1)))
    if reason is not None:
        clauses.append(ScanRefusal.reason == reason)
    return clauses


def _scoped(clauses: list[Any], scope: set[int] | None) -> list[Any]:
    """The filters narrowed to the reader's people, and the free tables that name nobody.

    A deleted card (no id, its copied name kept) is nobody's reach any more, so
    a narrowed reader does not read it.
    """
    if scope is None:
        return clauses
    return [
        *clauses,
        or_(
            ScanRefusal.worker_id.in_(sorted(scope)),
            and_(ScanRefusal.worker_id.is_(None), ScanRefusal.worker_name.is_(None)),
        ),
    ]


def _iso(value: datetime | None) -> str | None:
    return to_kyiv(value).isoformat() if value is not None else None


def _ordered_reasons(by_reason: dict[str, int]) -> dict[str, int]:
    """The classes, the most first and a tie in the panel's order."""
    return dict(sorted(by_reason.items(), key=lambda item: (-item[1], REASONS.index(item[0]))))


async def _people(
    db: AsyncSession, clauses: list[Any], mask: StealthMask = NO_MASK
) -> list[dict[str, Any]]:
    """The totals per person in «посада → прізвище → id» (invariant 28), then the rest.

    A card deleted since keeps its copied name and stands after the living, by
    name; the people the reader may not name are one «приховано» line after
    them; the refusals at a free table are one line at the very end.
    """
    counts: dict[tuple[int | None, str | None], dict[str, int]] = defaultdict(dict)
    for worker_id, worker_name, reason, n in (
        await db.execute(
            select(ScanRefusal.worker_id, ScanRefusal.worker_name, ScanRefusal.reason, func.count())
            .where(*clauses)
            .group_by(ScanRefusal.worker_id, ScanRefusal.worker_name, ScanRefusal.reason)
        )
    ).all():
        key = (worker_id, None if worker_id is not None else worker_name)
        bucket = counts[key]
        bucket[reason] = bucket.get(reason, 0) + int(n)
    if not counts:
        return []
    ids = [key[0] for key in counts if key[0] is not None]
    workers = {
        w.id: w
        for w in (await db.execute(select(Worker).where(Worker.id.in_(ids)))).scalars().all()
    }
    ranks = await spec_priority_map(db)

    def line(worker_id: int | None, name: str | None, by_reason: dict[str, int]) -> dict:
        return {
            "worker_id": worker_id,
            "worker_name": name,
            "total": sum(by_reason.values()),
            "by_reason": _ordered_reasons(by_reason),
        }

    present = [workers[key[0]] for key in counts if key[0] is not None and key[0] in workers]
    living = sorted(
        (w for w in present if not mask.hides(w.id)),
        key=lambda w: worker_sort_key(ranks, w),
    )
    out = [line(w.id, w.full_name, counts[(w.id, None)]) for w in living]
    gone = sorted(
        (key for key in counts if key[0] is None and key[1] is not None),
        key=lambda key: name_sort_key(key[1]),
    )
    # A deleted card is nobody's stealth any more: its copied name stands as it is.
    out.extend(line(None, key[1], counts[key]) for key in gone)
    hidden: dict[str, int] = {}
    for w in present:
        if mask.hides(w.id):
            for reason, n in counts[(w.id, None)].items():
                hidden[reason] = hidden.get(reason, 0) + n
    if hidden:
        out.append(line(None, HIDDEN_NAME, hidden))
    if (None, None) in counts:
        out.append(line(None, None, counts[(None, None)]))
    return out


async def _tables(db: AsyncSession, clauses: list[Any]) -> list[dict[str, Any]]:
    """The totals per table, the most refused first -- tables are not people."""
    counts: dict[tuple[int | None, str | None], dict[str, int]] = defaultdict(dict)
    labels: dict[tuple[int | None, str | None], str | None] = {}
    for workplace_id, code, label, reason, n in (
        await db.execute(
            select(
                ScanRefusal.workplace_id,
                ScanRefusal.workplace_code,
                Workplace.label_uk,
                ScanRefusal.reason,
                func.count(),
            )
            .outerjoin(Workplace, Workplace.id == ScanRefusal.workplace_id)
            .where(*clauses)
            .group_by(
                ScanRefusal.workplace_id,
                ScanRefusal.workplace_code,
                Workplace.label_uk,
                ScanRefusal.reason,
            )
        )
    ).all():
        key = (workplace_id, code)
        counts[key][reason] = counts[key].get(reason, 0) + int(n)
        labels[key] = label
    out: list[dict[str, Any]] = [
        {
            "workplace_id": key[0],
            "workplace_code": key[1],
            "label_uk": labels[key] or key[1],
            "total": sum(by_reason.values()),
            "by_reason": _ordered_reasons(by_reason),
        }
        for key, by_reason in counts.items()
    ]
    out.sort(key=lambda t: (-t["total"], t["workplace_code"] or ""))
    return out


def _holder(
    refusal: ScanRefusal, mask: StealthMask, scope: set[int] | None = None
) -> tuple[int | None, str | None]:
    """(worker_id, worker_name) of the row as this reader may read them."""
    return _within(scope, refusal.worker_id, mask.person(refusal.worker_id, refusal.worker_name))


def _row(
    refusal: ScanRefusal,
    label: str | None,
    mask: StealthMask = NO_MASK,
    scope: set[int] | None = None,
    outside: StealthMask = NO_MASK,
) -> dict[str, Any]:
    worker_id, worker_name = _holder(refusal, mask, scope)
    return {
        "id": refusal.id,
        "at": _iso(refusal.at),
        "workplace_code": refusal.workplace_code,
        "workplace_label": label or refusal.workplace_code,
        "worker_id": worker_id,
        "worker_name": worker_name,
        "serial": refusal.serial,
        "scanned_text": refusal.scanned_text,
        "route": refusal.route,
        "reason": refusal.reason,
        "detail": outside.scrub(mask.scrub(refusal.detail)),
        "source": refusal.source,
    }


async def _found(
    db: AsyncSession, clauses: list[Any], limit: int
) -> list[tuple[ScanRefusal, str | None]]:
    """The rows newest first, each with its table's name today."""
    return [
        (refusal, label)
        for refusal, label in (
            await db.execute(
                select(ScanRefusal, Workplace.label_uk)
                .outerjoin(Workplace, Workplace.id == ScanRefusal.workplace_id)
                .where(*clauses)
                .order_by(ScanRefusal.at.desc(), ScanRefusal.id.desc())
                .limit(limit)
            )
        ).all()
    ]


async def _rows(
    db: AsyncSession,
    clauses: list[Any],
    limit: int,
    mask: StealthMask,
    outside: StealthMask = NO_MASK,
) -> list[dict[str, Any]]:
    return [
        _row(refusal, label, mask, outside=outside)
        for refusal, label in await _found(db, clauses, limit)
    ]


async def period(
    db: AsyncSession,
    start: date,
    end: date,
    *,
    viewer: Worker | None = None,
    scope: set[int] | None = None,
    worker_id: int | None = None,
    workplace_id: int | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """«Відмови за період»: the rows newest first (at most `ROW_CAP`), and the totals.

    The totals per person and per table cover the whole filtered period, so a
    capped list never makes a count smaller than it is; `capped` says the list
    was cut and `rows_total` how many rows there are, `total` the plant's
    count. `viewer` decides the stealth mask; none is the mask for everybody.
    `scope` is the reader's people (`production_reads.person_scope`); None is
    the plant.
    """
    check_period(start, end, reason)
    clauses = _filters(start, end, worker_id, workplace_id, reason)
    own = _scoped(clauses, scope)
    mask = await stealth_mask(db, viewer)
    total = await _count(db, clauses)
    rows_total = total if scope is None else await _count(db, own)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "total": total,
        "rows_total": rows_total,
        "capped": rows_total > ROW_CAP,
        "rows": await _rows(db, own, ROW_CAP, mask, await scope_mask(db, scope)),
        "by_person": await _people(db, own, mask),
        "by_table": await _tables(db, clauses),
    }


async def _count(db: AsyncSession, clauses: list[Any]) -> int:
    return int(
        (
            await db.execute(select(func.count()).select_from(ScanRefusal).where(*clauses))
        ).scalar_one()
    )


async def total_between(db: AsyncSession, start: date, end: date) -> int:
    """Every refusal kept in the Kyiv days `[start, end]` -- the digest's figure («АВ-3»).

    From the rows, not the counters: the Monday digest reads a week the
    counters no longer reach.
    """
    return await _count(db, _filters(start, end, None, None, None))


async def person_summary(db: AsyncSession, worker_id: int, start: date, end: date) -> dict:
    """One line on the person's card: how many refusals at the tables they held, by class."""
    by_reason: dict[str, int] = {}
    for reason, n in (
        await db.execute(
            select(ScanRefusal.reason, func.count())
            .where(*_filters(start, end, worker_id, None, None))
            .group_by(ScanRefusal.reason)
        )
    ).all():
        by_reason[reason] = int(n)
    return {"total": sum(by_reason.values()), "by_reason": _ordered_reasons(by_reason)}


async def sheet(
    db: AsyncSession,
    start: date,
    end: date,
    *,
    viewer: Worker | None = None,
    scope: set[int] | None = None,
    worker_id: int | None = None,
    workplace_id: int | None = None,
    reason: str | None = None,
) -> tuple[list[str], list[list[Any]]]:
    """The workbook «Відмови сканування»: one line a refusal, newest first, bounded.

    The reader's own rows only, as on the panel (`scope`, «КЯ-16»).
    """
    check_period(start, end, reason)
    clauses = _scoped(_filters(start, end, worker_id, workplace_id, reason), scope)
    total = await _count(db, clauses)
    if total > EXPORT_CAP:
        raise PeriodTooWideError(EXPORT_TOO_MANY.format(cap=f"{EXPORT_CAP:,}".replace(",", " ")))
    mask = await stealth_mask(db, viewer)
    outside = await scope_mask(db, scope)
    headers = ["Час", "Стіл", "Людина", "Номер або текст", "Клас", "Двері", "Що відповів стіл"]
    lines = [
        [
            to_kyiv(refusal.at).strftime("%d.%m.%Y %H:%M:%S"),
            label or refusal.workplace_code or "",
            _holder(refusal, mask)[1] or FREE_TABLE,
            refusal.serial or refusal.scanned_text or "",
            REASON_WORDS.get(refusal.reason, refusal.reason),
            ROUTE_WORDS.get(refusal.route, refusal.route),
            outside.scrub(mask.scrub(refusal.detail)),
        ]
        for refusal, label in await _found(db, clauses, EXPORT_CAP)
    ]
    return headers, lines


async def unit_rows(
    db: AsyncSession,
    serial: str,
    viewer: Worker | None = None,
    scope: set[int] | None = None,
) -> list[dict[str, Any]]:
    """One pack's own refusals, oldest first, for its timeline.

    By the pack's key, not the text: a refusal is the pack's only once the
    serial named a pack that existed, and a deleted test pack («КЯ-8») takes
    its refusals' link with it (SET NULL) while the rows stay in the report.
    Outside `scope` the row stays and its person reads «інша дільниця».
    """
    mask = await stealth_mask(db, viewer)
    outside = await scope_mask(db, scope)
    return [
        _row(refusal, label, mask, scope, outside)
        for refusal, label in (
            await db.execute(
                select(ScanRefusal, Workplace.label_uk)
                .join(BatteryUnit, BatteryUnit.id == ScanRefusal.unit_id)
                .outerjoin(Workplace, Workplace.id == ScanRefusal.workplace_id)
                .where(BatteryUnit.serial == serial)
                .order_by(ScanRefusal.at, ScanRefusal.id)
            )
        ).all()
    ]
