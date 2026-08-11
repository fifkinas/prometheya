"""The one shared httpx.AsyncClient (Phase C item 3).

Every outbound HTTP call used to build its own client — telegram_service made
one PER RETRY ATTEMPT, broadcast_service and scheduler_service carried two
more, each with its own timeout policy. One shared client keeps the connection
pool warm (a TLS handshake to api.telegram.org on every retry is exactly what
a flaky plant uplink does not need) and defines the timeout once.
Application-level retries stay at the call sites; per-request overrides
(the export document upload uses 30 s) stay per request.
"""

import httpx

DEFAULT_TIMEOUT = httpx.Timeout(10.0)

_client: httpx.AsyncClient | None = None


def get_client() -> httpx.AsyncClient:
    """The process-wide client, created on first use.

    Lazy on purpose: it works identically in the backend (where the lifespan
    closes it on shutdown) and in the bot process (which has no lifespan).
    """
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT)
    return _client


async def aclose() -> None:
    """Closes the shared client; the next get_client() builds a fresh one."""
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None
