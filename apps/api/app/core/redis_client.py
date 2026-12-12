"""Redis connectivity helper for distributed rate limiting, sessions, and worker health."""

from __future__ import annotations

import logging

import redis as sync_redis
import redis.asyncio as aioredis

from app.core.config import settings

logger = logging.getLogger(__name__)

_async_redis: aioredis.Redis | None = None
_sync_redis: sync_redis.Redis | None = None


def get_async_redis() -> aioredis.Redis:
    """Return a shared async Redis client configured with short timeouts."""
    global _async_redis
    if _async_redis is None:
        _async_redis = aioredis.from_url(
            settings.redis_control_url,
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
    return _async_redis


def get_sync_redis() -> sync_redis.Redis:
    """Return a shared sync Redis client for Celery workers and dispatchers."""
    global _sync_redis
    if _sync_redis is None:
        _sync_redis = sync_redis.from_url(
            settings.redis_control_url,
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
    return _sync_redis


def reset_redis_clients() -> None:
    """Reset cached Redis clients (used in tests or after configuration changes)."""
    global _async_redis, _sync_redis
    if _sync_redis is not None:
        try:
            _sync_redis.close()
        except Exception:
            pass
    _async_redis = None
    _sync_redis = None


async def check_redis_health() -> bool:
    """Ping Redis cleanly without raising exceptions."""
    try:
        client = get_async_redis()
        return bool(await client.ping())
    except Exception as exc:
        logger.warning("Redis health check failed: %s", type(exc).__name__)
        return False
