"""Cache helpers on the cache Redis server.

The cache is best-effort: if Redis is down or slow, reads behave as misses
and writes are skipped, so the request falls back to the source of truth
instead of failing. Every key gets a TTL (see README "Caching Strategy").
"""

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from redis.exceptions import RedisError

from src.core.config import get_settings
from src.services.redis_client import get_redis

logger = logging.getLogger(__name__)


class Cache:
    def __init__(self, namespace: str = "cache", default_ttl_s: int | None = None):
        self.namespace = namespace
        self.default_ttl_s = default_ttl_s or get_settings().cache_default_ttl_s

    def key(self, key: str) -> str:
        return f"{self.namespace}:{key}"

    async def get_json(self, key: str) -> Any | None:
        try:
            raw = await get_redis().get(self.key(key))
        except RedisError:
            logger.warning("Cache GET failed for %s; treating as miss", key, exc_info=True)
            return None
        return None if raw is None else json.loads(raw)

    async def set_json(self, key: str, value: Any, ttl_s: int | None = None) -> None:
        try:
            await get_redis().set(self.key(key), json.dumps(value), ex=ttl_s or self.default_ttl_s)
        except RedisError:
            logger.warning("Cache SET failed for %s; skipping", key, exc_info=True)

    async def delete(self, *keys: str) -> None:
        """Invalidate after the underlying MongoDB data changes."""
        if not keys:
            return
        try:
            await get_redis().delete(*(self.key(k) for k in keys))
        except RedisError:
            logger.warning("Cache DELETE failed for %s", keys, exc_info=True)

    async def get_or_set(
        self, key: str, factory: Callable[[], Awaitable[Any]], ttl_s: int | None = None
    ) -> Any:
        cached = await self.get_json(key)
        if cached is not None:
            return cached
        value = await factory()
        if value is not None:
            await self.set_json(key, value, ttl_s)
        return value
