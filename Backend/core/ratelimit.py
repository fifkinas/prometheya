"""
Per-IP rate limiting for the authentication routes.

Limits used to exist only inside process_auth_request and were counted per
account (`rate:{foreman_id}`). That stops a PIN being brute-forced against one
person, but does nothing against enumerating the accounts themselves, phone
numbers in /auth/login, or hammering /confirm-auth forever. This is the second,
orthogonal line: how many attempts one address is allowed regardless of who
the attempts are aimed at.
"""

import inspect
import ipaddress
import os
from collections.abc import Awaitable, Callable

from fastapi import HTTPException, Request
from starlette.requests import HTTPConnection

from core.logger import logger
from core.redis_client import redis_client

# X-Forwarded-For / X-Real-IP can only be trusted when the immediate client is
# our own reverse proxy. Otherwise anyone simply puts someone else's address in
# the header and walks around the limit.
#
# In this deployment nginx reaches the backend from the compose network (172.16/12),
# and the plant's tablets and phones come from 192.168.0.0/24 through that same nginx.
_DEFAULT_TRUSTED_PROXIES = "127.0.0.0/8,::1/128,172.16.0.0/12"


def _parse_networks(raw: str, source: str = "TRUSTED_PROXY_CIDRS") -> list:
    """Shared with core.netpolicy — `source` names the env var in the warning."""
    nets = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            nets.append(ipaddress.ip_network(chunk, strict=False))
        except ValueError:
            logger.warning("[RATE LIMIT] Ігнорую некоректну підмережу в %s: %s", source, chunk)
    return nets


TRUSTED_PROXIES = _parse_networks(os.getenv("TRUSTED_PROXY_CIDRS", _DEFAULT_TRUSTED_PROXIES))


def _is_trusted_proxy(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(addr in net for net in TRUSTED_PROXIES)


def client_ip(request: HTTPConnection) -> str:
    """
    The client's real address, accounting for nginx in front.

    Typed as HTTPConnection — the shared base of Request and WebSocket — so
    core.netpolicy can ask the same question about a socket handshake.

    X-Forwarded-For is read RIGHT to left: nginx is configured with
    `proxy_add_x_forwarded_for`, so it appends the address it saw itself at the end.
    Everything to the left of that was sent by the client and can be anything; the
    last element is the only one our proxy vouches for.
    """
    peer = request.client.host if request.client else "unknown"

    if not _is_trusted_proxy(peer):
        return peer

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]

    return request.headers.get("x-real-ip") or peer


# The house 429 sentence names its wait («СК-51»): «Спробуйте пізніше» left a
# person retrying every few seconds into a bucket that only her waiting could
# empty. `{seconds}` is the same TTL the `Retry-After` header carries.
ROUTE_LIMIT_DETAIL = "Забагато запитів із цього пристрою. Спробуйте знову через {seconds} с."

# Whether the current Redis outage has been logged yet (see `RateLimit.__call__`).
_redis_down_logged = False


class RateLimit:
    """
    FastAPI dependency: at most `limit` requests from one address per `window` seconds.

    Usage: Depends(RateLimit("auth_login", limit=20, window=600))

    `key_by` replaces the address with something else worth counting — see
    `qr_session_subject` and `body_session_subject` in the auth router. The
    plant sits behind one NAT address, so for any route the whole shop reaches,
    "one address" is "everybody at once" and the first 429 lands on people who
    did nothing. Stack the address limit as a second, much looser dependency in
    that case; do not drop it.

    `message` replaces the house 429 sentence (`ROUTE_LIMIT_DETAIL`) for one
    bucket, with `{seconds}` substituted from the same TTL the `Retry-After`
    header carries. Use it where the person who trips a limit is a worker on a
    phone rather than a probe: the sentence can then say what is safe and what
    happens next, which the house text cannot. Every other bucket keeps the
    house text, which names its wait too.

    It may be `async def`. Anything that has to read the request body must be —
    see the note in `__call__`.

    When Redis is unreachable we deliberately let the request through (fail-open):
    the plant must not stop because a supporting service broke, and the primary
    checks -- password, 2FA, account lockout -- are all still in place.
    """

    def __init__(
        self,
        bucket: str,
        limit: int,
        window: int,
        key_by: Callable[[Request], str | Awaitable[str]] | None = None,
        message: str | None = None,
    ):
        self.bucket = bucket
        # Limits can be tuned without a release: RATE_LIMIT_AUTH_LOGIN=50 and so on.
        env_key = f"RATE_LIMIT_{bucket.upper()}"
        self.limit = int(os.getenv(env_key, limit))
        self.window = int(os.getenv(f"{env_key}_WINDOW", window))
        self.key_by = key_by
        self.message = message

    async def __call__(self, request: Request) -> None:
        global _redis_down_logged
        if self.limit <= 0:
            return

        # `key_by` may be async, because two of them have to read the request
        # BODY: /auth/login and /auth/identify carry their QR session there,
        # not in the query string the way /auth/check does. Starlette caches
        # the body on the Request, and the endpoint's own parsing reads the
        # same object, so consuming it here costs the route nothing.
        subject = await self._subject(request)
        key = f"rl:{self.bucket}:{subject}"

        try:
            pipe = redis_client.pipeline()
            pipe.incr(key)
            pipe.ttl(key)
            hits, ttl = await pipe.execute()

            # A TTL of -1 means a key with no expiry (the first INCR, or a key that lost it).
            if ttl is None or ttl < 0:
                await redis_client.expire(key, self.window)
                ttl = self.window
        except Exception as e:
            # Once per outage, not once per request: a dead Redis under the
            # station doors would otherwise write a line for every scan
            # («СК-20», D10-5 -- the scan itself always goes through).
            if not _redis_down_logged:
                _redis_down_logged = True
                logger.error("[RATE LIMIT] Redis is unreachable, letting requests through: %s", e)
            return
        _redis_down_logged = False

        if hits > self.limit:
            logger.warning(
                "[RATE LIMIT] %s: %s перевищив ліміт (%s за %s с)",
                self.bucket,
                subject,
                self.limit,
                self.window,
            )
            raise HTTPException(
                status_code=429,
                detail=(self.message or ROUTE_LIMIT_DETAIL).format(seconds=max(ttl, 1)),
                headers={"Retry-After": str(max(ttl, 1))},
            )

    async def _subject(self, request: Request) -> str:
        if self.key_by is None:
            return client_ip(request)
        subject = self.key_by(request)
        if inspect.isawaitable(subject):
            return await subject
        return subject

    async def refund(self, request: Request) -> None:
        """Hand back the one hit `__call__` charged this request («СК-55», E2).

        For a bucket that should count misses only: the route calls it once
        the request turned out right, so a right entry neither spends the
        budget nor is refused by misses still under the limit. The hit is
        taken at the door and handed back after, never counted after the
        check, so requests racing in parallel still meet the limit before
        anything is checked. The window is left as it runs; a key that has
        already expired is not brought back as a negative count.
        """
        if self.limit <= 0:
            return
        key = f"rl:{self.bucket}:{await self._subject(request)}"
        try:
            await redis_client.eval(_REFUND, 1, key)
        except Exception as e:
            # Fail-open, as the count itself is: a lost refund costs one
            # slot of the window, never a request.
            logger.warning("[RATE LIMIT] %s: refund not recorded: %s", self.bucket, e)


# Decrement a live count, never below zero, never a key that has gone.
_REFUND = """
local n = tonumber(redis.call('GET', KEYS[1]) or '0')
if n > 0 then
  return redis.call('DECR', KEYS[1])
end
return 0
"""
