"""Offline runtime/lifespan checks; the launcher is mocked and ASGI needs no socket."""

import asyncio
import json
import logging
from pathlib import Path
import subprocess
import sys
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.runner import ServerClosing
from asgi_helpers import ASGIConnection
from execution import ExecutionCancelled
from settings import ServerSettings


def test_fresh_process_lightweight_endpoints_forbid_heavy_imports_and_network(tmp_path):
    code = '''
import importlib.abc
from pathlib import Path
import socket
import sys
sys.path.insert(0, "src")
class NoModels(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in {"torch", "transformers", "sentence_transformers"}:
            raise AssertionError("Unexpected heavy import")
sys.meta_path.insert(0, NoModels())
def no_network(*args, **kwargs):
    raise AssertionError("Unexpected real network")
socket.socket.connect = no_network
socket.socket.connect_ex = no_network
from fastapi.testclient import TestClient
from api.app import create_app
from cache import CacheConfig
from settings import ServerSettings
directory = Path(sys.argv[1])
with TestClient(create_app(ServerSettings(cache=CacheConfig(directory)))) as client:
    for path in ("/api/v1/health", "/api/v1/capabilities", "/openapi.json"):
        assert client.get(path).status_code == 200
assert not directory.exists()
assert not {"torch", "transformers", "sentence_transformers"}.intersection(sys.modules)
print("lightweight-ok")
'''
    result = subprocess.run([sys.executable, "-c", code, str(tmp_path / "unused-cache")],
                            cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "lightweight-ok"


def test_launcher_forces_one_worker_no_reload_and_loopback(monkeypatch):
    import server
    run = Mock()
    monkeypatch.setitem(sys.modules, "uvicorn", SimpleNamespace(run=run))
    monkeypatch.delenv("BIONOESIS_HOST", raising=False)
    monkeypatch.setenv("BIONOESIS_PORT", "8123")
    server.main()
    run.assert_called_once_with("api.app:create_app", factory=True, host="127.0.0.1",
                                port=8123, workers=1, reload=False, timeout_graceful_shutdown=5)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("cancel_lifespan", [False, True])
def test_lifespan_drains_worker_before_closing_handlers(monkeypatch, tmp_path, stream, cancel_lifespan):
    async def check():
        entered, release, cancellation = Event(), Event(), Event()
        path = tmp_path / "server.log"
        app = create_app(ServerSettings(log_file=path))
        logger = logging.getLogger("bionoesis")
        original_handlers = list(logger.handlers)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        control_holder = []
        def work(control):
            control_holder.append(control)
            original_cancel = control.cancel
            def cancel():
                original_cancel()
                cancellation.set()
            monkeypatch.setattr(control, "cancel", cancel)
            entered.set()
            assert release.wait(5)
            control.checkpoint()
        future, _ = app.state.runner.submit("draining-id", work)
        assert await asyncio.to_thread(entered.wait, 5)
        closing = asyncio.create_task(lifespan.__aexit__(None, None, None))
        try:
            assert await asyncio.to_thread(cancellation.wait, 5)
            if cancel_lifespan:
                closing.cancel()
                # Let the lifespan process cancellation without blocking the loop.
                await asyncio.sleep(0)
            assert not closing.done()
            assert len(logger.handlers) == len(original_handlers) + 2
            connection = await ASGIConnection(app, "/api/v1/query/stream" if stream else "/api/v1/query",
                                              {"question": "Role?", "protein": "A"}).start()
            await connection.finish()
            assert connection.status == 503
            assert json.loads(connection.content)["error"]["code"] == "server_closing"
            with pytest.raises(ServerClosing):
                app.state.runner.submit("late", lambda control: None)
            assert app.state.runner.busy
        finally:
            release.set()
            with pytest.raises(ExecutionCancelled):
                await asyncio.wrap_future(future)
            if cancel_lifespan:
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(asyncio.shield(closing), 5)
            else:
                await asyncio.wait_for(closing, 5)
        assert logger.handlers == original_handlers
        assert not app.state.runner.busy
        assert "experiment_id=draining-id event=run_finished" in path.read_text()
    asyncio.run(check())


def test_existing_server_log_is_never_overwritten(tmp_path):
    path = tmp_path / "server.log"
    path.write_text("original", encoding="utf-8")
    logger = logging.getLogger("bionoesis")
    handlers = list(logger.handlers)
    with pytest.raises(FileExistsError):
        with TestClient(create_app(ServerSettings(log_file=path))):
            pytest.fail("Startup must fail before serving requests")
    assert path.read_text() == "original" and logger.handlers == handlers
