"""Offline tests for scientific retrieval and document mode."""

import sys
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import document
import europe_pmc
import source_client
from retrieval import Passage, chunk_text, semantic_search


def record():
    return {"id": "123", "source": "MED", "title": "ANXA2 study", "pmcid": "PMC123",
            "abstractText": "<p>Annexin A2 evidence.</p>", "pubYear": "2026", "doi": "10/example"}


def test_abstract_only_preserves_reference_and_skips_full_text(monkeypatch):
    response = Mock()
    response.json.return_value = {"resultList": {"result": [record()]}}
    get = Mock(return_value=response)
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    docs = europe_pmc.retrieve_documents("ANXA2", "role", abstracts_only=True)
    assert get.call_count == 1
    assert docs[0].text == "Annexin A2 evidence."
    assert docs[0].identifier == "MED:123"
    assert docs[0].doi == "10/example"


def test_full_text_is_default(monkeypatch):
    search = Mock()
    search.json.return_value = {"resultList": {"result": [record()]}}
    full = Mock(status_code=200, content=b"<article><body><p>Full evidence.</p></body></article>")
    monkeypatch.setattr(europe_pmc.requests, "get", Mock(side_effect=[search, full]))
    docs = europe_pmc.retrieve_documents("ANXA2", "role")
    assert docs[0].content_type == "full text"
    assert docs[0].text == "Full evidence."


def test_unavailable_full_text_falls_back_to_abstract(monkeypatch):
    search = Mock()
    search.json.return_value = {"resultList": {"result": [record()]}}
    monkeypatch.setattr(europe_pmc.requests, "get", Mock(side_effect=[search, Mock(status_code=404)]))
    assert europe_pmc.retrieve_documents("ANXA2", "role")[0].content_type == "abstract"


def test_chunking_ranking_and_prompt_keep_provenance():
    doc = europe_pmc.Document("MED:1", "Study", "Authors", "2026", "url", "text", "abstract")
    chunks = chunk_text("alpha beta gamma delta", 12)
    assert all(len(text) <= 12 for text in chunks)
    passages = [Passage("low", doc), Passage("high", doc)]
    encoder = Mock()
    encoder.encode.side_effect = [np.array([[0., 1.], [1., 0.]]), np.array([1., 0.])]
    selected = semantic_search("ANXA2", passages, encoder, top_k=1)
    assert selected[0].text == "high"
    assert selected[0].document is doc
    assert "[1] Study\nhigh" in document.build_prompt("Role?", "ANXA2", selected)


def test_no_documents_skips_generation(monkeypatch):
    monkeypatch.setattr(document, "retrieve_documents", Mock(return_value=[]))
    generate = Mock()
    monkeypatch.setattr(document, "generate_answer", generate)
    assert document.answer_document("Role?", "ANXA2", abstracts_only=True) == (None, [])
    generate.assert_not_called()


def test_empty_search_retries_protein_only(monkeypatch):
    response = Mock()
    response.json.return_value = {"resultList": {"result": []}}
    get = Mock(return_value=response)
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    assert europe_pmc.retrieve_documents("ANXA2", "Quel rôle ?", abstracts_only=True) == []
    assert get.call_count == 2
    assert get.call_args.kwargs["params"]["query"] == '"ANXA2"'
    assert get.call_args.kwargs["params"] == {
        "query": '"ANXA2"', "format": "json", "resultType": "core", "pageSize": 10,
    }
    assert get.call_args.kwargs["timeout"] == 60


def test_document_timeout_retries_once_then_succeeds(monkeypatch, caplog):
    caplog.set_level("INFO", logger="bionoesis")
    get = Mock(side_effect=[europe_pmc.requests.Timeout(), Mock()])
    sleep = Mock()
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    europe_pmc.request_document("url", timeout=90)
    assert get.call_count == 2
    sleep.assert_called_once_with(1)
    assert get.call_args.kwargs["timeout"] == 90
    logs = caplog.text
    assert "event=source_retry" in logs and "decision=retry" in logs
    assert "event=request_finished" in logs


def test_document_network_failure_is_explicit(monkeypatch):
    get = Mock(side_effect=europe_pmc.requests.ConnectionError("connection lost"))
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", Mock())
    with pytest.raises(europe_pmc.requests.ConnectionError):
        europe_pmc.request_document("url", timeout=60)
    assert get.call_count == 3
