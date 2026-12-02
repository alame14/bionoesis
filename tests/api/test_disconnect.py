"""Client lifetime never substitutes for the lifetime of blocked application work."""

import asyncio
import json
from threading import Event, get_ident

import pytest
import requests

from api.app import create_app
from asgi_helpers import ASGIConnection
from cache import LocalCache
from settings import ServerSettings

BODY = {"question": "Role?", "protein": "ANXA2", "abstracts_only": True}


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("phase", ["preflight", "retrieval", "encoding", "generation_headers", "generation_body"])
def test_disconnect_keeps_capacity_until_worker_cleanup(monkeypatch, pipeline, tmp_path, stream, phase):
    entered, release = Event(), Event()
    original_get, original_post, original_close = requests.get, requests.post, LocalCache.close
    closures = []
    owner_thread = []

    def block():
        owner_thread.append(get_ident())
        entered.set()
        assert release.wait(5)

    def get(url, **kwargs):
        if (phase == "preflight" and url.endswith("/tags")) or (phase == "retrieval" and "europepmc" in url):
            block()
        return original_get(url, **kwargs)

    def post(url, **kwargs):
        if phase == "generation_headers":
            block()
        response = original_post(url, **kwargs)
        if phase == "generation_body":
            if stream:
                def lines(**kwargs):
                    yield b'{"model":"model","done":false,"response":"partial"}'
                    block()
                    yield json.dumps(pipeline.generation).encode()
                response.iter_lines.side_effect = lines
            else:
                def decode():
                    block()
                    return pipeline.generation
                response.json.side_effect = decode
        return response

    def close(cache):
        closures.append((get_ident(), cache.connection is not None))
        return original_close(cache)

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(LocalCache, "close", close)
    if phase == "encoding":
        original_encode = pipeline.factory.return_value.encode.side_effect
        def encode(*args, **kwargs):
            block()
            return original_encode(*args, **kwargs)
        pipeline.factory.return_value.encode.side_effect = encode

    async def check():
        settings = ServerSettings(log_file=tmp_path / "server.log")
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            submitted = []
            original_submit = app.state.runner.submit
            def submit(*args):
                job = original_submit(*args)
                submitted.append(job)
                return job
            monkeypatch.setattr(app.state.runner, "submit", submit)
            mode = "hybrid" if phase in ("retrieval", "encoding") else "direct"
            path = "/api/v1/query/stream" if stream else "/api/v1/query"
            connection = await ASGIConnection(app, path, {**BODY, "mode": mode}).start()
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                if stream and phase == "generation_body":
                    while (await connection.next_event())["type"] != "chunk":
                        pass
                await connection.disconnect()
                assert submitted[0][1].cancelled
                assert not submitted[0][0].done()
                assert app.state.runner.busy
                refused = await ASGIConnection(app, path, BODY).start()
                await refused.finish()
                assert refused.status == 409
                assert json.loads(refused.content)["error"]["code"] == "experiment_in_progress"
                release.set()
                response = await asyncio.wait_for(asyncio.wrap_future(submitted[0][0]), 5)
                assert response.status_code == 503
                assert json.loads(response.body)["error"]["code"] == "execution_cancelled"
                assert not app.state.runner.busy
                if phase in ("retrieval", "encoding"):
                    assert not pipeline.post_calls
                    assert closures == [(owner_thread[0], True)]
                for response in pipeline.responses:
                    response.close.assert_called_once_with()
                if phase == "encoding":
                    assert pipeline.factory.return_value.encode.call_count == 1
                if stream:
                    assert not any(event["type"] == "completed" for event in connection.events)
                else:
                    assert connection.content == b""
                # The same server can admit another experiment after actual cleanup.
                subsequent = await ASGIConnection(app, "/api/v1/query", BODY).start()
                await subsequent.finish()
                assert subsequent.status == 200
            finally:
                release.set()
                await connection.finish()
        log = settings.log_file.read_text()
        assert "event=client_disconnected" in log
        assert log.index("event=client_disconnected") < log.index("error_type=ExecutionCancelled")

    asyncio.run(check())


@pytest.mark.parametrize("stream", [False, True])
def test_normal_response_completion_is_not_logged_as_client_abort(pipeline, tmp_path, stream):
    async def check():
        path = tmp_path / "server.log"
        app = create_app(ServerSettings(log_file=path))
        async with app.router.lifespan_context(app):
            endpoint = "/api/v1/query/stream" if stream else "/api/v1/query"
            connection = await ASGIConnection(app, endpoint, BODY).start()
            await connection.finish()
            assert connection.status == 200
            if stream:
                assert connection.events[-1]["type"] == "completed"
            else:
                assert json.loads(connection.content)["result"]["status"] == "completed"
        assert "event=run_finished" in path.read_text()
        assert "event=client_disconnected" not in path.read_text()
    asyncio.run(check())


def test_simultaneous_sender_failure_and_disconnect_preserves_sender_error(monkeypatch):
    from concurrent.futures import Future
    from api.transport import ExperimentResponse
    from execution import RunControl

    async def check():
        finished = asyncio.Event()
        future, control = Future(), RunControl()
        future.set_result(None)
        response = ExperimentResponse(future, control, "synthetic-id")

        async def send_failure(*args):
            finished.set()
            raise RuntimeError("synthetic sender failure")

        async def receive():
            await finished.wait()
            return {"type": "http.disconnect"}

        monkeypatch.setattr(response, "_send", send_failure)
        with pytest.raises(RuntimeError, match="synthetic sender failure"):
            await response({}, receive, None)
        assert control.cancelled and not future.cancelled()
    asyncio.run(check())


@pytest.mark.parametrize("first_stream", [False, True])
@pytest.mark.parametrize("second_stream", [False, True])
def test_both_endpoints_share_one_admission_gate(monkeypatch, pipeline, first_stream, second_stream):
    import application
    entered, release = Event(), Event()
    original = application.answer_direct
    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)
    monkeypatch.setattr(application, "answer_direct", blocked)
    async def check():
        app = create_app(ServerSettings())
        async with app.router.lifespan_context(app):
            path = lambda stream: "/api/v1/query/stream" if stream else "/api/v1/query"
            first = await ASGIConnection(app, path(first_stream), BODY).start()
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                second = await ASGIConnection(app, path(second_stream), BODY).start()
                await second.finish()
                assert second.status == 409
                assert not pipeline.post_calls
                assert len(pipeline.get_calls) == 1
            finally:
                release.set()
                await first.finish()
            assert first.status == 200
    asyncio.run(check())


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
def test_outer_asgi_task_cancellation_does_not_cancel_worker_future(monkeypatch, pipeline, spec_version):
    entered, release = Event(), Event()
    original = requests.post
    def post(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)
    monkeypatch.setattr(requests, "post", post)
    async def check():
        app = create_app(ServerSettings())
        async with app.router.lifespan_context(app):
            submitted = []
            original_submit = app.state.runner.submit
            def submit(*args):
                job = original_submit(*args)
                submitted.append(job)
                return job
            monkeypatch.setattr(app.state.runner, "submit", submit)
            connection = await ASGIConnection(app, "/api/v1/query/stream", BODY, spec_version=spec_version).start()
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                connection.task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await connection.task
                assert not submitted[0][0].cancelled() and not submitted[0][0].done()
                assert app.state.runner.busy and submitted[0][1].cancelled
            finally:
                release.set()
                await asyncio.wait_for(asyncio.wrap_future(submitted[0][0]), 5)
    asyncio.run(check())
