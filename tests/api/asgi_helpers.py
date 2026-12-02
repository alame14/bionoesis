"""Direct ASGI connections for incremental output and deterministic disconnects."""

import asyncio
import json


class ASGIConnection:
    def __init__(self, app, path, body=None, *, method="POST", send_hook=None, spec_version="2.4"):
        self.app, self.path, self.body = app, path, body
        self.method, self.send_hook, self.spec_version = method, send_hook, spec_version
        self.messages = []
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()
        self.task = None

    async def start(self):
        raw = json.dumps(self.body, ensure_ascii=False).encode("utf-8") if self.body is not None else b""
        self.incoming.put_nowait({"type": "http.request", "body": raw, "more_body": False})
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": self.spec_version},
                 "http_version": "1.1", "method": self.method, "scheme": "http", "path": self.path,
                 "raw_path": self.path.encode(), "query_string": b"", "root_path": "",
                 "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())],
                 "client": ("127.0.0.1", 12345), "server": ("127.0.0.1", 8000)}

        async def send(message):
            if self.send_hook is not None:
                await self.send_hook(message)
            self.messages.append(message)
            self.outgoing.put_nowait(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                # Like Uvicorn/TestClient, receive() can report disconnect after a
                # normally completed response, without an actual client abort.
                self.incoming.put_nowait({"type": "http.disconnect"})

        self.task = asyncio.create_task(self.app(scope, self.incoming.get, send))
        return self

    async def next_event(self):
        while True:
            message = await asyncio.wait_for(self.outgoing.get(), 5)
            if message["type"] == "http.response.body" and message.get("body"):
                # The adapter writes exactly one complete NDJSON line per ASGI send.
                return json.loads(message["body"])

    async def finish(self):
        await asyncio.wait_for(asyncio.shield(self.task), 5)
        return self

    async def disconnect(self):
        self.incoming.put_nowait({"type": "http.disconnect"})
        await self.finish()

    @property
    def status(self):
        return next(message["status"] for message in self.messages if message["type"] == "http.response.start")

    @property
    def content(self):
        return b"".join(message.get("body", b"") for message in self.messages if message["type"] == "http.response.body")

    @property
    def events(self):
        return [json.loads(line) for line in self.content.splitlines()]
