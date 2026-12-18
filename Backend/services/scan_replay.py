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

**The declaration** («СК-20c», P-32 amendment 4, 31.10.2026). A recorded gap
alone let any client that knew a table had been silent backdate any number
of scans into it. So the seated PC beat names the scans its outbox holds
(`outbox_ids`, at most 500), and `record_contact` keeps each one in
`station:declared:{code}` -- a hash `client_id` -> `"{device_id} {tid} {stamp}"`,
the key's TTL 72 h refreshed by every declaring beat, and a field older than
72 h read as absent. A bench time is believed only for a `client_id` declared
by a beat of that table at or after the end of the gap it falls in, by the
same `device_id` the scan carries; a scan without `device_id` is never
believed. A trusted write consumes its declaration (`consume_declaration`),
so N declared ids buy at most N backdated scans. The tablet beat declares
nothing. A `client_id` already written is the replay and never consults the
declaration (`BenchClock.ignoring_declaration`).

**The device the server knows** («СК-27», 31.10.2026, the review of
`f1c3be57`). `device_id` is the page's own word, so any kiosk cookie on the
LAN could declare ids for any table. The identity the page cannot forge is
the kiosk cookie's `tid` (`core.security.kiosk_device_id`, minted by the
server at the unlock; `legacy-<hash>` for a cookie older than the claim): the
seated beat and both scan routes read it off the cookie. A declaration
stores it beside `device_id`, and the beat notes the FIRST time each `tid`
beat for the table in `station:seen:{code}` (`HSETNX`, never overwritten, the
hash's TTL 72 h refreshed by every beat, at most `SEEN_MAX` devices). A bench
time is believed only when the scan's `tid` is the declaring beat's AND that
`tid` was first seen at this table EARLIER than the start of the gap -- the
device was at the table before the silence began. A two-field declaration
left from before this rule never matches. No cookie, no `tid`, no bench time:
a stack with no kiosk password trusts no bench time at all.

**The time.** The device's `scanned_at`, less the device's drift
(`sent_at` - arrival, 0 without `sent_at`), is the bench time. Within
`LIVE_TOLERANCE` of the arrival it is a live send and the arrival is stored,
as today. Otherwise it is TAKEN only when it lies inside [arrival - 72 h,
arrival] -- never later than the arrival -- AND the device was silent then AND it
declared the scan (above); anything else stores the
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
from collections.abc import Sequence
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
# «СК-20c»: the scans a PC page said it holds, `client_id` -> "{device_id} {stamp}".
_DECLARED = "station:declared:{code}"
# The client sends at most its outbox's cap per beat, one or two devices beat
# per table; past this the hash is somebody else's, and it starts over with
# this beat's ids (an honest page declares its whole outbox again a minute later).
DECLARED_MAX = 2000
# «СК-27»: the kiosk cookies (`tid`) that beat for a table, `tid` -> the FIRST stamp.
_SEEN = "station:seen:{code}"
# A table sees a handful of devices; past this no new `tid` is recorded (fail closed).
SEEN_MAX = 50
_ATTEMPTS = "scan:chainwait:{client_id}"
_ATTEMPTS_KEPT = "scan:chainwait:kept:{client_id}"
# The attempt that puts the waiting on the «Відмови» shelf, once per beep.
CHAIN_WAIT_KEEP_AT = 5
CHAIN_WAIT_KEPT = f"чекає на попередній етап: {CHAIN_WAIT_KEEP_AT} спроб"

CHAIN_WAIT = (
    "Попередній етап цього виробу ще не надійшов на сервер - скан чекає на пристрої "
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


async def record_contact(
    workplace_code: str,
    now: datetime | None = None,
    *,
    device_id: str | None = None,
    tid: str | None = None,
    declared: Sequence[UUID] = (),
) -> None:
    """Note one beat from this table, and the gap since the previous one if it was long.

    `declared` is the PC page's `outbox_ids` («СК-20c»): each id is kept for
    this table under `device_id` and the kiosk cookie's `tid` at this beat's
    time, in the same pipeline. A beat without both declares nothing. A beat
    with a `tid` notes the first time that device beat here («СК-27», `_SEEN`).

    Never raises: a beat's answer comes first, and a lost note only means a
    later replay is stored at its arrival time -- the safe side.
    """
    code = _code(workplace_code)
    if not code:
        return
    stamp = (now or now_kyiv()).timestamp()
    last_key, gaps_key = _LAST_BEAT.format(code=code), _GAPS.format(code=code)
    declared_key = _DECLARED.format(code=code)
    # Any: redis-py's `hset` mapping type is invariant in its key.
    ids: dict[Any, Any] = (
        {str(client_id): f"{device_id} {tid} {stamp!r}" for client_id in declared}
        if device_id and tid
        else {}
    )
    try:
        raw = await redis_client.getset(last_key, repr(stamp))
        pipe = redis_client.pipeline(transaction=False)
        pipe.expire(last_key, GAP_KEEP_SECONDS)
        previous = float(raw) if raw is not None else None
        if previous is not None and stamp - previous > CONTACT_GAP_SECONDS:
            pipe.zadd(gaps_key, {f"{previous!r}:{stamp!r}": previous})
            pipe.expire(gaps_key, GAP_KEEP_SECONDS)
        pipe.zremrangebyscore(gaps_key, "-inf", stamp - GAP_KEEP_SECONDS)
        if ids:
            pipe.hset(declared_key, mapping=ids)
            pipe.expire(declared_key, GAP_KEEP_SECONDS)
            pipe.hlen(declared_key)
        results = await pipe.execute()
        if ids and int(results[-1]) > DECLARED_MAX:
            pipe = redis_client.pipeline(transaction=True)
            pipe.delete(declared_key)
            pipe.hset(declared_key, mapping=ids)
            pipe.expire(declared_key, GAP_KEEP_SECONDS)
            await pipe.execute()
        if tid:
            await _note_seen(code, tid, stamp)
    except Exception as exc:
        logger.warning("[СК-20] contact of table %s not recorded: %s", code, exc)


async def _note_seen(code: str, tid: str, stamp: float) -> None:
    """Keep the first beat of this device at this table («СК-27»); never overwrite it.

    The last stamp would be the beat after the outage and defeat the rule, so
    `HSETNX`. Past `SEEN_MAX` devices a new one is not recorded: its bench
    times land at the arrival, the safe side.
    """
    seen_key = _SEEN.format(code=code)
    pipe = redis_client.pipeline(transaction=False)
    pipe.hexists(seen_key, tid)
    pipe.hlen(seen_key)
    known, size = await pipe.execute()
    pipe = redis_client.pipeline(transaction=False)
    if not known and int(size) < SEEN_MAX:
        pipe.hsetnx(seen_key, tid, repr(stamp))
    pipe.expire(seen_key, GAP_KEEP_SECONDS)
    await pipe.execute()


async def silence_at(
    redis: Any, workplace_code: str, at: datetime, now: datetime | None = None
) -> tuple[float, float] | None:
    """The recorded, closed gap of this table that holds `at`, as two timestamps, or None.

    Only inside a recorded, closed gap -- a beat before `at` and a beat after
    it -- and never later than `now` (the server's clock, never the device's).
    The time since the last beat is not a gap: the page may simply have
    stopped. Redis that cannot answer reads as «no»: without the evidence a
    device's time is not believed.
    """
    code = _code(workplace_code)
    moment = at.timestamp()
    if moment > (now or now_kyiv()).timestamp():
        return None
    try:
        nearest = await redis.zrevrangebyscore(
            _GAPS.format(code=code), moment, "-inf", start=0, num=1
        )
    except Exception as exc:
        logger.warning("[СК-20] contact of table %s not read: %s", code, exc)
        return None
    if not nearest:
        return None
    member = nearest[0].decode() if isinstance(nearest[0], bytes) else str(nearest[0])
    try:
        start, end = (float(part) for part in member.split(":"))
    except ValueError:
        return None
    return (start, end) if start <= moment <= end else None


async def device_was_silent_at(
    redis: Any, workplace_code: str, at: datetime, now: datetime | None = None
) -> bool:
    """Whether the server heard nothing from this table at `at` (`silence_at`)."""
    return await silence_at(redis, workplace_code, at, now) is not None


async def was_declared(
    redis: Any,
    workplace_code: str,
    client_id: UUID | None,
    device_id: str | None,
    *,
    tid: str | None,
    since: float,
    before: float,
    now: datetime,
) -> bool:
    """Whether this device declared `client_id` for this table at `since` or later («СК-20c»).

    `since` is the end of the gap the bench time falls in: a declaration
    older than the beat that closed the silence says nothing about it. A
    declaration older than 72 h is absent. «СК-27»: the declaration must also
    carry the request's kiosk `tid` (None never matches), and that `tid` must
    have been first seen at this table earlier than `before`, the start of
    the gap. Redis that cannot answer reads as «no».
    """
    if client_id is None or not device_id or not tid:
        return False
    code = _code(workplace_code)
    try:
        raw = await redis.hget(_DECLARED.format(code=code), str(client_id))
        seen_raw = await redis.hget(_SEEN.format(code=code), tid) if raw is not None else None
    except Exception as exc:
        logger.warning("[СК-20c] declaration of %s not read: %s", client_id, exc)
        return False
    if raw is None or seen_raw is None:
        return False
    text = raw.decode() if isinstance(raw, bytes) else str(raw)
    parts = text.rsplit(" ", 2)
    if len(parts) != 3:
        # A two-field value from before «СК-27»: fail closed.
        return False
    owner, owner_tid, stamp_text = parts
    try:
        stamp = float(stamp_text)
        first_seen = float(seen_raw.decode() if isinstance(seen_raw, bytes) else seen_raw)
    except ValueError:
        return False
    fresh = stamp >= now.timestamp() - GAP_KEEP_SECONDS
    return (
        owner == device_id and owner_tid == tid and fresh and stamp >= since and first_seen < before
    )


async def consume_declaration(workplace_code: str, client_id: UUID | None) -> None:
    """A trusted write used its declaration: one declaration serves one scan («СК-20c»).

    After the commit, and never raises: a declaration left behind expires in
    72 h, and the scan it served is already written, so a resend is a replay.
    """
    if client_id is None:
        return
    try:
        await redis_client.hdel(_DECLARED.format(code=_code(workplace_code)), str(client_id))
    except Exception as exc:
        logger.warning("[СК-20c] declaration of %s not consumed: %s", client_id, exc)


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
    # Whether this device declared this scan after that silence («СК-20c»).
    declared: bool = False

    @property
    def taken(self) -> bool:
        """Whether the stored time is the device's bench time rather than the arrival."""
        return self.from_bench

    @property
    def trusted(self) -> bool:
        """The evidence for the device's time: the server's silence and the declaration."""
        return self.silent and self.declared

    def ignoring_declaration(self) -> BenchClock:
        """The clock judged on the silence alone -- the answer to a replay («СК-20c»).

        A `client_id` already written answers its event, and that event was
        judged with its declaration, consumed since: judging the resend
        without it would tell the device «час сервера» for a time it was given.
        """
        if self.declared or not self.silent:
            return self
        return _judged(replace(self, declared=True))

    def bench(self) -> datetime | None:
        if self.client_at is None:
            return None
        return self.client_at - timedelta(seconds=self.drift)

    def waits_for_chain(self) -> bool:
        """Whether a chain refusal of this scan is answered «retry» rather than kept."""
        bench = self.bench()
        if bench is None or not self.trusted:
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


def _judged(clock: BenchClock) -> BenchClock:
    """Which time the request stores, by its window and its evidence (the module docstring)."""
    clock = replace(clock, at=clock.arrived, corrected=False, from_bench=False)
    bench = clock.bench()
    arrived = clock.arrived
    if bench is None or arrived - LIVE_TOLERANCE <= bench <= arrived:
        return clock
    if clock.trusted and arrived - CLIENT_TIME_PAST <= bench <= arrived:
        return replace(clock, at=bench.astimezone(KYIV_TZ), from_bench=True)
    return replace(clock, corrected=True)


def bench_clock(
    client_id: UUID | None,
    scanned_at: datetime | None,
    sent_at: datetime | None,
    now: datetime | None = None,
    *,
    silent: bool = False,
    declared: bool = False,
) -> BenchClock | None:
    """The clock of one request, or None for a body that carries none of the fields.

    `silent` is `device_was_silent_at` for the bench time and `declared` is
    `was_declared` for this scan («СК-20c»), both asked by the caller.
    """
    if client_id is None and scanned_at is None and sent_at is None:
        return None
    arrived = now or now_kyiv()
    drift = (_aware(sent_at) - arrived).total_seconds() if sent_at is not None else 0.0
    client_at = _aware(scanned_at) if scanned_at is not None else None
    return _judged(
        BenchClock(
            client_id,
            client_at,
            arrived,
            drift,
            arrived,
            False,
            silent=silent,
            declared=declared,
        )
    )


async def read_clock(
    workplace_code: str,
    client_id: UUID | None,
    scanned_at: datetime | None,
    sent_at: datetime | None,
    now: datetime | None = None,
    *,
    device_id: str | None = None,
    tid: str | None = None,
) -> BenchClock | None:
    """`bench_clock` with the evidence read for this table at the bench time.

    The silence first, then -- inside one -- the declaration by `device_id`
    and the kiosk cookie's `tid` at or after the end of that silence, from a
    `tid` this table saw before it began («СК-20c», «СК-27»).
    """
    first = bench_clock(client_id, scanned_at, sent_at, now)
    if first is None:
        return None
    bench = first.bench()
    if bench is None:
        return first
    gap = await silence_at(redis_client, workplace_code, bench, first.arrived)
    declared = gap is not None and await was_declared(
        redis_client,
        workplace_code,
        client_id,
        device_id,
        tid=tid,
        since=gap[1],
        before=gap[0],
        now=first.arrived,
    )
    return bench_clock(
        client_id,
        scanned_at,
        sent_at,
        first.arrived,
        silent=gap is not None,
        declared=declared,
    )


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


async def clock_of_body(
    body: dict[str, Any], now: datetime | None = None, *, tid: str | None = None
) -> BenchClock | None:
    """The same clock read off a raw JSON body -- the refusal row's path («КЯ-2»).

    A malformed field reads as absent: the route's own schema has refused the
    body already, and the refusal row must never raise. `tid` is the
    request's kiosk cookie («СК-27»), never a body field.
    """
    code = body.get("workplace_code")
    device = body.get("device_id")
    return await read_clock(
        code if isinstance(code, str) else "",
        _parse_uuid(body.get("client_id")),
        _parse_time(body.get("scanned_at")),
        _parse_time(body.get("sent_at")),
        now,
        device_id=device if isinstance(device, str) else None,
        tid=tid,
    )


def minutes_left(until: datetime, now: datetime) -> int:
    """Whole minutes from `now` to `until`, rounded up, never below one."""
    seconds = (until.astimezone(UTC) - now.astimezone(UTC)).total_seconds()
    return max(1, math.ceil(seconds / 60))
