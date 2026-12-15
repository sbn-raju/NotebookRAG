"""Redis connection (cache only) with production settings.

- capped pool (`max_connections`), so a slow Redis can't grow connections unbounded;
- connect/read timeouts, so a stalled Redis can't hang requests;
- retry with exponential backoff + jitter on transient connection/timeout errors;
- `health_check_interval` re-validates idle connections silently dropped by LBs/NAT;
- TLS automatically via a `rediss://` URL.
"""

import logging

from redis.asyncio import ConnectionPool, Redis
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialWithJitterBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from src.core.config import Settings

logger = logging.getLogger(__name__)

_redis: Redis | None = None


async def connect_redis(settings: Settings) -> Redis:
    global _redis
    if _redis is not None:
        return _redis
    pool = ConnectionPool.from_url(
        settings.redis_url.get_secret_value(),
        max_connections=settings.redis_max_connections,
        socket_timeout=settings.redis_socket_timeout_s,
        socket_connect_timeout=settings.redis_connect_timeout_s,
        socket_keepalive=True,
        health_check_interval=settings.redis_health_check_interval_s,
        retry=Retry(ExponentialWithJitterBackoff(base=0.1, cap=2.0), settings.redis_retry_attempts),
        retry_on_error=[RedisConnectionError, RedisTimeoutError],
        decode_responses=True,
        client_name="notebookrag",
    )
    _redis = Redis.from_pool(pool)  # client owns the pool; aclose() closes both
    await _redis.ping()  # fail at startup, not on first request
    logger.info("Connected to Redis")
    return _redis


def get_redis() -> Redis:
    if _redis is None:
        raise RuntimeError("Redis is not connected; call connect_redis() at startup")
    return _redis


async def ping_redis() -> bool:
    try:
        return _redis is not None and bool(await _redis.ping())
    except Exception:  # noqa: BLE001 - health checks must never raise
        logger.exception("Redis health check failed")
        return False


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
    _redis = None
