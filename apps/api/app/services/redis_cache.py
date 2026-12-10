"""Optional local Redis cache. The database remains the evidence authority.

Do not enable this experimental cache on hosted user traffic. Keys are
HMAC-scoped, values authenticated, and expiry bounds retention.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
from threading import Lock
from time import monotonic
from urllib.parse import unquote, urlsplit
from uuid import UUID

logger = logging.getLogger(__name__)
MAX_BYTES = 64 * 1024
SOCKET_TIMEOUT = 0.15
POOL_SIZE = 16
FAILURE_COOLDOWN = 1.0


class LocalRedisCache:
    def __init__(self, client, secret: str, ttl: int = 300):
        if len(secret.encode()) < 32:
            raise ValueError("Cache signing secret must contain at least 32 bytes")
        if not 1 <= ttl <= 900:
            raise ValueError("Cache TTL must be between 1 and 900 seconds")
        self.client = client
        self.secret = secret.encode()
        self.ttl = ttl
        self._failure_lock = Lock()
        self._retry_at = 0.0

    @classmethod
    def connect(cls, url: str, secret: str, ttl: int):
        if not url:
            return None
        try:
            # Pass validated fields explicitly so URL options cannot override the pool policy.
            parsed = urlsplit(url)
            if parsed.scheme != "redis" or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}:
                logger.warning("redis_cache.remote_endpoint_disabled")
                return None
            if any(character.isspace() for character in url) or "?" in url or "#" in url:
                raise ValueError("Redis URL must use escaped credentials and omit options")
            from redis import Redis
            from redis.backoff import NoBackoff
            from redis.retry import Retry

            database = parsed.path.removeprefix("/") or "0"
            if not database.isascii() or not database.isdecimal():
                raise ValueError("Redis database must be numeric")
            client = Redis(
                host="127.0.0.1" if parsed.hostname == "localhost" else parsed.hostname,
                port=parsed.port if parsed.port is not None else 6379,
                db=int(database),
                username=unquote(parsed.username) if parsed.username is not None else None,
                password=unquote(parsed.password) if parsed.password is not None else None,
                socket_connect_timeout=SOCKET_TIMEOUT, socket_timeout=SOCKET_TIMEOUT,
                retry=Retry(NoBackoff(), 0), max_connections=POOL_SIZE, decode_responses=False,
            )
            return cls(client, secret, ttl)
        except Exception:
            logger.warning("redis_cache.configuration_unavailable")
            return None

    def _digest(self, value: bytes) -> str:
        return hmac.new(self.secret, value, hashlib.sha256).hexdigest()

    def key(self, kind: str, scope: object) -> str:
        raw = json.dumps(scope, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        return f"documind:lab:v2:{kind}:" + self._digest(raw)

    def _available(self) -> bool:
        with self._failure_lock:
            return monotonic() >= self._retry_at

    def _pause(self) -> None:
        with self._failure_lock:
            self._retry_at = monotonic() + FAILURE_COOLDOWN

    def _decode(self, key: str, raw):
        if not isinstance(raw, bytes) or not 65 <= len(raw) <= MAX_BYTES:
            return None
        signature, separator, payload = raw.partition(b":")
        expected = self._digest(key.encode() + b"\x00" + payload).encode()
        if not separator or not hmac.compare_digest(signature, expected):
            return None
        try:
            return json.loads(payload)
        except (ValueError, RecursionError):
            return None

    def _encode(self, key: str, value: object) -> bytes:
        payload = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
        signature = self._digest(key.encode() + b"\x00" + payload).encode()
        return signature + b":" + payload

    def get(self, key: str):
        if not self._available():
            return None
        try:
            raw = self.client.get(key)
        except Exception:
            # Cache is never a prerequisite for authorized retrieval.
            self._pause()
            return None
        return self._decode(key, raw)

    def put(self, key: str, value: object) -> None:
        if not self._available():
            return
        try:
            raw = self._encode(key, value)
        except (TypeError, ValueError, OverflowError, RecursionError):
            return
        if len(raw) <= MAX_BYTES:
            try:
                self.client.set(key, raw, ex=self.ttl)
            except Exception:
                self._pause()


def valid_vector(value, dimension: int) -> bool:
    try:
        return (isinstance(value, list) and len(value) == dimension
                and all(type(x) in (int, float) and math.isfinite(x) for x in value))
    except OverflowError:
        return False


def validated_candidates(value, generations, limit: int, threshold: float):
    """Reject malformed cache values. Authoritative DB checks still follow."""
    if not isinstance(value, list) or not value or len(value) > limit:
        return None
    result = []
    seen = set()
    previous_score = math.inf
    try:
        for item in value:
            if not isinstance(item, list) or len(item) != 4:
                return None
            chunk, doc, generation, score = item
            if (str(UUID(chunk)) != chunk or str(UUID(doc)) != doc
                    or doc not in generations or generations[doc] != generation
                    or type(score) not in (int, float) or not math.isfinite(score)
                    or not threshold <= score <= previous_score or chunk in seen):
                return None
            result.append((chunk, doc, generation, score))
            seen.add(chunk)
            previous_score = score
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None
    return result
