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
