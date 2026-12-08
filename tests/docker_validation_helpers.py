"""Synthetic container-validation boundaries; never contact Docker or services."""

import copy
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import docker_validation as cli
import docker_validation_checks as checks
import docker_validation_runtime as runtime

MODEL = "qwen3.5:2b"
REVISION = "a" * 40
IDENTITY = {"name": MODEL, "digest": "b" * 64}


def result(mode="hybrid", warm=False, streamed=False):
    references = []
    retrieval = {"structured": [], "documentary": []}
    for kind, source in (("structured", "UniProt"), ("documentary", "Europe PMC")):
        used = mode in (("graph", "hybrid") if kind == "structured" else ("document", "hybrid"))
        if used:
            references.append({"source": source, "id": kind, "provenance": [{"content_sha256": "c" * 64, "fetched_at": "2026-01-01T00:00:00+00:00"}]})
            retrieval[kind] = [{"reference_id": kind, "text": "evidence", "score": .8}] if kind == "documentary" else [{"reference_id": kind}]
    body = {"schema_version": "1.0", "experiment_id": str(uuid4()), "timestamp": "2026-01-01T00:00:00+00:00",
            "question": cli.QUESTION, "protein": {"input": "ANXA2"}, "mode": mode, "status": "completed",
            "answer": " Exact é🧬\n ", "configuration": {"generation": {"stream": streamed}},
            "models": {"generation": {"requested": MODEL}, "embeddings": {"revision": REVISION,
                "loaded": not warm, "provenance": {"vectors_reused_without_loading": warm}}},
            "retrieval": retrieval, "references": references, "degradation": {"active": False},
            "metrics": {"generation": {"eval_count": 4}, "pipeline_duration_seconds": 1., "cache": {
                "avoided": {k: int(warm) for k in ("http_requests", "passage_encodings", "query_encodings", "embedding_model_loads")},
                "counters": {"sources": {"write_written": 1}}}}}
    return {"api_version": "1", "delivery": {"provider": "live"}, "result": body}


def events(envelope):
    ident = envelope["result"]["experiment_id"]
    rows = [("started", {"mode": "hybrid"}), ("progress", {"stage": "preflight", "state": "started"}),
            ("chunk", {"text": envelope["result"]["answer"]}), ("completed", envelope)]
    return [{"received_at": runtime.now(), "received_monotonic": float(i), "event": {
        "type": kind, "experiment_id": ident, "sequence": i + 1, "data": data,
        "event_schema_version": "1.0", "timestamp": runtime.now()}}
            for i, (kind, data) in enumerate(rows)]


class SilentMemory(runtime.Memory):
    def __init__(self, evidence, protect):
        super().__init__(evidence, protect, measure=lambda: {"available": 10 * runtime.GIB})

    def start(self):
        pass


class FakeDocker:
    instances = []
    model_digest = IDENTITY["digest"]
    fail_query = None
    prepared = True
    image_ids = {"runtime": "runtime", "tests": "tests"}

    def __init__(self, workspace, evidence, url, revision):
        self.workspace, self.data, self.evidence = workspace, workspace.data, evidence
        self.prefix = ["docker", "compose", "--project-name", self.data["project"]]
        self.port = 8000
        self.calls = []
        self.rows = copy.deepcopy(self.data.get("fake_rows", []))
        self.envelopes = []
        self.abort = lambda: None
        self.stopped_at = None
        self.before_costly = lambda: None
        self.__class__.instances.append(self)

    def register(self):
        self.data["registered"] = True

    def config(self):
        return {"synthetic": True}

    def images(self, inputs, build, full, before_build):
        for role in ("runtime", "tests") if full else ("runtime",):
            self.calls.append("verify-image-" + role)
            known = self.data["images"].get(role)
            if known:
                checks.require(known["id"] == self.image_ids[role], "Effective image identity changed")
            else:
                self.data["images"][role] = {"id": self.image_ids[role], "inputs": inputs[role]}

    def start_job(self, service):
        self.calls.append(service)
        if service == "prepare-e5":
            self.prepared = True

    def start_api(self):
        self.ident = uuid4().hex
        self.data["containers"] = {self.ident: {"Id": self.ident}}
        if not self.data["volumes"]:
            self.data["volumes"] = {"cache": {"Name": "synthetic", "CreatedAt": "stable"}}
        self.before_costly()
        self.calls.append("start")

    def service(self, service):
        return {"State": {"Running": True}}

    def api(self):
        if not self.data["containers"]:
            raise ValueError("API absent")
        return {"Id": next(iter(self.data["containers"])), "State": {"Health": {"Status": "healthy"}}}

    def inspect(self, kind, ident):
        return {"Config": {"Labels": {"com.docker.compose.service": "api"}}}

    def probe(self, program, data=None, timeout=30):
        if program == checks.SCHEMA_PROBE:
            self.calls.append("schema-" + data["kind"])
            return {"validated": len(data["values"])}
        if program == checks.OLLAMA_PROBE:
            self.calls.append("ollama-" + data["action"])
            if data["action"] == "tags":
                return {"models": [{"name": MODEL, "digest": self.model_digest}]}
            if data["action"] == "unload":
                return {"done": True}
            return {"models": []}
        if program == checks.E5_PROBE:
            return {"empty": not self.prepared, "manifest": {"revision": REVISION}, "manifest_sha256": "e" * 64}
        if program == checks.STORAGE_PROBE:
            return {"exists": bool(self.rows), "rows": self.rows, "quick_check": "ok" if self.rows else None,
                    "application_id": 0x424E4F45 if self.rows else None, "format_version": 1 if self.rows else None}
        if program == checks.SENSOR_PROBE:
            return {"python_rss": [{"rss_bytes": 100}], "cgroup": {"memory.current": "100"}}
        raise AssertionError("Unknown fixed probe")

    def logs(self):
        return "\n".join("experiment_id=" + e["result"]["experiment_id"] + " " + event for e in self.envelopes
                         for event in ("event=run_started", "event=generation_finished", "event=pipeline_finished outcome=returned",
                                       "event=run_finished outcome=returned"))

    def stop(self):
        self.calls.append("stop")
        return [{"cooperative": True}]

    def down(self):
        self.calls.append("down")
        self.data["containers"] = {}
        self.data["fake_rows"] = self.rows

    def protect(self):
        self.calls.append("protect")
        self.protection_reports = [{"attempted": True, "state_confirmed": True, "running": False}]

    def run(self, args, **kwargs):
        return subprocess.CompletedProcess(args, 0, "{}", "")


class FakeHTTP:
    def __init__(self, port):
        self.ops = FakeDocker.instances[-1]

    def abort(self):
        pass

    def request(self, method, path, body=None, streaming=False, **kwargs):
        ops = self.ops
        response = {"status": 200, "content_type": "application/json", "seconds": .1, "records": [], "raw": ""}
        if path == "/api/v1/health":
            value = {"status": "ok", "version": "synthetic-version", "busy": False}
        elif path == "/api/v1/capabilities":
            value = {"software_version": "synthetic-version", "api_version": "1", "result_schema_version": "1.0",
                     "modes": [{"mode": mode} for mode in ("direct", "graph", "document", "hybrid")],
                     "max_concurrent_experiments": 1, "queue_enabled": False, "model_availability": "not_checked",
                     "streaming": {"available": True, "media_type": "application/x-ndjson"},
                     "default_model": MODEL, "allowed_models": [MODEL]}
        elif path == "/openapi.json":
            value = {"info": {"version": "synthetic-version"}, "paths": {p: {} for p in (
                "/api/v1/health", "/api/v1/capabilities", "/api/v1/query", "/api/v1/query/stream")}}
            value["paths"]["/api/v1/query/stream"] = {"post": {"responses": {"200": {"content": {"application/x-ndjson": {}}}}}}
        elif path == "/":
            return {**response, "content_type": "text/html", "raw": '<div id="root"></div>'
                    '<script type="module" src="./assets/test.js"></script><link rel="stylesheet" href="./assets/test.css">'}
        elif path in ("/assets/test.js", "/assets/test.css"):
            return {**response, "content_type": "text/css" if path.endswith(".css") else "text/javascript", "raw": "/* test */"}
        elif body.get("question") == "":
            response["status"] = 422
            value = {"experiment_id": None, "error": {"code": "invalid_request"}}
        else:
            ops.calls.append("query-" + body["mode"] + ("-stream" if streaming else ""))
            if ops.fail_query == body["mode"]:
                raise ConnectionError("Synthetic lost inference connection")
            value = result(body["mode"], warm=bool(ops.rows), streamed=streaming)
            ops.rows = [{"payload_valid": True, "digest": "f" * 64}]
            ops.envelopes.append(value)
            if streaming:
                response.update(content_type="application/x-ndjson", records=events(value))
                value = None
        response["body"] = value
        return response


def args(profile="full", **changes):
    values = vars(cli.parser().parse_args([profile]))
    values.update(ollama_url=cli.DEFAULT_URL, e5_revision=REVISION if profile == "full" else None,
                  allow_inference=profile == "full", allow_sources=profile == "full", exclusive_ollama=profile == "full")
    values.update(changes)
    return SimpleNamespace(**values)


def runner(workspace, options):
    return cli.Validation(workspace, options, docker_factory=FakeDocker, http_factory=FakeHTTP, memory_factory=SilentMemory)
