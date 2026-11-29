"""Cache-aware acquisition tests with real collectors and simulated transport."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
import requests

from cache import LocalCache, CacheConfig
from instrumentation import RunMetrics
from source_client import acquire


def reply(value):
    return Mock(status_code=200, json=Mock(return_value=value))


def validated(value):
    if not isinstance(value, dict) or "results" not in value:
        raise ValueError("Invalid response")


def test_api_cache_hit_has_no_fabricated_http_trace(tmp_path):
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path), metrics)
    fetch = Mock(return_value=reply({"results": []}))
    args = ("UniProt", "protein_search", "https://example.org/search", {"query": "q"}, fetch, validated)
    first, op1 = acquire(*args, cache=cache, metrics=metrics)
    second, op2 = acquire(*args, cache=cache, metrics=metrics)
    assert first == second and fetch.call_count == 1
    assert op1["data_origin"] == "network" and op2["data_origin"] == "cache_fresh"
    assert op1["fetched_at"] == op2["fetched_at"]
    assert op2["request_ids"] == [] and metrics.external_requests == []
    assert metrics.avoided["http_requests"] == 1
    cache.close()


@pytest.mark.parametrize("error", [requests.Timeout(), ValueError("invalid")])
def test_failed_refresh_preserves_entry(tmp_path, error):
    cache = LocalCache(CacheConfig(tmp_path))
    fetch = Mock(return_value=reply({"results": [1]}))
    args = ("UniProt", "protein_search", "https://example.org", None, fetch, validated)
    acquire(*args, cache=cache)
    cache.config = replace(cache.config, refresh=True)
    fetch.side_effect = error
    with pytest.raises(type(error)):
        acquire(*args, cache=cache)
    cache.config = replace(cache.config, refresh=False)
    assert acquire(*args, cache=cache)[0] == {"results": [1]}
    assert cache.connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 1
    cache.close()


def test_invalid_response_is_never_written(tmp_path):
    cache = LocalCache(CacheConfig(tmp_path))
    with pytest.raises(ValueError):
        acquire("UniProt", "protein_search", "url", None, lambda: reply({}), validated, cache=cache)
    assert cache.connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
    cache.close()
