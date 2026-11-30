"""Offline regression cases for generation and acquisition hardening."""

import sys
from unittest.mock import Mock

import pytest
import requests

import europe_pmc
import llm
import main
import source_client
from cache import CacheConfig, LocalCache
from instrumentation import RunMetrics
from retrieval import chunk_text


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("update", [
    {"done": False}, {"done": 1}, {"model": 3}, {"response": None},
    {"eval_count": -1}, {"eval_count": True}, {"eval_count": 1.5},
    {"total_duration": -1}, {"eval_duration": float("nan")},
    {"load_duration": float("inf")}, {"prompt_eval_count": "2"},
    {"prompt_eval_duration": True}, {"done_reason": 3},
])
def test_invalid_final_generation_is_rejected(monkeypatch, stream, update):
    import json
    data = {"model": "model", "response": "answer", "done": True, **update}
    response = Mock(status_code=200, json=Mock(return_value=data))
    response.iter_lines.return_value = [json.dumps(data).encode()]
    monkeypatch.setattr(llm.requests, "post", Mock(return_value=response))
    metrics = RunMetrics()
    expected = llm.IncompleteGenerationStream if stream and update == {"done": False} else llm.InvalidGenerationEvent
    with pytest.raises(expected):
        llm.generate_answer("prompt", stream=stream, metrics=metrics)
    response.close.assert_called_once()
    assert metrics.external_requests[0]["error_type"] == expected.__name__


def test_nonstream_requires_completion(monkeypatch):
    monkeypatch.setattr(llm.requests, "post", Mock(return_value=Mock(
        status_code=200, json=Mock(return_value={"model": "model", "response": "answer"}))))
    with pytest.raises(llm.InvalidGenerationEvent):
        llm.generate_answer("prompt")


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("value", [None, 0, 2])
def test_valid_optional_final_metrics(monkeypatch, stream, value):
    import json
    data = {"model": "model", "response": "", "done": True, "eval_count": value,
            "total_duration": value, "eval_duration": value, "done_reason": None}
    response = Mock(status_code=200, json=Mock(return_value=data))
    response.iter_lines.return_value = [json.dumps(data).encode()]
    monkeypatch.setattr(llm.requests, "post", Mock(return_value=response))
    result = llm.generate_answer("prompt", stream=stream)
    assert result.answer == "" and result.eval_count == value
    assert result.time_to_first_token_seconds is None


@pytest.mark.parametrize("stream", [False, True])
def test_invalid_metrics_never_export(monkeypatch, tmp_path, stream):
    import json
    data = {"model": "model", "response": "partial", "done": True, "eval_count": -1}
    response = Mock(status_code=200, json=Mock(return_value=data))
    response.iter_lines.return_value = [json.dumps(data).encode()]
    monkeypatch.setattr(llm.requests, "post", Mock(return_value=response))
    monkeypatch.setattr(main.requests, "get", Mock(return_value=Mock(
        json=Mock(return_value={"models": [{"name": llm.DEFAULT_MODEL}]}))))
    destination = tmp_path / "invalid.json"
    monkeypatch.setattr(sys, "argv", ["main.py", "--protein", "P", "--question", "q",
        "--export", str(destination), *(["--stream"] if stream else [])])
    with pytest.raises(SystemExit, match="1"):
        main.main()
    assert not destination.exists()


@pytest.mark.parametrize("size", [1, 5, 500])
@pytest.mark.parametrize("extra", [0, 1, 9])
def test_long_chain_split_preserves_content(size, extra):
    chain = "🧬" * (size * 2 + extra)
    chunks = chunk_text(chain, size)
    assert "".join(chunks) == chain
    assert all(0 < len(chunk) <= size for chunk in chunks)
    mixed = chunk_text(f"a {chain} z", size)
    assert "".join(mixed).replace(" ", "") == "a" + chain + "z"


def test_chunking_nominal_boundaries_unchanged():
    assert chunk_text("alpha beta gamma delta", 12) == ["alpha beta", "gamma delta"]
    assert chunk_text("a\n\nb", 5) == ["a\n\nb"]
    assert chunk_text("a\n\nb", 3) == ["a", "b"]


@pytest.mark.parametrize("abstract,expected", [
    ("A & B", "A & B"), ("α &beta; &#178;", "α β ²"),
    ("Ca<sup>2+</sup> and H<sub>2</sub>O", "Ca2+ and H2O"),
    ("<p>A &amp; B</p><p>C&nbsp;D</p>", "A & B C\xa0D"),
    ("<p>Unclosed <b>evidence", "Unclosed evidence"),
    ("x < 2 and y > 1", "x < 2 and y > 1"),
])
def test_abstract_normalization_preserves_scientific_text(monkeypatch, abstract, expected):
    reply = Mock(status_code=200, json=Mock(return_value={"resultList": {"result": [
        {"id": "1", "abstractText": abstract}]}}))
    monkeypatch.setattr(europe_pmc.requests, "get", Mock(return_value=reply))
    assert europe_pmc.retrieve_documents("P", "q", abstracts_only=True)[0].text == expected


def test_normalized_abstract_cache_preserves_raw_source(monkeypatch, tmp_path):
    raw = "<p>Ca<sup>2+</sup> &amp; β</p>"
    get = Mock(return_value=Mock(status_code=200, json=lambda: {"resultList": {"result": [
        {"id": "1", "abstractText": raw}]}}))
    monkeypatch.setattr(europe_pmc.requests, "get", get)
    cache = LocalCache(CacheConfig(tmp_path))
    cold = europe_pmc.retrieve_documents("P", "q", abstracts_only=True, cache=cache)
    warm = europe_pmc.retrieve_documents("P", "q", abstracts_only=True, cache=cache)
    assert cold[0].text == warm[0].text == "Ca2+ & β"
    assert cold[0].provenance[0]["fetched_at"] == warm[0].provenance[0]["fetched_at"]
    import json
    payload = cache.connection.execute("SELECT payload FROM entries").fetchone()[0]
    assert json.loads(payload)["resultList"]["result"][0]["abstractText"] == raw
    assert get.call_count == 1
    cache.close()


@pytest.mark.parametrize("error", [requests.exceptions.SSLError, requests.exceptions.ProxyError,
    requests.exceptions.InvalidURL, requests.exceptions.InvalidSchema, requests.exceptions.InvalidHeader])
def test_permanent_transport_never_retries_or_uses_stale(monkeypatch, tmp_path, error):
    from datetime import datetime, timedelta, timezone
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path, allow_stale=True), metrics)
    args = ("UniProt", "protein_search", "https://example.org", None)
    source_client.acquire(*args, lambda: Mock(status_code=200, json=lambda: {}), lambda value: None,
                          cache=cache, metrics=metrics)
    with cache.connection:
        cache.connection.execute("UPDATE entries SET created_at=?", (
            (datetime.now(timezone.utc) - timedelta(days=8)).isoformat(),))
    get = Mock(side_effect=error("private"))
    sleep = Mock()
    monkeypatch.setattr(source_client.requests, "get", get)
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    fetch = lambda: source_client.request_source(*args, 10, metrics, "structured_requests")
    with pytest.raises(error):
        source_client.acquire(*args, fetch, lambda value: None, cache=cache, metrics=metrics)
    assert get.call_count == 1
    sleep.assert_not_called()
    assert not any(op["stale"] for op in metrics.retrieval_operations)
    assert metrics.external_requests[-1]["retryable"] is False
    cache.close()


@pytest.mark.parametrize("option", ["--timeout", "--document-timeout", "--uniprot-timeout", "--cache-ttl-days"])
@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "0", "-1"])
def test_invalid_numbers_fail_before_network(monkeypatch, option, value):
    get = Mock()
    monkeypatch.setattr(main.requests, "get", get)
    monkeypatch.setattr(sys, "argv", ["main.py", "--protein", "P", "--question", "q", f"{option}={value}"])
    with pytest.raises(SystemExit, match="2"):
        main.main()
    get.assert_not_called()


def test_ttl_seconds_overflow_fails_before_network(monkeypatch):
    get = Mock()
    monkeypatch.setattr(main.requests, "get", get)
    monkeypatch.setattr(sys, "argv", ["main.py", "--protein", "P", "--question", "q", "--cache-ttl-days=1e308"])
    with pytest.raises(SystemExit, match="2"):
        main.main()
    get.assert_not_called()


@pytest.mark.parametrize("kind", ["file", "directory", "dangling", "parent"])
def test_export_preflight_never_networks(monkeypatch, tmp_path, kind):
    path = tmp_path / "result.json"
    if kind == "file":
        path.write_text("keep")
    elif kind == "directory":
        path.mkdir()
    elif kind == "dangling":
        path.symlink_to(tmp_path / "absent")
    else:
        path = tmp_path / "missing" / "result.json"
    get = Mock()
    monkeypatch.setattr(main.requests, "get", get)
    monkeypatch.setattr(sys, "argv", ["main.py", "--protein", "P", "--question", "q", "--export", str(path)])
    with pytest.raises(SystemExit, match="1"):
        main.main()
    get.assert_not_called()
    if kind == "file":
        assert path.read_text() == "keep"
