"""What «up» actually means, asked of the things that can be down.

Two callers share this. `GET /health` renders it for the deploy gate and for
anyone looking from outside; the heartbeat job (services/heartbeat.py) refuses
to ping the outside watchdog unless every answer here is yes.

It lives in services rather than core because the scheduler is one of the
things it asks about, and core is not allowed to know about services.
"""

import asyncio
from collections.abc import Awaitable

from sqlalchemy import literal, select

from core.logger import logger
from core.redis_client import redis_client
from database.config import AsyncSessionLocal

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
