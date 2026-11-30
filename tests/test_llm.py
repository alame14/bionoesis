"""Offline NDJSON protocol, exact reconstruction, timing, and response ownership."""

import json
import logging
from unittest.mock import Mock

import pytest
import requests

import llm
from instrumentation import RunMetrics
from logging_config import LoggingFailure


def event(text="", done=False, **fields):
    return json.dumps({"model": "reported-model", "response": text, "done": done,
                       **fields}, ensure_ascii=False).encode("utf-8")


def stream_response(monkeypatch, lines, status=200):
    response = Mock(status_code=status)
    response.iter_lines.return_value = iter(lines)
    post = Mock(return_value=response)
    monkeypatch.setattr(llm.requests, "post", post)
    return response, post


@pytest.mark.parametrize("callback", [False, True])
def test_exact_fragments_final_text_and_optional_callback(monkeypatch, caplog, callback):
    caplog.set_level(logging.INFO, logger="bionoesis")
    fragments = [" ", "Annexin é🧬", "\n\n", " A2\t", "\r\n "]
    response, post = stream_response(monkeypatch, [b"", event(), *map(event, fragments[:-1]),
        event(fragments[-1], done=True, total_duration=4_000_000_000, load_duration=1_000_000_000,
              prompt_eval_count=30, prompt_eval_duration=500_000_000, eval_count=6,
              eval_duration=2_000_000_000, done_reason="length")])
    chunks = []
    metrics = RunMetrics()
    result = llm.generate_answer("Prompt", language="fr", context="Evidence", stream=True,
                                 on_chunk=chunks.append if callback else None, metrics=metrics,
                                 max_tokens=12, timeout=90)
    assert result.answer == "".join(fragments)
    assert chunks == (fragments if callback else [])
    assert result.model == "reported-model"
    assert result.prompt == "Answer in French.\n\nPrompt" and result.context == "Evidence"
    assert (result.total_duration, result.load_duration, result.prompt_eval_duration) == (4, 1, 0.5)
    assert (result.prompt_eval_count, result.eval_count, result.eval_duration) == (30, 6, 2)
    assert result.tokens_per_second == 3 and result.done_reason == "length"
    assert result.time_to_first_token_seconds is not None
    assert metrics.time_to_first_response_seconds is None
    assert metrics.external_requests[0]["parameters"] == {
        "model": llm.DEFAULT_MODEL, "stream": True, "think": False, "num_predict": 12}
    assert post.call_args.kwargs["stream"] is True and post.call_args.kwargs["timeout"] == 90
    response.iter_lines.assert_called_once_with(chunk_size=1)
    response.json.assert_not_called()
    response.close.assert_called_once_with()
    assert caplog.text.count("event=generation_first_response") == 1
    assert caplog.text.count("event=generation_finished") == 1
    assert "Annexin" not in caplog.text


def test_deterministic_timing_includes_body_callbacks_and_close(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(llm.time, "perf_counter", lambda: now[0])
    metrics = RunMetrics()
    metrics.pipeline_start = 2.0

    def lines():
        now[0] = 13.0
        yield event(thinking="not response text")
        assert metrics.time_to_first_response_seconds is None
        now[0] = 14.0
        yield event(" ")
        now[0] = 22.0
        yield event("answer")
        now[0] = 40.0
        yield event(done=True)

    response, post = stream_response(monkeypatch, lines())
    def send(*args, **kwargs):
        assert now[0] == 10.0
        now[0] = 12.0  # Headers arrive well before the first response fragment.
        return response
    post.side_effect = send
    response.close.side_effect = lambda: now.__setitem__(0, 42.0)
    received = []
    def callback(fragment):
        assert metrics.time_to_first_response_seconds == 12.0
        received.append((fragment, now[0]))
        now[0] += 6.0
    result = llm.generate_answer("Prompt", stream=True, on_chunk=callback, metrics=metrics)
    assert result.time_to_first_token_seconds == 4.0
    assert received == [(" ", 14.0), ("answer", 22.0)]
    assert metrics.external_requests[0]["duration_seconds"] == 32.0
    assert metrics.stage_durations["generation_call"] == 32.0
    assert metrics.external_requests[0]["status_code"] == 200
    assert metrics.external_requests[0]["error_type"] is None
    assert all(sample["point"] != "first_response" for sample in metrics.memory_samples)


@pytest.mark.parametrize("lines", [
    [event(done=True)],
    [event(), event(), event(done=True)],
    [b'{"model":"model","done":true}'],
])
def test_completed_empty_answer_warns_and_has_no_initial_metrics(monkeypatch, caplog, lines):
    response, _ = stream_response(monkeypatch, lines)
    callback = Mock()
    metrics = RunMetrics()
    metrics.pipeline_start = 0.0
    result = llm.generate_answer("Prompt", stream=True, on_chunk=callback, metrics=metrics)
    assert result.answer == ""
    assert result.time_to_first_token_seconds is metrics.time_to_first_response_seconds is None
    assert result.total_duration is result.tokens_per_second is None
    callback.assert_not_called()
    assert "completed generation without response text" in caplog.text
    assert "generation_first_response" not in caplog.text
    response.close.assert_called_once_with()


@pytest.mark.parametrize("bad_line,error", [
    (b'{"error":"password=secret"}', llm.OllamaGenerationError),
    (b"{bad json", llm.InvalidGenerationJSON),
    (b"\xff", llm.InvalidGenerationJSON),
    (b"[]", llm.InvalidGenerationEvent),
    (b"null", llm.InvalidGenerationEvent),
    (b'{"model":"model","response":"x"}', llm.InvalidGenerationEvent),
    (b'{"model":"model","response":"x","done":1}', llm.InvalidGenerationEvent),
    (b'{"model":"model","response":null,"done":true}', llm.InvalidGenerationEvent),
    (b'{"model":3,"response":"x","done":true}', llm.InvalidGenerationEvent),
    (b'{"model":"model","done":false}', llm.InvalidGenerationEvent),
])
@pytest.mark.parametrize("started", [False, True])
def test_invalid_stream_retains_status_and_safe_error(monkeypatch, caplog, bad_line, error, started):
    caplog.set_level(logging.DEBUG, logger="bionoesis")
    response, _ = stream_response(monkeypatch, ([event("partial")] if started else []) + [bad_line])
    metrics = RunMetrics()
    with pytest.raises(error):
        llm.generate_answer("Prompt", stream=True, metrics=metrics)
    trace = metrics.external_requests[0]
    assert trace["status_code"] == 200 and trace["error_type"] == error.__name__
    assert trace["duration_seconds"] is not None
    assert "secret" not in caplog.text and "partial" not in caplog.text
    assert "generation_finished" not in caplog.text
    response.close.assert_called_once_with()


@pytest.mark.parametrize("lines", [[], [b""], [event("partial")]])
def test_missing_final_event_is_not_a_success(monkeypatch, lines):
    response, _ = stream_response(monkeypatch, lines)
    with pytest.raises(llm.IncompleteGenerationStream):
        llm.generate_answer("Prompt", stream=True)
    response.close.assert_called_once_with()


@pytest.mark.parametrize("stream", [False, True])
def test_http_failure_is_traced_and_closed_before_body(monkeypatch, stream):
    response, _ = stream_response(monkeypatch, [], status=503)
    response.raise_for_status.side_effect = requests.HTTPError("secret", response=response)
    metrics = RunMetrics()
    with pytest.raises(requests.HTTPError):
        llm.generate_answer("Prompt", stream=stream, metrics=metrics)
    trace = metrics.external_requests[0]
    assert trace["status_code"] == 503 and trace["error_type"] == "HTTPError"
    response.json.assert_not_called()
    response.iter_lines.assert_not_called()
    response.close.assert_called_once_with()


@pytest.mark.parametrize("error", [requests.Timeout, requests.ConnectionError,
                                  requests.exceptions.ChunkedEncodingError, KeyboardInterrupt])
def test_read_failure_or_interruption_is_traced_and_closed(monkeypatch, error):
    def lines():
        yield event("partial")
        raise error("secret")
    response, _ = stream_response(monkeypatch, lines())
    metrics = RunMetrics()
    with pytest.raises(error):
        llm.generate_answer("Prompt", stream=True, metrics=metrics)
    assert metrics.external_requests[0]["status_code"] == 200
    assert metrics.external_requests[0]["error_type"] == error.__name__
    assert metrics.stage_durations["generation_call"] is not None
    response.close.assert_called_once_with()


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_callback_failure_closes_and_cleanup_does_not_replace_error(monkeypatch, error):
    response, _ = stream_response(monkeypatch, [event("partial"), event(done=True)])
    response.close.side_effect = OSError("cleanup failure")
    metrics = RunMetrics()
    with pytest.raises(error, match="original"):
        llm.generate_answer("Prompt", stream=True, on_chunk=Mock(side_effect=error("original")),
                            metrics=metrics)
    assert metrics.external_requests[0]["error_type"] == error.__name__
    response.close.assert_called_once_with()


@pytest.mark.parametrize("stream", [False, True])
def test_request_finish_logging_failure_cannot_leak_response(monkeypatch, stream):
    response, _ = stream_response(monkeypatch, [event("answer", done=True)])
    response.json.return_value = {"model": "model", "response": "answer", "done": True}
    original = llm.logger.info
    def log(message, *args):
        if "request_finished" in message:
            raise LoggingFailure("disk full")
        return original(message, *args)
    monkeypatch.setattr(llm.logger, "info", log)
    with pytest.raises(LoggingFailure):
        llm.generate_answer("Prompt", stream=stream)
    response.close.assert_called_once_with()


def test_nonstream_callback_is_ignored_and_missing_metrics_stay_null(monkeypatch):
    response, post = stream_response(monkeypatch, [])
    response.json.return_value = {"model": "model", "response": " Answer\n", "done": True}
    metrics = RunMetrics()
    metrics.pipeline_start = 0.0
    callback = Mock()
    result = llm.generate_answer("Prompt", on_chunk=callback, metrics=metrics)
    assert result.answer == " Answer\n"
    assert result.time_to_first_token_seconds is metrics.time_to_first_response_seconds is None
    assert result.total_duration is result.eval_count is result.eval_duration is None
    assert post.call_args.kwargs["stream"] is False
    callback.assert_not_called()
    response.iter_lines.assert_not_called()
    response.close.assert_called_once_with()


def test_real_requests_line_reader_handles_split_utf8_and_transport_chunks(monkeypatch):
    wire = b"\n" + event(" é🧬\n") + b"\n" + event("end ", done=True) + b"\n"
    chunks = [wire[i:i + 1] for i in range(len(wire))]
    response = requests.Response()
    response.status_code = 200
    response.raw = Mock()
    response.raw.stream.return_value = iter(chunks)
    monkeypatch.setattr(llm.requests, "post", Mock(return_value=response))
    received = []
    result = llm.generate_answer("Prompt", stream=True, on_chunk=received.append)
    assert result.answer == " é🧬\nend " and received == [" é🧬\n", "end "]
    response.raw.stream.assert_called_once_with(1, decode_content=True)
    response.raw.close.assert_called_once_with()


def test_close_failure_after_success_is_not_silently_ignored(monkeypatch):
    response, _ = stream_response(monkeypatch, [event("answer", done=True)])
    response.close.side_effect = OSError("close failure")
    metrics = RunMetrics()
    with pytest.raises(OSError):
        llm.generate_answer("Prompt", stream=True, metrics=metrics)
    assert metrics.external_requests[0]["error_type"] == "OSError"
    assert metrics.external_requests[0]["status_code"] == 200
