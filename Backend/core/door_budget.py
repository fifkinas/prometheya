"""What a wrong password costs at the management door, and who pays it.

The counters used to be keyed by the account alone, and nobody had to prove
anything to spend them: three junk passwords sent with the director's payroll
number from anywhere on the internet kept the director out of the login for
fifteen minutes, again and again (M2-21, F11). Now a budget belongs to one
account **as seen from one address**, so whoever spends it locks only the door
in front of themselves.

The subject of a budget is an account id or, for a number that opens nothing,
`number_subject`: three guesses at a number nobody holds have to end in the same
«Забагато…» as three guesses at a director's, or the lockout itself is the
directory F8 closed.

The bot's `fails:{id}` / `lockout:{id}` and the per-chat pair are a different
budget and are not read here: a chat is not an address, and letting a stranger's
chat close this door would be F11 by another road. `clear_door_counters` still
lifts the account pair, because a new password behind any wall is no repair.
"""

import hashlib

from core.redis_client import redis_client

MAX_DOOR_FAILS = 3
DOOR_LOCKOUT_SECONDS = 900
MAX_DOOR_ATTEMPTS = 5
DOOR_ATTEMPTS_WINDOW_SECONDS = 1800

# One sentence for a spent budget, whichever counter spent it and whatever the
# number was, so the words cannot say which of them it was.
BUDGET_SPENT_DETAIL = "Забагато невдалих спроб. Спробуйте ще раз через 15 хвилин."


def number_subject(code: str) -> str:
    """The budget of a number that opens nothing. Hashed: the text is the sender's."""
    return "number:" + hashlib.sha256(code.encode("utf-8")).hexdigest()[:24]


def _key(kind: str, subject: int | str, address: str) -> str:
    return f"{kind}:{subject}:{address}"


async def is_locked(subject: int | str, address: str) -> bool:
    return bool(await redis_client.get(_key("lockout", subject, address)))


async def attempts_spent(subject: int | str, address: str) -> bool:
    """Count this attempt, right or wrong; True once the window's budget is gone."""
    key = _key("rate", subject, address)
    attempts = await redis_client.incr(key)
    if attempts == 1:
        await redis_client.expire(key, DOOR_ATTEMPTS_WINDOW_SECONDS)
    return attempts > MAX_DOOR_ATTEMPTS


async def charge_failure(subject: int | str, address: str) -> tuple[int, bool]:
    """Charge a wrong password; returns its number and whether it closed the door."""
    key = _key("fails", subject, address)
    fails = await redis_client.incr(key)
    if fails == 1:
        await redis_client.expire(key, DOOR_LOCKOUT_SECONDS)
    if fails < MAX_DOOR_FAILS:
        return fails, False
    await redis_client.setex(_key("lockout", subject, address), DOOR_LOCKOUT_SECONDS, "1")
    await redis_client.delete(key)
    return fails, True


async def reset_after_success(subject: int | str, address: str) -> None:
    """A right password spends nothing: two typos today are not owed tomorrow."""
    await redis_client.delete(_key("fails", subject, address), _key("rate", subject, address))


async def clear_door_counters(worker_id: int) -> None:
    """Lift everything standing between an account and its new password.

    From every address, because whoever lifts it is usually not where the
    person was locked: a keeper's reset comes from the keeper's computer. The
    keyspace is walked rather than indexed since this runs a few times a week.
    """
    keys = [f"lockout:{worker_id}", f"fails:{worker_id}"]
    for kind in ("lockout", "fails", "rate"):
        keys += [k async for k in redis_client.scan_iter(match=f"{kind}:{worker_id}:*", count=500)]
    await redis_client.delete(*keys)
