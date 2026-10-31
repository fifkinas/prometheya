"""The record at the bench («СК-20», 30.10.2026): a scan the device kept and sent later.

The owner, 29.10.2026: the server dies or deploys, the scans are kept on the
station and sent by themselves when the server is back -- credited to the
right person at the right minute. The station page keeps an outbox; this
module is the server's half of that contract, shared by `production_service`
(the scan and the verdict) and `scan_refusals.keep` (the refusal row), so the
event and the refusal read one clock the same way.

**The fields.** `/production/scan` and `/production/test-result` take three
optional ones beside today's body: `client_id` (a UUID the device mints once
per beep and sends with every retry of it), `scanned_at` (the device's clock
at the beep, ISO with an offset) and `sent_at` (the device's clock at this
send). A body with none of them is today's path, byte for byte, answer
included.

**The evidence** (the review of 30.10.2026, plan P-32). A device's word about
when it beeped decides who is paid, so it is believed only where the server
itself saw the device out of contact. The station beats -- the PC page's and
the tablet's, once a minute -- are the server's record of contact per table:
`record_contact` keeps the last beat (`station:lastbeat:{code}`) and, when a
beat arrives more than `CONTACT_GAP_SECONDS` after the previous one, the gap
between them (`station:gaps:{code}`, a sorted set scored by the gap's start,
kept 72 h). `device_was_silent_at` is true only inside a recorded, closed
gap -- a beat before the moment and a beat after it (the session's ruling of
31.10.2026). A table whose page merely stopped beating is not evidence: a gap
still open reads as «no», so the station beats first (its page beat) and
flushes its outbox only after that beat is answered -- the gap is closed on
record before the replays arrive. The WS `subscribed` message records nothing. A table
with no beat history is never silent. Only the server's own record decides
-- never `sent_at` or any other time in the body.

**The time.** The device's `scanned_at`, less the device's drift
(`sent_at` - arrival, 0 without `sent_at`), is the bench time. Within
`LIVE_TOLERANCE` of the arrival it is a live send and the arrival is stored,
as today. Otherwise it is TAKEN only when it lies inside [arrival - 72 h,
arrival] -- never later than the arrival -- AND the device was silent then; anything else stores the
arrival time and says `time_corrected: true`. A taken time is never earlier
than the pack's previous step (`production_service`, the clamp), which also
says `time_corrected: true`. Every answer to a body that carries the fields
says `queued_seconds` (arrival - bench time, 0 without `scanned_at`) and
`drift_seconds` (the device's clock minus the server's, 0 without
`sent_at`) for the device panel.

**The credit** goes by the binding in force at a taken time
(`production_reads.binding_at`): a person who left the table before the
queue flushed keeps the scan, and whoever sits there when the server returns
does not get it -- and the journal says so whenever the two differ.

**The replay.** A `client_id` already in `stage_events` answers the event it
wrote, `replayed: true`; one already in `scan_refusals` answers the refusal
kept for it, the same status and sentence, `replayed: true`
(`ReplayedRefusalError`). Never a fresh «вже відсканований» for the device's
own earlier write.

**The chain rule.** Devices flush independently, so a soldering scan may
arrive before the welding scan of the same pack from another device's queue.
A chain refusal («ще не зварений», «ще не зібрано», «ще не пройшов паяння»)
of a scan whose bench time is older than `CHAIN_WAIT_AFTER`, younger than
`CHAIN_WAIT_UNTIL`, and inside the device's silence is answered 409 with
`retry_after` and `attempts` (`ChainWaitError`, counted per `client_id` in
`scan:chainwait:{id}`) and keeps nothing: the device retries every minute.
Without the evidence, older than a day, or fresh, it is kept and answered as
today -- a made-up old time buys no silence.

**The waiting on record** (the session's ruling of 31.10.2026). The fifth
«retry» of one beep keeps ONE refusal row (`CHAIN_WAIT_KEPT`, class `stage`)
on the «Відмови» shelf, so a pack whose previous stage never arrives is
visible to the office; the answer stays the 409 above. Once per `client_id`
(`scan:chainwait:kept:{id}`, the attempts' TTL), and the row carries no
`client_id`: the beep's later retries still wait or land, never replay it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from core.errors import ConflictError, DomainError
from core.logger import logger
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ, now_kyiv

# The window a device's clock is believed in: the past three days, never the future.
CLIENT_TIME_PAST = timedelta(hours=72)
# A bench time this little before the arrival is a live send: the arrival is stored.
LIVE_TOLERANCE = timedelta(seconds=120)
# A beat later than this after the previous one leaves a contact gap.
CONTACT_GAP_SECONDS = 120
# The gaps are kept as long as a device's time is believed.
GAP_KEEP_SECONDS = int(CLIENT_TIME_PAST.total_seconds())
# The chain rule's wait: a scan queued longer than ten minutes may be waiting
# for its previous stage from another device; past a day nothing is coming.
CHAIN_WAIT_AFTER = timedelta(minutes=10)
CHAIN_WAIT_UNTIL = timedelta(hours=24)
CHAIN_RETRY_SECONDS = 60
# The attempts counter outlives the day of waiting by an hour.
CHAIN_ATTEMPTS_TTL_SECONDS = 25 * 3600

_LAST_BEAT = "station:lastbeat:{code}"
_GAPS = "station:gaps:{code}"
_ATTEMPTS = "scan:chainwait:{client_id}"
_ATTEMPTS_KEPT = "scan:chainwait:kept:{client_id}"
# The attempt that puts the waiting on the «Відмови» shelf, once per beep.
CHAIN_WAIT_KEEP_AT = 5
CHAIN_WAIT_KEPT = f"чекає на попередній етап: {CHAIN_WAIT_KEEP_AT} спроб"

CHAIN_WAIT = (
    "Попередній етап цього виробу ще не надійшов на сервер — скан чекає на пристрої "
    "і повториться за хвилину."
)


class ChainWaitError(ConflictError):
    """A queued scan the chain rule refuses for now: retry, keep nothing («СК-20»)."""

    def __init__(self, attempts: int | None) -> None:
        super().__init__(CHAIN_WAIT, code="chain_wait")
        self.extra = {"retry_after": CHAIN_RETRY_SECONDS, "attempts": attempts}


class ReplayedRefusalError(DomainError):
    """The refusal kept for this `client_id`, answered again exactly as the first time."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail, code=None)
        self.status_code = status
        self.extra = {"replayed": True}


def _aware(value: datetime) -> datetime:
    """A device time as an aware value; a naive one is read as Kyiv's wall clock."""
    return value.replace(tzinfo=KYIV_TZ) if value.tzinfo is None else value


def _code(workplace_code: str) -> str:
    return (workplace_code or "").strip().lower()


# --- The evidence: the station beats as the record of contact ---------------


async def record_contact(workplace_code: str, now: datetime | None = None) -> None:
    """Note one beat from this table, and the gap since the previous one if it was long.

    Never raises: a beat's answer comes first, and a lost note only means a
    later replay is stored at its arrival time -- the safe side.
    """
    code = _code(workplace_code)
    if not code:
        return
    stamp = (now or now_kyiv()).timestamp()
    last_key, gaps_key = _LAST_BEAT.format(code=code), _GAPS.format(code=code)
    try:
        raw = await redis_client.getset(last_key, repr(stamp))
        pipe = redis_client.pipeline(transaction=False)
        pipe.expire(last_key, GAP_KEEP_SECONDS)
        previous = float(raw) if raw is not None else None
        if previous is not None and stamp - previous > CONTACT_GAP_SECONDS:
            pipe.zadd(gaps_key, {f"{previous!r}:{stamp!r}": previous})
            pipe.expire(gaps_key, GAP_KEEP_SECONDS)
        pipe.zremrangebyscore(gaps_key, "-inf", stamp - GAP_KEEP_SECONDS)
        await pipe.execute()
    except Exception as exc:
        logger.warning("[СК-20] contact of table %s not recorded: %s", code, exc)


async def device_was_silent_at(
    redis: Any, workplace_code: str, at: datetime, now: datetime | None = None
) -> bool:
    """Whether the server heard nothing from this table at `at` (see the module docstring).

    Only inside a recorded, closed gap -- a beat before `at` and a beat after
    it -- and never later than `now` (the server's clock, never the device's).
    The time since the last beat is not a gap: the page may simply have
    stopped. Redis that cannot answer reads as «no»: without the evidence a
    device's time is not believed.
    """
    code = _code(workplace_code)
    moment = at.timestamp()
    if moment > (now or now_kyiv()).timestamp():
        return False
    try:
        nearest = await redis.zrevrangebyscore(
            _GAPS.format(code=code), moment, "-inf", start=0, num=1
        )
    except Exception as exc:
        logger.warning("[СК-20] contact of table %s not read: %s", code, exc)
        return False
    if not nearest:
        return False
    member = nearest[0].decode() if isinstance(nearest[0], bytes) else str(nearest[0])
    try:
        start, end = (float(part) for part in member.split(":"))
    except ValueError:
        return False
    return start <= moment <= end


async def count_chain_wait(client_id: UUID | None) -> int | None:
    """One more «retry in a minute» for this beep; the count, or None when it cannot be kept."""
    if client_id is None:
        return None
    key = _ATTEMPTS.format(client_id=client_id)
    try:
        pipe = redis_client.pipeline(transaction=False)
        pipe.incr(key)
        pipe.expire(key, CHAIN_ATTEMPTS_TTL_SECONDS)
        attempts, _ = await pipe.execute()
    except Exception as exc:
        logger.warning("[СК-20] chain wait of %s not counted: %s", client_id, exc)
        return None
    return int(attempts)


async def chain_wait_row_due(body: object, attempts: int | None) -> bool:
    """True once per beep, at its `CHAIN_WAIT_KEEP_AT`-th wait or later (see the docstring).

    Redis that cannot answer keeps no row: a row per retry is what the mark
    exists to prevent, and the waiting is still answered.
    """
    if attempts is None or attempts < CHAIN_WAIT_KEEP_AT or not isinstance(body, dict):
        return False
    client_id = _parse_uuid(body.get("client_id"))
    if client_id is None:
        return False
    try:
        marked = await redis_client.set(
            _ATTEMPTS_KEPT.format(client_id=client_id),
            "1",
            nx=True,
            ex=CHAIN_ATTEMPTS_TTL_SECONDS,
        )
    except Exception as exc:
        logger.warning("[СК-20] chain wait of %s not marked: %s", client_id, exc)
        return False
    return bool(marked)


# --- The clock of one request ------------------------------------------------


@dataclass(frozen=True)
class BenchClock:
    """One request's view of the device's time (see the module docstring)."""

    client_id: UUID | None
    client_at: datetime | None
    arrived: datetime
    drift: float
    # The time stored for the scan.
    at: datetime
    corrected: bool
    # Whether `at` is the device's bench time (credited by the binding then).
    from_bench: bool = False
    # Whether the server heard nothing from the table at the bench time.
    silent: bool = False

    @property
    def taken(self) -> bool:
        """Whether the stored time is the device's bench time rather than the arrival."""
        return self.from_bench

    def bench(self) -> datetime | None:
        if self.client_at is None:
            return None
        return self.client_at - timedelta(seconds=self.drift)

    def waits_for_chain(self) -> bool:
        """Whether a chain refusal of this scan is answered «retry» rather than kept."""
        bench = self.bench()
        if bench is None or not self.silent:
            return False
        age = self.arrived - bench
        return CHAIN_WAIT_AFTER < age <= CHAIN_WAIT_UNTIL

    def clamped(self, floor: datetime) -> BenchClock:
        """Never before the pack's previous step: that step's time, `time_corrected`."""
        if not self.from_bench or self.at >= floor:
            return self
        return replace(self, at=floor.astimezone(KYIV_TZ), corrected=True)

    def fields(self) -> dict[str, Any]:
        """What every answer to a body carrying the fields adds («СК-20»)."""
        bench = self.bench()
        queued = 0 if bench is None else max(0, round((self.arrived - bench).total_seconds()))
        return {
            "time_corrected": self.corrected,
            "queued_seconds": queued,
            "drift_seconds": round(self.drift),
        }


def bench_clock(
    client_id: UUID | None,
    scanned_at: datetime | None,
    sent_at: datetime | None,
    now: datetime | None = None,
    *,
    silent: bool = False,
) -> BenchClock | None:
    """The clock of one request, or None for a body that carries none of the fields.

    `silent` is `device_was_silent_at` for the bench time, asked by the caller.
    """
    if client_id is None and scanned_at is None and sent_at is None:
        return None
    arrived = now or now_kyiv()
    drift = (_aware(sent_at) - arrived).total_seconds() if sent_at is not None else 0.0
    client_at = _aware(scanned_at) if scanned_at is not None else None
    clock = BenchClock(client_id, client_at, arrived, drift, arrived, False, silent=silent)
    bench = clock.bench()
    if bench is None or arrived - LIVE_TOLERANCE <= bench <= arrived:
        return clock
    if silent and arrived - CLIENT_TIME_PAST <= bench <= arrived:
        return replace(clock, at=bench.astimezone(KYIV_TZ), from_bench=True)
    return replace(clock, corrected=True)


async def read_clock(
    workplace_code: str,
    client_id: UUID | None,
    scanned_at: datetime | None,
    sent_at: datetime | None,
    now: datetime | None = None,
) -> BenchClock | None:
    """`bench_clock` with the evidence read for this table at the bench time."""
    first = bench_clock(client_id, scanned_at, sent_at, now)
    if first is None:
        return None
    bench = first.bench()
    if bench is None:
        return first
    silent = await device_was_silent_at(redis_client, workplace_code, bench, first.arrived)
    return bench_clock(client_id, scanned_at, sent_at, first.arrived, silent=silent)


def _parse_time(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _parse_uuid(raw: object) -> UUID | None:
    if not isinstance(raw, str):
        return None
    try:
        return UUID(raw)
    except ValueError:
        return None


async def clock_of_body(body: dict[str, Any], now: datetime | None = None) -> BenchClock | None:
    """The same clock read off a raw JSON body -- the refusal row's path («КЯ-2»).

    A malformed field reads as absent: the route's own schema has refused the
    body already, and the refusal row must never raise.
    """
    code = body.get("workplace_code")
    return await read_clock(
        code if isinstance(code, str) else "",
        _parse_uuid(body.get("client_id")),
        _parse_time(body.get("scanned_at")),
        _parse_time(body.get("sent_at")),
        now,
    )


def minutes_left(until: datetime, now: datetime) -> int:
    """Whole minutes from `now` to `until`, rounded up, never below one."""
    seconds = (until.astimezone(UTC) - now.astimezone(UTC)).total_seconds()
    return max(1, math.ceil(seconds / 60))
