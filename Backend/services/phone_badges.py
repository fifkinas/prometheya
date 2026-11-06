"""«Мій бейдж» on the phone («Т-7»): a one-time badge code, minted on demand.

The printed badge is a permanent code on paper; a photo of it is a badge in
somebody else's gallery. So the phone never draws that code. It asks for a new
one here: the same 25 random digits (`core/badges.new_badge_code`), good for one
seat and ninety seconds, bound to the person whose cookie asked. A screenshot is
dead after either.

Redis holds `sha256(code) -> worker id` (and, once read, the table that read
it) and nothing else, under a key that is
the hash: the code itself reaches the answer that draws the QR and no log, no
journal line and no Redis key. The row `worker_badges` knows nothing of these
codes, so a code leaves no trace once it is read or expired («Т-7», D5).

A seat is not one read («Т-9», plan P-70): «Пересісти сюди» after `occupied`
and «КЯ-7»'s release after `held` send the same digits again. So the first read
CLAIMS the code for its table -- the value becomes `<worker id>@<table code>`,
the TTL untouched -- and from then on the code is good at that table only, for
every step of its ninety seconds, and dead at any other. The route spends it on
a new seat or a release (`spend`) and hands it back when the seat was refused
(`unclaim`), so a person refused at the wrong bench scans the right one with
the same card.
"""

from datetime import timedelta
from typing import TypedDict

from fastapi import HTTPException
from redis.exceptions import RedisError

from core.badges import badge_hash, new_badge_code
from core.logger import logger
from core.redis_client import redis_client
from core.role_registry import management_roles
from core.timeutils import now_kyiv
from database.models import Worker

PHONE_BADGE_TTL_SECONDS = 90
KEY_PREFIX = "phone_badge:"

MANAGEMENT_LOGIN_REFUSED = (
    "Для керівного облікового запису бейдж на телефоні не видається. "
    "За столом скористайтеся друкованим бейджем."
)
VIEW_AS_REFUSED = "У режимі перегляду бейдж не видається: код діє лише для власника акаунта."
MINT_FAILED = (
    "Код не створено: на сервері не відповідає сховище кодів. "
    "Спробуйте за хвилину або скористайтеся друкованим бейджем чи QR столу."
)
RATE_LIMITED = (
    "Забагато кодів за короткий час. Наступний буде за {seconds} с. "
    "За столом діють друкований бейдж і QR столу."
)


class PhoneBadge(TypedDict):
    code: str
    expires_at: str


def _key(code: str) -> str:
    return f"{KEY_PREFIX}{badge_hash(code)}"


def offered_to(worker: Worker) -> bool:
    """Whether this person has a badge on the phone at all (P-63, P-71).

    Everybody but management. A senior who signs in with a password and
    Telegram has it too: a badge seats such a post without signing it in
    (`station_pin.may_hold_station_cookie`, unchanged), exactly as the printed
    one does, and a senior stands at a table. The plan's test says a management
    account has no such button.
    """
    return worker.system_role not in management_roles()


async def mint(worker: Worker) -> PhoneBadge:
    """A fresh code for `worker`. A Redis that does not answer is said, never a 500."""
    code = new_badge_code()
    try:
        await redis_client.set(_key(code), str(worker.id), ex=PHONE_BADGE_TTL_SECONDS)
    except (RedisError, OSError) as exc:
        logger.error("[PHONE BADGE] Redis refused a new code: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail=MINT_FAILED) from exc
    expires = now_kyiv() + timedelta(seconds=PHONE_BADGE_TTL_SECONDS)
    return {"code": code, "expires_at": expires.isoformat()}


# One step, so two scanners racing for one code cannot both claim it for two
# tables. A bare id is a code nobody has read yet: it is marked with this table
# and its id answered. Marked with this table: the id again (the second step of
# a seat). Marked with another table, or no key: nil. KEEPTTL, so a claim never
# stretches the ninety seconds the phone's ring shows.
_CLAIM = """
local raw = redis.call('GET', KEYS[1])
if not raw then return nil end
local at = string.find(raw, '@', 1, true)
if not at then
  redis.call('SET', KEYS[1], raw .. '@' .. ARGV[1], 'KEEPTTL')
  return raw
end
if string.sub(raw, at + 1) == ARGV[1] then
  return string.sub(raw, 1, at - 1)
end
return nil
"""

# Back to a bare id, only while this table still holds the claim; the TTL kept.
_UNCLAIM = """
local raw = redis.call('GET', KEYS[1])
if not raw then return 0 end
local at = string.find(raw, '@', 1, true)
if at and string.sub(raw, at + 1) == ARGV[1] then
  redis.call('SET', KEYS[1], string.sub(raw, 1, at - 1), 'KEEPTTL')
  return 1
end
return 0
"""


async def claim(code: str, workplace_code: str) -> int | None:
    """The worker id a live code was minted for, claiming it for this table; None otherwise.

    None for a code nobody minted, an expired one, one spent, and one claimed
    by another table. A Redis that does not answer is None too: the caller goes
    on to the printed badge, which must keep working through a Redis outage.
    """
    try:
        raw = await redis_client.eval(_CLAIM, 1, _key(code), workplace_code)
    except (RedisError, OSError) as exc:
        logger.warning("[PHONE BADGE] Redis did not answer a read: %s", type(exc).__name__)
        return None
    return int(raw) if raw else None


async def spend(code: str) -> None:
    """Kill the code for good: the seat it was read for has landed (a new seat or a release).

    A Redis that does not answer leaves it to its TTL, still claimed by the
    table it was spent at, so no other table can use it meanwhile.
    """
    try:
        await redis_client.delete(_key(code))
    except (RedisError, OSError) as exc:
        logger.warning("[PHONE BADGE] Redis did not spend a code: %s", type(exc).__name__)


async def unclaim(code: str, workplace_code: str) -> None:
    """Hand a claimed code back: this table refused the seat, another one may take it."""
    try:
        await redis_client.eval(_UNCLAIM, 1, _key(code), workplace_code)
    except (RedisError, OSError) as exc:
        logger.warning("[PHONE BADGE] Redis did not return a code: %s", type(exc).__name__)
