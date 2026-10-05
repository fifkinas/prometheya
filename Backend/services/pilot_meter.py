"""The pilot's instrument («СК-3», 05.10.2026): what a table tablet's scanner and charge did today.

The pilot of «Т-6» puts one tablet at an assembly bench for two weeks, and three
of the six numbers it must pass are about the tablet itself: the charge at the
end of a shift with the scanner on the hub (1), whether the wedge arrives whole
and under 120 ms through Android (2), and how often the tablet falls off the
network (6). Read by eye they are numbers nobody can replay; here they come off
the server and «Пристрої» shows them under the tablet.

**What the page sends.** Every beat (`station_tablets.record_beat`) carries the
charge it always carried, and now the bursts the page's meter heard since the
previous beat (`wedgeMeter.ts`): for each burst ending in Enter, its length,
the longest pause between two of its keys, the moment, and its shape -- a
serial, a badge, a table sticker, or none of those. The text itself never
leaves the page.

The meter is not the scan hook. Since «СК-6» the hook takes a burst with a
pause up to 400 ms and names a pause over 120 ms slow on the station, and it
drops anything slower; both are exactly what this measure is for, and the
meter hears every burst, delivered or not.

**Where it lives.** Redis, two sorted sets per tablet scored by the moment and
trimmed to a day: `pilot:beats:{id}` and `pilot:bursts:{id}`. A day is what the
panel shows. Redis down: the beat still writes the tablet's row, and the panel
says the measure is unavailable rather than showing zeros.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise

from core.logger import logger
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ, start_of_day_kyiv

# `useWedgeScanner.ts` WEDGE_GAP_MS: a healthy wedge keeps every pause under
# this. Since «СК-6» the hook still takes a slower burst (up to its
# WEDGE_SLOW_GAP_MS, 400) with a warning, but «good» here stays the healthy
# rule: a slow scan is a cable or a hub to look at. Kept in step by hand.
WEDGE_GAP_MS = 120
# «Десять з десяти» -- the pilot's acceptance reads the last ten bursts.
RECENT_BURSTS = 10
# The page queues at most this many between two beats; a minute of scanning
# is a few packs, so sixty is a jammed trigger, not a working bench.
BURSTS_PER_BEAT = 60
# A burst longer than this is no scan the plant prints (a table sticker's
# address is the longest, ≈ 40 characters).
BURST_MAX_LEN = 200
# A pause longer than a minute inside one burst is not a burst; the meter
# itself starts over after a second of silence.
GAP_MAX_MS = 60_000
# A day of history: what the panel shows is today.
KEEP_SECONDS = 86_400
# The keys outlive the trim by a day, so a tablet that went quiet for good
# leaves nothing behind.
KEY_TTL_SECONDS = 2 * KEEP_SECONDS
# The page's clock is the tablet's; a moment further than this from the
# server's is a wrong clock, and the burst is put at the beat's own moment.
CLOCK_SLACK = timedelta(minutes=5)
# `station_tablets.TABLET_BEAT_SECONDS`, the length of one expected silence.
BEAT_SECONDS = 60

SHAPES = ("serial", "badge", "table", "other")


@dataclass(frozen=True)
class Burst:
    at_ms: int
    length: int
    max_gap_ms: int
    shape: str

    @property
    def good(self) -> bool:
        """Whole -- a shape the plant prints -- and under the hook's pause."""
        return self.shape != "other" and self.max_gap_ms < WEDGE_GAP_MS


@dataclass(frozen=True)
class Beat:
    at_ms: int
    battery: int | None
    plugged: bool | None


def _beats_key(tablet_id: int) -> str:
    return f"pilot:beats:{tablet_id}"


def _bursts_key(tablet_id: int) -> str:
    return f"pilot:bursts:{tablet_id}"


def _int(raw: object, low: int, high: int) -> int | None:
    # bool is an int to Python and a lie here.
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw if low <= raw <= high else None


def clean_bursts(raw: object, now: datetime) -> list[Burst]:
    """The page's list, kept to what it can honestly say.

    A malformed entry is dropped, never the beat: a beat refused for one bad
    burst would stop the tablet's row too, and the row is what the panel needs
    most.
    """
    if not isinstance(raw, list):
        return []
    now_ms = int(now.timestamp() * 1000)
    slack_ms = int(CLOCK_SLACK.total_seconds() * 1000)
    out: list[Burst] = []
    for item in raw[:BURSTS_PER_BEAT]:
        if not isinstance(item, dict):
            continue
        length = _int(item.get("len"), 1, BURST_MAX_LEN)
        gap = _int(item.get("max_gap_ms"), 0, GAP_MAX_MS)
        shape = item.get("shape")
        if length is None or gap is None or shape not in SHAPES:
            continue
        at = _int(item.get("at"), 0, 2**53)
        # A burst can only have come before the beat that carries it, and not
        # longer ago than the meter's queue lasts.
        if at is None or not now_ms - KEEP_SECONDS * 1000 <= at <= now_ms + slack_ms:
            at = now_ms
        out.append(Burst(at_ms=at, length=length, max_gap_ms=gap, shape=str(shape)))
    return out


async def record(
    tablet_id: int,
    *,
    battery: int | None,
    plugged: bool | None,
    bursts: list[Burst],
    now: datetime | None = None,
) -> None:
    """Add one beat and its bursts to the tablet's day. Never raises."""
    now = now or datetime.now(UTC)
    now_ms = int(now.timestamp() * 1000)
    floor = now_ms - KEEP_SECONDS * 1000
    plug = "" if plugged is None else ("1" if plugged else "0")
    beat_member = f"{now_ms}:{'' if battery is None else battery}:{plug}"
    try:
        pipe = redis_client.pipeline(transaction=False)
        pipe.zadd(_beats_key(tablet_id), {beat_member: now_ms})
        pipe.zremrangebyscore(_beats_key(tablet_id), "-inf", f"({floor}")
        pipe.expire(_beats_key(tablet_id), KEY_TTL_SECONDS)
        if bursts:
            pipe.zadd(
                _bursts_key(tablet_id),
                {f"{b.at_ms}:{b.length}:{b.max_gap_ms}:{b.shape}": b.at_ms for b in bursts},
            )
        pipe.zremrangebyscore(_bursts_key(tablet_id), "-inf", f"({floor}")
        pipe.expire(_bursts_key(tablet_id), KEY_TTL_SECONDS)
        await pipe.execute()
    except Exception as exc:
        logger.warning(f"[ПІЛОТ] Redis недоступний, замір планшета #{tablet_id} пропущено: {exc}")


def _parse_burst(member: str) -> Burst | None:
    parts = member.split(":")
    if len(parts) != 4 or parts[3] not in SHAPES:
        return None
    try:
        return Burst(int(parts[0]), int(parts[1]), int(parts[2]), parts[3])
    except ValueError:
        return None


def _parse_beat(member: str) -> Beat | None:
    parts = member.split(":")
    if len(parts) != 3:
        return None
    try:
        at = int(parts[0])
        battery = int(parts[1]) if parts[1] else None
    except ValueError:
        return None
    plugged = None if parts[2] == "" else parts[2] == "1"
    return Beat(at, battery, plugged)


def summarise_bursts(bursts: Iterable[Burst]) -> dict:
    """Today's bursts as the pilot reads them: the last ten, the day, the slowest pause."""
    rows = sorted(bursts, key=lambda b: b.at_ms)
    recent = rows[-RECENT_BURSTS:]
    return {
        "count": len(rows),
        "good": sum(1 for b in rows if b.good),
        "recent": len(recent),
        "recent_good": sum(1 for b in recent if b.good),
        # The longest pause inside any burst today: how close the scanner runs
        # to the healthy 120 ms and to the hook's 400 ms ceiling («СК-6»),
        # which «good» alone cannot say.
        "slowest_gap_ms": max((b.max_gap_ms for b in rows), default=None),
        "not_whole": sum(1 for b in rows if b.shape == "other"),
    }


def missed_in(gap_ms: int) -> int:
    """Beats that should have come inside one silence between two that did."""
    return max(0, math.floor(gap_ms / (BEAT_SECONDS * 1000) + 0.5) - 1)


def summarise_beats(beats: Iterable[Beat]) -> dict | None:
    """Today's beats: how many came, how many did not, the charge from first to last."""
    rows = sorted(beats, key=lambda b: b.at_ms)
    if not rows:
        return None
    missed = sum(missed_in(b.at_ms - a.at_ms) for a, b in pairwise(rows))
    charged = [b for b in rows if b.battery is not None]

    def moment(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000, tz=UTC).isoformat()

    return {
        "received": len(rows),
        "missed": missed,
        "first_at": moment(rows[0].at_ms),
        "last_at": moment(rows[-1].at_ms),
        "first_battery": charged[0].battery if charged else None,
        "first_battery_at": moment(charged[0].at_ms) if charged else None,
        "last_battery": charged[-1].battery if charged else None,
        "last_battery_at": moment(charged[-1].at_ms) if charged else None,
        "min_battery": min(b.battery for b in charged if b.battery is not None)
        if charged
        else None,
    }


async def read(tablet_ids: list[int], now: datetime | None = None) -> dict[int, dict]:
    """Today's measure per tablet; `{"available": False}` for each when Redis cannot say."""
    if not tablet_ids:
        return {}
    today = (now or datetime.now(UTC)).astimezone(KYIV_TZ).date()
    since_ms = int(start_of_day_kyiv(today).timestamp() * 1000)
    try:
        pipe = redis_client.pipeline(transaction=False)
        for tablet_id in tablet_ids:
            pipe.zrangebyscore(_beats_key(tablet_id), since_ms, "+inf")
            pipe.zrangebyscore(_bursts_key(tablet_id), since_ms, "+inf")
        answers = await pipe.execute()
    except Exception as exc:
        logger.warning(f"[ПІЛОТ] Redis недоступний, замір на «Пристрої» не прочитано: {exc}")
        return {tablet_id: {"available": False} for tablet_id in tablet_ids}

    out: dict[int, dict] = {}
    for index, tablet_id in enumerate(tablet_ids):
        beat_rows = answers[2 * index] or []
        burst_rows = answers[2 * index + 1] or []
        beats = [b for b in (_parse_beat(_text(m)) for m in beat_rows) if b is not None]
        bursts = [b for b in (_parse_burst(_text(m)) for m in burst_rows) if b is not None]
        out[tablet_id] = {
            "available": True,
            "beats": summarise_beats(beats),
            "bursts": summarise_bursts(bursts),
        }
    return out


def _text(member: object) -> str:
    return member.decode() if isinstance(member, bytes) else str(member)


async def forget(tablet_id: int) -> None:
    """A forgotten tablet leaves no measure behind."""
    try:
        await redis_client.delete(_beats_key(tablet_id), _bursts_key(tablet_id))
    except Exception as exc:
        logger.warning(f"[ПІЛОТ] Redis недоступний, замір планшета #{tablet_id} не стерто: {exc}")
