"""A small read cache for the storefront's hot paths (catalogue search, product
lookups, the public price explanation).

Backed by Redis when REDIS_URL is set, so every API replica shares one cache;
otherwise an in-process dictionary with the same interface, so a laptop without
Redis behaves identically. Entries live a few seconds and are dropped the
moment a product, price or stock event is emitted, so the storefront never
shows a price the owner has already changed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from .config import settings

log = logging.getLogger(__name__)

PREFIX = "shelfiq:"
_local: dict[str, tuple[float, str]] = {}
_redis: Any = None
_lock = asyncio.Lock()


async def connect() -> None:
    global _redis
    if not settings.redis_url:
        return
    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(settings.redis_url, socket_timeout=1, socket_connect_timeout=1)
        await client.ping()
        _redis = client
        log.info("Read cache: Redis at %s", settings.redis_url)
    except Exception as exc:  # noqa: BLE001 - fall back rather than refuse to start
        log.warning("Redis unavailable (%s); using the in-process cache", exc)
        _redis = None


async def close() -> None:
    global _redis
    if _redis is not None:
        try:
            await _redis.aclose()
        except Exception:  # noqa: BLE001
            pass
        _redis = None


def backend() -> str:
    return "redis" if _redis is not None else "memory"


async def get(key: str) -> Any | None:
    full = PREFIX + key
    if _redis is not None:
        try:
            raw = await _redis.get(full)
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            return None
    entry = _local.get(full)
    if entry and entry[0] > time.monotonic():
        return json.loads(entry[1])
    _local.pop(full, None)
    return None


async def put(key: str, value: Any, ttl: float) -> None:
    full = PREFIX + key
    raw = json.dumps(value, default=str)
    if _redis is not None:
        try:
            await _redis.set(full, raw, px=int(ttl * 1000))
            return
        except Exception:  # noqa: BLE001
            pass
    if len(_local) > 5000:
        _local.clear()
    _local[full] = (time.monotonic() + ttl, raw)


async def remember(key: str, ttl: float, producer: Callable[[], Awaitable[Any]]) -> Any:
    from . import metrics

    cached = await get(key)
    if cached is not None:
        metrics.cache_hits.labels("hit").inc()
        return cached
    metrics.cache_hits.labels("miss").inc()
    value = await producer()
    await put(key, value, ttl)
    return value


def invalidate(prefix: str = "") -> None:
    """Drop every entry under a prefix. Synchronous so bus.emit can call it;
    the Redis delete is scheduled on the loop."""
    full = PREFIX + prefix
    for key in [k for k in _local if k.startswith(full)]:
        _local.pop(key, None)
    if _redis is not None:
        try:
            asyncio.get_running_loop().create_task(_redis_invalidate(full))
        except RuntimeError:
            pass


async def _redis_invalidate(full: str) -> None:
    try:
        async with _lock:
            keys = [k async for k in _redis.scan_iter(match=full + "*", count=500)]
            if keys:
                await _redis.delete(*keys)
    except Exception:  # noqa: BLE001
        pass
