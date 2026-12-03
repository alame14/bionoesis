"""The container healthcheck only checks local process liveness."""

import io
from unittest.mock import Mock

import pytest

import container_health


@pytest.mark.parametrize("busy", [True, False])
def test_healthcheck_accepts_busy_process(monkeypatch, busy):
    response = io.StringIO('{"status":"ok","busy":' + str(busy).lower() + '}')
    opener = Mock()
    opener.open.return_value = response
    monkeypatch.setattr(container_health, "build_opener", lambda handler: opener)
    container_health.check_health()
    opener.open.assert_called_once_with("http://127.0.0.1:8000/api/v1/health", timeout=3)


def test_healthcheck_rejects_bad_status(monkeypatch):
    opener = Mock()
    opener.open.return_value = io.StringIO('{"status":"failed"}')
    monkeypatch.setattr(container_health, "build_opener", lambda handler: opener)
    with pytest.raises(ValueError):
        container_health.check_health()
