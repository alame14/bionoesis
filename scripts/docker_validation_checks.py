"""Small independent checks and fixed container probes; no host dependencies."""

import json
import math
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit
from uuid import UUID


def require(condition, message):
    if not condition:
        raise ValueError(message)


def decode(text):
    """Reject non-standard JSON and duplicate members in evidence and responses."""
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "Duplicate JSON member")
            result[key] = value
        return result

    def invalid(value):
        raise ValueError("Nonfinite JSON number: " + value)

    return json.loads(text, object_pairs_hook=pairs, parse_constant=invalid)


def local_url(value):
    parts = urlsplit(value)
    require(parts.scheme == "http" and parts.hostname == "host.docker.internal"
            and parts.username is None and parts.password is None
            and parts.path == "/api/generate" and not parts.query and not parts.fragment
            and parts.port is not None and 1024 <= parts.port <= 65535,
            "Use a reviewed host.docker.internal HTTP generation URL with an explicit port")
    return value


def model_identity(models, name):
    matches = [item for item in models if item.get("name") == name]
    require(len(matches) == 1, "Exact Ollama model missing or ambiguous")
    item = matches[0]
    require(isinstance(item.get("digest"), str)
            and re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", item["digest"]),
            "Ollama model has no immutable digest")
    return {"name": name, "digest": item["digest"].removeprefix("sha256:")}


def discovery(health, capabilities, openapi):
    require(health == {"status": "ok", "version": capabilities["software_version"], "busy": False},
            "API not idle or software identities disagree")
    require(openapi["info"]["version"] == health["version"], "OpenAPI software version mismatch")
    require(capabilities["api_version"] == "1" and capabilities["result_schema_version"] == "1.0",
            "Unsupported public contract")
    require({item["mode"] for item in capabilities["modes"]} == {"direct", "document", "graph", "hybrid"},
            "Expected four public modes")
    require(capabilities["max_concurrent_experiments"] == 1 and capabilities["queue_enabled"] is False
            and capabilities["model_availability"] == "not_checked", "Unexpected admission capabilities")
    require(capabilities["streaming"]["available"] is True
            and capabilities["streaming"]["media_type"] == "application/x-ndjson", "NDJSON unavailable")
    paths = openapi["paths"]
    for path in ("/api/v1/health", "/api/v1/capabilities", "/api/v1/query", "/api/v1/query/stream"):
        require(path in paths, "Missing public OpenAPI path")
    require("application/x-ndjson" in paths["/api/v1/query/stream"]["post"]["responses"]["200"]["content"],
            "Missing OpenAPI NDJSON contract")


class WebIndex(HTMLParser):
    """Only allow entry modules and styles inside the built assets directory."""

    def __init__(self):
        super().__init__()
        self.assets = {}
        self.root = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div" and attrs.get("id") == "root":
            self.root = True
        if tag == "script" and attrs.get("type") == "module":
            path, kind = attrs.get("src"), "js"
        elif tag == "link" and attrs.get("rel") == "stylesheet":
            path, kind = attrs.get("href"), "css"
        else:
            return
        require(isinstance(path, str) and re.fullmatch(rf"\./assets/[A-Za-z0-9_-]+\.{kind}", path),
                "Unexpected asset path in web index")
        self.assets[path[1:]] = kind


def web_distribution(get):
    page = get("/")
    require(page["status"] == 200 and page["content_type"] == "text/html", "Web index unavailable")
    parser = WebIndex()
    parser.feed(page["raw"])
    parser.close()
    require(parser.root and set(parser.assets.values()) == {"js", "css"}, "Incomplete web index")
    require(len(parser.assets) <= 16, "Too many web entry assets")
    files = []
    for path, kind in parser.assets.items():
        reply = get(path)
        types = {"text/css"} if kind == "css" else {"text/javascript", "application/javascript"}
        require(reply["status"] == 200 and reply["content_type"] in types and reply["raw"].strip()
                and not reply["raw"].lstrip().startswith("<"), "Invalid compiled web asset")
        files.append({"path": path, "content_type": reply["content_type"], "bytes": len(reply["raw"].encode())})
    return files


def result(envelope, request, streamed=False):
    body = envelope["result"]
    require(envelope["api_version"] == "1" and envelope["delivery"] == {"provider": "live"},
            "Expected Live envelope")
    require(body["schema_version"] == "1.0", "Unexpected result version")
    UUID(body["experiment_id"])
    require(datetime.fromisoformat(body["timestamp"]).utcoffset().total_seconds() == 0, "Non-UTC result")
    require(body["question"] == request["question"] and body["mode"] == request["mode"]
            and body["protein"]["input"] == request["protein"], "Result/request mismatch")
    require(body["models"]["generation"]["requested"] == request["model"], "Requested model mismatch")
    require(body["configuration"]["generation"]["stream"] is streamed, "Stream configuration mismatch")
    # A valid no_evidence contract is not proof of the required real generation.
    require(body["status"] == "completed" and isinstance(body["answer"], str)
            and bool(body["answer"].strip()) and body["metrics"]["generation"] is not None,
            "Representative generation not established (no evidence or empty answer)")
    require(body["degradation"]["active"] is False, "Degraded representative result")
    for key in ("pipeline_duration_seconds",):
        value = body["metrics"][key]
        require(type(value) in (float, int) and math.isfinite(value) and value >= 0, "Invalid duration")
    for kind in ("structured", "documentary"):
        expected = request["mode"] in (("graph", "hybrid") if kind == "structured" else ("document", "hybrid"))
        require(bool(body["retrieval"][kind]) is expected, "Unexpected or missing " + kind + " evidence")
    private = ("/data/cache", "/data/models", "host.docker.internal", "bionoesis-e5-manifest")
    require(not any(item in json.dumps(body) for item in private), "Private container administration leaked")
    return body


def stream(records, request):
    require(bool(records), "Empty NDJSON stream")
    events = [row["event"] for row in records]
    require(events[0]["type"] == "started" and events[-1]["type"] == "completed", "Incomplete NDJSON stream")
    require([e["sequence"] for e in events] == list(range(1, len(events) + 1)), "Broken NDJSON sequence")
    require(len({e["experiment_id"] for e in events}) == 1, "Mixed stream experiments")
    require(events[0]["data"]["mode"] == request["mode"], "Started mode mismatch")
    received = [row["received_monotonic"] for row in records]
    require(all(type(v) in (float, int) and math.isfinite(v) for v in received)
            and received == sorted(received), "Invalid receive chronology")
    for event, row in zip(events, records):
        require(event["event_schema_version"] == "1.0", "Unexpected event version")
        for timestamp in (event["timestamp"], row["received_at"]):
            parsed = datetime.fromisoformat(timestamp)
            require(parsed.utcoffset() is not None and parsed.utcoffset().total_seconds() == 0, "Non-UTC stream timestamp")
    require(all(e["type"] in ("progress", "chunk") for e in events[1:-1]), "Unexpected stream terminal")
    require(any(e["type"] == "progress" for e in events), "No progress event")
    body = result(events[-1]["data"], request, streamed=True)
    require(body["experiment_id"] == events[0]["experiment_id"], "Terminal experiment mismatch")
    require(body["answer"] == "".join(e["data"]["text"] for e in events if e["type"] == "chunk"),
            "Stream fragments differ from final answer")
    return body


def normal_completion(logs, ident):
    lines = [line for line in logs.splitlines() if "experiment_id=" + ident + " " in line]
    require(sum("event=run_started" in line for line in lines) == 1
            and sum("event=run_finished outcome=returned" in line for line in lines) == 1
            and any("event=generation_finished" in line for line in lines)
            and any("event=pipeline_finished" in line and "outcome=returned" in line for line in lines)
            and not any("event=run_failed" in line or "event=client_disconnected" in line for line in lines),
            "Normal generation and worker completion not correlated")


def persistence(before, after):
    require(before["container"] != after["container"], "Container was not recreated")
    require(before["volumes"] == after["volumes"], "Persistent volume identity changed")
    require(bool(before["sqlite"]["rows"]) and before["sqlite"] == after["sqlite"], "SQLite rows changed")
    require(after["sqlite"]["quick_check"] == "ok" and after["sqlite"]["application_id"] == 0x424E4F45
            and after["sqlite"]["format_version"] == 1
            and all(row["payload_valid"] for row in after["sqlite"]["rows"]), "SQLite integrity failed")
    require(before["e5"] == after["e5"], "E5 identity or manifest changed")


def cache_reuse(baseline, warm):
    require(all(warm["metrics"]["cache"]["avoided"].get(key, 0) > 0 for key in (
        "http_requests", "passage_encodings", "query_encodings", "embedding_model_loads")),
        "Effective source/vector reuse missing")
    emb = warm["models"]["embeddings"]
    require(emb["loaded"] is False and emb["provenance"]["vectors_reused_without_loading"] is True,
            "Warm vectors loaded an encoder")
    require(baseline["models"]["embeddings"]["revision"] == emb["revision"], "Embedding revision changed")
    def sources(body):
        return sorted((ref["source"], ref["id"], p["content_sha256"], p["fetched_at"])
                      for ref in body["references"] for p in ref["provenance"])
    require(sources(baseline) == sources(warm), "Source content or acquisition dates changed")
    require(baseline["retrieval"]["structured"] == warm["retrieval"]["structured"], "Structured evidence changed")
    left, right = baseline["retrieval"]["documentary"], warm["retrieval"]["documentary"]
    require(len(left) == len(right), "Documentary evidence changed")
    for a, b in zip(left, right):
        require({k: v for k, v in a.items() if k != "score"} == {k: v for k, v in b.items() if k != "score"}
                and math.isclose(a["score"], b["score"], rel_tol=1e-5, abs_tol=1e-6), "Selected evidence changed")


# These constant programs run only in a verified API container. JSON data travels
# on stdin, never through executable interpolation. The host needs only stdlib.
SCHEMA_PROBE = '''import sys,json
sys.path.insert(0,"src")
from pydantic import TypeAdapter
from api.schemas import QueryResponse,ErrorResponse,CapabilitiesResponse,StreamEvent
data=json.load(sys.stdin)
adapters={"result":TypeAdapter(QueryResponse),"error":TypeAdapter(ErrorResponse),
          "capabilities":TypeAdapter(CapabilitiesResponse),"event":TypeAdapter(StreamEvent)}
for value in data["values"]:
    adapter=adapters[data["kind"]]
    validated=adapter.validate_python(value)
    if adapter.dump_python(validated,mode="json")!=value:
        raise ValueError("Public schema projection/coercion changed received data")
print(json.dumps({"validated":len(data["values"])}))
'''

OLLAMA_PROBE = '''import sys,json,os,requests
data=json.load(sys.stdin); base=os.environ["BIONOESIS_OLLAMA_URL"].rsplit("/",1)[0]
s=requests.Session(); s.trust_env=False
if data["action"]=="unload":
    r=s.post(base+"/generate",json={"model":data["model"],"keep_alive":0,"stream":False},timeout=10)
else:
    r=s.get(base+("/ps" if data["action"]=="residence" else "/tags"),timeout=5)
r.raise_for_status(); print(json.dumps(r.json(),allow_nan=False))
'''

STORAGE_PROBE = '''import json,sqlite3,hashlib
from pathlib import Path
p=Path("/data/cache/cache.sqlite3")
out={"exists":p.exists(),"rows":[],"quick_check":None,"application_id":None,"format_version":None}
if p.exists():
    c=sqlite3.connect("file:/data/cache/cache.sqlite3?mode=ro",uri=True)
    out.update(quick_check=c.execute("PRAGMA quick_check").fetchone()[0],application_id=c.execute("PRAGMA application_id").fetchone()[0],format_version=c.execute("PRAGMA user_version").fetchone()[0])
    for ns,key,descriptor,payload,digest,created in c.execute("SELECT namespace,key,descriptor,payload,digest,created_at FROM entries ORDER BY namespace,key"):
        out["rows"].append({"namespace":ns,"key":key,"digest":digest,"created_at":created,"payload_valid":hashlib.sha256(payload).hexdigest()==digest,"descriptor_sha256":hashlib.sha256(descriptor.encode()).hexdigest()})
    c.close()
print(json.dumps(out))
'''

E5_PROBE = '''import json,sys,hashlib
from pathlib import Path
sys.path.insert(0,"src")
from prepare_embeddings import verify,MANIFEST
p=Path("/data/models/hub")
if not p.exists() or not any(p.iterdir()):
    print(json.dumps({"empty":True}))
else:
    m=verify(p)
    print(json.dumps({"empty":False,"manifest":m,"manifest_sha256":hashlib.sha256((p/MANIFEST).read_bytes()).hexdigest()}))
'''

SENSOR_PROBE = '''import json,os,psutil
from pathlib import Path
rss=[]
for p in psutil.process_iter(["pid","name"]):
    if p.pid!=os.getpid() and "python" in (p.info["name"] or "").lower():
        try: rss.append({"pid":p.pid,"rss_bytes":p.memory_info().rss})
        except psutil.Error: rss.append({"pid":p.pid,"rss_bytes":None})
cg={}
for name in ("memory.current","memory.max","memory.events"):
    try: cg[name]=Path("/sys/fs/cgroup",name).read_text().strip()
    except OSError: cg[name]=None
print(json.dumps({"python_rss":rss,"cgroup":cg}))
'''
