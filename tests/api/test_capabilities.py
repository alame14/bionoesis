"""Capabilities are static, share query definitions, and never probe dependencies."""

from fastapi.testclient import TestClient

from api.app import create_app
from api.schemas import QueryRequest
from query_options import LANGUAGES, MODE_SOURCES, MODES
from settings import ServerSettings


def test_capabilities_share_definitions(client, pipeline):
    response = client.get("/api/v1/capabilities")
    assert response.status_code == 200, response.text
    data = response.json()
    assert [item["mode"] for item in data["modes"]] == list(MODES)
    assert {item["mode"]: tuple(item["sources"]) for item in data["modes"]} == MODE_SOURCES
    assert data["languages"] == list(LANGUAGES)
    assert data["request_schema"] == QueryRequest.model_json_schema()
    assert data["model_availability"] == "not_checked"
    assert data["max_concurrent_experiments"] == 1 and not data["queue_enabled"]
    assert data["parameter_applicability"]["limit"] == ["document", "hybrid"]
    assert data["parameter_applicability"]["question"] == list(MODES)
    assert not pipeline.get_calls and not pipeline.factory.called


def test_administrative_model_allowlist(pipeline):
    settings = ServerSettings(default_model="alternate", allowed_models=("alternate", "other"))
    pipeline.models = [{"name": "alternate"}, {"name": "other"}]
    with TestClient(create_app(settings)) as client:
        capabilities = client.get("/api/v1/capabilities").json()
        assert capabilities["default_model"] == "alternate"
        assert capabilities["allowed_models"] == ["alternate", "other"]
        response = client.post("/api/v1/query", json={"question": "Role?", "protein": "A"})
        assert response.status_code == 200, response.text
        assert pipeline.post_calls[-1][1]["json"]["model"] == "alternate"
