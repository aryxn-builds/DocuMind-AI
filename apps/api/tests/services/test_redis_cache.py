import os
import time
import uuid
from unittest.mock import Mock

import pytest

from app.services.redis_cache import LocalRedisCache, valid_vector, validated_candidates


def cache(client, ttl=300):
    return LocalRedisCache(client, "synthetic-key-material-" * 2, ttl)


def test_signed_values_and_tenant_scope():
    values = {}
    client = Mock()
    client.get.side_effect = values.get
    client.set.side_effect = lambda key, value, ex: values.update({key: value})
    a, b = cache(client), cache(client)
    key = a.key("embedding", ["tenant-a", "model", "private query"])
    other = b.key("embedding", ["tenant-b", "model", "private query"])
    assert key != other and "private query" not in key and "tenant-a" not in key
    a.put(key, [0.1, 0.2])
    assert b.get(key) == [0.1, 0.2]
    assert b.get(other) is None
    values[other] = values[key]
    assert b.get(other) is None  # replay to a different scope fails
    values[key] += b" "
    assert b.get(key) is None


def test_outage_is_a_miss():
    client = Mock()
    client.get.side_effect = OSError("offline")
    client.set.side_effect = OSError("offline")
    c = cache(client)
    assert c.get("key") is None
    c.put("key", [0.1])


def test_generations_and_filters():
    doc, chunk, gen = map(str, (uuid.uuid4(), uuid.uuid4(), uuid.uuid4()))
    row = [chunk, doc, gen, 0.7]
    assert validated_candidates([row], {doc: gen}, 3, 0.3) == [tuple(row)]
    assert validated_candidates([row], {doc: "new"}, 3, 0.3) is None
    assert validated_candidates([row], {}, 3, 0.3) is None
    assert validated_candidates([row], {doc: gen}, 3, 0.9) is None
    assert validated_candidates([row] * 4, {doc: gen}, 3, 0.3) is None
    assert not valid_vector([float("nan")], 1)
    assert not valid_vector([True], 1)
    assert valid_vector([0.1], 1)


def test_real_redis_cross_client_ttl():
    url = os.getenv("DOCUMIND_TEST_REDIS_URL")
    if not url:
        pytest.skip("Local Redis service not configured")
    a = LocalRedisCache.connect(url, "synthetic-key-material-" * 2, 1)
    b = LocalRedisCache.connect(url, "synthetic-key-material-" * 2, 1)
    assert a and b
    key = a.key("embedding", [str(uuid.uuid4()), "fixture"])
    a.put(key, [0.1] * 384)
    assert b.get(key) == [0.1] * 384
    assert 0 < a.client.ttl(key) <= 1
    time.sleep(1.2)
    assert b.get(key) is None
