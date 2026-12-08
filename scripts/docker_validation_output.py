"""Presentation only: bounded console output and summaries of recorded results."""

import math
import os
import queue
import re
import sys
import threading
import time

from docker_validation_runtime import now

STEP_LABELS = {
    "images": "Image build and identification", "regression": "Offline application regression",
    "smoke": "Runtime and API smoke checks", "e5": "E5 snapshot readiness",
    "hybrid": "Hybrid REST", "direct": "Direct REST", "document": "Document REST", "graph": "Graph REST",
    "before-recreation": "Storage inventory before recreation", "stop": "Cooperative API shutdown",
    "down": "Owned temporary resource cleanup", "recreate": "API recreation and identity",
    "persistence": "SQLite/E5 persistence after recreation", "hybrid-stream": "Hybrid NDJSON after recreation",
}


def control_catalog(selection):
    """Expected presentation rows, not executable scenarios or assertions."""
    rows = {"preflight": [("workspace", "Local prerequisites and owned workspace"),
                          ("config", "Resolved Compose configuration"), ("disk", "Evidence storage space")]}
    for step in selection:
        if step == "smoke":
            rows[step] = [("startup", "Container startup"), ("health", "API health"),
                          ("discovery", "Capabilities and OpenAPI contracts"),
                          ("web", "Web index and compiled JS/CSS"),
                          ("ollama", "Ollama connectivity"), ("model", "Model identity"),
                          ("dependencies", "Runtime dependency consistency"),
                          ("invalid", "Invalid request rejected without admission")]
        elif step == "e5":
            rows[step] = [("inspection", "Local E5 snapshot inspection"), ("prepare", "E5 model preparation"),
                          ("integrity", "E5 revision and integrity")]
        elif step in ("hybrid", "direct", "document", "graph", "hybrid-stream"):
            rows[step] = [("ollama", "Ollama connectivity"), ("model", "Model identity"),
                          ("response", STEP_LABELS[step] + " and public contract"),
                          ("completion", "Normal generation and worker completion"),
                          ("unload", "Ollama model unload")]
            if step == "hybrid":
                rows[step].append(("cache", "Initial SQLite cache state"))
            if step == "hybrid-stream":
                rows[step] += [("reuse", "Warm source/vector reuse"), ("progressive", "Progressive delivery")]
        else:
            rows[step] = [("check", STEP_LABELS[step])]
    rows["cleanup"] = [("check", "Final cleanup")]
    return {f"{step}/{key}": {"step": step, "label": label, "status": "NOT_RUN", "seconds": None}
            for step, controls in rows.items() for key, label in controls}


def clean(value):
    return "".join(c if c.isprintable() else " " for c in str(value)).replace("|", "\\|")


def seconds(value):
    return f"{value:.2f}" if type(value) in (int, float) and math.isfinite(value) and value >= 0 else "unavailable"


def memory_size(value):
    return f"{value / 1024 ** 3:.3f} GiB" if type(value) is int and value >= 0 else "Unavailable"


def docker_memory(value):
    """Parse an existing docker stats MemUsage observation, without a new probe."""
    match = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(B|KiB|MiB|GiB|TiB|kB|KB|MB|GB|TB)\s*", str(value).split("/")[0])
    if not match:
        return None
    units = {"B": 1, "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3, "TiB": 1024 ** 4,
             "kB": 1000, "KB": 1000, "MB": 1000 ** 2, "GB": 1000 ** 3, "TB": 1000 ** 4}
    return int(float(match[1]) * units[match[2]])


class Console:
    """A blocked/broken terminal must never block memory sampling or protection.

    Only this daemon writes stdout. Descriptor writes bypass Python's buffered
    stream lock, so a blocked OS write cannot abort interpreter shutdown.
    Producers enqueue without waiting, no evidence
    lock is shared, and heartbeat data comes exclusively from cached observations.
    """
    def __init__(self, snapshot=lambda: {}, stream=None, clock=time.monotonic, interval=30):
        self.snapshot, self.stream, self.clock = snapshot, stream if stream is not None else sys.stdout, clock
        try:
            self.descriptor = self.stream.fileno()
        except (AttributeError, OSError, ValueError):
            self.descriptor = None  # In-memory/test streams have no OS descriptor.
        self.interval = interval
        self.messages = queue.Queue(maxsize=128)
        self.activity = None
        self.last_tick = 0
        self.finished = threading.Event()
        self.thread = None
        self.dropped = 0
        self.broken = False

    def emit(self, status, label, detail=""):
        self.put(f"[{now()}] [{status:<4}] {clean(label)}" + (" | " + clean(detail) if detail else ""))

    def put(self, text, final=False):
        if self.broken:
            self.dropped += 1
            return
        try:
            self.messages.put_nowait(text)
        except queue.Full:
            self.dropped += 1
            if final:
                # Prefer the final table over an older queued status, still
                # without waiting for a stalled terminal writer.
                try:
                    self.messages.get_nowait()
                    self.messages.put_nowait(text)
                except (queue.Empty, queue.Full):
                    pass

    def begin(self, label):
        previous = self.activity
        self.activity = (label, self.clock())
        self.last_tick = self.clock()
        return previous

    def restore(self, previous):
        self.activity = previous
        self.last_tick = self.clock()

    def tick(self):
        activity = self.activity
        if not activity or self.clock() - self.last_tick < self.interval:
            return
        self.last_tick = self.clock()
        try:
            data = self.snapshot()
        except Exception:
            data = {}
        detail = f"elapsed {self.clock() - activity[1]:.0f}s; host available {memory_size(data.get('available'))}"
        if data.get("progress"):
            detail += "; " + clean(data["progress"])
        self.emit("RUN", activity[0], detail)

    def start(self):
        def write():
            while not self.finished.is_set() or not self.messages.empty():
                self.tick()
                try:
                    message = self.messages.get(timeout=.1)
                except queue.Empty:
                    continue
                try:
                    if self.descriptor is not None:
                        data = memoryview((message + "\n").encode(self.stream.encoding or "utf-8", errors="replace"))
                        while data:
                            written = os.write(self.descriptor, data)
                            if written <= 0:
                                raise OSError("Console write made no progress")
                            data = data[written:]
                    else:
                        self.stream.write(message + "\n")
                        self.stream.flush()
                except Exception:
                    self.broken = True
                    return
        self.thread = threading.Thread(target=write, name="validation-console", daemon=True)
        self.thread.start()

    def close(self):
        self.activity = None
        self.finished.set()
        if self.thread:
            self.thread.join(timeout=.5)


def table(headers, rows):
    values = [[clean(v) for v in row] for row in [headers, *rows]]
    widths = [max(len(row[column]) for row in values) for column in range(len(headers))]
    line = lambda row: "| " + " | ".join(v.ljust(widths[i]) for i, v in enumerate(row)) + " |"
    return [line(values[0]), "| " + " | ".join("-" * width for width in widths) + " |", *map(line, values[1:])]


def render(report, selection, root):
    """Render recorded statuses without executing or duplicating any assertion."""
    view = report.get("presentation", {})
    observations = report.get("resource_observations", {})
    rows = [("Profile", "OBSERVED", report["profile"]),
            ("Software version", "OBSERVED" if report.get("software_version") else "NOT_OBSERVED",
             report.get("software_version") or "Unavailable: API discovery not completed"),
            ("Global result / exit code", report["status"], report.get("exit_code", "Unavailable")),
            ("operator_intervention_required", "OBSERVED" if "operator_intervention_required" in report else "NOT_OBSERVED",
             str(report["operator_intervention_required"]).lower() if "operator_intervention_required" in report else "Unavailable"),
            ("Total elapsed (current invocation)", "OBSERVED", seconds(report.get("total_duration_seconds")) + " s; through report preparation"),
            ("Final cleanup", "PASS" if report.get("cleanup_confirmed") else "INCOMPLETE",
             report.get("cleanup_error") or ("Confirmed; volumes/images retained" if report.get("cleanup_confirmed") else "Not confirmed"))]
    for label, key in (("Host MemAvailable minimum sampled", "host_available_min_sample_bytes"),
                       ("Container memory maximum sampled (cgroup)", "cgroup_current_max_sample_bytes"),
                       ("Container memory maximum sampled (Docker stats)", "docker_memory_max_sample_bytes"),
                       ("Largest Python-process RSS sampled", "largest_python_process_rss_sample_bytes")):
        value = observations.get(key)
        rows.append((label, "OBSERVED" if type(value) is int else "NOT_OBSERVED", memory_size(value)))
    model = report.get("ollama_identity") or {}
    rows += [("Ollama model", "OBSERVED" if model else "NOT_OBSERVED", model.get("name", "Unavailable")),
             ("Ollama digest", "OBSERVED" if model else "NOT_OBSERVED", model.get("digest", "Unavailable")),
             ("E5 revision", view.get("e5_status", "NOT_OBSERVED"), view.get("e5_revision", "Unavailable")),
             ("Initial SQLite cache", view.get("cache_status", "NOT_OBSERVED"), view.get("cache_detail", "Unavailable")),
             ("Persistence", view.get("persistence_status", "NOT_RUN"), view.get("persistence_detail", "Not executed")),
             ("Ollama unloading", view.get("unload_status", "NOT_RUN"), view.get("unload_detail", "Not requested")),
             ("SHA-256 inventory generation", view.get("inventory_generation", "NOT_RUN"), "SHA256.json"),
             ("SHA-256 inventory verification", "NOT_OBSERVED", "Not performed; generation is not verification"),
             ("Detailed report", "AVAILABLE", str(root / "report.json"))]
    inhibitor = report.get("sleep_inhibitor", {})
    rows.append(("Sleep inhibitor", inhibitor.get("status", "NOT_RUN"), inhibitor.get("confirmation", "Not requested")))
    if report.get("finalization_error"):
        rows.append(("Report finalization", "FAIL", report["finalization_error"]))
    text = ["# Container validation", "", *table(("Item", "Result", "Observation"), rows), "", "## Individual controls", ""]
    controls = []
    for value in report.get("controls", {}).values():
        label = f"{STEP_LABELS.get(value['step'], value['step'].title())}: {value['label']}"
        detail = value.get("detail", "")
        if value.get("reused"):
            detail = "Verified checkpoint reused. " + detail
        controls.append((label, value["status"], seconds(value.get("seconds")), detail))
    text += table(("Control", "Result", "Seconds", "Detail"), controls) if controls else ["No individual observations recorded."]
    text += ["", "## Stage durations", ""]
    stages = report.get("step_results", {})
    text += table(("Stage", "Result", "Seconds", "Origin"), [
        (STEP_LABELS[step], stages.get(step, {}).get("status", "NOT_RUN"), seconds(stages.get(step, {}).get("seconds")),
         "Reused checkpoint" if stages.get(step, {}).get("reused") else "Current invocation") for step in selection]
        + [("Final cleanup and supervision drain", "PASS" if report.get("cleanup_confirmed") else "INCOMPLETE",
            seconds(report.get("cleanup_duration_seconds")), "Current invocation")])
    text += ["", "Measurements are sampled observations, never exhaustive peaks. Host, cgroup, Docker stats and RSS have different scopes; do not add them.",
             "Ollama residence is not activity or inference-termination proof. Missing metrics are unavailable, never zero.",
             "On resume, reused stage durations are historical and must not be added to the current invocation total.",
             "A successfully generated inventory covers this report and summary; generation does not establish verification or authenticity. After finalization failure, any previous inventory is stale.",
             "Named volumes and validation images are retained. Historical reservations and scientific accuracy are not evaluated here."]
    if report.get("error"):
        text += ["", "Error: " + clean(report["error"])]
    return "\n".join(text) + "\n"
