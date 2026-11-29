"""Offline coverage of experiment serialization and safe exclusive writing."""

import sys
from pathlib import Path
from unittest.mock import Mock
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import experiment
import main
from instrumentation import RunMetrics
from llm import GenerationResult, OLLAMA_URL


def test_serialization_failure_does_not_create_file(tmp_path):
    path = tmp_path / "invalid.json"
    for value in (object(), float("nan"), "\ud800"):
        with pytest.raises((TypeError, ValueError, UnicodeError)):
            experiment.export_experiment(path, {"value": value})
        assert not path.exists()


def test_existing_file_is_preserved(tmp_path):
    path = tmp_path / "existing.json"
    path.write_text("original")
    with pytest.raises(FileExistsError):
        experiment.export_experiment(path, {})
    assert path.read_text() == "original"


@pytest.mark.parametrize("destination", ["missing/export.json", "."])
def test_invalid_destination(tmp_path, destination):
    with pytest.raises(OSError):
        experiment.export_experiment(tmp_path / destination, {})
    assert not (tmp_path / "missing").exists()


def test_partial_write_is_removed(tmp_path, monkeypatch):
    path = tmp_path / "partial.json"
    original = experiment.os.fdopen

    class FailingStream:
        def __init__(self, descriptor, mode):
            self.stream = original(descriptor, mode)

        def __enter__(self):
            return self

        def write(self, content):
            self.stream.write(content[:4])
            raise OSError("disk full")

        def __exit__(self, *args):
            self.stream.close()

    monkeypatch.setattr(experiment.os, "fdopen", FailingStream)
    with pytest.raises(OSError, match="disk full"):
        experiment.export_experiment(path, {"answer": "content"})
    assert not path.exists()


def test_permission_error_has_explicit_cli_status(monkeypatch, caplog):
    monkeypatch.setattr(experiment.os, "open", Mock(side_effect=PermissionError("denied")))
    with pytest.raises(SystemExit, match="1"):
        main.write_export("experiment.json", {})
    assert "Cannot export experiment" in caplog.text
    assert "PermissionError" in caplog.text


@pytest.mark.parametrize("stream", [False, True])
def test_schema_12_keeps_existing_fields_and_adds_initial_latencies(stream):
    args = SimpleNamespace(mode="direct", language="en", timeout=300, max_tokens=1024,
                           question="Role?", protein="ANXA2", model="requested")
    # Old internal callers without a stream attribute still use the default.
    if stream:
        args.stream = True
    result = GenerationResult("reported", " exact\n ", 4, 6, 2, done_reason="stop",
                              prompt="Exact prompt", load_duration=1,
                              prompt_eval_count=30, prompt_eval_duration=0.5,
                              time_to_first_token_seconds=0.25 if stream else None)
    metrics = RunMetrics()
    metrics.time_to_first_response_seconds = 1.5 if stream else None
    data = experiment.build_experiment(args, result, [], None, None, 5, "timestamp",
                                       metrics=metrics, experiment_id="run-id")
    assert data["schema_version"] == "1.2"
    assert data["configuration"]["generation"] == {
        "language": "en", "timeout_seconds": 300, "endpoint": OLLAMA_URL,
        "stream": stream, "think": False, "num_predict": 1024}
    assert data["metrics"]["generation"] == {
        "total_duration_seconds": 4, "eval_count": 6, "eval_duration_seconds": 2,
        "tokens_per_second": 3, "load_duration_seconds": 1, "prompt_eval_count": 30,
        "prompt_eval_duration_seconds": 0.5, "done_reason": "stop",
        "time_to_first_token_seconds": 0.25 if stream else None}
    assert data["metrics"]["time_to_first_response_seconds"] == (1.5 if stream else None)
    assert data["answer"] == " exact\n " and data["prompt"] == "Exact prompt"
    assert data["context"] is None and data["references"] == []
    assert data["metrics"]["pipeline_duration_seconds"] == 5
    assert data["metrics"]["memory"] == metrics.memory_summary()
    assert data["metrics"]["stage_durations_seconds"] == metrics.stage_durations
    assert data["external_requests"] == []


def test_initial_pipeline_metric_is_null_without_collector():
    args = SimpleNamespace(mode="direct", language="auto", timeout=300, max_tokens=1024,
                           question="Role?", protein="ANXA2", model="requested")
    result = GenerationResult("model", "answer", None, None, None)
    data = experiment.build_experiment(args, result, [], None, None, 1, "timestamp")
    assert data["metrics"]["time_to_first_response_seconds"] is None
    assert data["metrics"]["generation"]["time_to_first_token_seconds"] is None
