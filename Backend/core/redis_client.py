import os

import redis.asyncio as redis

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

# Global asynchronous Redis client
redis_client = redis.from_url(REDIS_URL, decode_responses=True)


async def redis_get_str(key: str) -> str | None:
    """`redis_client.get`, typed the way this client actually behaves.

    The client is built with `decode_responses=True`, so a value always
    comes back decoded -- but redis-py declares `get()` as
    `bytes | str | None` whatever the client was built with, and a caller
    that puts the result into the next key reads as one that could write
    `auth_session:b'...'`. One place states the guarantee, and states it
    by actually decoding rather than by asserting.
    """
    value = await redis_client.get(key)
    return value.decode() if isinstance(value, bytes) else value
