"""Cache-aware acquisition tests with real collectors and simulated transport."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
import requests

from cache import LocalCache, CacheConfig
from instrumentation import RunMetrics
from source_client import acquire
import source_client
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime


def transport_reply(status=200, retry_after=None):
    result = reply({"results": []})
    result.status_code = status
    result.headers = {} if retry_after is None else {"Retry-After": retry_after}
    if status >= 400:
        result.raise_for_status.side_effect = requests.HTTPError("failure", response=result)
    return result


@pytest.mark.parametrize("source", ["UniProt", "Europe PMC"])
@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_common_http_retry_is_bounded_and_traced(monkeypatch, source, status):
    replies = [transport_reply(status), transport_reply(status), transport_reply()]
    get, sleep = Mock(side_effect=replies), Mock()
    monkeypatch.setattr(source_client.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    metrics = RunMetrics()
    result = source_client.request_source(source, "search", "url", {}, 10, metrics, "structured_requests")
    assert result is replies[2] and get.call_count == 3
    assert [call.args[0] for call in sleep.call_args_list] == [1, 2]
    assert [trace["attempt"] for trace in metrics.external_requests] == [1, 2, 3]
    assert [trace["retry_decision"] for trace in metrics.external_requests] == ["retry", "retry", "success"]
    assert metrics.retry_wait_duration is not None
    replies[0].close.assert_called_once()


@pytest.mark.parametrize("status", [400, 401, 403, 404, 501])
def test_permanent_http_error_is_not_retried(monkeypatch, status):
    get, sleep = Mock(return_value=transport_reply(status)), Mock()
    monkeypatch.setattr(source_client.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    result = source_client.request_source("UniProt", "search", "url", None, 10, RunMetrics(), "structured_requests")
    assert result.status_code == status and get.call_count == 1
    sleep.assert_not_called()


@pytest.mark.parametrize("error", [requests.Timeout, requests.ConnectionError])
def test_transport_exhaustion_has_exactly_three_attempts(monkeypatch, error):
    get, sleep = Mock(side_effect=error("private")), Mock()
    monkeypatch.setattr(source_client.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    metrics = RunMetrics()
    with pytest.raises(error):
        source_client.request_source("UniProt", "search", "url", None, 10, metrics, "structured_requests")
    assert get.call_count == 3 and sleep.call_count == 2
    assert metrics.external_requests[-1]["retry_decision"] == "exhausted"


@pytest.mark.parametrize("header,expected", [("5", 5), ("0", 1), ("bad", 1), ("-1", 1)])
def test_retry_after_is_respected(monkeypatch, header, expected):
    get, sleep = Mock(side_effect=[transport_reply(429, header), transport_reply()]), Mock()
    monkeypatch.setattr(source_client.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    source_client.request_source("Europe PMC", "search", "url", None, 10, RunMetrics(), "document_search_requests")
    sleep.assert_called_once_with(expected)


def test_retry_after_date_and_cap_never_retry_early(monkeypatch):
    from types import SimpleNamespace
    fixed = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(source_client, "datetime", SimpleNamespace(now=lambda timezone: fixed))
    date = format_datetime(fixed + timedelta(seconds=60))
    get, sleep = Mock(return_value=transport_reply(503, date)), Mock()
    monkeypatch.setattr(source_client.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    metrics = RunMetrics()
    with pytest.raises(requests.HTTPError):
        source_client.request_source("UniProt", "search", "url", None, 10, metrics, "structured_requests")
    assert get.call_count == 1
    sleep.assert_not_called()
    assert metrics.external_requests[0]["retry_decision"] == "retry_after_exceeds_cap"


def test_retry_after_http_date_is_deterministic(monkeypatch):
    from types import SimpleNamespace
    fixed = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(source_client, "datetime", SimpleNamespace(now=lambda timezone: fixed))
    assert source_client.retry_after(format_datetime(fixed + timedelta(seconds=5))) == 5
    assert source_client.retry_after(format_datetime(fixed - timedelta(seconds=5))) == 0


def test_interruption_during_retry_sleep_stops_immediately(monkeypatch):
    get = Mock(return_value=transport_reply(503))
    monkeypatch.setattr(source_client.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", Mock(side_effect=KeyboardInterrupt))
    metrics = RunMetrics()
    with pytest.raises(KeyboardInterrupt):
        source_client.request_source("UniProt", "search", "url", None, 10, metrics, "structured_requests")
    assert get.call_count == 1 and metrics.retry_wait_duration is not None


@pytest.mark.parametrize("allow", [False, True])
def test_stale_requires_explicit_permission_and_preserves_date(tmp_path, monkeypatch, allow):
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path, allow_stale=allow), metrics)
    args = ("UniProt", "protein_search", "url", None)
    fetch = Mock(return_value=reply({"results": []}))
    acquire(*args, fetch, validated, cache=cache, metrics=metrics)
    date = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    with cache.connection:
        cache.connection.execute("UPDATE entries SET created_at=?", (date,))
    fetch.side_effect = requests.Timeout()
    if allow:
        _, operation = acquire(*args, fetch, validated, cache=cache, metrics=metrics)
        assert operation["data_origin"] == "cache_stale" and operation["fetched_at"] == date
        assert operation["age_seconds"] >= 8 * 86400
        assert metrics.degradations[-1]["kind"] == "stale_cache"
        assert metrics.cache_summary()["stale_entries_used"] == 1
    else:
        with pytest.raises(requests.Timeout):
            acquire(*args, fetch, validated, cache=cache, metrics=metrics)
    cache.close()


@pytest.mark.parametrize("failure", ["permanent", "invalid", "interrupt"])
def test_stale_never_masks_permanent_invalid_or_interrupted_acquisition(tmp_path, failure):
    cache = LocalCache(CacheConfig(tmp_path, allow_stale=True))
    fetch = Mock(return_value=reply({"results": []}))
    args = ("UniProt", "protein_search", "url", None, fetch, validated)
    acquire(*args, cache=cache)
    with cache.connection:
        cache.connection.execute("UPDATE entries SET created_at=?", ((datetime.now(timezone.utc) - timedelta(days=8)).isoformat(),))
    if failure == "permanent":
        fetch.return_value = transport_reply(401)
        expected = requests.HTTPError
    elif failure == "invalid":
        fetch.return_value = reply({})
        expected = ValueError
    else:
        fetch.side_effect = KeyboardInterrupt
        expected = KeyboardInterrupt
    with pytest.raises(expected):
        acquire(*args, cache=cache)
    cache.close()


def test_logical_traces_and_cache_descriptors_keep_http_privacy_boundary(tmp_path):
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path), metrics)
    acquire("UniProt", "protein_search", "https://user:password@example.org/search?token=secret", {
        "query": "functional", "api_key": "credential"}, lambda: reply({"results": []}), validated,
        cache=cache, metrics=metrics)
    assert metrics.retrieval_operations[0]["endpoint"] == "https://example.org/search"
    descriptor = cache.connection.execute("SELECT descriptor FROM entries").fetchone()[0]
    for secret in ("password", "secret", "credential"):
        assert secret not in descriptor and secret not in str(metrics.retrieval_operations)
    cache.close()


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
