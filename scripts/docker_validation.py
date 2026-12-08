"""Reusable local container checks. Host Python uses only its standard library."""

import argparse
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sys
import threading
import time
from uuid import uuid4

import docker_validation_checks as checks
import docker_validation_output as output
from docker_validation_runtime import (Docker, Evidence, Incomplete, Memory, NotLaunched, SafetyStop, Workspace,
                                       digest, fingerprints, now, safe_path, write_json)

REPO = Path(__file__).resolve().parents[1]
DEFAULT_URL = "http://host.docker.internal:11434/api/generate"
STEPS = ("images", "regression", "smoke", "e5", "hybrid", "direct", "document", "graph",
         "before-recreation", "stop", "down", "recreate", "persistence", "hybrid-stream")
SMOKE_STEPS = ("images", "smoke")
STATE_STEPS = {"smoke", "e5", "hybrid", "direct", "document", "graph",
               "before-recreation", "recreate", "persistence", "hybrid-stream"}
QUESTION = "What is the role of ANXA2 in fibrinolysis?"


class _HTTPResponse(http.client.HTTPResponse):
    """Use stdlib framing, but require an actual chunked trailer terminator.

    HTTPResponse otherwise tolerates EOF after the zero chunk. Validation must
    distinguish that truncation from a complete response. Retain the stdlib's
    line/count bounds, including while a peer keeps sending trailer data.
    """
    def _read_and_discard_trailer(self):
        for _ in range(101):
            line = self.fp.readline(65537)
            if len(line) > 65536:
                raise http.client.LineTooLong("trailer line")
            if not line:
                raise http.client.IncompleteRead(b"")
            if line in (b"\r\n", b"\n"):
                return
        raise http.client.HTTPException("More than 100 trailers")


class HTTP:
    """Fresh loopback connections, no proxies/redirects, one total request deadline."""
    def __init__(self, port, connection_factory=None):
        self.port = port
        self.connection_factory = connection_factory
        self.connection = None
        self.active_socket = None
        self.partial = None
        self.aborted = threading.Event()

    def abort(self):
        connection = self.connection
        if connection is not None:
            self.aborted.set()
            if self.active_socket is not None:
                try:
                    self.active_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            connection.close()

    def request(self, method, path, body=None, timeout=5, streaming=False, check=lambda: None, before_send=lambda: None,
                static_text=False):
        check()
        deadline = time.monotonic() + timeout
        conn = (self.connection_factory or http.client.HTTPConnection)("127.0.0.1", self.port, timeout=min(5, timeout))
        conn.response_class = _HTTPResponse
        self.connection = conn
        self.aborted = threading.Event()
        records, raw, pending = [], bytearray(), bytearray()
        self.partial = {"records": records, "raw": "", "status": None, "complete": False, "received_bytes": 0}
        self.sent = False
        response, active_socket = None, None
        expired = threading.Event()

        def expire():
            expired.set()
            # Shutdown wakes blocking header/chunk/trailer reads. Do not close the
            # response's buffered file from this thread (it owns a reader lock).
            if active_socket is not None:
                try:
                    active_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        def checkpoint():
            check()
            if expired.is_set() or time.monotonic() >= deadline:
                raise TimeoutError("Total HTTP deadline")
            if self.aborted.is_set():
                raise InterruptedError("HTTP request aborted")

        timer = threading.Timer(max(0, deadline - time.monotonic()), expire)
        timer.daemon = True
        timer.start()
        try:
            conn.connect()
            self.active_socket = active_socket = conn.sock
            checkpoint()
            before_send()
            checkpoint()
            self.sent = True  # A subsequent error can leave admission uncertain.
            conn.request(method, path, body=None if body is None else json.dumps(body).encode(),
                         headers={"Content-Type": "application/json", "Connection": "close"})
            active_socket.settimeout(max(.001, deadline - time.monotonic()))
            response = conn.getresponse()
            self.partial["status"] = response.status
            expected = response.length
            self.partial["expected_bytes"] = expected
            while not response.isclosed():
                checkpoint()
                remaining = deadline - time.monotonic()
                # read1() can complete framing and close the descriptor itself.
                # Never touch that descriptor again once the response is closed.
                active_socket.settimeout(remaining)
                data = response.read1(65536)
                if not data:
                    break
                raw.extend(data)
                self.partial["raw"] = raw.decode("utf-8", errors="replace")
                self.partial["received_bytes"] = len(raw)
                checks.require(len(raw) <= 16 * 1024 ** 2, "HTTP response exceeds evidence budget")
                if streaming and response.status == 200:
                    received_at, received_monotonic = now(), time.monotonic()
                    pending.extend(data)
                    while b"\n" in pending:
                        line, _, rest = pending.partition(b"\n")
                        pending = bytearray(rest)
                        if line.strip():
                            records.append({"received_at": received_at, "received_monotonic": received_monotonic,
                                            "event": checks.decode(line.decode("utf-8"))})
            checkpoint()
            if expected is not None and len(raw) != expected:
                raise http.client.IncompleteRead(bytes(raw), expected - len(raw))
            self.partial["complete"] = True  # HTTP framing, not JSON/schema validity.
            checks.require(not pending, "Unterminated NDJSON line")
            body_value = None
            if raw and not static_text and (not streaming or response.status != 200):
                body_value = checks.decode(raw.decode("utf-8"))
            checkpoint()
            return {"status": response.status, "content_type": response.getheader("Content-Type", "").split(";")[0],
                    "body": body_value,
                    "records": records, "raw": raw.decode("utf-8"), "seconds": timeout - (deadline - time.monotonic())}
        except BaseException as error:
            self.partial["raw_hex"] = raw.hex()  # Preserve incomplete UTF-8 bytes too.
            if isinstance(error, Exception):
                checkpoint()  # Expose cancellation/deadline instead of its socket side effect.
            raise
        finally:
            timer.cancel()
            timer.join()
            try:
                if response is not None:
                    response.close()
            finally:
                conn.close()
                self.connection = None
                self.active_socket = None


class Validation:
    def __init__(self, workspace, args, docker_factory=Docker, http_factory=HTTP, memory_factory=Memory):
        self.workspace, self.args = workspace, args
        self.http_factory = http_factory
        self.http = None
        self.inputs = fingerprints(workspace.repo)
        self.selection = STEPS if args.profile == "full" else SMOKE_STEPS
        if args.resume:
            self.root = Path(args.resume).absolute()
            checks.require(self.root.parent == workspace.root / "runs", "Resume directory outside this workspace")
            self.check_resume_target()
            self.report = checks.decode(safe_path(self.root, "report.json").read_text())
            if not (self.report.get("status") == "INCOMPLETE" and self.report.get("exit_code") == 3
                    and self.report.get("cleanup_confirmed") is True
                    and any(step not in self.report["steps"] for step in self.selection)):
                raise Incomplete("Only the latest safely stopped incomplete campaign may resume; completed campaigns are immutable")
            checks.require(self.report["schema_version"] == 1 and self.report["profile"] == args.profile
                           and self.report["inputs"] == self.inputs and self.report["owner"] == workspace.data["owner"],
                           "Resume code/profile/workspace identity changed; start a new safe execution")
            checks.require(self.report["parameters"] == self.parameters(), "Resume parameters changed")
        else:
            self.root = safe_path(workspace.root, "runs/" + datetime_id())
            self.root.mkdir(parents=True, exist_ok=False)
            self.report = {"schema_version": 1, "owner": workspace.data["owner"], "profile": args.profile,
                           "created_at": now(), "inputs": self.inputs, "parameters": self.parameters(),
                           "steps": {}, "cleanup_confirmed": False, "status": "NOT_RUN", "images": None}
        self.evidence = Evidence(self.root)
        if args.resume:
            prior = self.evidence.write("prior-report-" + datetime_id() + ".json", self.report)
            self.report.setdefault("prior_reports", []).append(prior)
            self.report["status"], self.report["cleanup_confirmed"] = "NOT_RUN", False
            for key in ("error", "cleanup_error", "finished_at", "exit_code"):
                self.report.pop(key, None)
        self.ops = docker_factory(workspace, self.evidence, args.ollama_url, args.e5_revision)
        self.memory = memory_factory(self.evidence, self.protect)
        self.console = output.Console(self.display_snapshot)
        self.memory.on_wait = lambda message: self.console.emit("RUN", "Memory admission", message)
        self.ops.abort = self.memory.check
        self.phase = None
        self.completed_work = False
        self.configuration_checked = False
        self.observer_end = threading.Event()
        self.observer = None
        self.current_step = "preflight"
        self.report["controls"] = {**output.control_catalog(self.selection), **{
            key: {**value, "reused": True} for key, value in self.report.get("controls", {}).items()
            if value.get("step") in self.report["steps"] and value.get("status") in ("PASS", "NOT_RUN", "NOT_OBSERVED")}}
        self.historical_controls = {key: dict(value) for key, value in self.report["controls"].items() if value.get("reused")}
        for value in self.report["controls"].values():
            if value.get("reused"):
                value.update(status="NOT_OBSERVED", detail="Historical result; resume verification not completed", reused=False)
        self.report["step_results"] = {step: {"status": "NOT_RUN", "seconds": None} for step in self.selection}
        self.report["sleep_inhibitor"] = {"status": "PASS" if getattr(args, "inhibitor_child", False) else "NOT_RUN",
                                          "confirmation": "systemd-inhibit launched this child" if getattr(args, "inhibitor_child", False) else "Not requested"}

    def display_snapshot(self):
        """Use cached observations only; never probe from the console thread."""
        sample = getattr(self.memory, "latest_sample", None) or {}
        partial = getattr(self.http, "partial", None) or {}
        records = partial.get("records", []) if str(self.phase).endswith("request") else []
        progress = ""
        if records:
            progress = f"NDJSON records received: {len(records)}; body bytes: {partial.get('received_bytes', 'unavailable')}"
            for row in reversed(records):
                event = row.get("event", {})
                if isinstance(event, dict) and event.get("type") == "progress":
                    data = event.get("data", {})
                    progress += f"; received stage: {data.get('stage', 'unknown')} {data.get('state', '')}"
                    break
        return {"available": sample.get("available"), "progress": progress}

    def record_control(self, key, label, status, seconds=None, detail=""):
        ident = self.current_step + "/" + key
        self.report["controls"][ident] = {"step": self.current_step, "label": label, "status": status,
                                          "seconds": seconds, "detail": detail}
        self.console.emit(status, label, detail)

    @contextmanager
    def control(self, key, label):
        started = time.monotonic()
        previous = self.console.begin(label)
        self.console.emit("RUN", label)
        try:
            yield
        except BaseException as error:
            status = "INCOMPLETE" if isinstance(error, (Incomplete, KeyboardInterrupt)) else "FAIL"
            self.record_control(key, label, status, time.monotonic() - started, str(error)[:500])
            raise
        else:
            self.record_control(key, label, "PASS", time.monotonic() - started)
        finally:
            self.console.restore(previous)

    def parameters(self):
        return {key: getattr(self.args, key) for key in ("ollama_url", "model", "e5_revision", "unload_ollama",
                                                       "exclusive_ollama", "max_tokens")}

    def check_resume_target(self):
        if self.workspace.data.get("latest_run") != str(self.root):
            raise Incomplete("Resume refused: campaign is superseded or has no latest-campaign receipt")
        if self.workspace.data["blocked"] or self.workspace.data["active_run"] not in (None, str(self.root)):
            raise Incomplete("Resume refused: workspace is blocked or another campaign is active")

    def save(self):
        write_json(safe_path(self.root, "report.json"), self.report, replace=True)

    def check_inputs(self):
        checks.require(fingerprints(self.workspace.repo) == self.inputs, "Public inputs changed during execution")

    def protect(self):
        # HTTP closure cannot wait for Docker, and Docker cannot wait for storage.
        if self.http:
            threading.Thread(target=self.http.abort, daemon=True).start()
        self.ops.protect()

    @contextmanager
    def work(self, mode, description):
        self.memory.gate(mode, self.args.memory_wait_seconds)
        self.check_inputs()
        self.workspace.block("Work in progress: " + description)
        try:
            self.memory.gate(mode, 0)
        except BaseException:
            self.workspace.data["blocked"] = None  # No operation was launched.
            self.workspace.save()
            raise
        self.memory.active = True
        previous_gate = self.ops.before_costly
        self.ops.before_costly = lambda: self.launch_gate(mode)
        try:
            yield
            self.memory.check()
        except NotLaunched:
            self.workspace.data["blocked"] = None
            self.workspace.save()
            raise
        except BaseException:
            # The durable prelaunch marker survives even if error reporting fails.
            raise
        else:
            # Keep the prelaunch marker until evidence AND its PASS checkpoint are
            # durable. A crash in this gap must never trigger automatic replay.
            self.completed_work = True
        finally:
            self.ops.before_costly = previous_gate

    def launch_gate(self, mode):
        self.check_inputs()
        try:
            self.memory.gate(mode, 0)
        except Incomplete as error:
            raise NotLaunched(str(error)) from error

    @contextmanager
    def mutation(self, description):
        self.memory.check()
        self.workspace.block("Lifecycle in progress: " + description)
        try:
            yield
            self.memory.check()
        except BaseException:
            raise
        else:
            self.workspace.data["blocked"] = None
            self.workspace.save()

    def observe(self):
        while not self.observer_end.is_set():
            phase, started = self.phase, time.monotonic()
            sample = {"utc": now(), "phase": phase, "started_monotonic": started,
                      "python_rss": None, "cgroup": None, "docker_stats": None, "ollama_residence": None,
                      "unavailable": {}}
            for name, operation in (
                ("container", lambda: self.ops.probe(checks.SENSOR_PROBE, timeout=5)),
                ("docker_stats", lambda: checks.decode(self.ops.run(
                    ["docker", "stats", "--no-stream", "--format", "{{json .}}", self.ops.api()["Id"]], timeout=5).stdout)),
                ("ollama_residence", lambda: self.ollama("residence")),
            ):
                try:
                    value = operation()
                    if name == "container":
                        sample.update(value)
                    else:
                        sample[name] = value
                except Exception as error:
                    sample["unavailable"][name] = type(error).__name__
                except SafetyStop:
                    return
            sample.update(finished_monotonic=time.monotonic(), phase_stable=phase == self.phase)
            try:
                self.evidence.append("resources.jsonl", sample)
            except Exception:
                self.memory.trip("Resource evidence write failure")
                return
            self.observer_end.wait(5)

    def get(self, path):
        return self.http.request("GET", path, check=self.memory.check)

    def idle(self, budget=90, healthy=False):
        deadline = time.monotonic() + budget
        while True:
            self.memory.check()
            item = self.ops.api()  # Identity failures are never retried as transport errors.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Incomplete("API availability/cleanup deadline; no replay")
            try:
                response = self.http.request("GET", "/api/v1/health", timeout=min(3, remaining), check=self.memory.check)
            except (OSError, http.client.HTTPException) as error:
                self.evidence.append("readiness.jsonl", {"utc": now(), "error": type(error).__name__,
                                     "message": str(error)[:2000], "errno": getattr(error, "errno", None),
                                     "retry": "GET health only"})
                self.http.abort()
                self.http = self.http_factory(self.ops.port)
            else:
                body = response["body"]
                checks.require(response["status"] == 200 and isinstance(body, dict) and body.get("status") == "ok"
                               and isinstance(body.get("version"), str) and type(body.get("busy")) is bool,
                               "Invalid health contract")
                if (time.monotonic() < deadline and not body["busy"]
                        and (not healthy or item["State"].get("Health", {}).get("Status") == "healthy")):
                    return body
            time.sleep(min(.5, max(0, deadline - time.monotonic())))

    def start_api(self):
        self.memory.active = True
        self.memory.gate("direct", self.args.memory_wait_seconds)
        previous_gate = self.ops.before_costly
        self.ops.before_costly = lambda: self.launch_gate("direct")
        try:
            with self.mutation("API creation/start"):
                self.memory.gate("direct", 0)
                self.ops.start_api()
        finally:
            self.ops.before_costly = previous_gate
        self.http = self.http_factory(self.ops.port)
        return self.idle(healthy=True)

    def ensure_api(self):
        services = [self.ops.inspect("container", ident)["Config"]["Labels"]["com.docker.compose.service"]
                    for ident in self.workspace.data["containers"]]
        if "api" not in services:
            self.start_api()
        elif not self.ops.service("api")["State"]["Running"]:
            # A stopped-but-present API is only resumed at an explicit lifecycle boundary.
            raise Incomplete("Stopped API still registered; inspect lifecycle checkpoints")
        elif self.http is None:
            self.http = self.http_factory(self.ops.port)
            self.idle()

    def schema(self, kind, values):
        return self.ops.probe(checks.SCHEMA_PROBE, {"kind": kind, "values": values})

    def ollama(self, action="tags"):
        return self.ops.probe(checks.OLLAMA_PROBE, {"action": action, "model": self.report.get("model_name")}, timeout=15)

    def check_model(self):
        with self.control("ollama", "Ollama connectivity"):
            models = self.ollama()["models"]
        with self.control("model", "Model identity: " + self.report["model_name"]):
            if not any(item.get("name") == self.report["model_name"] for item in models):
                raise Incomplete("Exact requested Ollama model is not installed; no acquisition attempted")
            identity = checks.model_identity(models, self.report["model_name"])
            known = self.report.get("ollama_identity")
            checks.require(known is None or known == identity, "Ollama digest changed; resume refused")
            resident = [item for item in self.ollama("residence").get("models", [])
                        if item.get("name") == self.report["model_name"]]
            if resident:
                checks.require(checks.model_identity(resident, self.report["model_name"]) == identity,
                               "Resident Ollama digest differs from installed/recorded identity")
        return identity

    def checkpoint(self, step, value):
        self.memory.check()
        self.check_inputs()
        number = len(list(self.root.glob(step + "-*.json"))) + 1
        receipt = self.evidence.write(f"{step}-{number}.json", value)
        if self.args.profile == "full" and self.configuration_checked and step in STATE_STEPS:
            self.report["resume_state"] = self.evidence.write(f"state-{step}-{number}.json", self.persistent_state())
        self.report["steps"][step] = {"status": "PASS", "evidence": receipt, "utc": now()}
        if hasattr(self, "phase_started"):
            self.report["steps"][step]["seconds"] = time.monotonic() - self.phase_started
        self.save()
        self.memory.check()
        if self.completed_work:
            self.workspace.data["blocked"] = None
            self.workspace.save()
            self.completed_work = False

    def previous(self, step):
        entry = self.report["steps"].get(step)
        if not entry or entry["status"] != "PASS":
            raise Incomplete("Missing prerequisite checkpoint: " + step)
        return self.evidence.verify(entry["evidence"])

    def storage(self):
        self.idle()
        return {"container": self.ops.api()["Id"], "volumes": dict(self.workspace.data["volumes"]),
                "sqlite": self.ops.probe(checks.STORAGE_PROBE), "e5": self.e5()}

    def persistent_state(self):
        """Checkpoint the actual persistent bytes/identities, not a new container ID.

        Empty E5 is valid before its explicit preparation; a nonempty snapshot is
        verified by the fixed probe. SQLite inventories include row digests/dates.
        """
        self.idle()
        sqlite = self.ops.probe(checks.STORAGE_PROBE)
        if sqlite["exists"]:
            checks.require(sqlite["quick_check"] == "ok" and sqlite["application_id"] == 0x424E4F45
                           and sqlite["format_version"] == 1 and all(row["payload_valid"] for row in sqlite["rows"]),
                           "Persistent SQLite integrity/format invalid")
        return {"volumes": dict(self.workspace.data["volumes"]),
                "sqlite": sqlite,
                "e5": self.ops.probe(checks.E5_PROBE, timeout=120)}

    def e5(self):
        data = self.ops.probe(checks.E5_PROBE, timeout=120)
        if data["empty"]:
            raise Incomplete("E5 empty: approve a one-time --prepare-e5 acquisition")
        checks.require(data["manifest"]["revision"] == self.args.e5_revision, "E5 revision differs from workspace expectation")
        return data

    def unload(self, ident):
        if not self.args.unload_ollama:
            return None
        with self.control("unload", "Ollama model unload"):
            checks.require(self.args.exclusive_ollama and not self.memory.tripped.is_set(), "Ollama unload not authorized")
            self.idle()
            checks.normal_completion(self.ops.logs(), ident)
            self.check_model()
            response = self.ollama("unload")
            checks.require(response.get("done") is True, "Ollama unload not acknowledged")
            residence = self.ollama("residence")
            checks.require(not any(item.get("name") == self.report["model_name"] for item in residence.get("models", [])),
                           "Model still resident after unload")
        return {"response": response, "residence": residence, "scope": "operator-exclusive exact model only"}

    def query(self, mode, streaming=False):
        self.ensure_api()
        self.idle()
        self.check_model()
        baseline = self.ops.probe(checks.STORAGE_PROBE) if mode == "hybrid" and not streaming else None
        request = {"question": QUESTION, "protein": "ANXA2", "language": "en", "model": self.report["model_name"],
                   "mode": mode, "max_tokens": self.args.max_tokens, "limit": 10, "top_k": 5, "abstracts_only": True}
        with self.work(mode, mode + (" NDJSON" if streaming else " REST")):
            # Probe/idle work above cannot consume the final launch-time safety margin.
            self.phase = self.memory.phase = mode + (":stream-request" if streaming else ":request")
            label = output.STEP_LABELS["hybrid-stream" if streaming else mode] + " and public contract"
            with self.control("response", label):
                try:
                    response = self.http.request("POST", "/api/v1/query/stream" if streaming else "/api/v1/query",
                                                 request, timeout=900, streaming=streaming, check=self.memory.check,
                                                 before_send=lambda: self.launch_gate(mode))
                except NotLaunched:
                    raise
                except BaseException:
                    self.memory.trip("Inference connection interrupted; no replay or unload")
                    partial = getattr(self.http, "partial", None)
                    if partial:
                        self.evidence.write("partial-http-" + datetime_id() + ".json", partial)
                    raise
                finally:
                    self.phase = self.memory.phase = mode + ":cleanup"
                checks.require(response["status"] == 200, "Representative query did not return HTTP 200")
                checks.require(response["content_type"] == ("application/x-ndjson" if streaming else "application/json"),
                               "Unexpected query media type")
                checks.require(streaming or isinstance(response["body"], dict), "Missing JSON result object")
                if not streaming and response["body"].get("result", {}).get("status") == "no_evidence":
                    raise Incomplete("Valid no-evidence outcome does not establish representative inference")
                if streaming:
                    self.schema("event", [row["event"] for row in response["records"]])
                    body = checks.stream(response["records"], request)
                else:
                    self.schema("result", [response["body"]])
                    body = checks.result(response["body"], request)
                if mode in ("document", "hybrid"):
                    checks.require(body["models"]["embeddings"]["revision"] == self.args.e5_revision, "Result E5 revision mismatch")
                ids = [self.previous(name)["result"]["experiment_id"] for name in ("hybrid", "direct", "document", "graph")
                       if name in self.report["steps"]]
                checks.require(body["experiment_id"] not in ids, "Reused experiment UUID")
            with self.control("completion", "Normal generation and worker completion"):
                self.idle(360)
                logs = self.ops.logs()
                checks.normal_completion(logs, body["experiment_id"])
            if streaming:
                with self.control("reuse", "Warm source/vector reuse"):
                    checks.cache_reuse(self.previous("hybrid")["result"], body)
            cold = baseline is not None and not baseline["rows"]
            if baseline is not None:
                with self.control("cache", "Initial SQLite cache state"):
                    if cold:
                        counters = body["metrics"]["cache"]["counters"]
                        checks.require(any(v.get("write_written", 0) > 0 for v in counters.values()), "Empty cache was not populated")
                self.report["controls"][self.current_step + "/cache"]["detail"] = (
                    "Initially empty; cold writes observed" if cold else "Already populated; no new cold claim")
            unloading = self.unload(body["experiment_id"])
            progressive = None
            if streaming:
                terminal_time = response["records"][-1]["received_monotonic"]
                progressive = any(row["event"]["type"] == "chunk" and row["received_monotonic"] < terminal_time
                                  for row in response["records"])
                self.record_control("progressive", "Progressive delivery", "PASS" if progressive else "NOT_OBSERVED",
                                    detail="Observed before terminal event" if progressive else "No distinct receive window; no replay")
            return {"request": request, "response": response, "result": body, "logs": logs,
                    "progressive_delivery_observed": progressive,
                    "cache_initially_empty": cold if baseline is not None else None, "unload": unloading}

    def step(self, step):
        if step == "images":
            with self.control("check", output.STEP_LABELS[step]):
                if self.args.build:
                    with self.work("direct", "image construction"):
                        self.ops.images(self.inputs, True, self.args.profile == "full", lambda: self.launch_gate("direct"))
                else:
                    self.ops.images(self.inputs, False, self.args.profile == "full", lambda: None)
            self.report["images"] = dict(self.workspace.data["images"])
            return self.report["images"]
        if step == "regression":
            with self.control("check", output.STEP_LABELS[step]), self.work("direct", "offline container regression"):
                self.ops.start_job("tests")
            return {"offline": True, "network_mode": "none"}
        if step == "smoke":
            with self.control("startup", "Container startup"):
                self.ensure_api()
            with self.control("health", "API health"):
                health = self.idle(healthy=True)
            with self.control("discovery", "Capabilities and OpenAPI contracts"):
                capabilities, openapi = self.get("/api/v1/capabilities"), self.get("/openapi.json")
                checks.require(capabilities["status"] == openapi["status"] == 200, "Discovery HTTP failure")
                self.schema("capabilities", [capabilities["body"]])
                checks.discovery(health, capabilities["body"], openapi["body"])
                self.report["software_version"] = capabilities["body"]["software_version"]
            with self.control("web", "Web index and compiled JS/CSS"):
                assets = checks.web_distribution(lambda path: self.http.request(
                    "GET", path, static_text=True, check=self.memory.check))
            model = self.args.model or capabilities["body"]["default_model"]
            checks.require(model in capabilities["body"]["allowed_models"], "Requested model is not administratively allowed")
            self.report["model_name"] = model
            identity = self.check_model()
            self.report["ollama_identity"] = identity
            with self.control("dependencies", "Runtime dependency consistency"):
                self.ops.run(self.ops.prefix + ["exec", "-T", "api", "python", "-m", "pip", "check"])
            before_logs = self.ops.logs()
            before_cache = self.ops.probe(checks.STORAGE_PROBE)
            with self.control("invalid", "Invalid request rejected without admission"), self.work("direct", "invalid request (must not be admitted)"):
                rejected = self.http.request("POST", "/api/v1/query", {"question": "", "protein": "ANXA2"},
                                             check=self.memory.check, before_send=lambda: self.launch_gate("direct"))
                checks.require(rejected["status"] == 422 and rejected["content_type"] == "application/json", "Invalid input was not rejected")
                self.schema("error", [rejected["body"]])
                checks.require(rejected["body"]["experiment_id"] is None
                               and rejected["body"]["error"]["code"] == "invalid_request", "Invalid request admitted")
                after_logs = self.ops.logs()
                admissions = lambda text: re.findall(r"experiment_id=([0-9a-f-]+) event=run_started", text)
                checks.require(admissions(before_logs) == admissions(after_logs), "Invalid request started work")
                checks.require(before_cache == self.ops.probe(checks.STORAGE_PROBE), "Smoke mutated SQLite")
                self.idle()
            return {"health": health, "capabilities": capabilities["body"], "openapi": openapi["body"], "web_assets": assets,
                    "ollama_identity": identity, "invalid_request": rejected}
        if step == "e5":
            self.ensure_api()
            with self.control("inspection", "Local E5 snapshot inspection"):
                state = self.ops.probe(checks.E5_PROBE, timeout=120)
            if state["empty"]:
                with self.control("prepare", "E5 model preparation"):
                    if not self.args.prepare_e5:
                        raise Incomplete("E5 not prepared; explicitly authorize --prepare-e5 once")
                    with self.work("document", "one-time E5 acquisition"):
                        self.ops.start_job("prepare-e5")
            else:
                self.record_control("prepare", "E5 model preparation", "NOT_RUN", detail="Existing snapshot reused; no acquisition")
            with self.control("integrity", "E5 revision and integrity"):
                return self.e5()
        if step in ("hybrid", "direct", "document", "graph"):
            return self.query(step)
        if step == "before-recreation":
            with self.control("check", output.STEP_LABELS[step]):
                return self.storage()
        if step == "stop":
            self.idle()
            with self.control("check", output.STEP_LABELS[step]), self.mutation("API stop"):
                value = self.ops.stop()
            self.http.abort()
            self.http = None
            return value
        if step == "down":
            with self.control("check", output.STEP_LABELS[step]), self.mutation("Compose down"):
                self.ops.down()
            return {"containers_absent": True, "network_absent": True, "volumes_preserved": True}
        if step == "recreate":
            with self.control("check", output.STEP_LABELS[step]):
                self.ensure_api()
                self.check_model()
            return {"container": self.ops.api()["Id"]}
        if step == "persistence":
            with self.control("check", output.STEP_LABELS[step]):
                after = self.storage()
                checks.persistence(self.previous("before-recreation"), after)
            return after
        if step == "hybrid-stream":
            return self.query("hybrid", streaming=True)
        raise ValueError("Unknown fixed step")

    def run(self):
        if self.args.resume:
            self.check_resume_target()
        self.run_started = time.monotonic()
        self.save()
        self.workspace.data["active_run"] = str(self.root)
        self.workspace.data["latest_run"] = str(self.root)
        self.workspace.save()
        self.memory.active = True
        self.memory.start()
        self.console.start()
        if self.report["sleep_inhibitor"]["status"] == "PASS":
            self.record_control("inhibitor", "Sleep inhibitor acquired", "PASS", detail="systemd-inhibit launched this child")
        code = 1
        try:
            with self.control("workspace", "Local prerequisites and owned workspace"):
                self.ops.register()
            with self.control("config", "Resolved Compose configuration"):
                config = self.ops.config()
                self.configuration_checked = True
            with self.control("disk", "Evidence storage space"):
                self.report["workspace_disk_available_bytes"] = shutil.disk_usage(self.workspace.root).free
                if self.report["workspace_disk_available_bytes"] < 64 * 1024 ** 2:
                    raise Incomplete("Less than 64 MiB free for evidence; no expensive operation started")
            if "config" in self.report:
                checks.require(self.evidence.verify(self.report["config"]) == config, "Resolved configuration changed on resume")
            else:
                self.report["config"] = self.evidence.write("compose.json", config)
                self.save()
            if self.args.resume:
                for receipt in self.report["prior_reports"]:
                    self.evidence.verify(receipt)
                if self.report["images"] is None:
                    raise Incomplete("Image preparation was not checkpointed; start a new safe execution")
                checks.require(self.report["images"] == self.workspace.data["images"], "Resume images changed")
                # Inspect actual tags/immutable IDs, never just two recorded dicts.
                self.ops.images(self.inputs, False, self.args.profile == "full", lambda: None)
                for step in self.selection:
                    if step in self.report["steps"]:
                        self.previous(step)
                # Always probe actual digest before accepting any inference checkpoint.
                # The safe cleanup of the previous invocation removed its API.
                if "smoke" in self.report["steps"]:
                    if "stop" in self.report["steps"] and "down" not in self.report["steps"]:
                        raise Incomplete("Resume stopped lifecycle: operator must inspect before proceeding")
                    self.ensure_api()
                    self.check_model()
                    if self.args.profile == "full":
                        checks.require("resume_state" in self.report, "No verified persistent-state checkpoint for resume")
                        expected_state = self.evidence.verify(self.report["resume_state"])
                        checks.require(self.persistent_state() == expected_state,
                                       "Persistent state changed since the latest checkpoint; reuse refused")
                    if "e5" in self.report["steps"]:
                        checks.require(self.e5() == self.previous("e5"), "E5 changed before resume")
            self.observer = threading.Thread(target=self.observe, daemon=True, name="validation-observer")
            self.observer.start()
            for step in self.selection:
                self.memory.check()
                if step in self.report["steps"]:
                    for key, value in self.historical_controls.items():
                        if value["step"] == step:
                            self.report["controls"][key] = value
                    self.report["step_results"][step] = {"status": "PASS", "seconds": self.report["steps"][step].get("seconds"), "reused": True}
                    self.console.emit("PASS", output.STEP_LABELS[step], "Verified checkpoint reused")
                    continue
                self.current_step = step
                self.phase = self.memory.phase = step
                self.phase_started = time.monotonic()
                self.report["step_results"][step] = {"status": "RUN", "seconds": None}
                previous_activity = self.console.begin(output.STEP_LABELS[step])
                try:
                    self.console.emit("RUN", output.STEP_LABELS[step])
                    self.checkpoint(step, self.step(step))
                    self.report["step_results"][step] = {"status": "PASS", "seconds": self.report["steps"][step].get("seconds")}
                finally:
                    self.console.restore(previous_activity)
            self.report["status"] = "PASS"
            code = 0
        except (KeyboardInterrupt, SafetyStop) as error:
            self.memory.trip(str(error) or "Operator interruption")
            self.report["status"], code = "INTERRUPTED", 130
            self.report["error"] = type(error).__name__ + ": " + str(error)
            self.stage_failure("INCOMPLETE", error)
        except Exception as error:
            if self.workspace.data["blocked"]:
                self.memory.trip("Failed or uncertain operation")
            self.report["status"] = "INCOMPLETE" if isinstance(error, Incomplete) else "FAIL"
            self.report["error"] = type(error).__name__ + ": " + str(error)
            code = 3 if isinstance(error, Incomplete) else 1
            self.stage_failure(self.report["status"], error)
        finally:
            cleanup_started = time.monotonic()
            self.current_step = "cleanup"
            self.console.begin("Final cleanup")
            self.console.emit("RUN", "Final cleanup")
            self.observer_end.set()
            self.memory.active = True  # Safety supervision continues through cleanup.
            if self.observer:
                self.observer.join(timeout=50)
                if self.observer.is_alive():
                    self.memory.trip("Resource observer did not finish")
                    self.workspace.block("Resource observer did not finish")
            if self.memory.tripped.is_set() or self.workspace.data["blocked"]:
                self.memory.trip("Failed or uncertain operation")
                self.workspace.block(self.memory.reason or "Failed or uncertain operation; operator intervention required")
                self.report["safety"] = getattr(self.ops, "protection_reports", [])
                self.report["cleanup_confirmed"] = False
                if code == 0:
                    code = 130
            else:
                try:
                    if self.workspace.data["registered"] and (self.workspace.data["containers"] or self.workspace.data["networks"]):
                        checks.require(self.configuration_checked, "Normal cleanup refused: configuration was not validated")
                        self.memory.phase = "cleanup"
                        with self.mutation("final cleanup"):
                            if self.report["status"] == "INCOMPLETE" and "resume_state" in self.report:
                                checks.require(self.persistent_state() == self.evidence.verify(self.report["resume_state"]),
                                               "Persistent state changed before safe cleanup")
                            self.ops.stop()
                            self.ops.down()
                    self.report["cleanup_confirmed"] = True
                except BaseException as error:
                    self.memory.trip("Cleanup not established")
                    self.workspace.block("Cleanup not established: " + str(error))
                    self.report["cleanup_confirmed"] = False
                    self.report["cleanup_error"] = str(error)
                    code = 130 if isinstance(error, KeyboardInterrupt) else (code or 3)
            try:
                self.memory.close()
            except Incomplete as error:
                self.workspace.block(str(error))
                code = 3 if code == 0 else code
            # A late sample or writer failure during cleanup/drain is definitive:
            # neither successful down nor an earlier PASS can override the latch.
            if self.memory.tripped.is_set():
                self.workspace.block(self.memory.reason or "Safety latch during cleanup")
                self.report["cleanup_confirmed"] = False
                code = 130 if code == 0 else code
            if self.http:
                self.http.abort()
            self.report["cleanup_duration_seconds"] = time.monotonic() - cleanup_started
            self.record_control("check", "Final cleanup", "PASS" if self.report["cleanup_confirmed"] else "INCOMPLETE",
                                self.report["cleanup_duration_seconds"], self.report.get("cleanup_error", ""))
            self.report.update(finished_at=now(), exit_code=code, retained={
                "volumes": self.workspace.data["volumes"], "images": self.workspace.data["images"]},
                operator_intervention_required=bool(self.workspace.data["blocked"]))
            if code != 0 and self.report["status"] == "PASS":
                self.report["status"] = "INTERRUPTED" if code == 130 else "INCOMPLETE"
            self.report["safety"] = getattr(self.ops, "protection_reports", [])
            self.save()
            try:
                self.summary()
                if self.report["cleanup_confirmed"] and not self.workspace.data["blocked"]:
                    self.workspace.data["active_run"] = None
                    self.workspace.save()
            except Exception as error:
                self.finalization_failure(error)
                self.report.setdefault("presentation", {}).update(inventory_generation="FAIL", inventory_verification="NOT_OBSERVED")
                self.console.emit("FAIL", "Evidence report finalization", str(error)[:500])
                # Preserve a truthful outcome even when an observation file is
                # malformed. A wholly unavailable evidence filesystem may also
                # prevent this last write; never hide that console diagnostic.
                try:
                    self.write_summary()
                except Exception as write_error:
                    self.console.emit("FAIL", "Final report write", str(write_error)[:500])
                self.console.put(output.render(self.report, self.selection, self.root), final=True)
            finally:
                self.console.close()
        return self.report["exit_code"]

    def stage_failure(self, status, error):
        if self.current_step in self.report["steps"]:
            # A signal may arrive after the durable PASS but before the next
            # stage begins (or before its presentation state is updated).
            entry = self.report["steps"][self.current_step]
            self.report["step_results"][self.current_step] = {"status": "PASS", "seconds": entry.get("seconds")}
            self.console.emit(status, "Validation stopped after checkpoint", str(error)[:500])
            return
        if self.current_step in self.selection:
            self.report["step_results"][self.current_step] = {"status": status,
                "seconds": time.monotonic() - self.phase_started}
        self.record_control("stage", output.STEP_LABELS.get(self.current_step, "Preflight completion"), status,
                            detail=str(error)[:500])

    def finalization_failure(self, error):
        self.report["finalization_error"] = str(error)[:2000]
        if self.report.get("exit_code") == 130 or self.report["status"] == "INTERRUPTED":
            self.report.update(status="INTERRUPTED", exit_code=130)
        else:
            self.report.update(status="FAIL", exit_code=1)

    def summary(self):
        observations = {"host_samples": 0, "host_available_min_sample_bytes": None,
                        "largest_python_process_rss_sample_bytes": None, "cgroup_current_max_sample_bytes": None,
                        "auxiliary_samples": 0, "stable_request_window_samples": 0,
                        "docker_stats_samples": 0, "ollama_metadata_samples": 0}
        memory_file = safe_path(self.root, "memory.jsonl")
        if memory_file.exists():
            host = [checks.decode(line) for line in memory_file.read_text().splitlines()]
            available = [row["available"] for row in host if type(row.get("available")) is int]
            observations.update(host_samples=len(host), host_available_min_sample_bytes=min(available) if available else None)
        resource_file = safe_path(self.root, "resources.jsonl")
        if resource_file.exists():
            resources = [checks.decode(line) for line in resource_file.read_text().splitlines()]
            rss = [p["rss_bytes"] for row in resources for p in (row.get("python_rss") or []) if type(p.get("rss_bytes")) is int]
            cgroup = [int(row["cgroup"]["memory.current"]) for row in resources
                      if str((row.get("cgroup") or {}).get("memory.current", "")).isdigit()]
            observations.update(auxiliary_samples=len(resources),
                stable_request_window_samples=sum(row.get("phase_stable") is True and str(row.get("phase", "")).endswith("request") for row in resources),
                largest_python_process_rss_sample_bytes=max(rss) if rss else None,
                cgroup_current_max_sample_bytes=max(cgroup) if cgroup else None,
                docker_stats_samples=sum(bool((row.get("docker_stats") or {}).get("MemUsage")) for row in resources),
                ollama_metadata_samples=sum(isinstance((row.get("ollama_residence") or {}).get("models"), list) for row in resources))
            docker_samples = [output.docker_memory((row.get("docker_stats") or {}).get("MemUsage")) for row in resources]
            docker_samples = [value for value in docker_samples if value is not None]
            observations["docker_memory_max_sample_bytes"] = max(docker_samples) if docker_samples else None
        self.report["resource_observations"] = observations
        self.report["total_duration_seconds"] = time.monotonic() - self.run_started
        view = {"inventory_generation": "NOT_RUN", "inventory_verification": "NOT_OBSERVED",
                "e5_revision": "Configured: " + str(self.args.e5_revision or "Unavailable") + "; not verified"}
        try:
            if self.report["step_results"].get("e5", {}).get("status") == "PASS":
                view.update(e5_status="PASS", e5_revision="Verified: " + self.previous("e5")["manifest"]["revision"])
            if self.report["step_results"].get("hybrid", {}).get("status") == "PASS":
                cold = self.previous("hybrid")["cache_initially_empty"]
                view.update(cache_status="PASS", cache_detail="Initially empty; cold writes observed" if cold else "Populated; no new cold claim")
        except (ValueError, OSError, KeyError) as error:
            view.update(e5_status="NOT_OBSERVED", cache_status="NOT_OBSERVED", cache_detail="Evidence unavailable: " + str(error))
        persistence = self.report["step_results"].get("persistence", {}).get("status", "NOT_RUN")
        view.update(persistence_status=persistence, persistence_detail="SQLite rows/digests and E5 snapshot compared" if persistence == "PASS" else "Not established")
        if self.args.unload_ollama:
            unloads = [self.report["controls"].get(step + "/unload", {}).get("status", "NOT_RUN")
                       for step in ("hybrid", "direct", "document", "graph", "hybrid-stream")]
            done = unloads.count("PASS")
            status = "FAIL" if "FAIL" in unloads else "PASS" if done == 5 else "INCOMPLETE" if done or "INCOMPLETE" in unloads else "NOT_RUN"
            view.update(unload_status=status, unload_detail=f"Requested; {done}/5 normally completed queries acknowledged and absence observed")
        self.report["presentation"] = view
        try:
            # These bytes are final only if inventory publication succeeds. On
            # failure rewrite both reports with FAIL; no verification is implied.
            view["inventory_generation"] = "PASS"
            self.write_summary()
            self.inventory()
        except Exception as error:
            view["inventory_generation"] = "FAIL"
            self.finalization_failure(error)
            self.console.emit("FAIL", "Evidence report/inventory finalization", str(error)[:500])
            self.write_summary()
        self.console.put(output.render(self.report, self.selection, self.root), final=True)

    def write_summary(self):
        self.save()
        safe_path(self.root, "summary.md").write_text(output.render(self.report, self.selection, self.root))

    def inventory(self):
        inventory = {}
        for candidate in sorted(self.root.rglob("*")):
            path = safe_path(self.root, candidate.relative_to(self.root))
            if path.is_file() and path.name != "SHA256.json":
                checks.require(not path.name.startswith(".env") and path.suffix in (".json", ".jsonl", ".md"),
                               "Unexpected material in owned evidence directory")
                inventory[path.relative_to(self.root).as_posix()] = digest(path)
        write_json(safe_path(self.root, "SHA256.json"), inventory, replace=True)


def datetime_id():
    return str(time.time_ns()) + "-" + uuid4().hex[:8]


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("profile", choices=("smoke", "full"))
    result.add_argument("--workspace", type=Path, default=REPO / "experiments/docker-validation")
    result.add_argument("--build", action="store_true", help="Authorize missing/outdated validation-image builds (may download dependencies)")
    result.add_argument("--resume", type=Path, help="Resume one matching, safely stopped execution")
    result.add_argument("--ollama-url", type=checks.local_url)
    result.add_argument("--model")
    result.add_argument("--e5-revision", help="Immutable 40-character upstream SHA, remembered by the workspace")
    result.add_argument("--prepare-e5", action="store_true", help="Authorize one-time acquisition into an empty dedicated E5 cache")
    result.add_argument("--allow-inference", action="store_true")
    result.add_argument("--allow-sources", action="store_true")
    result.add_argument("--exclusive-ollama", action="store_true", help="Operator attests exclusive use of the host Ollama endpoint")
    result.add_argument("--unload-ollama", action="store_true", help="Unload only this run's exact model after normally completed queries")
    result.add_argument("--inhibit-sleep", action="store_true", help="Temporarily inhibit Linux sleep using systemd-inhibit")
    result.add_argument("--inhibitor-child", action="store_true", help=argparse.SUPPRESS)
    result.add_argument("--memory-wait-seconds", type=float, default=180)
    result.add_argument("--max-tokens", type=int, default=1024)
    result.add_argument("--dry-run", action="store_true", help="Print an inert operational outline; no files, Docker or HTTP")
    return result


def main(argv=None):
    options = parser()
    args = options.parse_args(argv)
    if not 0 <= args.memory_wait_seconds <= 600 or not 1 <= args.max_tokens <= 4096:
        options.error("Memory wait must be 0..600 seconds and max tokens 1..4096")
    if args.e5_revision and not re.fullmatch(r"[0-9a-f]{40}", args.e5_revision):
        options.error("E5 revision must be an immutable lowercase 40-character SHA")
    if args.profile == "smoke" and (args.prepare_e5 or args.unload_ollama or args.allow_inference or args.allow_sources):
        options.error("Smoke never prepares E5, generates, retrieves or unloads models")
    if args.resume and args.prepare_e5:
        options.error("Resume never retries model acquisition; verify a completed acquisition or inspect the partial cache")
    if args.dry_run:
        print(json.dumps({"profile": args.profile, "steps": STEPS if args.profile == "full" else SMOKE_STEPS,
                          "workspace": str(args.workspace), "build_authorized": args.build,
                          "real_operations": False, "delegation_requires_review": [
                              "local Docker config/inspection/create/start/exec/stop/down; no volume deletion",
                              "owned validation image builds/tags", "container-side Ollama metadata",
                              "full only: inference and UniProt/Europe PMC", "opt-in E5 acquisition/unload/sleep inhibition",
                              "targeted owned-container emergency stop (may force termination)"]}, indent=2))
        return 0
    if sys.version_info < (3, 12) or sys.platform != "linux":
        print("Python 3.12+ on Linux is required", file=sys.stderr)
        return 3
    if args.profile == "full" and not (args.allow_inference and args.allow_sources and args.exclusive_ollama):
        print("Full validation requires --allow-inference --allow-sources --exclusive-ollama", file=sys.stderr)
        return 3
    if args.inhibit_sleep:
        if not shutil.which("systemd-inhibit"):
            print("Requested systemd-inhibit is unavailable", file=sys.stderr)
            return 3
        # Re-exec once, without an inhibitor flag: the child owns normal signals/exit status.
        original = list(sys.argv[1:] if argv is None else argv)
        original.remove("--inhibit-sleep")
        original.append("--inhibitor-child")
        os.execvp("systemd-inhibit", ["systemd-inhibit", "--what=sleep", "--mode=block",
                                     "--why=BioNoesis container validation", sys.executable, __file__, *original])
    try:
        with Workspace(REPO, args.workspace) as workspace:
            if workspace.data["blocked"]:
                raise Incomplete("Workspace safety barrier: " + workspace.data["blocked"]["reason"]
                                 + "; independent operator intervention required; no force/resume override")
            if workspace.data["active_run"] and (not args.resume or str(Path(args.resume).absolute()) != workspace.data["active_run"]):
                raise Incomplete("An unfinished execution exists; inspect it and use its explicit --resume path")
            expected = workspace.data.get("settings", {})
            args.ollama_url = args.ollama_url or expected.get("ollama_url", DEFAULT_URL)
            args.e5_revision = args.e5_revision or expected.get("e5_revision")
            if args.profile == "full" and not args.e5_revision:
                raise Incomplete("First full execution requires --e5-revision SHA")
            if expected.get("e5_revision") and args.e5_revision != expected["e5_revision"]:
                raise Incomplete("E5 revision change requires a new isolated workspace; existing volume preserved")
            if expected.get("ollama_url") and args.ollama_url != expected["ollama_url"]:
                raise Incomplete("Workspace Ollama endpoint changed; review a new workspace instead")
            workspace.data["settings"] = {"ollama_url": args.ollama_url, "e5_revision": args.e5_revision}
            workspace.save()
            previous = signal.getsignal(signal.SIGTERM)
            def terminate(signum, frame):
                raise KeyboardInterrupt("SIGTERM")
            signal.signal(signal.SIGTERM, terminate)
            try:
                return Validation(workspace, args).run()
            finally:
                signal.signal(signal.SIGTERM, previous)
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        print(type(error).__name__ + ": " + str(error), file=sys.stderr)
        return 3 if isinstance(error, (Incomplete, OSError)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
