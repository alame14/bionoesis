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
