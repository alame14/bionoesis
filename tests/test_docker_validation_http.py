"""Bound the real HTTP adapter using fake connections, not loopback sockets."""

import json
import socket
from unittest.mock import Mock

import pytest

from docker_validation_helpers import cli, runtime


@pytest.fixture
def connection(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("Real network in HTTP adapter test")
    monkeypatch.setattr(socket, "socket", forbidden)
    response = Mock(status=200)
    response.length = None
    response.isclosed.return_value = False
    response.getheader.return_value = "application/json"
    response.read1.side_effect = [b'{"ok":true}', b""]
    conn = Mock()
    conn.getresponse.return_value = response
    monkeypatch.setattr(cli.http.client, "HTTPConnection", lambda *a, **k: conn)
    return conn, response


def test_connection_and_stdin_data_not_shell_interpolated(connection):
    conn, response = connection
    http = cli.HTTP(8000)
    assert http.request("POST", "/api/v1/query", {"question": "; no shell"})["body"] == {"ok": True}
    conn.connect.assert_called_once()
    assert json.loads(conn.request.call_args.kwargs["body"])["question"] == "; no shell"
    conn.close.assert_called_once()


def test_launch_gate_runs_after_connect_but_before_post(connection):
    conn, response = connection
    def refuse():
        assert conn.connect.called
        assert not conn.request.called
        raise runtime.NotLaunched("Synthetic late memory refusal")
    http = cli.HTTP(8000)
    with pytest.raises(runtime.NotLaunched):
        http.request("POST", "/api/v1/query", {}, before_send=refuse)
    assert http.sent is False
    conn.close.assert_called_once()


def test_inference_transport_failure_not_retried(connection):
    conn, response = connection
    conn.getresponse.side_effect = ConnectionError("Synthetic lost reply")
    http = cli.HTTP(8000)
    with pytest.raises(ConnectionError):
        http.request("POST", "/api/v1/query", {})
    assert conn.request.call_count == 1 and http.sent is True


def test_stream_same_batch_does_not_invent_progressive_timing(connection):
    conn, response = connection
    response.getheader.return_value = "application/x-ndjson"
    response.read1.side_effect = [b'{"type":"chunk"}\n{"type":"completed"}\n', b""]
    value = cli.HTTP(8000).request("POST", "/api/v1/query/stream", {}, streaming=True)
    assert value["records"][0]["received_monotonic"] == value["records"][1]["received_monotonic"]


def test_unterminated_stream_line_refused(connection):
    conn, response = connection
    response.read1.side_effect = [b'{"type":"chunk"}', b""]
    with pytest.raises(ValueError, match="Unterminated"):
        cli.HTTP(8000).request("POST", "/api/v1/query/stream", {}, streaming=True)


def test_abort_shuts_down_response_owned_socket_even_after_detach(connection):
    conn, response = connection
    http = cli.HTTP(8000)
    http.connection, http.active_socket = conn, conn.sock
    sock = conn.sock
    conn.sock = None
    http.abort()
    sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
    conn.close.assert_called_once()
