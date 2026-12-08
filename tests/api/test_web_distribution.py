"""The optional local web build never takes ownership of an API path."""

import asyncio
import socket

from fastapi.testclient import TestClient
import pytest
import uvicorn

from api import app
from docker_validation_helpers import checks, cli
from settings import ServerSettings


@pytest.mark.parametrize("built", [False, True])
def test_optional_build_and_api_coexist(monkeypatch, tmp_path, built):
    monkeypatch.setattr(app, "WEB_DIST", tmp_path)
    if built:
        (tmp_path / "assets").mkdir()
        (tmp_path / "index.html").write_text(
            '<div id="root"></div><script type="module" src="./assets/test.js"></script>'
            '<link rel="stylesheet" href="./assets/test.css">')
        (tmp_path / "assets/test.js").write_text("/* compiled */")
        (tmp_path / "assets/test.css").write_text("body {margin: 0}")
    with TestClient(app.create_app(ServerSettings())) as client:
        page = client.get("/")
        assert page.status_code == (200 if built else 404)
        if built:
            assert page.headers["content-type"].startswith("text/html")
            def get(path):
                reply = client.get(path, follow_redirects=False)
                return {"status": reply.status_code, "content_type": reply.headers["content-type"].split(";")[0],
                        "raw": reply.text}
            assert {item["path"] for item in checks.web_distribution(get)} == {"/assets/test.js", "/assets/test.css"}
        assert client.get("/assets/missing.js").status_code == 404
        assert client.get("/api/v1/missing").json()["error"]["code"] == "http_error"
        assert client.get("/docs").status_code == 200
        assert "/" not in client.get("/openapi.json").json()["paths"]
        assert client.get("/api/v1/health").json()["busy"] is False


@pytest.mark.skipif(not (app.WEB_DIST / "index.html").is_file(), reason="Optional frontend is not built")
def test_compiled_web_distribution_over_loopback():
    """Exercise the actual Vite output, Uvicorn and smoke HTTP reader together."""
    async def probe():
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            config = uvicorn.Config(app.create_app(ServerSettings()), log_config=None)
            server = uvicorn.Server(config)
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        if task.done():
                            await task
                            pytest.fail("Uvicorn exited before startup")
                        await asyncio.sleep(0.01)
                http = cli.HTTP(port)
                return await asyncio.to_thread(checks.web_distribution, lambda path: http.request(
                    "GET", path, static_text=True))
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, timeout=10)

    assets = asyncio.run(probe())
    assert all(item["bytes"] > 0 for item in assets)
