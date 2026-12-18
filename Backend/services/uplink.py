"""Does the server itself reach the outside, and since when («И-14», P-172 D2, D6).

27.11.2026 18:05:13 → 18:10:23 the server's own Wi-Fi was gone, and the first
pulse after it came back told the floor a tablet was «не на зв'язку з 18:05»:
the tablet was fine, the server was the one off the air. The device watch now
asks this module before it blames a device (`station_watch`), and the holes it
counts are said once a day in the backup's success message (`holes_line`).

The probe is one TCP connect a minute to `api.telegram.org:443`, 3 s, no TLS
and no request: the host every alert leaves through, so «the uplink answers»
also means «a message can leave». Where `HEARTBEAT_URL` is set the ping's own
result is the probe and no second connection is made (`heartbeat.pulse`); on
the plant it is not set (P-171 D8), so the connect is what runs there.

The state lives in the process. After a restart the uplink is «up since now»
at its first good probe, which gives every device three quiet minutes after a
deploy -- the same as the hall's ear in `station_watch`.

Tests never reach the network: the autouse fixture `no_uplink_probe` in
`tests/conftest.py` replaces `probe` and puts the witness long ago.
"""

import asyncio
import contextlib
import json
from datetime import datetime, timedelta

from core.logger import logger
from core.plural import plural
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ, as_aware, now_kyiv

UPLINK_HOST = "api.telegram.org"
UPLINK_PORT = 443
UPLINK_TIMEOUT_S = 3.0

# One list per Kyiv day of the return, kept eight days: the backup message
# reads the last 24 hours, and a week of history is there for whoever compares
# before and after the cure of P-171.
HOLES_KEY = "uplink:holes:{day}"
HOLES_TTL_SECONDS = 8 * 24 * 3600

# Since when the outside has answered without a miss; None while it does not,
# and before the first look of this process.
_up_since: datetime | None = None
# Since when it has not answered; None while it does.
_down_since: datetime | None = None


def _reset() -> None:
    """For tests: forget what this process has seen."""
    global _up_since, _down_since
    _up_since = None
    _down_since = None


def uplink_since() -> datetime | None:
    """Since when the server reaches the outside; None while it does not."""
    return _up_since


def is_up() -> bool:
    """Did this minute's look reach the outside?"""
    return _up_since is not None


async def probe() -> bool:
    """One TCP connect to the alert host, no TLS and no request."""
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(UPLINK_HOST, UPLINK_PORT), timeout=UPLINK_TIMEOUT_S
        )
    except (OSError, TimeoutError):
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return True


async def check(now: datetime | None = None, *, ping: bool | None = None) -> bool:
    """The minute's look: the ping's answer when there was one, else the probe.

    A return after a miss appends the hole to Redis. A Redis that does not
    answer loses that one hole and is a log line -- the witness itself never
    depends on it.
    """
    global _up_since, _down_since
    now = now or now_kyiv()
    ok = ping if ping is not None else await probe()
    if ok:
        if _up_since is None:
            _up_since = now
            if _down_since is not None:
                await _record_hole(_down_since, now)
        _down_since = None
    else:
        if _down_since is None:
            _down_since = now
            logger.warning("[ЗВ'ЯЗОК] Сервер не досягає %s:%s", UPLINK_HOST, UPLINK_PORT)
        _up_since = None
    return ok


async def _record_hole(start: datetime, end: datetime) -> None:
    key = HOLES_KEY.format(day=end.astimezone(KYIV_TZ).date().isoformat())
    hole = json.dumps({"from": start.isoformat(), "to": end.isoformat()})
    logger.warning(
        "[ЗВ'ЯЗОК] Зв'язок повернувся: без зв'язку з %s до %s",
        start.astimezone(KYIV_TZ).strftime("%H:%M"),
        end.astimezone(KYIV_TZ).strftime("%H:%M"),
    )
    try:
        await redis_client.rpush(key, hole)
        await redis_client.expire(key, HOLES_TTL_SECONDS)
    except Exception:
        logger.exception("[ЗВ'ЯЗОК] The hole was not written to Redis")


def _minutes(seconds: float) -> int:
    return max(1, round(seconds / 60))


async def holes_of_the_day(now: datetime | None = None) -> list[tuple[datetime, datetime]]:
    """The holes that ended in the last 24 hours, oldest first."""
    now = now or now_kyiv()
    since = now - timedelta(hours=24)
    days = {since.astimezone(KYIV_TZ).date(), now.astimezone(KYIV_TZ).date()}
    holes: list[tuple[datetime, datetime]] = []
    for day in sorted(days):
        for raw in await redis_client.lrange(HOLES_KEY.format(day=day.isoformat()), 0, -1):
            try:
                item = json.loads(raw)
                start = as_aware(datetime.fromisoformat(item["from"]))
                end = as_aware(datetime.fromisoformat(item["to"]))
            except (TypeError, ValueError, KeyError):
                continue
            if since < end <= now:
                holes.append((start, end))
    return sorted(holes, key=lambda hole: hole[1])


async def holes_line(now: datetime | None = None) -> str | None:
    """«⚠️ За добу сервер був без зв'язку …» for the backup message; None on a clean day."""
    try:
        holes = await holes_of_the_day(now)
    except Exception:
        logger.exception("[ЗВ'ЯЗОК] The holes were not read from Redis")
        return None
    if not holes:
        return None
    lengths = [(end - start).total_seconds() for start, end in holes]
    total = _minutes(sum(lengths))
    longest = max(range(len(holes)), key=lambda i: lengths[i])
    at = holes[longest][0].astimezone(KYIV_TZ).strftime("%H:%M")
    # The plan's «{n} разів» agrees with its number: «1 раз», «3 рази», «5 разів».
    times = plural(len(holes), "раз", "рази", "разів")
    return (
        f"⚠️ За добу сервер був без зв'язку {len(holes)} {times}, разом {total} хв "
        f"(найдовше - {_minutes(lengths[longest])} хв о {at})."
    )
