"""Real documentary preparation with simulated HTTP and no generation/encoder."""

from unittest.mock import Mock
import pytest
import requests

import europe_pmc
import source_client
from cache import LocalCache, CacheConfig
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


def test_technical_full_text_error_does_not_fall_back(monkeypatch):
    reply = Mock(status_code=503, headers={})
    get, sleep = Mock(side_effect=[search([record()]), reply, reply, reply]), Mock()
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    with pytest.raises(requests.HTTPError):
        europe_pmc.retrieve_documents("ANXA2", "role")
    assert get.call_count == 4 and sleep.call_count == 2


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
