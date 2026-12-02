"""Exercise the installed launcher's SIGTERM lifecycle using local simulated work."""

from concurrent.futures import ThreadPoolExecutor
import http.client
import os
from pathlib import Path
from queue import Empty, Queue
import signal
import socket
import subprocess
import sys
from threading import Thread

import pytest


@pytest.mark.parametrize("policy,stream,output", [
    ("default", False, "normal"), ("launcher", False, "normal"),
    ("launcher", True, "normal"), ("launcher", True, "blocked"),
])
def test_sigterm_drains_http_then_waits_for_worker_cleanup(tmp_path, policy, stream, output):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    env = {key: value for key, value in os.environ.items() if not key.startswith("BIONOESIS_")}
    env.update(BIONOESIS_PORT=str(port), BIONOESIS_CACHE_DIR=str(tmp_path / "cache"),
               BIONOESIS_LOG_FILE=str(tmp_path / "server.log"))
    lines, observed = Queue(), []
    process = subprocess.Popen([sys.executable, str(Path(__file__).with_name("shutdown_server.py")), policy, output],
                               cwd=Path(__file__).resolve().parents[2], env=env,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True)

    def collect():
        for line in process.stdout:
            line = line.strip()
            if line.startswith("ready ") or line in {
                    "worker_started", "cancellation_requested", "cache_closed", "handlers_closed",
                    "send_blocked", "send_cancelled"}:
                lines.put(line)

    reader = Thread(target=collect, daemon=True)
    reader.start()

    def expect(prefix, timeout=10):
        line = lines.get(timeout=timeout)
        observed.append(line)
        assert line.startswith(prefix), observed

    def request():
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            path = "/api/v1/query/stream" if stream else "/api/v1/query"
            connection.request("POST", path, '{"question":"Synthetic?","protein":"X","mode":"document"}',
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            try:
                return response.status, response.read()
            except http.client.IncompleteRead as error:
                # Cancelling an open NDJSON response may end chunked HTTP without
                # its final transport chunk; that is never a successful result.
                return response.status, error.partial
        except (http.client.RemoteDisconnected, ConnectionResetError):
            return None
        finally:
            connection.close()

    try:
        expect("ready ")
        with ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(request)
            try:
                expect("worker_started")
                if output == "blocked":
                    expect("send_blocked")
                process.send_signal(signal.SIGTERM)
                if policy == "default":
                    # The installed Uvicorn default waits for active HTTP requests
                    # before entering application lifespan shutdown.
                    with pytest.raises(Empty):
                        lines.get(timeout=0.5)
                else:
                    expect("cancellation_requested")
                    if output == "blocked":
                        expect("send_cancelled")
                    assert process.poll() is None
                    assert "event=run_finished" not in (tmp_path / "server.log").read_text()
                    with pytest.raises(Empty):
                        lines.get(timeout=0.2)
            finally:
                process.stdin.write("release\n")
                process.stdin.flush()
            received = response.result(timeout=10)
            if stream and policy == "launcher":
                assert received is not None and received[0] == 200
                assert b'"type":"started"' in received[1]
                assert b'"type":"completed"' not in received[1]
        process.wait(timeout=10)
        reader.join(timeout=2)
        while not lines.empty():
            observed.append(lines.get_nowait())
        assert observed.index("cache_closed") < observed.index("handlers_closed"), observed
        if policy == "default":
            assert observed.index("cache_closed") < observed.index("cancellation_requested"), observed
        else:
            assert observed.index("cancellation_requested") < observed.index("cache_closed"), observed
        assert process.returncode in (0, -signal.SIGTERM), process.stderr.read()
        log = (tmp_path / "server.log").read_text()
        assert "event=run_finished" in log
        if policy == "launcher":
            assert "error_type=ExecutionCancelled" in log
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        process.stdin.close()
        process.stdout.close()
        process.stderr.close()
