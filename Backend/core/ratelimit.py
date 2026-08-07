"""
Обмеження частоти запитів за IP для маршрутів автентифікації.

Раніше ліміти існували лише всередині process_auth_request і рахувалися
за обліковим записом (`rate:{foreman_id}`). Це зупиняє підбір PIN до однієї
людини, але не заважає перебирати самі облікові записи, номери телефонів
у /auth/login чи безкінечно смикати /confirm-auth. Тут — другий, ортогональний
рубіж: скільки спроб дозволено з однієї адреси незалежно від того, до кого
саме вони адресовані.
"""

import ipaddress
import os

from fastapi import HTTPException, Request

from core.logger import logger
from core.redis_client import redis_client

# Довіряти заголовкам X-Forwarded-For / X-Real-IP можна лише тоді, коли
# безпосередній клієнт — наш власний реверс-проксі. Інакше будь-хто просто
# підставляє чужу адресу в заголовок і обходить ліміт.
#
# У цьому розгортанні nginx звертається до бекенда з мережі compose (172.16/12),
# а планшети й телефони цеху — з 192.168.0.0/24 через той самий nginx.
_DEFAULT_TRUSTED_PROXIES = "127.0.0.0/8,::1/128,172.16.0.0/12"


def _parse_networks(raw: str) -> list:
    nets = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            nets.append(ipaddress.ip_network(chunk, strict=False))
        except ValueError:
            logger.warning("[RATE LIMIT] Ігнорую некоректну підмережу в TRUSTED_PROXY_CIDRS: %s", chunk)
    return nets


TRUSTED_PROXIES = _parse_networks(os.getenv("TRUSTED_PROXY_CIDRS", _DEFAULT_TRUSTED_PROXIES))


def _is_trusted_proxy(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(addr in net for net in TRUSTED_PROXIES)


def client_ip(request: Request) -> str:
    """
    Реальна адреса клієнта з урахуванням nginx попереду.

    X-Forwarded-For береться ЗПРАВА наліво: nginx налаштований з
    `proxy_add_x_forwarded_for`, тобто дописує адресу, яку побачив сам, у кінець.
    Усе ліворуч від неї надіслав клієнт і підробити може будь-що; останній
    елемент — єдиний, за який ручається наш проксі.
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


class RateLimit:
    """
    Залежність FastAPI: не більше `limit` запитів з однієї адреси за `window` секунд.

    Використання: Depends(RateLimit("auth_login", limit=20, window=600))

    При недоступному Redis свідомо пропускаємо запит далі (fail-open):
    завод не має ставати колом через збій допоміжного сервісу, а основні
    перевірки — пароль, 2FA, блокування облікового запису — лишаються на місці.
    """

    def __init__(self, bucket: str, limit: int, window: int):
        self.bucket = bucket
        # Ліміти можна підкрутити без релізу: RATE_LIMIT_AUTH_LOGIN=50 тощо.
        env_key = f"RATE_LIMIT_{bucket.upper()}"
        self.limit = int(os.getenv(env_key, limit))
        self.window = int(os.getenv(f"{env_key}_WINDOW", window))

    async def __call__(self, request: Request) -> None:
        if self.limit <= 0:
            return

        ip = client_ip(request)
        key = f"rl:{self.bucket}:{ip}"

        try:
            pipe = redis_client.pipeline()
            pipe.incr(key)
            pipe.ttl(key)
            hits, ttl = await pipe.execute()

            # TTL -1 означає ключ без строку життя (перший INCR або збитий ключ).
            if ttl is None or ttl < 0:
                await redis_client.expire(key, self.window)
                ttl = self.window
        except Exception as e:
            logger.error("[RATE LIMIT] Redis недоступний, пропускаю запит: %s", e)
            return

        if hits > self.limit:
            logger.warning(
                "[RATE LIMIT] %s: адреса %s перевищила ліміт (%s за %s с)",
                self.bucket, ip, self.limit, self.window,
            )
            raise HTTPException(
                status_code=429,
                detail="Забагато спроб. Спробуйте пізніше.",
                headers={"Retry-After": str(max(ttl, 1))},
            )
