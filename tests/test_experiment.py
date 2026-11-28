"""Offline coverage of experiment serialization and safe exclusive writing."""

import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import experiment
import main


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
