"""Independent contract, stream, cache and identity checks using synthetic data."""

import copy

import pytest

from docker_validation_helpers import IDENTITY, MODEL, checks, events, result


@pytest.mark.parametrize("value", ['{"x":NaN}', '{"x":Infinity}', '{"x":1,"x":2}'])
def test_nonstandard_json_rejected(value):
    with pytest.raises(ValueError):
        checks.decode(value)


@pytest.mark.parametrize("url", ["http://user:pass@host.docker.internal:11434/api/generate",
                                 "http://example.org:11434/api/generate", "https://host.docker.internal:11434/api/generate",
                                 "http://host.docker.internal:11434/api/generate?secret=yes"])
def test_only_reviewed_host_endpoint(url):
    with pytest.raises(ValueError):
        checks.local_url(url)


def test_model_requires_digest_not_name_only():
    assert checks.model_identity([IDENTITY], MODEL) == IDENTITY
    with pytest.raises(ValueError):
        checks.model_identity([{"name": MODEL}], MODEL)
    with pytest.raises(ValueError):
        checks.model_identity([IDENTITY, IDENTITY], MODEL)


@pytest.mark.parametrize("mode", ["direct", "graph", "document", "hybrid"])
def test_representative_result(mode):
    envelope = result(mode)
    request = {"mode": mode, "question": envelope["result"]["question"], "protein": "ANXA2", "model": MODEL}
    assert checks.result(envelope, request)["mode"] == mode


@pytest.mark.parametrize("mutation", ["empty", "no_evidence", "private", "degraded", "missing_source"])
def test_insufficient_or_private_result_not_promoted_to_success(mutation):
    envelope = result()
    body = envelope["result"]
    if mutation == "empty":
        body["answer"] = ""
    elif mutation == "no_evidence":
        body["status"] = "no_evidence"
    elif mutation == "private":
        body["private"] = "/data/cache"
    elif mutation == "degraded":
        body["degradation"]["active"] = True
    else:
        body["retrieval"]["documentary"] = []
    with pytest.raises(ValueError):
        checks.result(envelope, {"mode": "hybrid", "question": body["question"], "protein": "ANXA2", "model": MODEL})


@pytest.mark.parametrize("mutation", ["sequence", "terminal", "uuid", "answer", "none"])
def test_ndjson_invariants(mutation):
    envelope = result(warm=True, streamed=True)
    records = events(envelope)
    if mutation == "sequence":
        records[1]["event"]["sequence"] = 42
    elif mutation == "terminal":
        records.pop()
    elif mutation == "uuid":
        records[1]["event"]["experiment_id"] = "other"
    elif mutation == "answer":
        records[2]["event"]["data"]["text"] = "changed"
    request = {"mode": "hybrid", "question": envelope["result"]["question"], "protein": "ANXA2", "model": MODEL}
    if mutation == "none":
        checks.stream(records, request)
    else:
        with pytest.raises(ValueError):
            checks.stream(records, request)


def test_effective_warm_reuse_not_just_volume_presence():
    baseline, warm = result()["result"], result(warm=True)["result"]
    checks.cache_reuse(baseline, warm)
    warm["metrics"]["cache"]["avoided"]["http_requests"] = 0
    with pytest.raises(ValueError, match="reuse"):
        checks.cache_reuse(baseline, warm)


def test_persistence_requires_nonempty_unchanged_integrity_and_new_container():
    before = {"container": "old", "volumes": {"v": "same"}, "e5": {"digest": "same"},
              "sqlite": {"rows": [{"payload_valid": True}], "quick_check": "ok", "application_id": 0x424E4F45, "format_version": 1}}
    after = copy.deepcopy(before)
    after["container"] = "new"
    checks.persistence(before, after)
    after["sqlite"]["rows"][0]["payload_valid"] = False
    with pytest.raises(ValueError):
        checks.persistence(before, after)


@pytest.mark.parametrize("asset,mime,body", [
    ("./assets/test.js", "text/javascript", "export {}"),
    ("//other/assets/test.js", "text/javascript", "export {}"),
    ("./assets/../test.js", "text/javascript", "export {}"),
    ("./assets/test.js", "text/html", "<html>"),
    ("./assets/test.js", "text/javascript", "<html>"),
])
def test_web_assets_use_local_build_outputs(asset, mime, body):
    def get(path):
        if path == "/":
            return {"status": 200, "content_type": "text/html", "raw": '<div id="root"></div>'
                    f'<script type="module" src="{asset}"></script><link rel="stylesheet" href="./assets/test.css">'}
        assert path in ("/assets/test.js", "/assets/test.css")
        return {"status": 200, "content_type": mime if path.endswith(".js") else "text/css", "raw": body}
    if asset == "./assets/test.js" and mime == "text/javascript" and body == "export {}":
        assert len(checks.web_distribution(get)) == 2
    else:
        with pytest.raises(ValueError):
            checks.web_distribution(get)
