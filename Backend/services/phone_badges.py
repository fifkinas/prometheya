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
CLAIMS the code for its holder -- the value becomes `<worker id>@<holder>`, the
TTL untouched -- and from then on the code is good for that holder only, for
every step of its ninety seconds, and dead for any other. The route spends it on
a new seat or a release (`spend`) and hands it back when the seat was refused
(`unclaim`), so a person refused at the wrong bench scans the right one with
the same card.

The holder is the KIOSK, not the table («Т-10», plan P-74): `workplace_code` is
the page's word, and any unlocked kiosk on the LAN can name any table, so a
claim by table left a photo of the code alive on every kiosk for the rest of
its ninety seconds. `claim_holder` answers `d:<device>` -- the kiosk cookie's
`tid`, or the `legacy-<hash>` a cookie minted before `tid` gets, both the
server's own -- and falls back to `t:<table code>` only where `station_gate`
admits a request without a cookie (no kiosk password and the dev opt-in). The
prefixes keep a device id and a table code from ever reading as one another.

A dead phone code is told in the phone's words («Т-11», plan P-75): the scan
cannot tell a phone code from a printed one (both are `new_badge_code`), and a
dead live key is simply gone, so `mint` also leaves `phone_badge:was:<hash>` =
"1" for fifteen minutes -- no worker id, no code. When both lookups fail,
`was_minted` decides between `PHONE_CODE_DEAD` and the printed refusal.
"""

from datetime import timedelta
from typing import TypedDict

from fastapi import HTTPException
from redis.exceptions import RedisError

from core.badges import badge_hash, new_badge_code
from core.logger import logger
from core.redis_client import redis_client
from core.role_registry import management_roles
from core.security import kiosk_device_id
from core.timeutils import now_kyiv
from database.models import Worker

PHONE_BADGE_TTL_SECONDS = 90
KEY_PREFIX = "phone_badge:"
# «Т-11»: how long a minted code is remembered as one, after it dies, so a scan
# of a dead phone code hears the phone's sentence rather than the printed one's.
# The marker holds "1": no worker id and no code.
PHONE_BADGE_MEMORY_SECONDS = 900
MARKER_PREFIX = f"{KEY_PREFIX}was:"

PHONE_CODE_DEAD = "Код із телефону вже не діє. Відкрийте «Мій бейдж» ще раз і покажіть новий код."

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


def _marker(code: str) -> str:
    return f"{MARKER_PREFIX}{badge_hash(code)}"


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
    """A fresh code for `worker`. A Redis that does not answer is said, never a 500.

    The marker first, in one pipeline with the live key («Т-11»): a live code
    always has its marker, so its death is always said in the phone's words.
    """
    code = new_badge_code()
    try:
        pipe = redis_client.pipeline(transaction=True)
        pipe.set(_marker(code), "1", ex=PHONE_BADGE_MEMORY_SECONDS)
        pipe.set(_key(code), str(worker.id), ex=PHONE_BADGE_TTL_SECONDS)
        await pipe.execute()
    except (RedisError, OSError) as exc:
        logger.error("[PHONE BADGE] Redis refused a new code: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail=MINT_FAILED) from exc
    expires = now_kyiv() + timedelta(seconds=PHONE_BADGE_TTL_SECONDS)
    return {"code": code, "expires_at": expires.isoformat()}


def claim_holder(kiosk_token: str | None, workplace_code: str) -> str:
    """Who claims a code read here («Т-10»): the kiosk's device, else the table the page names.

    `kiosk_device_id` answers for every cookie the server minted (a real `tid`
    or the legacy hash), so on the plant -- where `station_gate` admits nothing
    without a valid cookie -- the holder is always the device. The table code
    is the holder only on a stack whose gate is open without a cookie.
    """
    device = kiosk_device_id(kiosk_token)
    if device is not None:
        return f"d:{device}"
    return f"t:{workplace_code}"


# One step, so two scanners racing for one code cannot both claim it for two
# holders. A bare id is a code nobody has read yet: it is marked with this
# holder and its id answered. Marked with this holder: the id again (the second
# step of a seat). No key: nil. Marked with another holder: 0, so the caller can
# say a claimed code was shown elsewhere. KEEPTTL, so a claim never stretches
# the ninety seconds the phone's ring shows.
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
return 0
"""

# Back to a bare id, only while this holder still holds the claim; the TTL kept.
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


async def claim(code: str, holder: str) -> int | None:
    """The worker id a live code was minted for, claiming it for this holder; None otherwise.

    None for a code nobody minted, an expired one, one spent, and one claimed
    by another holder -- that last one logged with the asking holder only, never
    the code or the person. A Redis that does not answer is None too: the caller
    goes on to the printed badge, which must keep working through a Redis outage.
    """
    try:
        raw = await redis_client.eval(_CLAIM, 1, _key(code), holder)
    except (RedisError, OSError) as exc:
        logger.warning("[PHONE BADGE] Redis did not answer a read: %s", type(exc).__name__)
        return None
    if isinstance(raw, int):
        # Lua's 0: the code is live and claimed by another kiosk.
        logger.warning(
            "[PHONE BADGE] a claimed code was shown on another kiosk (holder %s)", holder
        )
        return None
    return int(raw) if raw else None


async def was_minted(code: str) -> bool:
    """Whether this code was minted for a phone in the last fifteen minutes («Т-11»).

    Asked only after both lookups failed, to choose the sentence. A Redis that
    does not answer is False: the printed sentence, as before the marker.
    """
    try:
        return bool(await redis_client.exists(_marker(code)))
    except (RedisError, OSError) as exc:
        logger.warning("[PHONE BADGE] Redis did not answer a marker: %s", type(exc).__name__)
        return False


async def spend(code: str) -> None:
    """Kill the code for good: the seat it was read for has landed (a new seat or a release).

    A Redis that does not answer leaves it to its TTL, still claimed by the
    holder it was spent by, so no other kiosk can use it meanwhile.
    """
    try:
        await redis_client.delete(_key(code))
    except (RedisError, OSError) as exc:
        logger.warning("[PHONE BADGE] Redis did not spend a code: %s", type(exc).__name__)


async def unclaim(code: str, holder: str) -> None:
    """Hand a claimed code back: the seat was refused here, any kiosk may take it now."""
    try:
        await redis_client.eval(_UNCLAIM, 1, _key(code), holder)
    except (RedisError, OSError) as exc:
        logger.warning("[PHONE BADGE] Redis did not return a code: %s", type(exc).__name__)
