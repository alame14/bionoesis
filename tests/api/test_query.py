"""End-to-end ASGI queries retain actual retrieval, selection and generation parsing."""

from dataclasses import replace
import json
import logging
import sys
from threading import Event
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest
import requests
from fastapi.testclient import TestClient

from api.app import create_app
from cache import LocalCache
from execution import RunControl
import main
import source_client
from query_options import MODES
from settings import ServerSettings

BODY = {"question": "Role?", "protein": "ANXA2", "abstracts_only": True}


@pytest.mark.parametrize("mode", MODES)
def test_four_modes_with_real_engine(client, pipeline, mode):
    response = client.post("/api/v1/query", json={**BODY, "mode": mode, "language": "en"})
    assert response.status_code == 200, response.text
    envelope = response.json()
    assert envelope["api_version"] == "1" and envelope["delivery"] == {"provider": "live"}
    result = envelope["result"]
    assert result["schema_version"] == "1.0" and result["status"] == "completed"
    assert result["answer"] == pipeline.generation["response"]
    assert result["mode"] == mode and UUID(result["experiment_id"]).version == 4
    assert result["prompt"] == pipeline.post_calls[0][1]["json"]["prompt"]
    assert result["models"]["generation"]["reported"] == pipeline.generation["model"]
    assert result["metrics"]["generation"]["tokens_per_second"] == 8
    assert result["metrics"]["generation"]["time_to_first_token_seconds"] is None
    assert result["metrics"]["time_to_first_response_seconds"] is None
    assert result["metrics"]["stage_durations_seconds"]["generation_call"] is not None
    assert result["metrics"]["prompt_characters"] == len(result["prompt"])
    assert result["metrics"]["memory"] == {
        "scope": "current_python_process_rss_snapshots", "python_rss_max_observed_bytes": 1000}
    refs = {item["id"]: item for item in result["references"]}
    for kind in ("structured", "documentary"):
        for item in result["retrieval"][kind]:
            assert item["reference_id"] in refs
            assert f"[{item['reference_id']}]" in result["context"]
            provenance = refs[item["reference_id"]]["provenance"]
            assert provenance and provenance[0]["data_origin"] == "network"
    assert len(pipeline.post_calls) == 1
    assert pipeline.factory.call_count == int(mode in ("document", "hybrid"))
    if mode == "direct":
        assert result["context"] is None and result["references"] == []
        assert result["models"]["embeddings"] is None
    if mode == "hybrid":
        assert set(refs) == {"D1", "G1"}
    for response in pipeline.responses:
        response.close.assert_called_once_with()


@pytest.mark.parametrize("mode", ["document", "graph", "hybrid"])
def test_no_evidence_is_not_failure(client, pipeline, mode):
    pipeline.entry["comments"] = []
    pipeline.records = []
    response = client.post("/api/v1/query", json={**BODY, "mode": mode})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["status"] == "no_evidence"
    assert result["answer"] is result["context"] is result["prompt"] is None
    assert result["metrics"]["generation"] is None
    assert result["metrics"]["stage_durations_seconds"]["generation_call"] is None
    assert result["retrieval"]["documentary"] == result["retrieval"]["structured"] == []
    assert not pipeline.post_calls and not pipeline.factory.called


@pytest.mark.parametrize("empty_source", ["documents", "annotations"])
def test_hybrid_single_source_is_explicit(client, pipeline, empty_source):
    if empty_source == "documents":
        pipeline.records = []
    else:
        pipeline.entry["comments"] = []
    response = client.post("/api/v1/query", json={**BODY, "mode": "hybrid"})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["status"] == "completed" and result["degradation"]["active"]
    assert {item["code"] for item in result["warnings"]} == {"single_source_evidence"}


def test_cache_failure_is_degraded_not_no_evidence(monkeypatch, client, pipeline):
    monkeypatch.setattr(LocalCache, "open", lambda *a, **k: (_ for _ in ()).throw(PermissionError("secret")))
    response = client.post("/api/v1/query", json={**BODY, "mode": "hybrid"})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["status"] == "completed" and result["degradation"]["active"]
    assert "cache_unavailable" in {item["code"] for item in result["warnings"]}
    assert "secret" not in response.text


def test_full_text_fallback_provenance(client, pipeline):
    pipeline.full_xml = b"<article/>"
    response = client.post("/api/v1/query", json={**BODY, "mode": "document", "abstracts_only": False})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["references"][0]["content_selection"]["reason"] == "no_usable_body"
    assert result["degradation"]["events"][0]["kind"] == "full_text_fallback"
    assert len(result["references"][0]["provenance"]) == 2


@pytest.mark.parametrize("abstract", ["Selected evidence.", ""])
def test_exhausted_full_text_retries_keep_api_and_cli_policy_aligned(monkeypatch, client, pipeline, tmp_path, abstract):
    pipeline.records[0]["abstractText"] = abstract
    upstream = requests.get
    attempts = []
    def get(url, **kwargs):
        if not url.endswith("fullTextXML"):
            return upstream(url, **kwargs)
        attempts.append(url)
        raise requests.ReadTimeout("private upstream detail")
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(RunControl, "wait", lambda control, _: control.checkpoint())
    monkeypatch.setattr(source_client.time, "sleep", lambda _: None)

    response = client.post("/api/v1/query/stream", json={**BODY, "mode": "hybrid", "abstracts_only": False})
    terminal = json.loads(response.text.splitlines()[-1])
    assert response.status_code == 200 and len(attempts) == 3
    assert "private upstream detail" not in response.text

    path = tmp_path / "cli.json"
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "hybrid", "--protein", "ANXA2",
                                     "--question", "Role?", "--no-cache", "--export", str(path)])
    if abstract:
        assert terminal["type"] == "completed"
        result = terminal["data"]["result"]
        assert result["schema_version"] == "1.0"
        assert {"code": "full_text_fallback", "source": "Europe PMC"} in result["warnings"]
        main.main()
        cli = json.loads(path.read_text())
        assert cli["schema_version"] == "1.3"
        assert cli["degradation"] == result["degradation"]
        documents = [item for item in cli["references"] if item["source"] == "Europe PMC"]
        assert documents[0]["content_type"] == "abstract"
        assert [item["retry_decision"] for item in cli["external_requests"] if item["operation"] == "full_text"] == [
            "retry", "retry", "exhausted",
        ]
    else:
        assert terminal["type"] == "error" and terminal["data"]["http_status"] == 504
        assert terminal["data"]["error"]["code"] == "dependency_timeout"
        assert terminal["data"]["error"]["source"] == "Europe PMC"
        with pytest.raises(SystemExit, match="1"):
            main.main()
        assert not path.exists() and not pipeline.post_calls
    assert len(attempts) == 6


def test_empty_answer_and_token_limit_are_warnings(client, pipeline):
    pipeline.generation.update(response="", done_reason="length")
    response = client.post("/api/v1/query", json=BODY)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["status"] == "completed" and result["answer"] == ""
    assert {item["code"] for item in result["warnings"]} == {"empty_answer", "token_limit"}


def test_successive_requests_isolate_metrics_logs_and_reuse_cache(pipeline, tmp_path):
    settings = ServerSettings(log_file=tmp_path / "server.log")
    logger = logging.getLogger("bionoesis")
    before = len(logger.handlers)
    with TestClient(create_app(settings)) as client:
        responses = [client.post("/api/v1/query", json={**BODY, "mode": "hybrid"}).json()["result"]
                     for _ in range(2)]
        assert len(logger.handlers) == before + 2
    assert len(logger.handlers) == before
    first, second = responses
    assert first["experiment_id"] != second["experiment_id"]
    assert first["context"] == second["context"]
    assert first["metrics"]["cache"]["avoided"]["http_requests"] == 0
    assert second["metrics"]["cache"]["avoided"]["http_requests"] == 2
    assert first["models"]["embeddings"]["loaded"] is True
    assert second["models"]["embeddings"]["loaded"] is False
    assert second["metrics"]["stage_durations_seconds"]["embedding_model_loading"] is None
    assert pipeline.factory.call_count == 1
    for operation in second["retrieval"]["operations"]:
        assert operation["data_origin"] == "cache_fresh"
        assert operation["operation_id"].startswith("s")
    first_provenance = first["references"][0]["provenance"][0]
    assert second["references"][0]["provenance"][0]["fetched_at"] == first_provenance["fetched_at"]
    lines = settings.log_file.read_text().splitlines()
    ids = {result["experiment_id"] for result in responses}
    assert all(any(f"experiment_id={identifier} " in line for identifier in ids) for line in lines)
    assert sum("event=run_started" in line for line in lines) == 2
    assert sum("event=run_finished" in line for line in lines) == 2


def test_concurrent_query_is_rejected_without_second_launch(monkeypatch, client, pipeline):
    import application
    original = application.answer_direct
    started, release = Event(), Event()
    def blocked(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return original(*args, **kwargs)
    monkeypatch.setattr(application, "answer_direct", blocked)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.post, "/api/v1/query", json=BODY)
        try:
            assert started.wait(5)
            response = client.post("/api/v1/query", json=BODY)
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "experiment_in_progress"
            assert response.json()["experiment_id"] is None
            assert client.get("/api/v1/health").json()["busy"]
            assert len(pipeline.get_calls) == 1
            assert client.get("/api/v1/capabilities").status_code == 200
        finally:
            release.set()
        assert future.result(timeout=5).status_code == 200
    assert client.post("/api/v1/query", json=BODY).status_code == 200
