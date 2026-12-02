"""ASGI-only health checks: no sockets, external services, storage or real models."""

import logging
from threading import Event
from unittest.mock import Mock

from fastapi.testclient import TestClient

from api.app import create_app
from cache import LocalCache
from settings import ServerSettings


def test_health_never_initializes_dependencies(monkeypatch):
    import application
    import retrieval
    forbidden = Mock(side_effect=AssertionError("Health must remain lightweight"))
    monkeypatch.setattr(application, "preflight", forbidden)
    monkeypatch.setattr(LocalCache, "open", forbidden)
    monkeypatch.setattr(retrieval, "load_encoder", forbidden)
    with TestClient(create_app(ServerSettings())) as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "version": "0.1.2", "busy": False}
    forbidden.assert_not_called()


def test_health_is_accessible_while_worker_is_busy():
    app, started, release = create_app(ServerSettings()), Event(), Event()
    def work(control):
        started.set()
        assert release.wait(5)
    with TestClient(app) as client:
        future, _ = app.state.runner.submit("synthetic", work)
        try:
            assert started.wait(5)
            assert client.get("/api/v1/health").json()["busy"] is True
        finally:
            release.set()
            future.result(timeout=5)
        assert client.get("/api/v1/health").json()["busy"] is False


def test_repeated_lifespans_close_only_owned_handlers(tmp_path):
    logger = logging.getLogger("bionoesis")
    handlers, previous = list(logger.handlers), (logger.level, logger.propagate)
    for index in range(2):
        path = tmp_path / f"server-{index}.log"
        app = create_app(ServerSettings(log_file=path))
        with TestClient(app) as client:
            assert len(logger.handlers) == len(handlers) + 2
            assert client.get("/api/v1/health").status_code == 200
        assert logger.handlers == handlers
        assert (logger.level, logger.propagate) == previous
        assert path.exists()
