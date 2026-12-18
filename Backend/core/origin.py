"""Where a request may come from: the CORS list and the foreign-origin refusal.

The CORS list moved here from `main.py` («M2-20e», 03.10.2026) because the
socket handshake needs it too, and `api/routers/websocket.py` cannot import
`main`.

**The refusal.** CORS decides what a foreign page may *read*; it never stopped
one from *sending*. A form or a `fetch(..., {mode: "no-cors"})` on any site
could POST to this API, and the browser would attach whatever cookie it held
for this host. `SameSite=lax` already keeps the session cookie off such a
cross-site POST — this is the second layer, for the day a browser, a cookie
flag or a subdomain makes the first one thinner. A write (POST, PUT, PATCH,
DELETE) whose `Origin` is neither this host nor an allowed CORS origin is
refused before any route runs. A request without `Origin` passes: the station
agent, curl, the test client and the server's own jobs send none, and a
browser always sends one on a write it makes from a page.

"This host" is compared by hostname only. nginx forwards `Host: $host`, which
carries no port, while a page served on `http://192.168.0.109:3000` sends that
port in its `Origin`; two ports of one machine are one owner.
"""

import os
from urllib.parse import urlsplit

from core.logger import logger

# The defaults cover local development only (Vite serves 5173, the built
# frontend in Docker serves 3000) — production must configure its own list.
DEFAULT_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://192.168.0.109:3000",
]

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

FOREIGN_ORIGIN_DETAIL = (
    "Запит прийшов з чужого сайту. Відкрийте сайт заводу за його адресою і повторіть дію."
)


def _configured_origins() -> list[str]:
    """The allowed CORS origins from the environment (CORS_ORIGINS, comma-separated)."""
    origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
    if origins:
        return origins
    if os.getenv("APP_ENV", "").lower() == "production":
        # Fail closed (audit F-8): a forgotten CORS_ORIGINS used to fall back
        # to the localhost list above, so any site on a developer's machine
        # could call the factory API with credentials. With no allowed origin
        # the same-origin SPA keeps working — CORS never applies to it.
        logger.critical(
            "[CORS] CORS_ORIGINS порожній у продакшні - сторонні origin заборонено всі "
            "(fail closed). Задайте CORS_ORIGINS у GitHub Variables."
        )
        return []
    return list(DEFAULT_CORS_ORIGINS)


CORS_ORIGINS = _configured_origins()
logger.info(f"[CORS] Дозволені origin: {', '.join(CORS_ORIGINS) or '(жодного)'}")


def _hostname(netloc: str) -> str | None:
    try:
        return urlsplit(f"//{netloc.strip()}").hostname
    except ValueError:
        return None


def foreign_origin(origin: str | None, host: str | None, allowed: list[str] | None = None) -> bool:
    """True when a browser says this request was made by a page of another site."""
    if origin is None:
        return False
    origin = origin.strip().rstrip("/")
    allowed_now = CORS_ORIGINS if allowed is None else allowed
    if origin.lower() in {o.lower().rstrip("/") for o in allowed_now}:
        return False
    try:
        origin_host = urlsplit(origin).hostname
    except ValueError:
        return True
    # «null» (a sandboxed frame, a file, a redirect across sites) has no host.
    if origin_host is None or not host:
        return True
    return origin_host != _hostname(host)
