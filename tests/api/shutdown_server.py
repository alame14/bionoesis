"""Local launcher probe with real Uvicorn and SQLite, but no external services."""

import asyncio
import logging
from pathlib import Path
import sys
from threading import Event, Lock, Thread, get_ident

import requests
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import api.app
from api.transport import ExperimentResponse
import application
import document
import server
from cache import LocalCache
from execution import RunControl

release = Event()
owner = []
cancel_lock = Lock()


def no_network(*args, **kwargs):
    raise AssertionError("External requests are forbidden in the shutdown probe")


def release_work():
    sys.stdin.readline()
    release.set()


def work(*args, cache, metrics, **kwargs):
    owner.append(get_ident())
    cache.put("shutdown_probe", {"id": 1}, b"synthetic")
    assert cache.connection is not None
    print("worker_started", flush=True)
    if sys.argv[2] == "blocked":
        metrics.progress("synthetic_block", "started")
    assert release.wait(20), "Parent did not release simulated blocking work"
    return None, []


original_cancel = RunControl.cancel
original_close = LocalCache.close
original_logging_close = api.app.close_logging
original_startup = uvicorn.Server.startup
original_run = uvicorn.run
original_event = ExperimentResponse._event


def cancel(control):
    with cancel_lock:
        if not control.cancelled:
            print("cancellation_requested", flush=True)
        original_cancel(control)


def close(cache):
    assert get_ident() == owner[0]
    assert logging.getLogger("bionoesis").handlers
    original_close(cache)
    print("cache_closed", flush=True)


def close_logging(configuration):
    original_logging_close(configuration)
    print("handlers_closed", flush=True)


async def startup(instance, sockets=None):
    await original_startup(instance, sockets=sockets)
    print("ready " + uvicorn.__version__, flush=True)


async def event(response, send, kind, data):
    if kind == "progress" and data["stage"] == "synthetic_block":
        print("send_blocked", flush=True)
        try:
            await asyncio.Event().wait()
        finally:
            print("send_cancelled", flush=True)
    await original_event(response, send, kind, data)


def run(*args, **kwargs):
    if sys.argv[1] == "default":
        kwargs.pop("timeout_graceful_shutdown", None)
    original_run(*args, **kwargs)


requests.sessions.Session.request = no_network
application.preflight = lambda options, metrics: None
document.answer_document = work
RunControl.cancel = cancel
LocalCache.close = close
api.app.close_logging = close_logging
uvicorn.Server.startup = startup
uvicorn.run = run
ExperimentResponse._event = event
Thread(target=release_work, daemon=True).start()
server.main([])
