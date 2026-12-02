"""OpenAPI is constructed offline and describes actual request/response contracts."""


def test_openapi_contract(client, pipeline):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["version"] == "0.1.2"
    for path in ("health", "capabilities", "query"):
        assert "/api/v1/" + path in schema["paths"]
    query = schema["paths"]["/api/v1/query"]["post"]
    assert set(query["responses"]) == {"200", "409", "422", "500", "502", "503", "504"}
    assert query["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("QueryResponse")
    assert query["responses"]["422"]["content"]["application/json"]["schema"]["$ref"].endswith("ErrorResponse")
    request = schema["components"]["schemas"]["QueryRequest"]
    assert request["additionalProperties"] is False
    assert request["properties"]["max_tokens"]["maximum"] == 4096
    assert "directory" not in schema["components"]["schemas"]["CacheConfiguration"]["properties"]
    assert not pipeline.get_calls


def test_stream_openapi_documents_ndjson_event_union_and_json_admission_errors(client):
    schema = client.get("/openapi.json").json()
    stream = schema["paths"]["/api/v1/query/stream"]["post"]
    assert "application/x-ndjson" in stream["responses"]["200"]["content"]
    events = stream["responses"]["200"]["content"]["application/x-ndjson"]["schema"]
    assert len(events["oneOf"]) == 5
    assert events["discriminator"]["propertyName"] == "type"
    for code in ("409", "422", "503"):
        assert set(stream["responses"][code]["content"]) == {"application/json"}
    assert schema["components"]["schemas"]["CompletedEvent"]["properties"]["data"]["$ref"].endswith("QueryResponse")
