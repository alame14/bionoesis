"""Cooperative cancellation and immediately rejecting experiment admission."""

import logging
from threading import Event, Thread

import pytest

from api.runner import ExperimentBusy, ExperimentRunner, ServerClosing
from execution import ExecutionCancelled, RunControl
from logging_config import LoggingFailure, close_logging, configure_logging, experiment_context


def test_control_wait_and_checkpoint():
    control = RunControl()
    control.checkpoint()
    control.wait(0)
    control.cancel()
    with pytest.raises(ExecutionCancelled):
        control.checkpoint()
    with pytest.raises(ExecutionCancelled):
        control.wait(60)


def test_runner_rejects_without_waiting_and_does_not_cancel_running_work():
    runner, started, release = ExperimentRunner(), Event(), Event()
    def work(control):
        started.set()
        assert release.wait(5)
        return "done"
    try:
        future, control = runner.submit("first", work)
        assert started.wait(5)
        assert runner.busy
        with pytest.raises(ExperimentBusy):
            runner.submit("second", lambda control: pytest.fail("must not run"))
        control.cancel()
        assert not future.cancel()  # A running thread is not a cancellable HTTP task.
        assert runner.busy
        with pytest.raises(ExperimentBusy):
            runner.submit("third", lambda control: None)
        release.set()
        assert future.result(timeout=5) == "done"
        assert not runner.busy
        assert runner.submit("next", lambda control: "next")[0].result(timeout=5) == "next"
    finally:
        release.set()
        runner.close()


def test_shutdown_requests_cancellation_and_waits_for_worker(monkeypatch):
    runner, started, release, closed = ExperimentRunner(), Event(), Event(), Event()
    cancellation_requested = Event()
    def work(control):
        started.set()
        assert release.wait(5)
        control.checkpoint()
    future, control = runner.submit("id", work)
    assert started.wait(5)
    original_cancel = control.cancel
    def cancel():
        original_cancel()
        cancellation_requested.set()
    monkeypatch.setattr(control, "cancel", cancel)
    def shutdown():
        runner.close()
        closed.set()
    thread = Thread(target=shutdown)
    thread.start()
    try:
        assert cancellation_requested.wait(5)
        assert runner.busy and not closed.is_set()
        with pytest.raises(ServerClosing):
            runner.submit("late", lambda control: None)
        release.set()
        with pytest.raises(ExecutionCancelled):
            future.result(timeout=5)
    finally:
        release.set()
        thread.join(timeout=5)
    assert closed.is_set() and not runner.busy


def test_worker_context_and_handlers_are_isolated_across_success_and_failure(tmp_path):
    path = tmp_path / "server.log"
    configuration = configure_logging(path=path)
    runner = ExperimentRunner()
    handlers = list(configuration[0].handlers)
    try:
        for index in range(3):
            def work(control):
                assert experiment_context.get() == str(index)
                logging.getLogger("bionoesis.test").info("event=synthetic")
                if index == 1:
                    raise ValueError("private")
                return "ok"
            future, _ = runner.submit(str(index), work)
            if index == 1:
                with pytest.raises(ValueError):
                    future.result(timeout=5)
            else:
                assert future.result(timeout=5) == "ok"
            assert configuration[0].handlers == handlers
        assert experiment_context.get() == "-"
        logging.getLogger("bionoesis.test").info("event=outside")
        text = path.read_text()
        assert text.count("event=synthetic") == 3 and "private" not in text
        assert "experiment_id=- event=outside" in text
        for index in range(3):
            assert text.count(f"experiment_id={index} ") == 3
    finally:
        runner.close()
        close_logging(configuration)


def test_cleanup_log_failure_does_not_mask_worker_error(monkeypatch):
    import api.runner
    original = api.runner.logger.info
    def info(message, *args):
        if "run_finished" in message:
            raise LoggingFailure("synthetic")
        return original(message, *args)
    monkeypatch.setattr(api.runner.logger, "info", info)
    runner = ExperimentRunner()
    try:
        def fail(control):
            raise ValueError("original")
        future, _ = runner.submit("id", fail)
        with pytest.raises(ValueError, match="original"):
            future.result(timeout=5)
        assert not runner.busy
    finally:
        runner.close()
