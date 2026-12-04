"""Execute the exact stdin schema probe in-process, without a Docker process."""

from contextlib import redirect_stdout
import io
import json

import pytest

from docker_validation_helpers import checks


def probe(monkeypatch, kind, values):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"kind": kind, "values": values})))
    output = io.StringIO()
    with redirect_stdout(output):
        exec(compile(checks.SCHEMA_PROBE, "<fixed-container-schema-probe>", "exec"), {})
    return json.loads(output.getvalue())


def test_real_public_schemas_and_stream_type_adapter(monkeypatch, client):
    body = {"question": "Role?", "protein": "ANXA2", "mode": "hybrid", "abstracts_only": True}
    response = client.post("/api/v1/query", json=body)
    assert response.status_code == 200
    assert probe(monkeypatch, "result", [response.json()]) == {"validated": 1}
    capabilities = client.get("/api/v1/capabilities").json()
    assert probe(monkeypatch, "capabilities", [capabilities]) == {"validated": 1}
    error = client.post("/api/v1/query", json={"question": ""}).json()
    assert probe(monkeypatch, "error", [error]) == {"validated": 1}
    events = [json.loads(line) for line in client.post("/api/v1/query/stream", json=body).content.splitlines()]
    assert probe(monkeypatch, "event", events) == {"validated": len(events)}


def test_projection_does_not_silently_hide_unknown_fields(monkeypatch, client):
    response = client.post("/api/v1/query", json={"question": "Role?", "protein": "ANXA2"}).json()
    response["result"]["configuration"]["generation"]["private"] = "secret"
    with pytest.raises(ValueError, match="projection"):
        probe(monkeypatch, "result", [response])
