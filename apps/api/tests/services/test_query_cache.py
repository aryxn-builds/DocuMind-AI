from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

from app.services.query_cache import QueryCache


def test_cache_isolated_by_tenant_and_model_and_repairs_expiration(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr("app.services.query_cache.time.monotonic", lambda: clock[0])
    cache = QueryCache(capacity=4, ttl=5)
    model = Mock(return_value=[0.2] * 768)
    cache.get_or_embed("a", "current", "test", model)[0] = 9
    assert cache.get_or_embed("a", "current", "test", model)[0] == 0.2
    cache.get_or_embed("b", "current", "test", model)
    cache.get_or_embed("a", "next", "test", model)
    clock[0] = 16
    cache.get_or_embed("a", "current", "test", model)
    assert (cache.hits, cache.misses, model.call_count) == (1, 4, 4)


def test_concurrent_requests_share_one_embedding():
    cache = QueryCache(capacity=4, ttl=5)
    model = Mock(return_value=[0.2] * 768)
    with ThreadPoolExecutor(max_workers=8) as pool:
        vectors = list(
            pool.map(lambda _: cache.get_or_embed("a", "model", "test", model), range(16))
        )
    assert len(vectors) == 16
    model.assert_called_once()


def test_cache_failure_and_corrupt_remote_values_do_not_break_embedding():
    cache = QueryCache(capacity=4, ttl=5)
    cache._remote = Mock()
    cache._remote.get.return_value = b'{"invalid": true}'
    cache._remote.set.side_effect = TimeoutError
    vector = cache.get_or_embed("a", "model", "test", lambda _: [0.3] * 768)
    assert vector[0] == 0.3
    assert (cache.errors, cache.remote_operations) == (2, 2)


def test_cache_disabled_always_computes():
    cache = QueryCache(capacity=0, ttl=1)
    model = Mock(return_value=[0.2] * 768)
    cache.get_or_embed("a", "model", "test", model)
    cache.get_or_embed("a", "model", "test", model)
    assert model.call_count == 2
