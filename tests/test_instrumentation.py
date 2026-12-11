"""Deterministic metrics and source instrumentation, without real HTTP or models."""

import logging
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
import requests

import document
import europe_pmc
import instrumentation
import llm
import retrieval
import source_client
import uniprot
from instrumentation import RunMetrics, STAGES
from logging_config import LoggingFailure


def response(data=None, status=200, content=b""):
    reply = Mock(status_code=status, content=content)
    reply.json.return_value = data
    return reply


def test_stage_accumulation_failure_and_unexecuted_values(monkeypatch):
    ticks = iter([1.0, 3.0, 4.0, 7.0])
    monkeypatch.setattr(instrumentation.time, "perf_counter", lambda: next(ticks))
    metrics = RunMetrics()
    with metrics.stage("chunking"):
        pass
    with pytest.raises(ValueError):
        with metrics.stage("chunking"):
            raise ValueError("not logged")
    assert metrics.stage_durations["chunking"] == 5.0
    assert set(metrics.stage_durations) == set(STAGES)
    assert all(value is None for name, value in metrics.stage_durations.items() if name != "chunking")


def test_nested_durations_are_inclusive(monkeypatch):
    ticks = iter([0.0, 1.0, 3.0, 5.0])
    monkeypatch.setattr(instrumentation.time, "perf_counter", lambda: next(ticks))
    metrics = RunMetrics()
    with metrics.stage("protein_resolution"):
        with metrics.stage("structured_requests"):
            pass
    assert metrics.stage_durations["protein_resolution"] == 5.0
    assert metrics.stage_durations["structured_requests"] == 2.0


def test_memory_extrema_and_current_process_only(monkeypatch):
    metrics = RunMetrics()
    metrics.pipeline_start = 1.0
    monkeypatch.setattr(instrumentation.time, "perf_counter", lambda: 2.0)
    process = Mock(return_value=SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=123)))
    monkeypatch.setattr(instrumentation.psutil, "Process", process)
    metrics.sample_memory("first")
    monkeypatch.setattr(instrumentation.psutil, "Process",
                        lambda: SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=456)))
    monkeypatch.setattr(instrumentation.psutil, "virtual_memory",
                        lambda: SimpleNamespace(total=12000, available=2000))
    metrics.sample_memory("second")
    process.assert_called_once_with()
    summary = metrics.memory_summary()
    assert summary["python_rss_max_observed_bytes"] == 456
    assert summary["system_available_min_observed_bytes"] == 2000
    assert summary["swap_used_max_observed_bytes"] == 0
    assert summary["samples"][0]["elapsed_seconds"] == 1.0
    assert summary["samples"][0]["swap_total_bytes"] == 0


def test_memory_probe_failure_preserves_other_values(monkeypatch, caplog):
    monkeypatch.setattr(instrumentation.psutil, "Process", Mock(side_effect=instrumentation.psutil.AccessDenied()))
    metrics = RunMetrics()
    metrics.sample_memory("restricted")
    summary = metrics.memory_summary()
    assert summary["python_rss_max_observed_bytes"] is None
    assert summary["samples"][0]["system_available_bytes"] == 6000
    assert "memory_measurement_unavailable" in caplog.text
    assert RunMetrics().memory_summary()["samples"] == []


@pytest.mark.parametrize("error", [requests.Timeout, requests.ConnectionError, KeyboardInterrupt])
def test_request_failure_retains_safe_trace(monkeypatch, caplog, error):
    caplog.set_level(logging.DEBUG, logger="bionoesis")
    ticks = iter([2.0, 5.0])
    monkeypatch.setattr(instrumentation.time, "perf_counter", lambda: next(ticks))
    metrics = RunMetrics()
    with pytest.raises(error):
        metrics.request("Europe PMC", "document_search", "GET",
                        "https://user:password@example.org/search?token=secret",
                        Mock(side_effect=error("Bearer credential must not leak")),
                        parameters={"query": "functional query", "api_key": "secret"})
    trace = metrics.external_requests[0]
    assert trace["endpoint"] == "https://example.org/search"
    assert trace["parameters"] == {"query": "functional query"}
    assert trace["error_type"] == error.__name__
    assert trace["status_code"] is None and trace["duration_seconds"] == 3.0
    assert "request_started" in caplog.text and "request_finished" in caplog.text
    assert "functional query" in caplog.text
    for secret in ("password", "secret", "Bearer credential"):
        assert secret not in caplog.text and secret not in str(trace)


def test_info_logs_hide_functional_queries(caplog):
    caplog.set_level(logging.INFO, logger="bionoesis")
    metrics = RunMetrics()
    metrics.request("UniProt", "protein_search", "GET", uniprot.BASE_URL + "/search",
                    lambda: response(), parameters={"query": "a private biological question"})
    assert "private biological question" not in caplog.text
    assert metrics.external_requests[0]["parameters"]["query"] == "a private biological question"


def test_logging_failure_does_not_replace_stage_error(monkeypatch):
    original = instrumentation.logger.info
    def fail_at_finish(message, *args):
        if "stage_finished" in message:
            raise LoggingFailure("disk full")
        original(message, *args)
    monkeypatch.setattr(instrumentation.logger, "info", fail_at_finish)
    metrics = RunMetrics()
    with pytest.raises(ValueError, match="original"):
        with metrics.stage("chunking"):
            raise ValueError("original")
    assert metrics.stage_durations["chunking"] is not None


def test_logging_failure_does_not_replace_request_error(monkeypatch):
    logger = logging.getLogger("bionoesis.llm")
    original = logger.info
    def fail_at_finish(message, *args):
        if "request_finished" in message:
            raise LoggingFailure("disk full")
        original(message, *args)
    monkeypatch.setattr(logger, "info", fail_at_finish)
    metrics = RunMetrics()
    with pytest.raises(requests.Timeout, match="original"):
        metrics.request("Ollama", "model_check", "GET", "http://localhost/tags",
                        Mock(side_effect=requests.Timeout("original")))
    assert metrics.external_requests[0]["error_type"] == "Timeout"


def test_europe_search_fallback_and_transport_attempts(monkeypatch):
    metrics = RunMetrics()
    records = [{"id": "1", "abstractText": "Evidence"}]
    get = Mock(side_effect=[requests.Timeout("credential"), response({"resultList": {"result": []}}),
                            response({"resultList": {"result": records}})])
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    sleep = Mock()
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    docs = europe_pmc.retrieve_documents("ANXA2", 'Role "quoted"?', abstracts_only=True, metrics=metrics)
    assert len(docs) == 1
    sleep.assert_called_once_with(1)
    traces = metrics.external_requests
    assert [trace["attempt"] for trace in traces] == [1, 2, 1]
    assert [trace["result_count"] for trace in traces] == [None, 0, 1]
    assert traces[0]["parameters"] == get.call_args_list[0].kwargs["params"]
    assert traces[-1]["parameters"]["query"] == '"ANXA2"'
    assert metrics.statistics["documentary"]["documents_retrieved"] == 1
    assert metrics.stage_durations["document_search_requests"] is not None


@pytest.mark.parametrize("status", [403, 404, 200])
def test_full_text_statistics_and_skipped_records(monkeypatch, status):
    records = [{"id": "1", "pmcid": "PMC1", "abstractText": "Abstract"},
               {"id": "2", "abstractText": "   "}]
    monkeypatch.setattr(europe_pmc.requests, "get", Mock(side_effect=[
        response({"resultList": {"result": records}}),
        response(status=status, content=b"<article><body><p>Full text.</p></body></article>"),
    ]))
    metrics = RunMetrics()
    docs = europe_pmc.retrieve_documents("ANXA2", "Role?", metrics=metrics)
    stats = metrics.statistics["documentary"]
    assert stats["documents_retrieved"] == 1 and stats["documents_skipped_no_text"] == 1
    assert stats["full_text_documents"] == int(status == 200)
    assert stats["abstract_documents"] == int(status != 200)
    assert stats["document_characters"] == len(docs[0].text)
    assert metrics.external_requests[-1]["status_code"] == status
    assert metrics.stage_durations["document_full_text_requests"] is not None


@pytest.mark.parametrize("accession", [False, True])
def test_uniprot_requests_and_initial_annotation_counts(monkeypatch, accession):
    entry = {"primaryAccession": "P07355", "organism": {"taxonId": 9606, "scientificName": "Homo sapiens"},
             "comments": [{"commentType": "FUNCTION", "texts": [{"value": "Evidence"}]}]}
    replies = ([response(entry)] if accession else
               [response({"results": []}), response({"results": [entry]})])
    get = Mock(side_effect=replies)
    monkeypatch.setattr(uniprot.requests, "get", get)
    metrics = RunMetrics()
    protein = uniprot.retrieve_protein("P07355" if accession else "ANXA2", metrics=metrics)
    assert len(protein.knowledge) == 1
    assert metrics.statistics["structured"]["annotations_retrieved"] == 1
    assert metrics.statistics["structured"]["annotations_by_category"]["FUNCTION"] == 1
    assert metrics.statistics["structured"]["annotations_by_category"]["GO"] == 0
    assert len(metrics.external_requests) == (1 if accession else 2)
    if not accession:
        assert [trace["result_count"] for trace in metrics.external_requests] == [0, 1]
        assert "reviewed:true" in metrics.external_requests[0]["parameters"]["query"]
        assert "reviewed:true" not in metrics.external_requests[1]["parameters"]["query"]


def test_real_document_orchestration_with_fake_encoder(monkeypatch):
    monkeypatch.setattr(europe_pmc.requests, "get", Mock(return_value=response({
        "resultList": {"result": [{"id": "1", "abstractText": "alpha beta gamma delta"}]}})))
    encoder = Mock()
    from embedding_helpers import configure_encoder
    import retrieval
    configure_encoder(encoder, retrieval.embedding_identity())
    encoder.encode.side_effect = [np.array([[1.0, 0.0]]), np.array([1.0, 0.0])]
    factory = Mock(return_value=encoder)
    monkeypatch.setitem(__import__("sys").modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=factory))
    metrics = RunMetrics()
    selected = document.retrieve_passages("Role?", "ANXA2", abstracts_only=True, metrics=metrics)
    assert len(selected) == 1 and selected[0].score == 1.0
    stats = metrics.statistics["documentary"]
    assert stats["passages_created"] == stats["passages_vectorized"] == stats["passages_semantically_selected"] == 1
    assert encoder.encode.call_args_list[0].args[0] == ["passage: alpha beta gamma delta"]
    for stage in ("document_retrieval", "document_preparation", "chunking", "embedding_model_loading",
                  "passage_embeddings", "query_embedding", "semantic_selection"):
        assert metrics.stage_durations[stage] is not None
    assert any(sample["point"] == "embedding_model_loading_end" for sample in metrics.memory_samples)


def test_empty_documents_do_not_claim_embeddings(monkeypatch):
    monkeypatch.setattr(europe_pmc.requests, "get", Mock(return_value=response({"resultList": {"result": []}})))
    metrics = RunMetrics()
    assert document.retrieve_passages("Role?", "ANXA2", metrics=metrics) == []
    assert metrics.statistics["documentary"]["passages_vectorized"] == 0
    assert metrics.stage_durations["passage_embeddings"] is None
    assert metrics.stage_durations["embedding_model_loading"] is None


@pytest.mark.parametrize("data,expected_speed", [
    ({"total_duration": 4_000_000_000, "load_duration": 1_000_000_000,
      "prompt_eval_duration": 500_000_000, "prompt_eval_count": 10,
      "eval_duration": 2_000_000_000, "eval_count": 6}, 3.0),
    ({}, None),
    ({"eval_count": 0, "eval_duration": 0}, None),
    ({"eval_count": 0, "eval_duration": 1_000_000_000}, 0.0),
    ({"eval_duration": 1_000_000_000}, None),
])
def test_optional_ollama_metrics(monkeypatch, data, expected_speed):
    monkeypatch.setattr(llm.requests, "post", Mock(return_value=response({"model": "model", "response": "Answer", "done": True, **data})))
    metrics = RunMetrics()
    result = llm.generate_answer("Prompt", metrics=metrics)
    assert result.tokens_per_second == expected_speed
    for key in ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration"):
        assert getattr(result, key) == (data[key] / 1e9 if key in data else None)
    assert result.prompt_eval_count == data.get("prompt_eval_count")
    assert metrics.stage_durations["generation_call"] is not None
    assert metrics.external_requests[0]["parameters"] == {
        "model": llm.DEFAULT_MODEL, "stream": False, "think": False, "num_predict": 1024}
    assert "Prompt" not in str(metrics.external_requests)


def test_embedding_empty_input_does_not_run_encoder():
    encoder = Mock()
    metrics = RunMetrics()
    assert retrieval.semantic_search("query", [], encoder, metrics=metrics) == []
    encoder.encode.assert_not_called()
    assert metrics.stage_durations["passage_embeddings"] is None
