"""Cancellation at synchronous boundaries retains measurements and closes owned HTTP."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest
import requests

from execution import ExecutionCancelled, RunControl
from instrumentation import RunMetrics
from source_client import request_source
from logging_config import LoggingFailure


def test_retry_delay_is_interruptible_and_never_retries_cancellation(monkeypatch):
    control, waiting = RunControl(), Event()
    original_wait = control.wait
    def wait(seconds):
        waiting.set()
        original_wait(seconds)
    monkeypatch.setattr(control, "wait", wait)
    response = Mock(status_code=503, headers={"Retry-After": "30"})
    get = Mock(return_value=response)
    monkeypatch.setattr(requests, "get", get)
    metrics = RunMetrics(control=control)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(request_source, "UniProt", "protein_search", "https://example.org", {},
                             1, metrics, "structured_requests")
        assert waiting.wait(5)
        control.cancel()
        with pytest.raises(ExecutionCancelled):
            future.result(timeout=5)
    assert get.call_count == 1
    response.close.assert_called_once_with()
    assert metrics.retry_wait_duration is not None
    assert metrics.external_requests[0]["retry_wait_duration_seconds"] is not None


def test_cancellation_after_source_receipt_closes_before_ownership_transfer(monkeypatch):
    control = RunControl()
    response = Mock(status_code=200)
    monkeypatch.setattr(requests, "get", Mock(return_value=response))
    def progress(event):
        if event["state"] == "finished":
            control.cancel()
            control.checkpoint()
    metrics = RunMetrics(control=control, on_progress=progress)
    with pytest.raises(ExecutionCancelled):
        request_source("UniProt", "protein_search", "https://example.org", {},
                       1, metrics, "structured_requests")
    response.close.assert_called_once_with()
    assert metrics.stage_durations["structured_requests"] is not None


def test_progress_observer_cannot_mask_original_error():
    def progress(event):
        if event["state"] == "finished":
            raise RuntimeError("observer")
    metrics = RunMetrics(on_progress=progress)
    with pytest.raises(ValueError, match="original"):
        with metrics.stage("generation_call"):
            raise ValueError("original")
    assert metrics.stage_durations["generation_call"] is not None


def test_final_request_log_failure_closes_response_before_failed_transfer(monkeypatch):
    import logging
    logger = logging.getLogger("bionoesis.uniprot")
    original = logger.info
    def info(message, *args):
        if "request_finished" in message:
            raise LoggingFailure("synthetic")
        return original(message, *args)
    monkeypatch.setattr(logger, "info", info)
    response = Mock(status_code=200)
    monkeypatch.setattr(requests, "get", Mock(return_value=response))
    with pytest.raises(LoggingFailure):
        request_source("UniProt", "protein_search", "https://example.org", {},
                       1, RunMetrics(), "structured_requests")
    response.close.assert_called_once_with()
