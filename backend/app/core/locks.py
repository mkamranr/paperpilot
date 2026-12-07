"""Short-lived per-user locks (e.g. one answer generating at a time per user).
Redis-backed so they hold across API replicas; in-process fallback for tests/dev."""

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from redis import asyncio as aioredis
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)
_memory: dict[str, float] = {}
_client: aioredis.Redis | None = None


def _redis() -> aioredis.Redis | None:
    global _client
    url = get_settings().redis_url
    if url.startswith("memory://"):
        return None
    if _client is None:
        _client = aioredis.from_url(url, socket_timeout=1, socket_connect_timeout=1)
    return _client


async def acquire(key: str, ttl: int) -> str | None:
    token = uuid.uuid4().hex
    client = _redis()
    if client is not None:
        try:
            ok = await client.set(f"lock:{key}", token, nx=True, ex=ttl)
            return token if ok else None
        except (RedisError, OSError):
            log.warning("lock_backend_unavailable")  # fall back to in-process
    now = time.monotonic()
    if _memory.get(key, 0) > now:
        return None
    _memory[key] = now + ttl
    return token


async def release(key: str, token: str) -> None:
    client = _redis()
    if client is not None:
        try:
            # Only delete our own lock.
            await client.eval(
                "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) "
                "else return 0 end",
                1,
                f"lock:{key}",
                token,
            )
            return
        except (RedisError, OSError):
            pass
    _memory.pop(key, None)


@asynccontextmanager
async def held(key: str, token: str) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await release(key, token)
