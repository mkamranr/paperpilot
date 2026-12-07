"""Fixed-window rate limiting backed by Redis (shared across API replicas).

If Redis is unreachable the limiter fails open and logs, so an outage of the cache does not
take authentication down; account lockout in the database still protects passwords.
"""

import time
from collections import defaultdict
from typing import Protocol

from redis import asyncio as aioredis
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.core.errors import RateLimitedError
from app.core.logging import get_logger

log = get_logger(__name__)


class RateLimitBackend(Protocol):
    async def hit(self, key: str, window_seconds: int) -> int: ...


class RedisBackend:
    def __init__(self, url: str) -> None:
        self.client = aioredis.from_url(url, socket_timeout=1, socket_connect_timeout=1)

    async def hit(self, key: str, window_seconds: int) -> int:
        bucket = f"rl:{key}:{int(time.time()) // window_seconds}"
        pipe = self.client.pipeline()
        pipe.incr(bucket)
        pipe.expire(bucket, window_seconds)
        count, _ = await pipe.execute()
        return int(count)


class MemoryBackend:
    """For tests and single-process development only."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = defaultdict(int)

    async def hit(self, key: str, window_seconds: int) -> int:
        bucket = f"{key}:{int(time.time()) // window_seconds}"
        self.counts[bucket] += 1
        return self.counts[bucket]


_backend: RateLimitBackend | None = None


def get_backend() -> RateLimitBackend:
    global _backend
    if _backend is None:
        url = get_settings().redis_url
        _backend = MemoryBackend() if url.startswith("memory://") else RedisBackend(url)
    return _backend


def set_backend(backend: RateLimitBackend | None) -> None:
    global _backend
    _backend = backend


async def enforce(key: str, limit: int, window_seconds: int = 60) -> None:
    if not get_settings().rate_limit_enabled:
        return
    try:
        count = await get_backend().hit(key, window_seconds)
    except (RedisError, OSError):
        log.warning("rate_limit_backend_unavailable")
        return
    if count > limit:
        raise RateLimitedError(retry_after=window_seconds)
