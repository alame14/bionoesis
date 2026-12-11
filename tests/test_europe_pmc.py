"""Real documentary preparation with simulated HTTP and no generation/encoder."""

from unittest.mock import Mock
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import pytest
import requests

import europe_pmc
import source_client
from cache import LocalCache, CacheConfig
from execution import ExecutionCancelled, RunControl
from instrumentation import RunMetrics
from retrieval import chunk_text


def search(records):
    return Mock(status_code=200, json=Mock(return_value={"resultList": {"result": records}}))


def record(**updates):
    return {"source": "MED", "id": "1", "pmcid": "PMC1", "doi": "10.1/example",
            "abstractText": "<p>Abstract evidence.</p>", **updates}


@pytest.mark.parametrize("xml", [b"<article><body><p>Full evidence.</p></body></article>",
    b'<article xmlns="urn:jats"><body><p>Full evidence.</p></body></article>'])
def test_full_text_body_namespaces_and_provenance(monkeypatch, xml):
    get = Mock(side_effect=[search([record()]), Mock(status_code=200, content=xml)])
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    metrics = RunMetrics()
    docs = europe_pmc.retrieve_documents("ANXA2", "role", metrics=metrics)
    assert docs[0].text == "Full evidence." and docs[0].content_type == "full text"
    assert docs[0].identifiers == {"doi": "10.1/example", "pmid": "1", "pmcid": "PMC1"}
    assert len(docs[0].provenance) == 2
    assert chunk_text(docs[0].text) == ["Full evidence."]
    assert not metrics.degradations


@pytest.mark.parametrize("status,xml,reason", [(403, b"", "http_403"), (404, b"", "http_404"),
    (200, b"<article><front/></article>", "no_usable_body"),
    (200, b"<article><body>  </body></article>", "no_usable_body")])
def test_unavailability_is_explicit_abstract_fallback(monkeypatch, status, xml, reason):
    monkeypatch.setattr(europe_pmc.requests, "get", Mock(side_effect=[search([record()]), Mock(status_code=status, content=xml)]))
    metrics = RunMetrics()
    docs = europe_pmc.retrieve_documents("ANXA2", "role", metrics=metrics)
    assert docs[0].content_type == "abstract"
    assert docs[0].content_selection["reason"] == reason
    assert metrics.degradations[-1]["kind"] == "full_text_fallback"


@pytest.mark.parametrize("xml", [b"<broken", b"<html><body>Not an article</body></html>"])
def test_invalid_xml_is_not_hidden_by_available_abstract(monkeypatch, xml):
    get = Mock(side_effect=[search([record()]), Mock(status_code=200, content=xml)])
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    with pytest.raises((ValueError, europe_pmc.ElementTree.ParseError)):
        europe_pmc.retrieve_documents("ANXA2", "role")
    assert get.call_count == 2


@pytest.mark.parametrize("abstract,other_document", [("Abstract evidence.", False), ("", True), ("", False)])
def test_exhausted_transient_full_text_retries(tmp_path, monkeypatch, abstract, other_document):
    prior = [record(id=str(i), pmcid=f"PMC{i}", doi="") for i in range(1, 10)] if other_document else []
    records = [*prior, record(id="10", pmcid="PMC10", doi="", abstractText=abstract)]
    xml = [Mock(status_code=200, content=b"<article><body>Prior evidence.</body></article>") for _ in prior]
    reply = Mock(status_code=500, headers={})
    timeout = requests.ReadTimeout("private timeout detail")
    get = Mock(side_effect=[search(records), *xml, reply, timeout, timeout])
    sleep = Mock()
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path), metrics)
    try:
        if not (abstract or other_document):
            with pytest.raises(requests.ReadTimeout) as raised:
                europe_pmc.retrieve_documents("ANXA2", "role", metrics=metrics, cache=cache)
            assert raised.value is timeout
        else:
            docs = europe_pmc.retrieve_documents("ANXA2", "role", metrics=metrics, cache=cache)
            assert len(docs) == (len(prior) or 1)
            doc = docs[0]
            assert doc.text == ("Prior evidence." if other_document else abstract)
            if abstract:
                assert doc.content_type == "abstract"
                assert doc.content_selection["reason"] == "transient_retries_exhausted"
                assert [item["data_origin"] for item in doc.provenance] == ["network", None]
        operation = metrics.retrieval_operations[-1]
        assert operation["outcome"] == "unavailable" and operation["data_origin"] is None
        assert [x["status_code"] for x in metrics.external_requests[-3:]] == [500, None, None]
        assert [x["retry_decision"] for x in metrics.external_requests[-3:]] == ["retry", "retry", "exhausted"]
        assert operation["request_ids"] == [x["request_id"] for x in metrics.external_requests[-3:]]
        assert metrics.degradations[-1]["operation_id"] == operation["operation_id"]
        assert metrics.degradations[-1]["kind"] == ("full_text_fallback" if abstract else "full_text_excluded")
        assert metrics.statistics["documentary"]["documents_skipped_no_text"] == (not abstract)
        assert sleep.call_args_list == [((1.0,), {}), ((2.0,), {})]
        assert cache.connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 1 + len(prior)
    finally:
        cache.close()


@pytest.mark.parametrize("status,headers", [(429, {"Retry-After": "31"}), (401, {})])
def test_full_text_early_stop_remains_fatal(monkeypatch, status, headers):
    reply = Mock(status_code=status, headers=headers)
    reply.raise_for_status.side_effect = requests.HTTPError(response=reply)
    get = Mock(side_effect=[search([record()]), reply])
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    metrics = RunMetrics()
    with pytest.raises(requests.HTTPError):
        europe_pmc.retrieve_documents("ANXA2", "role", metrics=metrics)
    assert get.call_count == 2 and not metrics.degradations


@pytest.mark.parametrize("cancel_on_last_attempt", [False, True])
def test_full_text_cancellation_never_falls_back(monkeypatch, cancel_on_last_attempt):
    control = RunControl()
    metrics = RunMetrics(control=control)
    get = Mock(side_effect=[search([record()]), requests.ReadTimeout(), requests.ReadTimeout(), requests.ReadTimeout()])
    def fetch(*args, **kwargs):
        if cancel_on_last_attempt and get.call_count == 3:
            control.cancel()
        return get(*args, **kwargs)
    def wait(_delay):
        if not cancel_on_last_attempt:
            control.cancel()
        control.checkpoint()
    monkeypatch.setattr(control, "wait", wait)
    monkeypatch.setattr(europe_pmc.requests, "get", fetch)
    with pytest.raises(ExecutionCancelled):
        europe_pmc.retrieve_documents("ANXA2", "role", metrics=metrics)
    assert not metrics.degradations


@pytest.mark.parametrize("refresh", [False, True])
def test_cached_full_text_precedes_abstract_only_when_stale_permitted(tmp_path, monkeypatch, refresh):
    xml = Mock(status_code=200, content=b"<article><body>Cached full evidence.</body></article>")
    monkeypatch.setattr(europe_pmc.requests, "get", Mock(side_effect=[search([record()]), xml]))
    monkeypatch.setattr(source_client.time, "sleep", Mock())
    cache = LocalCache(CacheConfig(tmp_path, allow_stale=not refresh))
    try:
        europe_pmc.retrieve_documents("ANXA2", "role", cache=cache)
        old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        with cache.connection:
            cache.connection.execute("UPDATE entries SET created_at=? WHERE namespace=?", (old, "europe_pmc_full_text"))
        cache.config = replace(cache.config, refresh=refresh)
        replies = [search([record()])] if refresh else []
        replies.extend(requests.ReadTimeout() for _ in range(3))
        monkeypatch.setattr(europe_pmc.requests, "get", Mock(side_effect=replies))
        metrics = RunMetrics()
        docs = europe_pmc.retrieve_documents("ANXA2", "role", cache=cache, metrics=metrics)
        assert docs[0].content_type == ("abstract" if refresh else "full text")
        assert metrics.degradations[-1]["kind"] == ("full_text_fallback" if refresh else "stale_cache")
        assert cache.connection.execute("SELECT created_at FROM entries WHERE namespace=?",
                                        ("europe_pmc_full_text",)).fetchone() == (old,)
    finally:
        cache.close()


def test_unusable_stale_full_text_preserves_exhausted_retry_fallback(tmp_path, monkeypatch):
    xml = Mock(status_code=200, content=b"<article><body>Cached full evidence.</body></article>")
    monkeypatch.setattr(europe_pmc.requests, "get", Mock(side_effect=[search([record()]), xml]))
    monkeypatch.setattr(source_client.time, "sleep", Mock())
    cache = LocalCache(CacheConfig(tmp_path, allow_stale=True))
    try:
        europe_pmc.retrieve_documents("ANXA2", "role", cache=cache)
        payload = b"<article><front/></article>"
        old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        stored = (payload, sha256(payload).hexdigest(), old)
        with cache.connection:
            cache.connection.execute("UPDATE entries SET payload=?, digest=?, created_at=? WHERE namespace=?",
                                     (*stored, "europe_pmc_full_text"))
        get = Mock(side_effect=[requests.ReadTimeout() for _ in range(3)])
        monkeypatch.setattr(europe_pmc.requests, "get", get)
        metrics = RunMetrics()
        cache.metrics = metrics
        docs = europe_pmc.retrieve_documents("ANXA2", "role", cache=cache, metrics=metrics)
        assert get.call_count == 3
        assert docs[0].text == "Abstract evidence."
        assert docs[0].content_selection["reason"] == "transient_retries_exhausted"
        assert [item["data_origin"] for item in docs[0].provenance] == ["cache_fresh", None]
        assert metrics.retrieval_operations[-1]["cache_lookup"] == "invalid"
        assert metrics.cache_operations[-1]["outcome"] == "invalid"
        assert [item["kind"] for item in metrics.degradations] == ["full_text_fallback"]
        assert cache.connection.execute("SELECT payload,digest,created_at FROM entries WHERE namespace=?",
                                        ("europe_pmc_full_text",)).fetchone() == stored
    finally:
        cache.close()


def test_deduplication_precedes_full_text_and_preserves_notices(monkeypatch):
    duplicate = record(source="PMC", id="PMC1", abstractText="Longer abstract evidence.")
    get = Mock(side_effect=[search([record(), duplicate]),
                           Mock(status_code=200, content=b"<article><body>Full text</body></article>")])
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    metrics = RunMetrics()
    docs = europe_pmc.retrieve_documents("ANXA2", "role", metrics=metrics)
    assert len(docs) == 1 and get.call_count == 2
    assert metrics.deduplication["duplicates_removed"] == 1
    assert len(docs[0].source_records) == 2


def test_abstracts_only_never_even_reads_full_text_cache(tmp_path, monkeypatch):
    cache = LocalCache(CacheConfig(tmp_path))
    get = Mock(side_effect=[search([record()]), Mock(status_code=200, content=b"<article><body>Full</body></article>")])
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    europe_pmc.retrieve_documents("ANXA2", "role", cache=cache)
    metrics = RunMetrics()
    cache.metrics = metrics
    get.reset_mock()
    docs = europe_pmc.retrieve_documents("ANXA2", "role", abstracts_only=True, cache=cache, metrics=metrics)
    get.assert_not_called()
    assert docs[0].content_type == "abstract"
    assert all(event["namespace"] != "europe_pmc_full_text" for event in metrics.cache_operations)
    cache.close()


@pytest.mark.parametrize("data", [{}, {"resultList": {}}, {"resultList": {"result": None}},
    {"resultList": {"result": ["invalid"]}}, {"resultList": {"result": [{"abstractText": 123}]}}])
def test_invalid_search_is_not_successful_empty_result(tmp_path, monkeypatch, data):
    get = Mock(return_value=Mock(status_code=200, json=Mock(return_value=data)))
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    cache = LocalCache(CacheConfig(tmp_path))
    metrics = RunMetrics()
    with pytest.raises(ValueError):
        europe_pmc.retrieve_documents("ANXA2", "role", cache=cache, metrics=metrics)
    assert get.call_count == 1
    assert cache.connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
    assert metrics.external_requests[0]["validation_error_type"] == "ValueError"
    cache.close()
