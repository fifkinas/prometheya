"""«Мій бейдж» on the phone («Т-7»): a one-time badge code, minted on demand.

The printed badge is a permanent code on paper; a photo of it is a badge in
somebody else's gallery. So the phone never draws that code. It asks for a new
one here: the same 25 random digits (`core/badges.new_badge_code`), good for one
read and ninety seconds, bound to the person whose cookie asked. A screenshot is
dead after either.

Redis holds `sha256(code) -> worker id` and nothing else, under a key that is
the hash: the code itself reaches the answer that draws the QR and no log, no
journal line and no Redis key. The row `worker_badges` knows nothing of these
codes, so a code leaves no trace once it is read or expired («Т-7», D5).

`consume` is the only place a code is spent. Whether a code should survive the
second step of a seat (the plan's P-70) is one decision in that one function.
"""

from datetime import timedelta
from typing import TypedDict

from fastapi import HTTPException
from redis.exceptions import RedisError

from core.badges import badge_hash, new_badge_code
from core.logger import logger
from core.redis_client import redis_client
from core.role_registry import password_2fa_roles
from core.timeutils import now_kyiv
from database.models import Worker

PHONE_BADGE_TTL_SECONDS = 90
KEY_PREFIX = "phone_badge:"

MANAGEMENT_LOGIN_REFUSED = (
    "Для облікового запису з паролем бейдж на телефоні не видається. "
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
    """Whether this person has a badge on the phone at all (P-63).

    Everybody who signs in with the phone's QR door. A post that signs in with a
    password and Telegram is out: a badge seats it but never signs it in
    (`station_pin.may_hold_station_cookie`, the same list), and the plan's test
    says a management account has no such button.
    """
    return worker.system_role not in password_2fa_roles()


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


async def consume(code: str) -> int | None:
    """The worker id a live code was minted for, spending it; None when there is none.

    GETDEL, so two scanners racing for one code cannot both read it. A Redis
    that does not answer is None too: the caller goes on to the printed badge,
    which must keep working through a Redis outage.
    """
    try:
        raw = await redis_client.getdel(_key(code))
    except (RedisError, OSError) as exc:
        logger.warning("[PHONE BADGE] Redis did not answer a read: %s", type(exc).__name__)
        return None
    return int(raw) if raw else None
