"""Safe status mapping, degraded recovery and continued operation after failures."""

from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import pytest
import requests
from fastapi.testclient import TestClient

from api.app import create_app
from cache import CacheConfig, LocalCache
from errors import ProteinResolutionError
from settings import ServerSettings

BODY = {"question": "Role?", "protein": "ANXA2", "abstracts_only": True}


@pytest.mark.parametrize("endpoint", ["/api/v1/query", "/api/v1/query/stream"])
def test_method_not_allowed_keeps_protocol_headers_and_safe_body(client, pipeline, endpoint):
    response = client.get(endpoint)
    assert response.status_code == 405
    assert response.headers["allow"] == "POST"
    assert response.json()["error"]["code"] == "http_error"
    assert not pipeline.get_calls and not pipeline.post_calls


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("error,status,code,source,retryable", [
    (requests.Timeout("secret"), 504, "dependency_timeout", "Ollama", True),
    (requests.ConnectionError("secret"), 503, "dependency_unavailable", "Ollama", True),
    (ProteinResolutionError("secret"), 422, "invalid_protein", "UniProt", False),
    (RuntimeError("secret"), 500, "internal_error", None, False),
])
def test_final_log_failure_preserves_classified_pipeline_error(
        monkeypatch, client, pipeline, stream, error, status, code, source, retryable):
    import application
    import api.runner
    from logging_config import LoggingFailure

    original_work = application.answer_direct
    monkeypatch.setattr(application, "answer_direct", Mock(side_effect=error))
    original = api.runner.logger.info

    def fail(message, *args):
        if "run_finished" in message:
            raise LoggingFailure("secret log failure")
        return original(message, *args)

    monkeypatch.setattr(api.runner.logger, "info", fail)
    endpoint = "/api/v1/query/stream" if stream else "/api/v1/query"
    response = client.post(endpoint, json=BODY)
    if stream:
        events = [json.loads(line) for line in response.content.splitlines()]
        assert response.status_code == 200
        assert events[-1]["type"] == "error"
        assert not any(event["type"] == "completed" for event in events)
        data = events[-1]["data"]
        assert data["http_status"] == status
    else:
        assert response.status_code == status
        data = response.json()
    assert data["experiment_id"]
    assert data["error"]["code"] == code
    assert data["error"]["source"] == source
    assert data["error"]["retryable"] is retryable
    assert "secret" not in response.text
    assert client.get("/api/v1/health").json()["busy"] is False
    monkeypatch.setattr(api.runner.logger, "info", original)
    monkeypatch.setattr(application, "answer_direct", original_work)
    assert client.post("/api/v1/query", json=BODY).status_code == 200


def test_final_log_failure_still_rejects_successful_rest_result(monkeypatch, client, pipeline):
    import api.runner
    from logging_config import LoggingFailure

    original = api.runner.logger.info

    def fail(message, *args):
        if "run_finished" in message:
            raise LoggingFailure("secret")
        return original(message, *args)

    monkeypatch.setattr(api.runner.logger, "info", fail)
    response = client.post("/api/v1/query", json=BODY)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "logging_failure"
    assert "result" not in response.json() and "secret" not in response.text


@pytest.mark.parametrize("source,mode,error,status", [
    ("Ollama", "direct", requests.ConnectionError("password=secret"), 503),
    ("Ollama", "direct", requests.Timeout("password=secret"), 504),
    ("Europe PMC", "document", requests.Timeout("password=secret"), 504),
    ("UniProt", "graph", requests.ConnectionError("password=secret"), 503),
    ("Europe PMC", "hybrid", requests.ConnectionError("password=secret"), 503),
    ("generation", "direct", requests.Timeout("password=secret"), 504),
    ("Ollama", "direct", requests.exceptions.SSLError("password=secret"), 502),
])
def test_dependency_failures_are_safe_and_preserve_mode(client, pipeline, caplog, source, mode, error, status):
    pipeline.failures[source] = error
    response = client.post("/api/v1/query", json={**BODY, "mode": mode})
    assert response.status_code == status, response.text
    data = response.json()
    assert data["experiment_id"]
    assert data["error"]["source"] == ("Ollama" if source == "generation" else source)
    assert "secret" not in response.text and "secret" not in caplog.text
    assert "result" not in data
    assert len(pipeline.post_calls) == int(source == "generation")
    if source in ("UniProt", "Europe PMC"):
        assert sum(item[0] == source for item in pipeline.get_calls) == 3


@pytest.mark.parametrize("status,expected", [(429, 503), (503, 503), (403, 502)])
def test_source_http_errors_are_not_copied_as_own_status(client, pipeline, status, expected):
    pipeline.statuses["Europe PMC"] = status
    response = client.post("/api/v1/query", json={**BODY, "mode": "document"})
    assert response.status_code == expected
    assert response.json()["error"]["source"] == "Europe PMC"
    assert not pipeline.post_calls


@pytest.mark.parametrize("case", ["invalid", "missing", "nonhuman", "ambiguous", "accession_404"])
def test_protein_resolution_errors_are_422(client, pipeline, case):
    protein = "ANXA2"
    if case == "invalid":
        protein = "invalid spaces"
    elif case == "missing":
        pipeline.entries = []
    elif case == "nonhuman":
        pipeline.entry["organism"]["taxonId"] = 10090
    elif case == "ambiguous":
        pipeline.entries = [pipeline.entry, {**pipeline.entry, "primaryAccession": "Q00001"}]
    else:
        protein = "P07355"
        pipeline.statuses["UniProt"] = 404
    response = client.post("/api/v1/query", json={**BODY, "protein": protein, "mode": "hybrid"})
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_protein"
    assert not pipeline.post_calls and not any(item[0] == "Europe PMC" for item in pipeline.get_calls)


@pytest.mark.parametrize("case", ["source_json", "uniprot_metadata", "xml", "tags", "generation", "generation_error"])
def test_invalid_external_data_is_502(client, pipeline, case):
    mode, abstracts_only = "direct", True
    if case == "source_json":
        pipeline.records = [{"abstractText": 123}]
        mode = "document"
    elif case == "uniprot_metadata":
        pipeline.entry.pop("organism")
        mode = "graph"
    elif case == "xml":
        pipeline.full_xml = b"<broken"
        mode, abstracts_only = "document", False
    elif case == "tags":
        pipeline.models = None
    elif case == "generation":
        pipeline.generation["response"] = 123
    else:
        pipeline.generation["error"] = "password=secret"
    response = client.post("/api/v1/query", json={**BODY, "mode": mode, "abstracts_only": abstracts_only})
    assert response.status_code == 502, response.text
    assert "secret" not in response.text


def test_missing_generation_model_is_503(client, pipeline):
    pipeline.models = []
    response = client.post("/api/v1/query", json=BODY)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_unavailable"
    assert not pipeline.post_calls


def test_missing_e5_is_not_no_evidence(monkeypatch, client, pipeline):
    import retrieval
    identity = retrieval.embedding_identity()
    monkeypatch.setattr(retrieval, "embedding_identity", lambda: {key: identity[key] for key in ("name", "revision", "encoding")})
    response = client.post("/api/v1/query", json={**BODY, "mode": "document"})
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "embedding_unavailable"
    assert not pipeline.post_calls


def test_hybrid_budget_failure_is_422(monkeypatch, client, pipeline):
    import hybrid
    monkeypatch.setattr(hybrid, "MAX_CONTEXT_CHARACTERS", 10)
    response = client.post("/api/v1/query", json={**BODY, "mode": "hybrid"})
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "context_budget_exceeded"
    assert not pipeline.post_calls


@pytest.mark.parametrize("error", [ValueError("password=secret"), RuntimeError("password=secret"), SystemExit(1)])
def test_unexpected_error_is_500_not_parameter_error_and_server_recovers(monkeypatch, client, pipeline, error):
    import application
    original = application.answer_direct
    assert client.post("/api/v1/query", json=BODY).status_code == 200
    monkeypatch.setattr(application, "answer_direct", Mock(side_effect=error))
    response = client.post("/api/v1/query", json=BODY)
    assert response.status_code == 500, response.text
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret" not in response.text
    monkeypatch.setattr(application, "answer_direct", original)
    assert client.post("/api/v1/query", json=BODY).status_code == 200
    assert client.get("/api/v1/health").json()["busy"] is False


def test_stale_recovery_requires_administrative_permission(pipeline, tmp_path):
    config = CacheConfig(tmp_path / "cache", allow_stale=True)
    with TestClient(create_app(ServerSettings(cache=config))) as client:
        first = client.post("/api/v1/query", json={**BODY, "mode": "hybrid"})
        assert first.status_code == 200, first.text
        cache = LocalCache(config)
        old_date = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        try:
            with cache.open() as connection:
                connection.execute("UPDATE entries SET created_at=? WHERE namespace='europe_pmc_search'", (old_date,))
        finally:
            cache.close()
        pipeline.failures["Europe PMC"] = requests.ConnectionError("password=secret")
        recovered = client.post("/api/v1/query", json={**BODY, "mode": "hybrid"})
        assert recovered.status_code == 200, recovered.text
        result = recovered.json()["result"]
        assert result["status"] == "completed" and result["degradation"]["active"]
        event = next(item for item in result["degradation"]["events"] if item["kind"] == "stale_cache")
        assert event["fetched_at"] == old_date and event["age_seconds"] >= 8 * 86400
        reference = next(item for item in result["references"] if item["source"] == "Europe PMC")
        assert reference["provenance"][0]["data_origin"] == "cache_stale"
        assert "secret" not in recovered.text
