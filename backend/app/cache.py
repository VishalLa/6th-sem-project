from __future__ import annotations

import json
import logging
import threading
from typing import Any

from redis import Redis
from redis.exceptions import RedisError

from config import getCacheSettings, getSettings

logger = logging.getLogger(__name__)


class CacheNamespace:
    """A typed view over one isolated Redis key namespace."""

    def __init__(
        self,
        client: Redis,
        prefix: str,
        name: str,
        default_ttl: int,
        enabled: bool,
    ) -> None:
        self.client = client
        self.prefix = f"{prefix}:{name}"
        self.default_ttl = default_ttl
        self.enabled = enabled

    def _key(self, key: str) -> str:
        return f"{self.prefix}:{key}"

    def _expiry(self, ttl: int | None) -> dict[str, int]:
        seconds = self.default_ttl if ttl is None else ttl
        return {"ex": seconds} if seconds > 0 else {}


    def get_bytes(self, key: str) -> bytes | None:
        if not self.enabled:
            return None
        try:
            value = self.client.get(self._key(key))
            return bytes(value) if value is not None else None
        except RedisError:
            logger.debug("Redis cache read failed in namespace %s", self.prefix, exc_info=True)
            return None


    def set_bytes(self, key: str, value: bytes, ttl: int | None = None) -> bool:
        if not self.enabled:
            return False
        try:
            self.client.set(self._key(key), value, **self._expiry(ttl))
            return True
        except RedisError:
            logger.debug("Redis cache write failed in namespace %s", self.prefix, exc_info=True)
            return False


    def get_json(self, key: str) -> Any | None:
        value = self.get_bytes(key)
        if value is None:
            return None
        try:
            return json.loads(value)
        except (UnicodeDecodeError, json.JSONDecodeError):
            logger.warning("Discarding invalid cached JSON for key %s", self._key(key))
            self.delete(key)
            return None


    def set_json(self, key: str, value: Any, ttl: int | None = None) -> bool:
        try:
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        except (TypeError, ValueError):
            logger.warning("Value is not JSON serializable for cache key %s", self._key(key))
            return False
        return self.set_bytes(key, encoded, ttl)


    def get_many_json(self, keys: list[str]) -> dict[str, Any]:
        if not self.enabled or not keys:
            return {}
        try:
            values = self.client.mget([self._key(key) for key in keys])
        except RedisError:
            logger.debug("Redis cache batch read failed in namespace %s", self.prefix, exc_info=True)
            return {}

        found: dict[str, Any] = {}
        for key, value in zip(keys, values):
            if value is None:
                continue
            try:
                found[key] = json.loads(value)
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.delete(key)
        return found


    def set_many_json(self, values: dict[str, Any], ttl: int | None = None) -> bool:
        if not self.enabled or not values:
            return False
        try:
            pipeline = self.client.pipeline(transaction=False)
            expiry = self._expiry(ttl)
            for key, value in values.items():
                encoded = json.dumps(
                    value, ensure_ascii=False, separators=(",", ":")
                ).encode("utf-8")
                pipeline.set(self._key(key), encoded, **expiry)
            pipeline.execute()
            return True
        except (RedisError, TypeError, ValueError):
            logger.debug("Redis cache batch write failed in namespace %s", self.prefix, exc_info=True)
            return False


    def delete(self, key: str) -> bool:
        if not self.enabled:
            return False
        try:
            return bool(self.client.delete(self._key(key)))
        except RedisError:
            logger.debug("Redis cache delete failed in namespace %s", self.prefix, exc_info=True)
            return False


    def clear(self) -> int:
        """Delete only keys belonging to this namespace."""
        return self.clear_prefix("")


    def clear_prefix(self, prefix: str) -> int:
        """Delete namespace keys whose application key starts with ``prefix``."""
        if not self.enabled:
            return 0
        deleted = 0
        try:
            batch: list[bytes | str] = []
            for key in self.client.scan_iter(match=f"{self.prefix}:{prefix}*"):
                batch.append(key)
                if len(batch) >= 500:
                    deleted += self.client.delete(*batch)
                    batch.clear()
            if batch:
                deleted += self.client.delete(*batch)
            return deleted
        except RedisError:
            logger.debug("Redis cache clear failed in namespace %s", self.prefix, exc_info=True)
            return deleted


class RedisCache:
    """Shared Redis client with independent cache areas for each data type."""

    def __init__(self) -> None:
        settings = getCacheSettings()
        redis_url = settings.CACHE_REDIS_URL or getSettings().REDIS_URL
        client = Redis.from_url(
            redis_url,
            decode_responses=False,
            socket_connect_timeout=2,
            socket_timeout=2,
            health_check_interval=30,
        )
        self.client = client
        self.chroma = CacheNamespace(
            client,
            settings.CACHE_KEY_PREFIX,
            "chroma",
            settings.CACHE_CHROMA_TTL_SECONDS,
            settings.CACHE_ENABLED,
        )
        self.embeddings = CacheNamespace(
            client,
            settings.CACHE_KEY_PREFIX,
            "embeddings",
            settings.CACHE_EMBEDDING_TTL_SECONDS,
            settings.CACHE_ENABLED,
        )
        self.results = CacheNamespace(
            client,
            settings.CACHE_KEY_PREFIX,
            "results",
            settings.CACHE_RESULT_TTL_SECONDS,
            settings.CACHE_ENABLED,
        )

    def close(self) -> None:
        self.client.close()


_cache: RedisCache | None = None
_cache_lock = threading.Lock()


def get_cache() -> RedisCache:
    """Return the process-wide Redis cache and its isolated namespaces."""
    global _cache
    if _cache is None:
        with _cache_lock:
            if _cache is None:
                _cache = RedisCache()
    return _cache
