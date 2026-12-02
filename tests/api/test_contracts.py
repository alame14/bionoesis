"""Public contracts, validation and recursive projection of private technical fields."""

from copy import deepcopy
import json

import pytest
from pydantic import ValidationError

from api.schemas import QueryRequest, QueryResponse

BODY = {"question": "Role?", "protein": "ANXA2"}


@pytest.mark.parametrize("changes", [
    {"question": ""}, {"question": "   "}, {"question": "x" * 4001}, {"question": 1},
    {"protein": ""}, {"protein": "x" * 129}, {"mode": "rdf"}, {"language": "de"},
    {"max_tokens": 0}, {"max_tokens": 4097}, {"max_tokens": True}, {"max_tokens": 1.5},
    {"max_tokens": "12"}, {"limit": 0}, {"limit": 51}, {"top_k": 0}, {"top_k": 21},
    {"abstracts_only": "false"}, {"abstracts_only": 1}, {"model": " "},
    {"endpoint": "http://secret"}, {"timeout": 1}, {"cache_dir": "secret"},
    {"log_file": "secret"}, {"export": "secret"}, {"stream": True},
])
def test_invalid_parameters_never_start_work(client, pipeline, changes):
    response = client.post("/api/v1/query", json={**BODY, **changes})
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"
    assert response.json()["experiment_id"] is None
    assert "secret" not in response.text
    assert not pipeline.get_calls and not pipeline.post_calls


def test_forbidden_model_is_checked_before_network(client, pipeline):
    response = client.post("/api/v1/query", json={**BODY, "model": "secret-not-installed"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "model_not_allowed"
    assert "secret" not in response.text and not pipeline.get_calls


@pytest.mark.parametrize("body", ['{"question":', 'null', '[]', '{"question":"\\ud800","protein":"A"}'])
def test_invalid_json_and_unicode_are_sanitized(client, pipeline, body):
    response = client.post("/api/v1/query", content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 422, response.text
    assert not pipeline.get_calls
    assert "input" not in response.json()["error"]


def test_nonfinite_input_is_not_coerced(client, pipeline):
    response = client.post("/api/v1/query", content='{"question":"Role?","protein":"A","limit":NaN}',
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 422 and not pipeline.get_calls


def test_text_whitespace_is_preserved(client, pipeline):
    body = {"question": "  rôle é🧬\n ", "protein": "ANXA2"}
    response = client.post("/api/v1/query", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["result"]["question"] == body["question"]
    assert body["question"] in pipeline.post_calls[0][1]["json"]["prompt"]


def test_api_is_not_export_and_does_not_expose_private_nested_fields(client, pipeline, tmp_path):
    response = client.post("/api/v1/query", json={**BODY, "mode": "hybrid", "abstracts_only": True})
    assert response.status_code == 200, response.text
    data = response.json()
    result = data["result"]
    assert "external_requests" not in result and "cache" not in result
    assert "endpoint" not in result["configuration"]["generation"]
    assert "directory" not in result["configuration"]["cache"]
    assert "snapshot_path" not in result["models"]["embeddings"]["provenance"]
    assert "samples" not in result["metrics"]["memory"]
    assert "system_available_min_observed_bytes" not in result["metrics"]["memory"]
    assert "cache_key" not in result["retrieval"]["operations"][0]
    assert "endpoint" not in result["retrieval"]["operations"][0]
    assert str(tmp_path) not in response.text
    injected = deepcopy(data)
    injected["result"]["configuration"]["generation"]["endpoint"] = "secret"
    injected["result"]["models"]["embeddings"]["provenance"]["snapshot_path"] = "secret"
    injected["result"]["references"][0]["provenance"][0]["private"] = "secret"
    assert "secret" not in QueryResponse.model_validate(injected).model_dump_json()


@pytest.mark.parametrize("mutation", ["nan_score", "negative_duration", "boolean_count", "missing_citation",
                                     "no_evidence_with_answer", "missing_answer", "non_utc"])
def test_contract_rejects_incoherent_results(client, mutation):
    data = client.post("/api/v1/query", json={**BODY, "mode": "hybrid", "abstracts_only": True}).json()
    result = data["result"]
    if mutation == "nan_score":
        result["retrieval"]["documentary"][0]["score"] = float("nan")
    elif mutation == "negative_duration":
        result["metrics"]["pipeline_duration_seconds"] = -1
    elif mutation == "boolean_count":
        result["metrics"]["generation"]["eval_count"] = True
    elif mutation == "missing_citation":
        result["references"] = []
    elif mutation == "no_evidence_with_answer":
        result["status"] = "no_evidence"
    elif mutation == "missing_answer":
        result["answer"] = None
    else:
        result["timestamp"] = "2026-01-01T10:00:00"
    with pytest.raises(ValidationError):
        QueryResponse.model_validate(data)


def test_unavailable_generation_metrics_remain_null(client, pipeline):
    pipeline.generation = {"model": "model", "done": True, "response": "Answer"}
    response = client.post("/api/v1/query", json=BODY)
    assert response.status_code == 200, response.text
    assert all(value is None for value in response.json()["result"]["metrics"]["generation"].values())


@pytest.mark.parametrize("mode", ["document", "hybrid"])
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("metadata", ["absent", "empty", "null"])
def test_optional_bibliography_preserves_export_values_on_cold_and_warm_runs(
        monkeypatch, client, pipeline, mode, stream, metadata):
    import api.app

    fields = {"title": "title", "authorString": "authors", "pubYear": "year", "doi": "doi"}
    expected = {}
    for source, public in fields.items():
        if metadata == "absent":
            pipeline.records[0].pop(source, None)
            expected[public] = "Untitled" if source == "title" else ""
        else:
            pipeline.records[0][source] = "" if metadata == "empty" else None
            expected[public] = pipeline.records[0][source]
    exports = []
    original = api.app.present_result

    def present(outcome):
        exports.append(outcome.experiment())
        return original(outcome)

    monkeypatch.setattr(api.app, "present_result", present)
    endpoint = "/api/v1/query/stream" if stream else "/api/v1/query"
    for warm in (False, True):
        response = client.post(endpoint, json={**BODY, "mode": mode, "abstracts_only": True})
        assert response.status_code == 200, response.text
        if stream:
            terminal = json.loads(response.content.splitlines()[-1])
            assert terminal["type"] == "completed"
            result = terminal["data"]["result"]
        else:
            result = response.json()["result"]
        reference = next(item for item in result["references"] if item["source"] == "Europe PMC")
        exported = next(item for item in exports[-1]["references"] if item["source"] == "Europe PMC")
        assert exports[-1]["schema_version"] == "1.3"
        assert {key: reference[key] for key in expected} == expected
        assert {key: exported[key] for key in expected} == expected
        assert result["status"] == "completed"
        assert bool(result["metrics"]["cache"]["avoided"]["http_requests"]) is warm


@pytest.mark.parametrize("field", ["title", "authorString", "pubYear", "doi"])
def test_invalid_bibliography_still_fails_before_generation(client, pipeline, field):
    pipeline.records[0][field] = 123
    response = client.post("/api/v1/query", json={**BODY, "mode": "document", "abstracts_only": True})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "invalid_source_response"
    assert not pipeline.post_calls
