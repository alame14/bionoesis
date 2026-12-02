"""ASGI disconnect ownership and a bounded thread-to-NDJSON bridge."""

import asyncio
from concurrent.futures import TimeoutError as FutureTimeout
import json
import logging
from threading import Event
import time

from pydantic import TypeAdapter
from starlette.responses import JSONResponse, Response

from api.presenters import present_error
from api.schemas import StreamEvent
from execution import OutputBlocked
from instrumentation import RunMetrics, utc_timestamp
from logging_config import LoggingFailure, experiment_logging

logger = logging.getLogger("bionoesis.api")
EVENT_ADAPTER = TypeAdapter(StreamEvent)
EVENT_TYPES = ["started", "progress", "chunk", "completed", "error"]


def stream_event_schema():
    """Describe one NDJSON record; FastAPI registers the response model definitions."""
    schema = EVENT_ADAPTER.json_schema(ref_template="#/components/schemas/{model}", mode="serialization")
    return {"type": "object", **{key: value for key, value in schema.items() if key != "$defs"}}


class NDJSONResponse(Response):
    """OpenAPI media declaration; ExperimentResponse performs actual transmission."""

    media_type = "application/x-ndjson"


class EventChannel:
    def __init__(self, settings):
        self.loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue(maxsize=settings.stream_buffer_size)
        self.timeout = settings.stream_put_timeout
        self.started = Event()

    def wait_started(self, control):
        """Do not start preflight until started has actually been sent to ASGI."""
        deadline = time.monotonic() + self.timeout
        while not self.started.wait(min(0.05, max(0, deadline - time.monotonic()))):
            control.checkpoint()
            if time.monotonic() >= deadline:
                control.cancel()
                raise OutputBlocked("Stream startup blocked")
        control.checkpoint()

    def publish(self, control, kind, data):
        control.checkpoint()
        put = self.queue.put((kind, data))
        try:
            pending = asyncio.run_coroutine_threadsafe(put, self.loop)
        except RuntimeError:
            put.close()
            raise
        deadline = time.monotonic() + self.timeout
        try:
            while True:
                control.checkpoint()
                try:
                    pending.result(timeout=min(0.05, max(0, deadline - time.monotonic())))
                    return
                except FutureTimeout:
                    if time.monotonic() >= deadline:
                        control.cancel()
                        raise OutputBlocked("Stream output blocked") from None
        finally:
            # A cancelled producer must not leave a pending queue insertion behind.
            if not pending.done():
                pending.cancel()


class ExperimentResponse(Response):
    """Own receive() while responding, without delegating thread lifetime to HTTP."""

    def __init__(self, future, control, experiment_id, *, channel=None, mode=None):
        super().__init__()
        self.future = future
        self.control = control
        self.experiment_id = experiment_id
        self.channel = channel
        self.mode = mode
        self.sequence = 0

    async def __call__(self, scope, receive, send):
        result = asyncio.wrap_future(self.future)
        result.add_done_callback(lambda completed: completed.exception() if not completed.cancelled() else None)

        async def disconnected():
            while True:
                if (await receive())["type"] == "http.disconnect":
                    return

        sender = asyncio.create_task(self._send(scope, receive, send, result))
        watcher = asyncio.create_task(disconnected())
        try:
            done, _ = await asyncio.wait((sender, watcher), return_when=asyncio.FIRST_COMPLETED)
            if sender in done:
                # ASGI may report disconnect after normal response completion.
                # Prefer the sender's outcome when both tasks finish together.
                await sender
            else:
                await watcher
                self.control.cancel()
                try:
                    with experiment_logging(self.experiment_id):
                        logger.info("event=client_disconnected")
                except LoggingFailure:
                    pass
        finally:
            # Cancellation never cancels the concurrent Future or releases admission.
            self.control.cancel()
            for task in (sender, watcher):
                if not task.done():
                    task.cancel()
            await asyncio.gather(sender, watcher, return_exceptions=True)

    async def _send(self, scope, receive, send, result):
        if self.channel is None:
            response = await self._response(result)
            await response(scope, receive, send)
            return
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/x-ndjson"),
                                (b"cache-control", b"no-store"), (b"x-accel-buffering", b"no")]})
        await self._event(send, "started", {"mode": self.mode})
        self.channel.started.set()
        while True:
            if not self.channel.queue.empty():
                kind, data = self.channel.queue.get_nowait()
                await self._event(send, kind, data)
                continue
            if result.done():
                break
            pending = asyncio.create_task(self.channel.queue.get())
            try:
                done, _ = await asyncio.wait((pending, result), return_when=asyncio.FIRST_COMPLETED)
                if pending.done():
                    kind, data = pending.result()
                    await self._event(send, kind, data)
            finally:
                if not pending.done():
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        response = await self._response(result)
        data = json.loads(response.body)
        if response.status_code >= 400:
            await self._event(send, "error", {**data, "http_status": response.status_code})
        else:
            await self._event(send, "completed", data)
        await send({"type": "http.response.body", "body": b"", "more_body": False})

    async def _response(self, result):
        try:
            return await asyncio.shield(result)
        except Exception as error:
            # Worker-finalization failures also need a safe terminal representation.
            status, body = present_error(error, RunMetrics(), self.experiment_id)
            return JSONResponse(body.model_dump(mode="json"), status_code=status)

    async def _event(self, send, kind, data):
        self.sequence += 1
        event = EVENT_ADAPTER.validate_python({
            "type": kind, "experiment_id": self.experiment_id, "sequence": self.sequence,
            "timestamp": utc_timestamp(), "data": data})
        # Strict JSON serialization rejects nonfinite numbers even in source evidence.
        body = (json.dumps(event.model_dump(mode="json"), ensure_ascii=False,
                           allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")
        await send({"type": "http.response.body", "body": body, "more_body": True})
