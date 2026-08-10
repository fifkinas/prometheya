import os

import redis.asyncio as redis

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

# Global asynchronous Redis client
redis_client = redis.from_url(REDIS_URL, decode_responses=True)
