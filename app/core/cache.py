"""Cache applicatif : Redis si configuré, mémoire locale sinon.

L'invalidation se fait par *namespace versionné* : chaque clé embarque la version
courante de son namespace ; invalider revient à incrémenter cette version, ce qui
rend obsolètes toutes les clés d'un coup sans SCAN coûteux.
"""

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class CacheBackend(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, ttl: int) -> None: ...
    async def incr(self, key: str) -> int: ...
    async def hit(self, key: str, window: int) -> int: ...
    async def close(self) -> None: ...


class MemoryBackend:
    def __init__(self, max_entries: int = 5000) -> None:
        self._data: dict[str, tuple[float, str]] = {}
        self._max = max_entries

    async def get(self, key: str) -> str | None:
        item = self._data.get(key)
        if item is None:
            return None
        expires, value = item
        if expires and expires < time.monotonic():
            self._data.pop(key, None)
            return None
        return value

    async def set(self, key: str, value: str, ttl: int) -> None:
        if len(self._data) >= self._max:
            self._data.pop(next(iter(self._data)))
        self._data[key] = (time.monotonic() + ttl if ttl else 0, value)

    async def incr(self, key: str) -> int:
        current = int(await self.get(key) or 0) + 1
        self._data[key] = (0, str(current))
        return current

    async def hit(self, key: str, window: int) -> int:
        """Incrémente un compteur qui expire `window` secondes après le premier coup."""
        item = self._data.get(key)
        now = time.monotonic()
        if item is None or (item[0] and item[0] < now):
            self._data[key] = (now + window, "1")
            return 1
        count = int(item[1]) + 1
        self._data[key] = (item[0], str(count))
        return count

    async def close(self) -> None:
        self._data.clear()


class RedisBackend:
    def __init__(self, url: str) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(url, decode_responses=True)

    async def get(self, key: str) -> str | None:
        return await self._redis.get(key)

    async def set(self, key: str, value: str, ttl: int) -> None:
        await self._redis.set(key, value, ex=ttl or None)

    async def incr(self, key: str) -> int:
        return int(await self._redis.incr(key))

    async def hit(self, key: str, window: int) -> int:
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, window, nx=True)
            count, _ = await pipe.execute()
        return int(count)

    async def close(self) -> None:
        await self._redis.aclose()


class Cache:
    def __init__(self, backend: CacheBackend, prefix: str = "lm") -> None:
        self.backend = backend
        self.prefix = prefix

    async def _version(self, namespace: str) -> str:
        return await self.backend.get(f"{self.prefix}:ns:{namespace}") or "0"

    async def _key(self, namespace: str, key: str) -> str:
        return f"{self.prefix}:{namespace}:v{await self._version(namespace)}:{key}"

    async def get_or_set(
        self,
        namespace: str,
        key: str,
        loader: Callable[[], Awaitable[Any]],
        ttl: int | None = None,
    ) -> Any:
        """Renvoie la valeur JSON en cache ou l'obtient via `loader` et la stocke."""
        try:
            full_key = await self._key(namespace, key)
            raw = await self.backend.get(full_key)
            if raw is not None:
                return json.loads(raw)
        except Exception:  # le cache ne doit jamais casser une requête
            logger.warning("cache.read_failed", namespace=namespace, exc_info=True)
            return await loader()
        value = await loader()
        try:
            await self.backend.set(full_key, json.dumps(value, default=str), ttl or settings.CACHE_DEFAULT_TTL)
        except Exception:
            logger.warning("cache.write_failed", namespace=namespace, exc_info=True)
        return value

    async def invalidate(self, *namespaces: str) -> None:
        for namespace in namespaces:
            try:
                await self.backend.incr(f"{self.prefix}:ns:{namespace}")
            except Exception:
                logger.warning("cache.invalidate_failed", namespace=namespace, exc_info=True)


def _build_backend() -> CacheBackend:
    if settings.REDIS_URL:
        return RedisBackend(settings.REDIS_URL)
    return MemoryBackend()


cache = Cache(_build_backend())
