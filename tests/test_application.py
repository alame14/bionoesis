"""Shared service tests: real orchestration, synthetic transports and retained values."""

from dataclasses import replace
from datetime import datetime
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

import application
import direct
import document
import graph
import hybrid
import llm
from cache import CacheConfig, LocalCache
from errors import ModelUnavailable
from instrumentation import RunMetrics
from query_options import LANGUAGES, MODES, QueryOptions
from uniprot import Protein


@pytest.fixture
def tags(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"models": [{"name": llm.DEFAULT_MODEL}]}
    get = Mock(return_value=response)
    monkeypatch.setattr(application.requests, "get", get)
    return get, response


def test_namespace_adapter_drops_terminal_options():
    options = QueryOptions.from_namespace(SimpleNamespace(
        question="Role?", protein="ANXA2", show_context=True, export="private.json",
        stream=True, limit=3))
    assert options == replace(QueryOptions("Role?", "ANXA2"), stream=True, limit=3)
    assert not hasattr(options, "show_context") and not hasattr(options, "export")
    assert options.mode in MODES and options.language in LANGUAGES


@pytest.mark.parametrize("mode", MODES)
def test_service_dispatch_has_no_terminal_output(monkeypatch, capsys, tags, mode):
    answer = llm.GenerationResult("model", "exact\n", None, None, None)
    protein = Protein("P07355", "Annexin A2", "ANXA2", "Homo sapiens", True, [])
    context = hybrid.HybridContext(protein, [])
    calls = {
        "direct": Mock(return_value=answer),
        "document": Mock(return_value=(answer, [])),
        "graph": Mock(return_value=(answer, protein)),
        "hybrid": Mock(return_value=(answer, context)),
    }
    monkeypatch.setattr(application, "answer_direct", calls["direct"])
    for module in (document, graph, hybrid):
        monkeypatch.setattr(module, "answer_" + module.__name__, calls[module.__name__])
    options = QueryOptions("Role?", "ANXA2", mode=mode, cache_config=CacheConfig(enabled=False))
    metrics = RunMetrics()
    outcome = application.run_query(options, metrics, "run-id")
    assert outcome.result is answer and outcome.options is options
    assert outcome.metrics is metrics and outcome.experiment_id == "run-id"
    assert outcome.duration >= 0 and metrics.preflight_duration >= 0
    assert datetime.fromisoformat(outcome.timestamp).utcoffset().total_seconds() == 0
    assert metrics.memory_samples[-1]["point"] == "pipeline_end"
    assert not capsys.readouterr().out
    for name, call in calls.items():
        assert call.call_count == int(name == mode)
    tags[1].close.assert_called_once_with()


@pytest.mark.parametrize("failure", ["http", "json", "shape", "missing_model"])
def test_preflight_closes_responses_and_never_exits(monkeypatch, tags, failure):
    _, response = tags
    if failure == "http":
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        error = requests.HTTPError
    elif failure == "json":
        response.json.side_effect = ValueError("private detail")
        error = ValueError
    elif failure == "shape":
        response.json.return_value = {"models": [None]}
        error = ValueError
    else:
        response.json.return_value = {"models": []}
        error = ModelUnavailable
    answer = Mock()
    monkeypatch.setattr(application, "answer_direct", answer)
    metrics = RunMetrics()
    with pytest.raises(error):
        application.run_query(QueryOptions("Role?", "ANXA2"), metrics, "id")
    response.close.assert_called_once_with()
    answer.assert_not_called()
    assert metrics.preflight_duration is not None and metrics.pipeline_start is None


def test_preflight_cleanup_preserves_original_failure(tags):
    tags[1].json.side_effect = ValueError("original")
    tags[1].close.side_effect = OSError("cleanup")
    with pytest.raises(ValueError, match="original"):
        application.preflight(QueryOptions("Role?", "ANXA2"), RunMetrics())


@pytest.mark.parametrize("mode", MODES)
def test_custom_endpoint_reaches_real_generation(monkeypatch, tags, mode):
    protein = Protein("P07355", "A2", "ANXA2", "Homo sapiens", True, [])
    from uniprot import Knowledge
    protein.knowledge.append(Knowledge("FUNCTION", "Evidence", "comments[0]"))
    from europe_pmc import Document
    from retrieval import Passage
    passages = [Passage("Evidence", Document("MED:1", "Study", "A", "2026", "https://example.org",
                                           "Evidence", "abstract"), 0.9)]
    monkeypatch.setattr(document, "retrieve_passages", Mock(return_value=passages))
    monkeypatch.setattr(graph, "retrieve_protein", Mock(return_value=protein))
    monkeypatch.setattr(hybrid, "retrieve_protein", Mock(return_value=protein))
    monkeypatch.setattr(hybrid, "retrieve_passages", Mock(return_value=passages))
    response = Mock(status_code=200)
    response.json.return_value = {"model": "model", "response": "Answer", "done": True}
    post = Mock(return_value=response)
    monkeypatch.setattr(llm.requests, "post", post)
    options = QueryOptions("Role?", "ANXA2", mode=mode, endpoint="http://ollama:11434/api/generate",
                           cache_config=CacheConfig(enabled=False))
    outcome = application.run_query(options, RunMetrics(), "id")
    assert tags[0].call_args.args == ("http://ollama:11434/api/tags",)
    assert post.call_args.args == (options.endpoint,)
    assert outcome.experiment()["configuration"]["generation"]["endpoint"] == options.endpoint
    response.close.assert_called_once_with()


@pytest.mark.parametrize("failure", [False, True])
def test_cache_connection_created_used_and_closed_in_worker(monkeypatch, tmp_path, tags, failure):
    from concurrent.futures import ThreadPoolExecutor
    threads = []
    original_close = LocalCache.close

    def close(cache):
        threads.append(("close", get_ident()))
        assert cache.connection is not None
        original_close(cache)

    def answer(*args, cache, **kwargs):
        threads.append(("use", get_ident()))
        cache.put("test", {"id": 1}, b"payload")
        assert cache.get("test", {"id": 1})[0].payload == b"payload"
        if failure:
            raise RuntimeError("synthetic")
        return None, []

    monkeypatch.setattr(LocalCache, "close", close)
    monkeypatch.setattr(document, "answer_document", answer)
    options = QueryOptions("q", "p", mode="document", cache_config=CacheConfig(tmp_path / "cache"))
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(application.run_query, options, RunMetrics(), "id")
        if failure:
            with pytest.raises(RuntimeError, match="synthetic"):
                future.result(timeout=5)
        else:
            assert future.result(timeout=5).result is None
    assert [name for name, _ in threads] == ["use", "close"]
    assert threads[0][1] == threads[1][1] != get_ident()


def test_export_13_complete_direct_structure_is_unchanged(tmp_path):
    options = QueryOptions("Role?", "ANXA2", cache_config=CacheConfig(tmp_path, enabled=False))
    result = llm.GenerationResult("reported", " exact\n", None, None, None, prompt="Exact prompt")
    from experiment import build_experiment
    data = build_experiment(options, result, [], None, None, 2.5, "timestamp", experiment_id="id")
    assert data == {
        "schema_version": "1.3", "timestamp": "timestamp", "experiment_id": "id",
        "status": "completed", "question": "Role?", "mode": "direct",
        "protein": {"input": "ANXA2", "resolved": None},
        "configuration": {
            "generation": {"language": "auto", "timeout_seconds": 300, "endpoint": llm.OLLAMA_URL,
                           "stream": False, "think": False, "num_predict": 1024},
            "documentary": None, "structured": None, "cache": options.cache_config.export(),
            "source_requests": None},
        "models": {"generation": {"requested": llm.DEFAULT_MODEL, "reported": "reported"}, "embeddings": None},
        "retrieval": {"structured": [], "documentary": [], "operations": [], "deduplication": None,
                      "statistics": None, "omissions": {"structured": None, "documentary": None}},
        "context": None, "prompt": "Exact prompt", "answer": " exact\n", "references": [],
        "metrics": {
            "pipeline_duration_seconds": 2.5,
            "generation": dict.fromkeys(("total_duration_seconds", "eval_count", "eval_duration_seconds",
                "tokens_per_second", "load_duration_seconds", "prompt_eval_count",
                "prompt_eval_duration_seconds", "done_reason", "time_to_first_token_seconds")),
            "cache": None, "retry_wait_duration_seconds": None, "time_to_first_response_seconds": None,
            "preflight_duration_seconds": None, "stage_durations_seconds": None, "memory": None,
            "context_characters": None, "prompt_characters": 12, "hybrid_prompt_characters": None},
        "external_requests": [], "cache": {"operations": [], "enabled_for_run": None, "storage_failed": False},
        "degradation": {"active": False, "events": []},
    }
