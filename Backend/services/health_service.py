"""What «up» actually means, asked of the things that can be down.

Two callers share this. `GET /health` renders it for the deploy gate and for
anyone looking from outside; the heartbeat job (services/heartbeat.py) refuses
to ping the outside watchdog unless every answer here is yes.

It lives in services rather than core because the scheduler is one of the
things it asks about, and core is not allowed to know about services.
"""

import asyncio
from collections.abc import Awaitable
from datetime import datetime
from typing import Any

from sqlalchemy import literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.redis_client import redis_client
from core.timeutils import now_kyiv, to_kyiv
from database.config import AsyncSessionLocal
from database.models import ScanRefusal, StageEvent

# Each probe gets its own deadline, because the failure worth catching is the
# one that hangs, not the one that raises. On 24.08.2026 the plant looked at a
# spinner all morning: every container was healthy, the server had simply moved
# off its address, and nothing that hung ever came back to say so. Three
# seconds is longer than any of these take when they work and shorter than any
# watchdog's patience when they do not.
HEALTH_PROBE_TIMEOUT_S = 3.0


async def _database_answers() -> bool:
    # `select(literal(1))` rather than the idiomatic raw-SQL one-liner: the
    # structural guard in tests/test_sql_surface.py allows raw SQL in exactly
    # two reviewed places, and a health probe is not worth a third exception
    # to the rule that keeps it out of this codebase. This emits SELECT 1.
    #
    # (That guard reads the source and does not skip comments, so writing the
    # rejected form here in full would trip it — which is why this paragraph
    # talks around it.)
    #
    # Its own session, not one handed in: this has to be able to report that
    # the pool itself is the problem.
    async with AsyncSessionLocal() as db:
        await db.execute(select(literal(1)))
    return True


async def _redis_answers() -> bool:
    return bool(await redis_client.ping())


async def _scheduler_answers() -> bool:
    # Not a round trip -- APScheduler holds the flag in this process. It is
    # here because a backend that came up without its scheduler looks perfect
    # from outside and silently never runs the 17:40 export.
    from services.scheduler_service import scheduler

    return bool(scheduler.running)


async def _probe(name: str, work: Awaitable[bool]) -> tuple[str, bool]:
    try:
        return name, bool(await asyncio.wait_for(work, HEALTH_PROBE_TIMEOUT_S))
    except TimeoutError:
        logger.error("[HEALTH] %s did not answer within %ss", name, HEALTH_PROBE_TIMEOUT_S)
        return name, False
    except Exception as exc:
        logger.error("[HEALTH] %s failed: %s", name, exc)
        return name, False


async def health_snapshot() -> dict[str, bool]:
    """
    All three probes, run together, each bounded by its own deadline.

    All three are load-bearing, so a caller should treat any False as down:
      - the database is the work;
      - Redis holds the login sessions, so without it no QR pairs and nobody
        signs in, even though the rate limiter deliberately fails open;
      - the scheduler is the 17:40 export.
    """
    return dict(
        await asyncio.gather(
            _probe("database", _database_answers()),
            _probe("redis", _redis_answers()),
            _probe("scheduler", _scheduler_answers()),
        )
    )


# =============================================================================
# The deploy waits for a quiet floor («СК-20», D10-2, 30.10.2026)
# =============================================================================

# The floor is quiet when nothing was scanned or refused for this long.
FLOOR_QUIET_SECONDS = 60


async def floor_quiet(db: AsyncSession, now: datetime | None = None) -> dict[str, Any]:
    """Whether the stations are between scans: the deploy swaps the containers then.

    The newest `stage_events` and `scan_refusals` row by id -- the primary
    key, so two index reads whatever the tables' size -- and the later of
    their two times. Quiet when that is more than `FLOOR_QUIET_SECONDS` ago,
    or when there is no row at all. The station's outbox («СК-20») keeps a
    scan through a swap anyway; waiting for a gap only makes it rarer.
    """
    times = [
        (await db.execute(select(column).order_by(key.desc()).limit(1))).scalar_one_or_none()
        for column, key in (
            (StageEvent.scanned_at, StageEvent.id),
            (ScanRefusal.at, ScanRefusal.id),
        )
    ]
    seen = [to_kyiv(t) for t in times if t is not None]
    if not seen:
        return {"quiet": True, "last_scan_at": None, "seconds_since": None}
    last = max(seen)
    since = max(0, int(((now or now_kyiv()) - last).total_seconds()))
    return {
        "quiet": since >= FLOOR_QUIET_SECONDS,
        "last_scan_at": last.isoformat(),
        "seconds_since": since,
    }
