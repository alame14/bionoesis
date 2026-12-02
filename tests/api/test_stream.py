"""NDJSON protocol and real incremental ASGI output with synthetic Ollama events."""

import asyncio
import json
from threading import Event

import pytest
import requests
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from api.app import create_app
from api.schemas import QueryResponse, StreamEvent
from asgi_helpers import ASGIConnection
from cache import CacheConfig
from logging_config import LoggingFailure
from query_options import MODES
from settings import ServerSettings

BODY = {"question": "Role?", "protein": "ANXA2", "abstracts_only": True}


@pytest.mark.parametrize("mode", MODES)
def test_stream_contract_in_all_modes(client, pipeline, mode):
    response = client.post("/api/v1/query/stream", json={**BODY, "mode": mode})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/x-ndjson"
    assert response.headers["cache-control"] == "no-store"
    events = [json.loads(line) for line in response.content.splitlines()]
    assert events[0]["type"] == "started" and events[-1]["type"] == "completed"
    assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
    assert len({event["experiment_id"] for event in events}) == 1
    for event in events:
        TypeAdapter(StreamEvent).validate_python(event)
        assert "percent" not in event["data"]
    progress = [event["data"] for event in events if event["type"] == "progress"]
    assert progress[0]["stage"] == "preflight" and progress[0]["state"] == "started"
    assert any(item["stage"] == "generation_call" and item["state"] == "started" for item in progress)
    result = QueryResponse.model_validate(events[-1]["data"]).result
    assert result.experiment_id == events[0]["experiment_id"]
    assert result.answer == "".join(event["data"]["text"] for event in events if event["type"] == "chunk")
    assert result.configuration.generation.stream is True
    assert result.metrics.generation.time_to_first_token_seconds is not None
    assert result.metrics.time_to_first_response_seconds is not None
    assert pipeline.post_calls[0][1]["stream"] is True


def test_started_precedes_preflight_and_chunk_is_sent_before_generation_finishes(monkeypatch, pipeline):
    first_received, started_sent = Event(), Event()
    original_get, original_post = requests.get, requests.post
    fragments = [" é🧬\n ", "second", "\r\n "]
    def get(*args, **kwargs):
        assert started_sent.is_set()
        return original_get(*args, **kwargs)
    def post(*args, **kwargs):
        response = original_post(*args, **kwargs)
        def lines(**kwargs):
            yield json.dumps({"model": "model", "done": False, "response": fragments[0]}).encode()
            assert first_received.wait(5)
            yield json.dumps({"model": "model", "done": False, "response": fragments[1]}).encode()
            yield json.dumps({**pipeline.generation, "response": fragments[2]}).encode()
        response.iter_lines.side_effect = lines
        return response
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", post)
    async def check():
        app = create_app(ServerSettings())
        async with app.router.lifespan_context(app):
            async def observe(message):
                if message["type"] == "http.response.body" and message.get("body"):
                    if json.loads(message["body"])["type"] == "started":
                        started_sent.set()
            connection = await ASGIConnection(app, "/api/v1/query/stream", BODY, send_hook=observe).start()
            try:
                seen = []
                while True:
                    event = await connection.next_event()
                    seen.append(event)
                    if event["type"] == "chunk":
                        assert app.state.runner.busy
                        assert not connection.task.done()
                        assert event["data"]["text"] == fragments[0]
                        assert any(item["type"] == "progress" for item in seen)
                        break
                first_received.set()
                await connection.finish()
                events = connection.events
                assert events[-1]["type"] == "completed"
                assert events[-1]["data"]["result"]["answer"] == "".join(fragments)
                assert [event["data"]["text"] for event in events if event["type"] == "chunk"] == fragments
            finally:
                first_received.set()
                await connection.finish()
    asyncio.run(check())


@pytest.mark.parametrize("mode", ["document", "graph", "hybrid"])
def test_no_evidence_completes_without_chunks(client, pipeline, mode):
    pipeline.records = []
    pipeline.entry["comments"] = []
    response = client.post("/api/v1/query/stream", json={**BODY, "mode": mode})
    events = [json.loads(line) for line in response.content.splitlines()]
    assert events[-1]["type"] == "completed"
    assert events[-1]["data"]["result"]["status"] == "no_evidence"
    assert not any(event["type"] == "chunk" for event in events)
    assert not pipeline.post_calls


def test_empty_stream_is_completed_not_no_evidence(client, pipeline):
    pipeline.generation["response"] = ""
    events = [json.loads(line) for line in client.post("/api/v1/query/stream", json=BODY).content.splitlines()]
    result = events[-1]["data"]["result"]
    assert result["status"] == "completed" and result["answer"] == ""
    assert result["metrics"]["generation"]["time_to_first_token_seconds"] is None
    assert not any(event["type"] == "chunk" for event in events)


@pytest.mark.parametrize("failure", ["invalid_json", "ollama_error", "missing_final", "network"])
def test_errors_after_partial_text_are_terminal(monkeypatch, client, pipeline, failure):
    original_post = requests.post
    def post(*args, **kwargs):
        response = original_post(*args, **kwargs)
        def lines(**kwargs):
            yield b'{"model":"model","done":false,"response":"partial"}'
            if failure == "invalid_json":
                yield b'{secret'
            elif failure == "ollama_error":
                yield b'{"error":"secret"}'
            elif failure == "network":
                raise requests.ConnectionError("secret")
        response.iter_lines.side_effect = lines
        return response
    monkeypatch.setattr(requests, "post", post)
    response = client.post("/api/v1/query/stream", json=BODY)
    assert response.status_code == 200
    events = [json.loads(line) for line in response.content.splitlines()]
    assert events[-1]["type"] == "error"
    assert "secret" not in response.text
    assert "".join(item["data"]["text"] for item in events if item["type"] == "chunk") == "partial"
    assert not any(item["type"] == "completed" for item in events)
    assert client.get("/api/v1/health").json()["busy"] is False
    pipeline.responses[-1].close.assert_called_once_with()


def test_preflight_failure_after_opening_is_error_event(client, pipeline):
    pipeline.failures["Ollama"] = requests.ConnectionError("secret")
    response = client.post("/api/v1/query/stream", json=BODY)
    assert response.status_code == 200
    events = [json.loads(line) for line in response.content.splitlines()]
    assert events[0]["type"] == "started" and events[-1]["type"] == "error"
    assert events[-1]["data"]["http_status"] == 503
    assert events[-1]["data"]["error"]["source"] == "Ollama"
    assert not pipeline.post_calls


@pytest.mark.parametrize("body", [{**BODY, "mode": "unknown"}, {**BODY, "model": "not-allowed"}])
def test_invalid_stream_request_remains_json_before_admission(client, pipeline, body):
    response = client.post("/api/v1/query/stream", json=body)
    assert response.status_code == 422 and response.headers["content-type"] == "application/json"
    assert response.json()["experiment_id"] is None and not pipeline.get_calls


@pytest.mark.parametrize("mode", MODES)
def test_rest_and_stream_share_functional_result_contract(pipeline, mode):
    with TestClient(create_app(ServerSettings(cache=CacheConfig(enabled=False)))) as client:
        body = {**BODY, "mode": mode}
        rest = client.post("/api/v1/query", json=body).json()["result"]
        stream = client.post("/api/v1/query/stream", json=body)
        final = json.loads(stream.content.splitlines()[-1])["data"]["result"]
    for key in ("question", "mode", "protein", "answer", "context", "prompt"):
        assert rest[key] == final[key]
    for key in ("structured", "documentary", "statistics", "omissions", "deduplication"):
        assert rest["retrieval"][key] == final["retrieval"][key]
    assert [{key: value for key, value in item.items() if key != "provenance"} for item in rest["references"]] == [
        {key: value for key, value in item.items() if key != "provenance"} for item in final["references"]]


def test_final_logging_failure_cannot_emit_completed(monkeypatch, client, pipeline):
    import api.runner
    original = api.runner.logger.info
    def fail(message, *args):
        if "run_finished" in message:
            raise LoggingFailure("secret")
        return original(message, *args)
    monkeypatch.setattr(api.runner.logger, "info", fail)
    response = client.post("/api/v1/query/stream", json=BODY)
    events = [json.loads(line) for line in response.content.splitlines()]
    assert events[-1]["type"] == "error" and events[-1]["data"]["error"]["code"] == "logging_failure"
    assert "secret" not in response.text and not any(item["type"] == "completed" for item in events)


def test_slow_consumer_has_bounded_channel_and_failure_not_silent_drops(monkeypatch, pipeline):
    original_post = requests.post
    def post(*args, **kwargs):
        response = original_post(*args, **kwargs)
        response.iter_lines.side_effect = lambda **kwargs: iter(
            [b'{"model":"model","done":false,"response":"text"}'] * 20
            + [json.dumps(pipeline.generation).encode()])
        return response
    monkeypatch.setattr(requests, "post", post)
    async def check():
        app = create_app(ServerSettings(stream_buffer_size=1, stream_put_timeout=0.15))
        async with app.router.lifespan_context(app):
            submitted = []
            original_submit = app.state.runner.submit
            def submit(*args):
                job = original_submit(*args)
                submitted.append(job)
                return job
            monkeypatch.setattr(app.state.runner, "submit", submit)
            blocked, release = asyncio.Event(), asyncio.Event()
            async def slow_send(message):
                if message["type"] == "http.response.body" and message.get("body"):
                    if json.loads(message["body"])["type"] == "chunk":
                        blocked.set()
                        await release.wait()
            connection = await ASGIConnection(app, "/api/v1/query/stream", BODY, send_hook=slow_send).start()
            try:
                await asyncio.wait_for(blocked.wait(), 5)
                response = await asyncio.wait_for(asyncio.wrap_future(submitted[0][0]), 5)
                assert response.status_code == 503
                assert json.loads(response.body)["error"]["code"] == "output_blocked"
                assert not app.state.runner.busy
                release.set()
                await connection.finish()
                assert connection.events[-1]["type"] == "error"
                assert not any(item["type"] == "completed" for item in connection.events)
                assert len([item for item in connection.events if item["type"] == "chunk"]) < 20
            finally:
                release.set()
                await connection.finish()
    asyncio.run(check())
