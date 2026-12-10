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
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)
MAX_BYTES = 64 * 1024


class LocalRedisCache:
    def __init__(self, client, secret: str, ttl: int = 300):
        if len(secret.encode()) < 32:
            raise ValueError("Cache signing secret must contain at least 32 bytes")
        self.client = client
        self.secret = secret.encode()
        self.ttl = ttl

    @classmethod
    def connect(cls, url: str, secret: str, ttl: int):
        if not url:
            return None
        # A hosted cache requires a separate data-handling/security review.
        parsed = urlsplit(url)
        if parsed.scheme != "redis" or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}:
            logger.warning("redis_cache.remote_endpoint_disabled")
            return None
        try:
            from redis import Redis
            from redis.backoff import NoBackoff
            from redis.retry import Retry
            client = Redis.from_url(url, socket_connect_timeout=0.15,
                                    socket_timeout=0.15, retry=Retry(NoBackoff(), 0),
                                    max_connections=16, decode_responses=False)
            return cls(client, secret, ttl)
        except Exception:
            logger.warning("redis_cache.configuration_unavailable")
            return None

    def _digest(self, value: bytes) -> str:
        return hmac.new(self.secret, value, hashlib.sha256).hexdigest()

    def key(self, kind: str, scope: object) -> str:
        raw = json.dumps(scope, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        return f"documind:lab:v1:{kind}:" + self._digest(raw)

    def get(self, key: str):
        try:
            raw = self.client.get(key)
            if not isinstance(raw, bytes) or len(raw) > MAX_BYTES or len(raw) < 65:
                return None
            signature, payload = raw.split(b":", 1)
            expected = self._digest(key.encode() + b"\x00" + payload).encode()
            if not hmac.compare_digest(signature, expected):
                return None
            return json.loads(payload)
        except Exception:
            # Cache is never a prerequisite for authorized retrieval.
            return None

    def put(self, key: str, value: object) -> None:
        try:
            payload = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
            signature = self._digest(key.encode() + b"\x00" + payload).encode()
            raw = signature + b":" + payload
            if len(raw) <= MAX_BYTES:
                self.client.set(key, raw, ex=self.ttl)
        except Exception:
            pass


def valid_vector(value, dimension: int) -> bool:
    return (isinstance(value, list) and len(value) == dimension
            and all(type(x) in (int, float) and math.isfinite(x) for x in value))


def validated_candidates(value, generations, limit: int, threshold: float):
    """Reject malformed cache values. Authoritative DB checks still follow."""
    import uuid
    if not isinstance(value, list) or not value or len(value) > limit:
        return None
    result = []
    try:
        for item in value:
            if not isinstance(item, list) or len(item) != 4:
                return None
            chunk, doc, generation, score = item
            if (str(uuid.UUID(chunk)) != chunk or str(uuid.UUID(doc)) != doc
                    or doc not in generations or generations[doc] != generation
                    or type(score) not in (int, float) or not math.isfinite(score)
                    or score < threshold):
                return None
            result.append((chunk, doc, generation, score))
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None
    return result
