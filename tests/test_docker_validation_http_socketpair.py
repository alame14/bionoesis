"""Exercise genuine stdlib HTTP framing over AF_UNIX pairs, never a service.

Only connect() selects the paired transport (TCP_NODELAY has no meaning here).
Request serialization, getresponse(), HTTPResponse, read1() and closure are real.
No HTTP parser, response or socket operation is replaced by a Mock.
"""

from http import client as stdlib_http
import json
import socket
import threading
import time

import pytest

from docker_validation_helpers import cli, runtime


@pytest.fixture
def paired_http():
    sockets = []

    def create(wire=b"", eof=True):
        client, peer = socket.socketpair()
        sockets.extend((client, peer))
        peer.settimeout(2)
        connections = []

        class PairedConnection(stdlib_http.HTTPConnection):
            def connect(self):
                self.sock = client
                self.sock.settimeout(self.timeout)

        def factory(*args, **kwargs):
            connection = PairedConnection(*args, **kwargs)
            connections.append(connection)
            return connection

        if wire:
            peer.sendall(wire)
        if eof:
            # Keep the read half open so the genuine client can send its request
            # even when the complete synthetic reply is already waiting.
            peer.shutdown(socket.SHUT_WR)
        return cli.HTTP(8000, connection_factory=factory), peer, client, connections

    yield create
    for sock in sockets:
        sock.close()


def response(payload=b'{"ok":true}', *, close=False, length=True, status=200):
    headers = [f"HTTP/1.1 {status} Synthetic\r\n".encode(), b"Content-Type: application/json\r\n"]
    if close:
        headers.append(b"Connection: close\r\n")
    if length:
        headers.append(f"Content-Length: {len(payload)}\r\n".encode())
    return b"".join(headers) + b"\r\n" + payload


def chunked(parts, *, terminal=b"0\r\n\r\n", media=b"application/json"):
    return (b"HTTP/1.1 200 OK\r\nConnection: close\r\nTransfer-Encoding: chunked\r\nContent-Type: "
            + media + b"\r\n\r\n"
            + b"".join(f"{len(part):x}\r\n".encode() + part + b"\r\n" for part in parts) + terminal)


@pytest.mark.parametrize("close", [False, True])
@pytest.mark.parametrize("peer_eof", [False, True])
def test_complete_content_length_does_not_touch_closed_descriptor(paired_http, close, peer_eof):
    http, peer, client, connections = paired_http(response(close=close), eof=peer_eof)
    value = http.request("GET", "/api/v1/health", timeout=1)
    assert value["body"] == {"ok": True}
    assert value["raw"] == '{"ok":true}'
    assert http.partial["complete"] is True
    assert http.partial["received_bytes"] == http.partial["expected_bytes"] == 11
    assert client.fileno() == -1 and http.connection is None
    assert len(connections) == 1 and isinstance(connections[0], stdlib_http.HTTPConnection)


def test_close_delimited_json_completes_at_peer_eof(paired_http):
    http, peer, client, connections = paired_http(response(close=True, length=False))
    assert http.request("GET", "/api/v1/health")["body"] == {"ok": True}
    assert http.partial["expected_bytes"] is None and http.partial["complete"] is True
    assert client.fileno() == -1


def test_web_probe_preserves_framing_without_json_decoding(paired_http):
    http, *_ = paired_http(response(b"<html/>"))
    assert http.request("GET", "/", static_text=True)["raw"] == "<html/>"
    assert http.partial["complete"]


@pytest.mark.parametrize("status", [200, 204])
def test_empty_framed_response_is_not_a_premature_close(paired_http, status):
    http, peer, client, connections = paired_http(response(b"", close=True, status=status), eof=False)
    value = http.request("GET", "/api/v1/health")
    assert value["status"] == status and value["body"] is None and value["raw"] == ""
    assert http.partial["complete"] is True and http.partial["received_bytes"] == 0
    assert client.fileno() == -1


def test_close_before_status_line_is_premature(paired_http):
    http, peer, client, connections = paired_http()
    with pytest.raises(stdlib_http.RemoteDisconnected):
        http.request("GET", "/api/v1/health")
    assert http.partial["status"] is None and http.partial["complete"] is False
    assert client.fileno() == -1 and len(connections) == 1


@pytest.mark.parametrize("received", [b"", b'{"ok":true}', b'{"text":"\xc3'])
def test_truncated_content_length_rejected_even_when_json_is_valid(paired_http, received):
    wire = b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 100\r\n\r\n" + received
    http, peer, client, connections = paired_http(wire)
    with pytest.raises(stdlib_http.IncompleteRead) as error:
        http.request("POST", "/api/v1/query", {"question": "Synthetic"})
    assert error.value.partial == received
    assert http.partial["raw_hex"] == received.hex()
    assert http.partial["received_bytes"] == len(received) and http.partial["complete"] is False
    assert client.fileno() == -1 and len(connections) == 1  # Never replay a POST.


@pytest.mark.parametrize("terminal", [b"0\r\n\r\n", b"0\r\nX-Synthetic: yes\r\n\r\n"])
def test_chunked_json_and_trailers_complete_without_peer_eof(paired_http, terminal):
    http, peer, client, connections = paired_http(chunked([b'{"ok":', b'true}'], terminal=terminal), eof=False)
    assert http.request("GET", "/api/v1/health")["body"] == {"ok": True}
    assert http.partial["complete"] is True and client.fileno() == -1


@pytest.mark.parametrize("terminal", [b"", b"0\r\n", b"0\r\nX-Synthetic: yes\r\n"])
def test_chunked_missing_terminator_or_trailer_end_is_truncated(paired_http, terminal):
    http, peer, client, connections = paired_http(chunked([b'{"ok":true}'], terminal=terminal))
    with pytest.raises(stdlib_http.IncompleteRead):
        http.request("POST", "/api/v1/query", {})
    assert http.partial["raw"] == '{"ok":true}' and http.partial["complete"] is False
    assert client.fileno() == -1 and len(connections) == 1


def test_truncated_chunk_payload_preserves_received_prefix(paired_http):
    http, peer, client, connections = paired_http(
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\na\r\n{}")
    with pytest.raises(stdlib_http.IncompleteRead):
        http.request("POST", "/api/v1/query", {})
    assert http.partial["raw_hex"] == b"{}".hex() and http.partial["complete"] is False
    assert client.fileno() == -1


@pytest.mark.parametrize("framing", ["length", "chunked"])
def test_ndjson_with_split_utf8_reconstructs_events(paired_http, framing):
    events = [{"type": "chunk", "data": {"text": " é🧬\n "}}, {"type": "completed", "data": {}}]
    payload = b"".join(json.dumps(event, ensure_ascii=False).encode() + b"\n" for event in events)
    if framing == "chunked":
        wire = chunked([payload[index:index + 3] for index in range(0, len(payload), 3)], media=b"application/x-ndjson")
    else:
        wire = response(payload, close=True).replace(b"application/json", b"application/x-ndjson")
    http, peer, client, connections = paired_http(wire, eof=False)
    value = http.request("POST", "/api/v1/query/stream", {}, streaming=True)
    assert [row["event"] for row in value["records"]] == events
    assert value["raw"] == payload.decode() and value["body"] is None
    assert http.partial["complete"] is True and client.fileno() == -1
    assert len(connections) == 1


def test_framed_ndjson_without_final_newline_is_not_complete_protocol(paired_http):
    payload = b'{"type":"completed"}'
    http, peer, client, connections = paired_http(response(payload, close=True), eof=False)
    with pytest.raises(ValueError, match="Unterminated NDJSON"):
        http.request("POST", "/api/v1/query/stream", {}, streaming=True)
    assert http.partial["complete"] is True  # HTTP complete, NDJSON invalid.
    assert http.partial["raw_hex"] == payload.hex() and client.fileno() == -1


def test_safety_interruption_preserves_partial_ndjson_without_replay(paired_http):
    prefix = b'{"type":"chunk","data":{"text":"prefix"}}\n'
    wire = b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n" + prefix
    http, peer, client, connections = paired_http(wire, eof=False)
    def check():
        if http.partial and http.partial["records"]:
            raise runtime.SafetyStop("Synthetic interruption")
    with pytest.raises(runtime.SafetyStop, match="Synthetic interruption"):
        http.request("POST", "/api/v1/query/stream", {}, streaming=True, check=check)
    assert http.partial["raw_hex"] == prefix.hex() and not http.partial["complete"]
    assert http.partial["records"][0]["event"]["data"]["text"] == "prefix"
    assert client.fileno() == -1 and len(connections) == 1


@pytest.mark.parametrize("close", [False, True])
def test_abort_wakes_a_blocking_stdlib_body_read(paired_http, close):
    prefix = b'{"type":"chunk"}\n'
    wire = b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n"
    if close:
        wire += b"Connection: close\r\n"
    http, peer, client, connections = paired_http(wire + b"\r\n" + prefix, eof=False)
    received, outcome = threading.Event(), []
    def check():
        if http.partial and http.partial["records"]:
            received.set()
    def request():
        try:
            outcome.append(http.request("POST", "/api/v1/query/stream", {}, streaming=True, check=check, timeout=2))
        except BaseException as error:
            outcome.append(error)
    thread = threading.Thread(target=request, daemon=True)
    thread.start()
    try:
        assert received.wait(1), "Client did not receive the synthetic prefix"
        http.abort()
        thread.join(timeout=1)
        assert not thread.is_alive()
        assert len(outcome) == 1 and isinstance(outcome[0], InterruptedError)
        assert http.partial["raw_hex"] == prefix.hex() and not http.partial["complete"]
        assert client.fileno() == -1 and len(connections) == 1
    finally:
        http.abort()
        thread.join(timeout=3)


def test_ndjson_is_received_before_the_peer_finishes_its_stream(paired_http):
    first, last = b'{"type":"chunk"}\n', b'{"type":"completed"}\n'
    http, peer, client, connections = paired_http(
        chunked([first], terminal=b"", media=b"application/x-ndjson"), eof=False)
    prefix_received = threading.Event()
    errors = []
    def finish():
        try:
            if not prefix_received.wait(1):
                raise AssertionError("Client buffered the prefix until completion")
            peer.sendall(f"{len(last):x}\r\n".encode() + last + b"\r\n0\r\n\r\n")
        except BaseException as error:
            errors.append(error)
    def check():
        if http.partial and http.partial["records"]:
            prefix_received.set()
    thread = threading.Thread(target=finish, daemon=True)
    thread.start()
    try:
        value = http.request("POST", "/api/v1/query/stream", {}, streaming=True, check=check, timeout=2)
        assert [row["event"]["type"] for row in value["records"]] == ["chunk", "completed"]
        assert value["records"][0]["received_monotonic"] < value["records"][1]["received_monotonic"]
        assert http.partial["complete"] is True and client.fileno() == -1
        assert len(connections) == 1
    finally:
        thread.join(timeout=2)
    assert not errors and not thread.is_alive()


@pytest.mark.parametrize("wire", [b"", b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{}",
                                b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n"])
def test_deadline_interrupts_headers_body_and_trailer_reads(paired_http, wire):
    http, peer, client, connections = paired_http(wire, eof=False)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        http.request("POST", "/api/v1/query", {}, timeout=.2)
    assert time.monotonic() - started < 2
    assert http.partial["complete"] is False and client.fileno() == -1
    assert len(connections) == 1


def test_total_deadline_not_reset_by_slow_header_trickle(paired_http):
    http, peer, client, connections = paired_http(b"HTTP/1.1 200 OK\r\n", eof=False)
    stop = threading.Event()
    def trickle():
        while not stop.wait(.02):
            try:
                peer.sendall(b"X-Synthetic: waiting\r\n")
            except OSError:
                return
    thread = threading.Thread(target=trickle, daemon=True)
    thread.start()
    try:
        started = time.monotonic()
        with pytest.raises(TimeoutError, match="Total HTTP deadline"):
            http.request("GET", "/api/v1/health", timeout=.2)
        assert time.monotonic() - started < 2
        assert not http.partial["complete"] and len(connections) == 1
    finally:
        stop.set()
        thread.join(timeout=1)


def test_ndjson_timeout_keeps_partial_records_and_does_not_retry(paired_http):
    prefix = b'{"type":"chunk","data":{"text":"prefix"}}\n'
    http, peer, client, connections = paired_http(
        b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\nContent-Length: 1000\r\n\r\n" + prefix, eof=False)
    with pytest.raises(TimeoutError):
        http.request("POST", "/api/v1/query/stream", {}, streaming=True, timeout=.2)
    assert http.partial["records"][0]["event"]["data"]["text"] == "prefix"
    assert http.partial["raw_hex"] == prefix.hex() and http.partial["complete"] is False
    assert client.fileno() == -1 and len(connections) == 1


def test_explicit_new_request_uses_new_socket_after_truncated_reply(paired_http):
    http, peer, old_client, old_connections = paired_http(
        b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{}")
    with pytest.raises(stdlib_http.IncompleteRead):
        http.request("POST", "/api/v1/query", {})
    new_http, peer, new_client, new_connections = paired_http(response(close=True), eof=False)
    http.connection_factory = new_http.connection_factory
    assert http.request("GET", "/api/v1/health")["body"] == {"ok": True}
    assert old_client.fileno() == new_client.fileno() == -1
    assert len(old_connections) == len(new_connections) == 1
