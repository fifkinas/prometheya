"""What a wrong password costs at the management door, and who pays it.

The counters used to be keyed by the account alone, and nobody had to prove
anything to spend them: three junk passwords sent with the director's payroll
number from anywhere on the internet kept the director out of the login for
fifteen minutes, again and again (M2-21, F11). Now a budget belongs to one
account **as seen from one address**, so whoever spends it locks only the door
in front of themselves.

An address here is what one person can actually hold (M2-21c, F7): an IPv6 /64,
because one home router hands out 2^64 addresses and three guesses per address
would be three guesses per second; a v4 address whole. `budget_address` is the
one place that says so, and `_key` the one place that asks.

The subject of the management door's budget is what was typed, `number_subject`
of the payroll number («СК-51»): a director's number and a number nobody holds
are the same kind of key, so three guesses at either end in the same sentence
at the same speed, and a try inside a live lock is refused before the number is
looked up at all — no lookup, no bcrypt, nothing counted (`door_closed`). Until
09.12.2026 a real account's budget was keyed by its id, which meant looking the
number up before the lock could be read. The change-password route spends the
same budget under the account's own number (`account_subject`), so a guess at a
password costs the same whichever form it was typed into.

A lock says when it ends («Вхід закрито до 15:47…»), Kyiv time, rounded UP to
the minute, so a person who comes back at that minute finds the door open. The
old sentence said «через 15 хвилин» to every try inside the lock, and the
thirty-minute window of attempts used it too, so the time it named was wrong
twice over and the person kept trying, the right password included (09.12.2026).

The bot's `fails:{id}` / `lockout:{id}` and the per-chat pair are a different
budget and are not read here: a chat is not an address, and letting a stranger's
chat close this door would be F11 by another road. `clear_door_counters` still
lifts the account pair, because a new password behind any wall is no repair.

The day's count (`fails:day:{id}`, M2-21c, F6) is the only thing here that sees
one account across addresses, and it refuses nobody: an account-wide refusal is
F11 again, the stranger's lockout at a higher price. It only says who should be
told. Neither a right password nor `clear_door_counters` touches it, because an
owner signing in every morning must not wipe somebody's patient guessing.
"""

import hashlib
import ipaddress
from datetime import timedelta
from typing import NamedTuple

from core.redis_client import redis_client
from core.timeutils import now_kyiv

MAX_DOOR_FAILS = 3
DOOR_LOCKOUT_SECONDS = 900
MAX_DOOR_ATTEMPTS = 5
DOOR_ATTEMPTS_WINDOW_SECONDS = 1800
DAY_WARN_PAST = 20
DAY_WINDOW_SECONDS = 24 * 3600

# The doors that have not moved to the sentences below yet (the change-password
# route, the door from home): one sentence whichever counter spent the budget.
BUDGET_SPENT_DETAIL = "Забагато невдалих спроб. Спробуйте ще раз через 15 хвилин."

# The management door's two locks («СК-51», plan P-187 wave 1a). The same words
# whatever the number was — known, unknown or archived — because the subject is
# what was typed; only the minute differs, and it is the lock's own.
LOCKED_UNTIL = (
    "Вхід закрито до {t}: три невдалі спроби. "
    "Зачекайте до цього часу — зараз не спрацює навіть правильний пароль."
)
ATTEMPTS_SPENT_UNTIL = (
    "Забагато спроб входу. Спробуйте знову після {t} — до цього часу вхід не працює."
)


def number_subject(code: str) -> str:
    """The budget of what was typed. Hashed: the text is the sender's."""
    return "number:" + hashlib.sha256(code.encode("utf-8")).hexdigest()[:24]


def account_subject(unique_code: str | None) -> str:
    """The login door's subject for an account: its payroll number as it would be typed."""
    return number_subject((unique_code or "").strip())


def clock_after(milliseconds: int) -> str:
    """The minute a wait of this length ends, Kyiv time, as «15:47».

    Rounded up: «до 15:47» for a lock that ends at 15:47:20 would send the
    person back twenty seconds early, into a refusal that reads like a lie.
    """
    ends = now_kyiv() + timedelta(milliseconds=max(milliseconds, 0))
    if ends.second or ends.microsecond:
        ends = (ends + timedelta(minutes=1)).replace(second=0, microsecond=0)
    return ends.strftime("%H:%M")


async def lock_clock(key: str, full_seconds: int) -> str | None:
    """When the lock under `key` ends, as «15:47»; None when there is no lock.

    A key that lost its expiry (`PTTL` -1) is read as a fresh lock of
    `full_seconds` rather than as one that never ends.
    """
    left = await redis_client.pttl(key)
    if left == -2 or left is None:
        return None
    if left < 0:
        left = full_seconds * 1000
    return clock_after(left)


def budget_address(address: str) -> str:
    """Where one budget ends: a v4 address whole, an IPv6 address by its /64.

    A v4 address carried in IPv6 is that v4 address: all of ::ffff:0:0/96 sits in
    one /64, so a dual-stack proxy would otherwise put the whole v4 internet on
    one budget, and that is a lockout anybody could spend. Text that is no
    address (`client_ip` can answer «unknown») keeps a budget of its own under
    that same text, so being unreadable buys nothing.
    """
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(parsed, ipaddress.IPv4Address):
        return str(parsed)
    if parsed.ipv4_mapped is not None:
        return str(parsed.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(parsed), 64), strict=False))


def _key(kind: str, subject: int | str, address: str) -> str:
    return f"{kind}:{subject}:{budget_address(address)}"


# One counter step, atomic in Redis («СК-51a»): the INCR, the window's expiry
# set only while the key has none (`EXPIRE … NX` semantics, by `TTL < 0`, so a
# key that lost its expiry gets one back), and -- with a ceiling -- the step
# undone at once when it went past it. INCR then EXPIRE as two round trips left
# a counter with no lifetime when the process died between them, i.e. a door
# shut for good; the ceiling's DECR as a third trip let two parallel tries read
# the same count. Returns the count as the INCR left it.
_COUNT_IN_WINDOW = """
local n = redis.call('INCR', KEYS[1])
if redis.call('TTL', KEYS[1]) < 0 then
  redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
local ceiling = tonumber(ARGV[2])
if ceiling > 0 and n > ceiling then
  redis.call('DECR', KEYS[1])
end
return n
"""


async def _count_in_window(key: str, window_seconds: int, *, ceiling: int = 0) -> int:
    """Count one step under `key` with its window; `ceiling` > 0 never lets the count pass it."""
    raw = await redis_client.eval(_COUNT_IN_WINDOW, 1, key, str(window_seconds), str(ceiling))
    return int(raw)


async def is_locked(subject: int | str, address: str) -> bool:
    return bool(await redis_client.get(_key("lockout", subject, address)))


async def attempts_spent(subject: int | str, address: str) -> bool:
    """Count this attempt, right or wrong; True once the window's budget is gone."""
    attempts = await _count_in_window(_key("rate", subject, address), DOOR_ATTEMPTS_WINDOW_SECONDS)
    return attempts > MAX_DOOR_ATTEMPTS


async def _left_ms(key: str, full_seconds: int) -> int | None:
    left = await redis_client.pttl(key)
    if left is None or left == -2:
        return None
    return full_seconds * 1000 if left < 0 else left


async def door_closed(subject: int | str, address: str) -> str | None:
    """The sentence for a door already shut to `subject` from `address`; None while it is open.

    Reads only: a try made inside a lock is refused here, before anything is
    looked up or checked, and costs nothing — counting it would only stretch a
    wait the person cannot shorten. When both locks stand, the sentence names
    the one that ends later, since that is when the door opens.
    """
    locked_ms = await _left_ms(_key("lockout", subject, address), DOOR_LOCKOUT_SECONDS)
    rate_key = _key("rate", subject, address)
    spent_ms = None
    if int(await redis_client.get(rate_key) or 0) >= MAX_DOOR_ATTEMPTS:
        spent_ms = await _left_ms(rate_key, DOOR_ATTEMPTS_WINDOW_SECONDS)
    if locked_ms is None and spent_ms is None:
        return None
    if spent_ms is None or (locked_ms is not None and locked_ms >= spent_ms):
        return LOCKED_UNTIL.format(t=clock_after(locked_ms or 0))
    return ATTEMPTS_SPENT_UNTIL.format(t=clock_after(spent_ms))


async def count_attempt(subject: int | str, address: str) -> bool:
    """Count one attempt that is about to be checked; False, counting nothing, once the window is spent.

    `door_closed` refuses a spent window first; this is the atomic ceiling for
    two attempts that passed it side by side.
    """
    attempts = await _count_in_window(
        _key("rate", subject, address), DOOR_ATTEMPTS_WINDOW_SECONDS, ceiling=MAX_DOOR_ATTEMPTS
    )
    return attempts <= MAX_DOOR_ATTEMPTS


async def charge_failure(subject: int | str, address: str) -> tuple[int, bool]:
    """Charge a wrong password; returns its number and whether it closed the door."""
    key = _key("fails", subject, address)
    fails = await _count_in_window(key, DOOR_LOCKOUT_SECONDS)
    if fails < MAX_DOOR_FAILS:
        return fails, False
    await redis_client.setex(_key("lockout", subject, address), DOOR_LOCKOUT_SECONDS, "1")
    await redis_client.delete(key)
    return fails, True


class DayOfMisses(NamedTuple):
    """What the warning says: wrong passwords in the window, and from how many addresses."""

    wrong_passwords: int
    addresses: int


async def count_wrong_password_today(worker_id: int, address: str) -> DayOfMisses | None:
    """Count one wrong password across addresses; the tally only for the call that must warn.

    Atomic twice over, because wrong passwords arrive side by side: the count and
    its window go in one MULTI, so a crash cannot leave a counter with no expiry,
    and `SET NX` decides who warns, so one tally comes back per window however
    many of them cross the line together. The addresses are a HyperLogLog and not
    a set: a stranger rotating /64s cannot grow it past 12 KB, and no address is
    kept. Its count is an estimate, exact in practice at the sizes a person reads.
    """
    counter = f"fails:day:{worker_id}"
    addresses = f"{counter}:addresses"
    async with redis_client.pipeline(transaction=True) as pipe:
        pipe.set(counter, 0, nx=True, ex=DAY_WINDOW_SECONDS)
        pipe.incr(counter)
        pipe.pfadd(addresses, budget_address(address))
        pipe.expire(addresses, DAY_WINDOW_SECONDS, nx=True)
        pipe.pfcount(addresses)
        _, wrong_passwords, _, _, seen = await pipe.execute()
    if wrong_passwords <= DAY_WARN_PAST:
        return None
    if not await redis_client.set(f"{counter}:told", "1", nx=True, ex=DAY_WINDOW_SECONDS):
        return None
    return DayOfMisses(wrong_passwords, seen)


# «Зняти блокування» («СК-52», P-187.2): three lifts a day per person. Each
# lift hands a guesser three more tries per address, so three bound a day at
# twelve.
MAX_LIFTS_PER_DAY = 3


def lifts_key(worker_id: int) -> str:
    return f"lifts:day:{worker_id}"


async def lifts_today(worker_id: int) -> int:
    """How many times a keeper has lifted this account's locks in the last 24 hours."""
    return int(await redis_client.get(lifts_key(worker_id)) or 0)


async def count_a_lift(worker_id: int) -> int:
    """Charge one lift that happened: the count and its 24 hours in one atomic step.

    The step of `_count_in_window`, so a crash between two commands cannot
    leave a counter that never expires, i.e. a person nobody may help again.
    """
    return await _count_in_window(lifts_key(worker_id), DAY_WINDOW_SECONDS)


async def reset_after_success(subject: int | str, address: str) -> None:
    """A right password spends nothing: two typos today are not owed tomorrow."""
    await redis_client.delete(_key("fails", subject, address), _key("rate", subject, address))


async def clear_door_counters(worker_id: int, unique_code: str | None) -> None:
    """Lift everything standing between an account and its new password.

    From every address, because whoever lifts it is usually not where the
    person was locked: a keeper's reset comes from the keeper's computer. The
    keyspace is walked rather than indexed since this runs a few times a week.
    Both subjects: the id (the bot's pair, the change-password route) and the
    payroll number the login door keys by since «СК-51».
    """
    subjects: list[int | str] = [worker_id]
    if unique_code and unique_code.strip():
        subjects.append(account_subject(unique_code))
    keys = [f"lockout:{worker_id}", f"fails:{worker_id}"]
    for subject in subjects:
        for kind in ("lockout", "fails", "rate"):
            keys += [
                k async for k in redis_client.scan_iter(match=f"{kind}:{subject}:*", count=500)
            ]
    await redis_client.delete(*keys)
