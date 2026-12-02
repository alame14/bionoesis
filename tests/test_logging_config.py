"""Exclusive file logs, severity filtering, cleanup, and safe failure reporting."""

import logging
import sys
from unittest.mock import Mock
from uuid import UUID

import pytest
import requests

import logging_config
import application
import main
from logging_config import LoggingFailure, close_logging, configure_logging


@pytest.mark.parametrize("level", ["DEBUG", "INFO", "WARNING", "ERROR"])
def test_threshold_format_and_console_file_parity(tmp_path, capsys, level):
    path = tmp_path / "run.log"
    config = configure_logging("run-id", level, path)
    try:
        logger = logging.getLogger("bionoesis.document")
        for name in ("DEBUG", "INFO", "WARNING", "ERROR"):
            logger.log(getattr(logging, name), "event=%s", name.lower())
        # Handler emissions are flushed before configuration teardown.
        text = path.read_text()
        output = capsys.readouterr()
        assert not output.out
        assert output.err == text
        for name in ("DEBUG", "INFO", "WARNING", "ERROR"):
            assert (f"event={name.lower()}" in text) == (getattr(logging, name) >= getattr(logging, level))
        for line in text.splitlines():
            assert "Z " in line and "bionoesis.document experiment_id=run-id" in line
    finally:
        close_logging(config)


def test_configuration_preserves_host_handlers_and_restores_levels(tmp_path):
    logger = logging.getLogger("bionoesis")
    existing = list(logger.handlers)
    previous = (logger.level, logger.propagate)
    for index in range(2):
        config = configure_logging(str(index), path=tmp_path / f"{index}.log")
        assert len(logger.handlers) == len(existing) + 2
        close_logging(config)
        assert logger.handlers == existing
        assert (logger.level, logger.propagate) == previous
        assert config[2].closed


def test_existing_file_and_symlink_are_not_overwritten(tmp_path):
    path = tmp_path / "existing.log"
    path.write_text("original")
    link = tmp_path / "link.log"
    link.symlink_to(path)
    for destination in (path, link):
        with pytest.raises(FileExistsError):
            configure_logging("id", path=destination)
    assert path.read_text() == "original"


def cli_args(monkeypatch, *extra):
    monkeypatch.setattr(sys, "argv", ["main.py", "--protein", "ANXA2", "--question", "Role?", *extra])


@pytest.mark.parametrize("destination", ["existing.log", "missing/run.log", "."])
def test_cli_rejects_log_destination_before_network(monkeypatch, tmp_path, capsys, destination):
    (tmp_path / "existing.log").write_text("original")
    get = Mock()
    monkeypatch.setattr(main.requests, "get", get)
    cli_args(monkeypatch, "--log-file", str(tmp_path / destination))
    with pytest.raises(SystemExit, match="1"):
        main.main()
    get.assert_not_called()
    assert "Cannot initialize application logs" in capsys.readouterr().err
    assert not (tmp_path / "missing").exists()
    assert (tmp_path / "existing.log").read_text() == "original"


def test_same_export_and_log_path_rejected(monkeypatch, tmp_path):
    path = tmp_path / "same.json"
    get = Mock()
    monkeypatch.setattr(main.requests, "get", get)
    cli_args(monkeypatch, "--log-file", str(path), "--export", str(path))
    with pytest.raises(SystemExit, match="2"):
        main.main()
    assert not path.exists()
    get.assert_not_called()


def test_permission_error_does_not_leak_exception_message(monkeypatch, capsys):
    monkeypatch.setattr(logging_config, "open", Mock(side_effect=PermissionError("password=secret")), raising=False)
    cli_args(monkeypatch, "--log-file", "denied.log")
    with pytest.raises(SystemExit, match="1"):
        main.main()
    output = capsys.readouterr().err
    assert "PermissionError" in output and "secret" not in output


def test_file_write_error_is_explicit_without_resilience_layer(monkeypatch, tmp_path, capsys):
    stream = Mock()
    stream.write.side_effect = OSError("password=secret")
    monkeypatch.setattr(logging_config, "open", Mock(return_value=stream), raising=False)
    cli_args(monkeypatch, "--log-file", str(tmp_path / "run.log"))
    get = Mock()
    monkeypatch.setattr(main.requests, "get", get)
    with pytest.raises(SystemExit, match="1"):
        main.main()
    text = capsys.readouterr().err
    assert "LoggingFailure" in text and "secret" not in text
    stream.close.assert_called_once()
    get.assert_not_called()


def test_file_close_failure_produces_nonzero_status(monkeypatch, capsys):
    stream = Mock()
    stream.close.side_effect = OSError("password=secret")
    monkeypatch.setattr(logging_config, "open", Mock(return_value=stream), raising=False)
    monkeypatch.setattr(main, "_run", Mock())
    cli_args(monkeypatch, "--log-file", "close.log")
    with pytest.raises(SystemExit, match="1"):
        main.main()
    text = capsys.readouterr().err
    assert "Cannot close application logs" in text and "secret" not in text


@pytest.mark.parametrize("error", [requests.Timeout("https://user:password@host?token=secret"),
                                   ValueError("Authorization: Bearer secret"),
                                   RuntimeError("api_key=secret")])
def test_cli_errors_are_sanitized_and_keep_prior_logs(monkeypatch, tmp_path, capsys, error):
    monkeypatch.setattr(main.requests, "get", Mock(return_value=Mock(json=Mock(return_value={
        "models": [{"name": main.DEFAULT_MODEL}]}))))
    monkeypatch.setattr(application, "answer_direct", Mock(side_effect=error))
    path = tmp_path / "failed.log"
    export = tmp_path / "failed.json"
    cli_args(monkeypatch, "--log-file", str(path), "--log-level", "DEBUG", "--export", str(export))
    with pytest.raises(SystemExit, match="1"):
        main.main()
    text = path.read_text()
    assert "pipeline_start" in text and "pipeline_finished" in text
    assert f"Execution failed (type={type(error).__name__})" in text
    assert "error_location" in text
    assert "secret" not in text and "password" not in text
    assert "secret" not in capsys.readouterr().err
    assert not export.exists()


def test_keyboard_interrupt_retains_logs_without_export(monkeypatch, tmp_path):
    monkeypatch.setattr(main.requests, "get", Mock(return_value=Mock(json=Mock(return_value={
        "models": [{"name": main.DEFAULT_MODEL}]}))))
    monkeypatch.setattr(application, "answer_direct", Mock(side_effect=KeyboardInterrupt))
    path = tmp_path / "interrupted.log"
    export = tmp_path / "interrupted.json"
    cli_args(monkeypatch, "--log-file", str(path), "--export", str(export))
    with pytest.raises(SystemExit, match="130"):
        main.main()
    text = path.read_text()
    assert "Execution interrupted" in text and "pipeline_finished" in text
    identifier = text.split("experiment_id=", 1)[1].split()[0]
    assert UUID(identifier).version == 4
    assert not export.exists()


def test_strict_handler_never_exposes_raw_error():
    stream = Mock()
    stream.write.side_effect = OSError("credential")
    handler = logging_config.StrictStreamHandler(stream)
    with pytest.raises(LoggingFailure, match="Cannot write application logs"):
        handler.emit(logging.LogRecord("test", logging.INFO, "", 0, "safe", (), None))


def test_late_file_failure_preserves_prior_events(monkeypatch, tmp_path, capsys):
    path = tmp_path / "partial.log"
    stream = open(path, "x", encoding="utf-8")
    class FailingFile:
        def write(self, text):
            if "stage_started" in text:
                raise OSError("password=secret")
            return stream.write(text)

        def flush(self):
            stream.flush()

        def close(self):
            stream.close()

    monkeypatch.setattr(logging_config, "open", Mock(return_value=FailingFile()), raising=False)
    monkeypatch.setattr(main.requests, "get", Mock(return_value=Mock(json=Mock(return_value={
        "models": [{"name": main.DEFAULT_MODEL}]}))))
    cli_args(monkeypatch, "--log-file", str(path))
    with pytest.raises(SystemExit, match="1"):
        main.main()
    assert stream.closed
    text = path.read_text()
    assert "run_started" in text and "pipeline_start" in text
    assert "LoggingFailure" in text
    assert "secret" not in text and "secret" not in capsys.readouterr().err


def test_close_failure_does_not_replace_interruption(monkeypatch, capsys):
    stream = Mock()
    stream.close.side_effect = OSError("secret")
    monkeypatch.setattr(logging_config, "open", Mock(return_value=stream), raising=False)
    monkeypatch.setattr(main, "_run", Mock(side_effect=KeyboardInterrupt))
    cli_args(monkeypatch, "--log-file", "run.log")
    with pytest.raises(SystemExit, match="130"):
        main.main()
    assert "secret" not in capsys.readouterr().err


def test_preflight_failure_is_traced_without_pipeline_or_export(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(main.requests, "get", Mock(side_effect=requests.ConnectionError("password=secret")))
    path = tmp_path / "preflight.log"
    export = tmp_path / "preflight.json"
    cli_args(monkeypatch, "--log-file", str(path), "--export", str(export))
    with pytest.raises(SystemExit, match="1"):
        main.main()
    text = path.read_text()
    assert "run_started" in text and "request_started" in text and "ConnectionError" in text
    assert "pipeline_start" not in text
    assert "secret" not in text and "secret" not in capsys.readouterr().err
    assert not export.exists()


def test_http_error_reports_only_numeric_status(monkeypatch, capsys):
    reply = Mock(status_code=503)
    error = requests.HTTPError("https://user:password@host/?token=secret", response=reply)
    reply.raise_for_status.side_effect = error
    monkeypatch.setattr(main.requests, "get", Mock(return_value=reply))
    cli_args(monkeypatch)
    with pytest.raises(SystemExit, match="1"):
        main.main()
    text = capsys.readouterr().err
    assert "HTTP status=503" in text
    assert "password" not in text and "secret" not in text
