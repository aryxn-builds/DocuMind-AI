"""Bounded cache-aside for query vectors, with no document-derived values."""

import hashlib
import json
import logging
import math
import time
from collections import OrderedDict
from threading import BoundedSemaphore, Lock

from app.core.config import settings

logger = logging.getLogger(__name__)


class EmbeddingBusy(RuntimeError):
    pass


class QueryCache:
    def __init__(self, capacity: int, ttl: int) -> None:
        self.capacity = capacity
        self.ttl = ttl
        self._entries: OrderedDict[bytes, tuple[float, tuple[float, ...]]] = OrderedDict()
        self._lock = Lock()
        self._stripes = [Lock() for _ in range(32)]
        self._slots = BoundedSemaphore(settings.embedding_slots)
        self.hits = self.misses = self.writes = self.errors = 0
        self.remote_operations = 0
        self._remote = None
        if settings.query_cache_valkey_url and capacity:
            try:
                from redis import Redis
                from redis.backoff import NoBackoff
                from redis.retry import Retry

                self._remote = Redis.from_url(
                    settings.query_cache_valkey_url,
                    socket_timeout=0.15,
                    socket_connect_timeout=0.15,
                    max_connections=8,
                    retry=Retry(NoBackoff(), 0),
                )
            except (ImportError, ValueError):
                self.errors += 1
                logger.warning("cache.valkey_unavailable")

    def close(self) -> None:
        if self._remote is not None:
            self._remote.close()

    def _remote_read(self, key: str) -> list[float] | None:
        if self._remote is None:
            return None
        start = time.perf_counter()
        try:
            with self._lock:
                self.remote_operations += 1
            raw = self._remote.get(key)
            if raw is None:
                return None
            if len(raw) > 32768:
                raise ValueError("Oversized cached vector")
            value = json.loads(raw)
            if (
                not isinstance(value, list)
                or len(value) != 768
                or not all(type(x) in (float, int) and math.isfinite(x) for x in value)
            ):
                raise ValueError("Invalid cached vector")
            return value
        except Exception:
            with self._lock:
                self.errors += 1
            return None
        finally:
            logger.debug("cache.remote_read elapsed_ms=%.3f", (time.perf_counter() - start) * 1000)

    def _remote_write(self, key: str, vector: list[float]) -> None:
        if self._remote is None:
            return
        start = time.perf_counter()
        try:
            encoded = json.dumps(vector, separators=(",", ":"), allow_nan=False)
            if len(encoded) > 32768:
                return
            with self._lock:
                self.remote_operations += 1
            self._remote.set(key, encoded, ex=self.ttl)
        except Exception:
            with self._lock:
                self.errors += 1
        finally:
            logger.debug("cache.remote_write elapsed_ms=%.3f", (time.perf_counter() - start) * 1000)

    def get_or_embed(self, user: str, model: str, query: str, embed) -> list[float]:
        if not self.capacity:
            return self._compute(query, embed)
        key = hashlib.sha256(f"query-vector:v1:768\0{user}\0{model}\0{query}".encode()).digest()
        start = time.perf_counter()
        stripe = self._stripes[key[0] % len(self._stripes)]
        if not stripe.acquire(timeout=5):
            raise EmbeddingBusy("Embedding is busy.")
        try:
            with self._lock:
                entry = self._entries.get(key)
                if entry is not None and entry[0] > time.monotonic():
                    self._entries.move_to_end(key)
                    self.hits += 1
                    logger.debug(
                        "cache.read hit=true elapsed_ms=%.3f", (time.perf_counter() - start) * 1000
                    )
                    return list(entry[1])
                self._entries.pop(key, None)
            remote_key = "documind:query-vector:v1:" + key.hex()
            vector = self._remote_read(remote_key)
            remote_hit = vector is not None
            with self._lock:
                if remote_hit:
                    self.hits += 1
                else:
                    self.misses += 1
            logger.debug(
                "cache.read hit=%s elapsed_ms=%.3f",
                remote_hit,
                (time.perf_counter() - start) * 1000,
            )
            if vector is None:
                vector = self._compute(query, embed)
            write_at = time.perf_counter()
            with self._lock:
                if len(vector) == 768 and all(math.isfinite(value) for value in vector):
                    if not remote_hit:
                        self._entries[key] = (time.monotonic() + self.ttl, tuple(vector))
                        if len(self._entries) > self.capacity:
                            self._entries.popitem(last=False)
                        self.writes += 1
                else:
                    self.errors += 1
            if not remote_hit and len(vector) == 768:
                self._remote_write(remote_key, vector)
            logger.debug("cache.write elapsed_ms=%.3f", (time.perf_counter() - write_at) * 1000)
            return vector
        finally:
            stripe.release()

    def _compute(self, query: str, embed) -> list[float]:
        if not self._slots.acquire(timeout=2):
            raise EmbeddingBusy("Embedding is busy.")
        try:
            return embed(query)
        finally:
            self._slots.release()


query_cache = QueryCache(settings.query_cache_entries, settings.query_cache_ttl_seconds)
