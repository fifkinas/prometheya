"""The pilot's two numbers per table: touches on its screen, opens from a phone («Т-6a»).

The pilot of «Т-6» asks, per table, whether a screen there earns its place: a
tablet, a PC with a touch monitor, or nothing but the worker's own phone. Two
numbers answer it at two weeks, and both are counted here:

- **touches** -- `pointerdown` on the station page, a finger or a mouse alike
  (never a key, never the scanner's wedge), counted by the page since its last
  beat and carried on the beat as `touches: n` -- the tablet's beat and the PC
  page's alike. A beat that failed loses its delta: a measurement, not money;
- **phone opens** -- `GET /production/workplace/{code}`, the phone's view of
  its table: «how often the welder takes his phone out» -- the number a
  headless table has instead of touches. The screen refetches every 30 s and
  on focus, so one (person, table) counts once per five minutes
  (`station:phone_seen:<worker>:<code>`, `SET NX EX 300`); without the guard
  the number would be how long the screen stays open.

**Where.** Redis, one counter per (table, Kyiv day):
`station:touches:<code>:<YYYY-MM-DD>` and `station:phone_opens:<code>:<YYYY-MM-DD>`,
INCRBY, with `EXPIRE` 35 days set on the first increment of the day -- the
two-week pilot and the weeks of reading it. No table, no migration: if the
number is still read a year on, it earns a table then. The day is
`today_kyiv()` (invariant 2): the plant's midnight, not UTC's.

No Redis: the beat and the phone's page still answer, the count is skipped,
and «Пристрої» says «Redis недоступний» instead of a zero.
"""

from __future__ import annotations

from datetime import date, timedelta

from core.errors import ConflictError
from core.logger import logger
from core.redis_client import redis_client
from core.timeutils import today_kyiv

KEEP_SECONDS = 35 * 86_400
# A minute of tapping is a few hundred touches; anything above is a page gone
# wrong, and it must not swamp a pilot's whole day.
TOUCHES_PER_BEAT_MAX = 2_000
DAYS_MAX = 35

# One phone open per (person, table) in this window: the screen's refetches
# and focus returns inside it are the same look at the phone.
PHONE_OPEN_WINDOW_SECONDS = 300

TOUCHES = "touches"
PHONE_OPENS = "phone_opens"

UNAVAILABLE = "Дотики недоступні — Redis недоступний"


def key(kind: str, code: str, day: date) -> str:
    return f"station:{kind}:{code}:{day.isoformat()}"


async def _add(kind: str, code: str, n: int) -> None:
    if n <= 0 or not code:
        return
    name = key(kind, code, today_kyiv())
    try:
        total = int(await redis_client.incrby(name, n))
        # The first increment of the day made the key; only it sets the life,
        # so a busy day's counter is never kept alive past its 35 days.
        if total == n:
            await redis_client.expire(name, KEEP_SECONDS)
    except Exception as exc:
        logger.warning(f"[ПРИСТРОЇ] counter {kind} of table {code} not written: {exc}")


async def add_touches(code: str, touches: int) -> None:
    """The touches a beat carried, added to its table's day."""
    await _add(TOUCHES, code, min(max(int(touches or 0), 0), TOUCHES_PER_BEAT_MAX))


def seen_key(worker_id: int, code: str) -> str:
    return f"station:phone_seen:{worker_id}:{code}"


async def add_phone_open(worker_id: int, code: str) -> None:
    """One phone opened this table's page -- once per person and table in five minutes."""
    if not code:
        return
    try:
        first = await redis_client.set(
            seen_key(worker_id, code), "1", nx=True, ex=PHONE_OPEN_WINDOW_SECONDS
        )
    except Exception as exc:
        logger.warning(f"[ПРИСТРОЇ] phone open of table {code} not counted: {exc}")
        return
    if first:
        await _add(PHONE_OPENS, code, 1)


def _int(raw: str | bytes | int | None) -> int:
    """A counter as Redis returns it; a missing key is a zero."""
    if raw is None:
        return 0
    try:
        return int(raw)
    except ValueError:
        return 0


async def read_today(codes: list[str]) -> dict[str, dict] | None:
    """Today's two numbers per table; None when Redis cannot say."""
    wanted = sorted({c for c in codes if c})
    if not wanted:
        return {}
    day = today_kyiv()
    names = [key(kind, code, day) for code in wanted for kind in (TOUCHES, PHONE_OPENS)]
    try:
        values = await redis_client.mget(names)
    except Exception as exc:
        logger.warning(f"[ПРИСТРОЇ] touches not read: {exc}")
        return None
    return {
        code: {"touches": _int(values[2 * i]), "phone_opens": _int(values[2 * i + 1])}
        for i, code in enumerate(wanted)
    }


async def read_days(codes: list[str], days: int) -> dict[str, list[dict]]:
    """The last `days` Kyiv days per table, newest first; ConflictError when Redis is down."""
    wanted = sorted({c for c in codes if c})
    span = min(max(days, 1), DAYS_MAX)
    today = today_kyiv()
    dates = [today - timedelta(days=i) for i in range(span)]
    if not wanted:
        return {}
    names = [
        key(kind, code, day) for code in wanted for day in dates for kind in (TOUCHES, PHONE_OPENS)
    ]
    try:
        values = await redis_client.mget(names)
    except Exception as exc:
        logger.warning(f"[ПРИСТРОЇ] touches by day not read: {exc}")
        raise ConflictError(UNAVAILABLE) from exc
    out: dict[str, list[dict]] = {}
    at = 0
    for code in wanted:
        rows = []
        for day in dates:
            rows.append(
                {
                    "day": day.isoformat(),
                    "touches": _int(values[at]),
                    "phone_opens": _int(values[at + 1]),
                }
            )
            at += 2
        out[code] = rows
    return out
