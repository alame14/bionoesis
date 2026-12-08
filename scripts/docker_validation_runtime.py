"""Owned local Docker resources, durable receipts and independent memory safety.

No operation runs on import. Docker access is operational authority, not a sandbox.
"""

import errno
import fcntl
import hashlib
import json
import os
import queue
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from uuid import uuid4

from docker_validation_checks import decode, local_url, require

GIB = 1024 ** 3
MINIMUM = {"direct": 5, "graph": 5, "document": 5.5, "hybrid": 6}
OWNER_LABEL = "io.bionoesis.validation.owner"
MAX_OUTPUT = 8 * 1024 ** 2


class Incomplete(RuntimeError):
    """Prerequisite, external condition or unresolved state (exit 3)."""


class SafetyStop(KeyboardInterrupt):
    """Latched interruption: this invocation may not launch more work."""


class NotLaunched(Incomplete):
    """The final launch-time memory check refused before starting costly work."""


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_path(root, relative):
    root = Path(root).absolute()
    path = root / relative
    require(not Path(relative).is_absolute() and ".." not in Path(relative).parts, "Escaping evidence path")
    require(not any(p.is_symlink() for p in (path, *path.parents)), "Symbolic workspace/evidence path")
    require(path.resolve().is_relative_to(root.resolve()), "Escaping evidence path")
    return path


def write_json(path, value, replace=False):
    """Exclusive artifacts, atomic known checkpoints; flush before admitting work."""
    path = Path(path)
    require(not any(p.is_symlink() for p in (path, *path.parents)), "Symbolic evidence path")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".pending") if replace else path
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    if replace:
        temporary.replace(path)
    descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def fingerprints(repo):
    """Only public, allowlisted inputs; never inspect dotenv or personal files."""
    repo = Path(repo)
    base = ["Dockerfile", ".dockerignore", "requirements.txt", "requirements-docker.lock"]
    runtime = base + [p.relative_to(repo).as_posix() for p in sorted((repo / "src").rglob("*.py"))]
    runtime += ["frontend/" + name for name in (
        "index.html", "package.json", "package-lock.json", "tsconfig.json", "vite.config.ts")]
    runtime += [p.relative_to(repo).as_posix() for p in (repo / "frontend/src").rglob("*")
                if p.suffix in (".ts", ".tsx", ".css") and p.is_file()]
    tests = runtime + ["requirements-dev.txt", "requirements-docker-dev.lock", "pyproject.toml", "compose.yaml"]
    tests += ["frontend/tests/fixtures/direct.json", "frontend/tests/fixtures/contract-cases.json"]
    tests += [p.relative_to(repo).as_posix() for folder in ("tests", "scripts")
              for p in sorted((repo / folder).rglob("*")) if p.is_file() and p.suffix in (".py", ".sh")]
    def collect(names):
        return {name: digest(safe_path(repo, name)) for name in sorted(set(names))}
    return {"runtime": collect(runtime), "tests": collect(tests)}


class Workspace:
    def __init__(self, repo, root):
        self.repo, self.root = Path(repo).resolve(), Path(root).absolute()
        require(self.root.resolve().is_relative_to(self.repo / "experiments")
                and self.root != self.repo / "experiments", "Workspace must be inside repository experiments/")
        safe_path(self.repo, self.root.relative_to(self.repo))
        self.data = None
        self.lock = None
        self.io_lock = threading.RLock()

    def __enter__(self):
        self.root.mkdir(parents=True, exist_ok=True)
        path = safe_path(self.root, "execution.lock")
        self.lock = path.open("a+")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise Incomplete("Another supervisor owns this workspace lock") from None
        manifest = safe_path(self.root, "workspace.json")
        try:
            if manifest.exists():
                self.data = decode(manifest.read_text())
                require(self.data["schema_version"] == 1 and self.data["repository"] == str(self.repo),
                        "Workspace scope/version mismatch")
                require(self.data["workspace"] == str(self.root)
                        and len(self.data["owner"]) == 32, "Workspace identity mismatch")
            else:
                # No resources are claimed until Docker's fresh-resource check succeeds.
                require(not any(p.name != "execution.lock" for p in self.root.iterdir()),
                        "Nonempty unregistered workspace refused")
                owner = uuid4().hex
                self.data = {"schema_version": 1, "repository": str(self.repo), "workspace": str(self.root),
                             "owner": owner, "project": "bn-validation-" + owner[:16], "registered": False,
                             "containers": {}, "volumes": {}, "networks": {}, "images": {},
                              "blocked": None, "active_run": None, "latest_run": None, "history": []}
                self.save()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def save(self):
        with self.io_lock:
            write_json(safe_path(self.root, "workspace.json"), self.data, replace=True)

    def block(self, reason):
        self.data["blocked"] = {"reason": reason, "utc": now()}
        self.save()

    def __exit__(self, *args):
        if self.lock and not self.lock.closed:
            fcntl.flock(self.lock, fcntl.LOCK_UN)
            self.lock.close()


class Evidence:
    def __init__(self, root):
        self.root = Path(root)
        self.lock = threading.RLock()

    def write(self, name, value):
        with self.lock:
            path = safe_path(self.root, name)
            write_json(path, value)
            return {"path": name, "sha256": digest(path)}

    def append(self, name, value):
        with self.lock:
            path = safe_path(self.root, name)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(value, allow_nan=False) + "\n")
                stream.flush()

    def verify(self, receipt):
        path = safe_path(self.root, receipt["path"])
        require(digest(path) == receipt["sha256"], "Evidence digest mismatch: " + receipt["path"])
        return decode(path.read_text())


def host_memory():
    try:
        fields = {line.split(":")[0]: int(line.split()[1]) * 1024
                  for line in Path("/proc/meminfo").read_text().splitlines() if len(line.split()) >= 2}
        return {"available": fields["MemAvailable"], "swap_used": fields["SwapTotal"] - fields["SwapFree"]}
    except (OSError, KeyError, ValueError):
        return {"available": None, "swap_used": None}


class Memory:
    """Host monitoring never waits for a Docker observation, HTTP close or disk I/O."""
    def __init__(self, evidence, protect, measure=host_memory, clock=time.monotonic, sleep=time.sleep):
        self.evidence, self.protect, self.measure = evidence, protect, measure
        self.clock, self.sleep = clock, sleep
        self.tripped, self.finished = threading.Event(), threading.Event()
        self.active = False
        self.low = self.missing = 0
        self.phase = "preflight"
        self.reason = None
        self.thread = None
        self.protection = None
        self.trip_lock = threading.Lock()
        self.samples = queue.Queue(maxsize=10)
        self.writer = None
        self.latest_sample = None
        self.on_wait = None

    def check(self):
        if self.tripped.is_set():
            raise SafetyStop(self.reason or "Safety latch set")

    def trip(self, reason):
        with self.trip_lock:
            if self.tripped.is_set():
                return
            self.reason = reason
            self.tripped.set()
            self.protection = threading.Thread(target=self.protect, name="validation-protection", daemon=True)
            self.protection.start()

    def sample(self):
        sample = {"utc": now(), "monotonic": self.clock(), "phase": self.phase, **self.measure()}
        self.latest_sample = sample
        available = sample.get("available")
        valid = type(available) is int and available >= 0
        self.low = self.low + 1 if valid and available < .75 * GIB else 0
        self.missing = self.missing + 1 if not valid else 0
        if self.active and (self.low >= 2 or self.missing >= 2):
            self.trip("Critical host memory" if self.low >= 2 else "Host memory unavailable")
        # A blocked evidence filesystem must not postpone the protection action.
        try:
            self.samples.put_nowait(sample)
        except queue.Full:
            self.trip("Memory evidence writer stalled")
        return sample

    def start(self):
        def persist():
            while not self.finished.is_set() or not self.samples.empty():
                try:
                    sample = self.samples.get(timeout=.1)
                except queue.Empty:
                    continue
                try:
                    self.evidence.append("memory.jsonl", sample)
                except Exception:
                    self.trip("Memory evidence write failure")
                    return
        def watch():
            while not self.finished.is_set():
                try:
                    self.sample()
                except Exception:
                    self.trip("Memory probe/evidence failure")
                self.finished.wait(1)
        self.thread = threading.Thread(target=watch, name="validation-memory", daemon=True)
        self.writer = threading.Thread(target=persist, name="validation-memory-writer", daemon=True)
        self.writer.start()
        self.thread.start()

    def gate(self, mode, budget):
        deadline = self.clock() + budget
        while True:
            self.check()
            available = self.measure().get("available")
            self.latest_sample = {"available": available, "phase": self.phase}
            if type(available) is not int or available < 0:
                raise Incomplete("Host memory measure unavailable; no work admitted")
            if available >= MINIMUM[mode] * GIB:
                self.check()
                return
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise Incomplete(f"Fixed {MINIMUM[mode]} GiB memory gate refused {mode}")
            message = f"Waiting for {MINIMUM[mode]} GiB ({available / GIB:.2f} available)"
            if self.on_wait:
                self.on_wait(message)
            else:
                print(f"[{now()}] {message}", flush=True)
            self.sleep(min(5, remaining))

    def close(self):
        self.finished.set()
        for thread in (self.thread, self.writer):
            if thread:
                thread.join(timeout=50)
                if thread.is_alive():
                    raise Incomplete("Safety thread still active; operator intervention required")
        # Draining the writer can itself trip protection; inspect this thread only
        # after both producers have finished, not in an earlier tuple snapshot.
        if self.protection:
            self.protection.join(timeout=50)
            if self.protection.is_alive():
                raise Incomplete("Protection thread still active; operator intervention required")


def port_probe(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", port))
        probe.listen(1)


def wait_port(port, stopped_at=None, probe=port_probe, clock=time.monotonic, sleep=time.sleep):
    """O11: only a recent confirmed cooperative owned stop allows retries."""
    while True:
        try:
            probe(port)
            return
        except OSError as error:
            remaining = 0 if stopped_at is None else stopped_at + 10 - clock()
            if error.errno != errno.EADDRINUSE or remaining <= 0:
                raise Incomplete("Loopback port unavailable; its occupant will not be modified") from error
            sleep(min(.25, remaining))


def validate_config(config, repo, project, owner, tags, url, revision):
    """Fail closed on deployment changes outside the reviewed local topology."""
    services = config["services"]
    require(set(services) == {"api", "tests", "prepare-e5"}, "Unexpected Compose roles")
    for key in ("source-cache", "e5-models"):
        volume = config["volumes"][key]
        require(volume["name"] == project + "_" + key and not volume.get("external")
                and volume.get("labels", {}).get(OWNER_LABEL) == owner
                and volume.get("driver", "local") == "local"
                and not volume.get("driver_opts"), "Non-isolated volume")
    require(set(config["volumes"]) == {"source-cache", "e5-models"}, "Unexpected volumes")
    require(set(config["networks"]) == {"default"}, "Unexpected networks")
    network = config["networks"]["default"]
    require(network["name"] == project + "_default" and not network.get("external")
            and network.get("labels", {}).get(OWNER_LABEL) == owner
            and network.get("driver", "bridge") == "bridge" and not network.get("driver_opts"), "Unsafe network")
    for name, service in services.items():
        require(service.get("image") == tags["tests" if name == "tests" else "runtime"], "Unexpected image")
        require(service.get("labels", {}).get(OWNER_LABEL) == owner, "Missing ownership label")
        require(not any(service.get(k) for k in ("privileged", "devices", "cap_add", "env_file", "secrets",
                                                "configs", "volumes_from", "entrypoint", "container_name",
                                                "pid", "ipc", "userns_mode")), "Unsafe Compose capability")
        require(service.get("network_mode") in (None, "none"), "Host/foreign network refused")
        require(service.get("cap_drop") == ["ALL"] and service.get("security_opt") == ["no-new-privileges:true"],
                "Missing runtime protections")
        for mount in service.get("volumes", []):
            require(mount["type"] == "volume" and mount["source"] in config["volumes"], "Arbitrary mount refused")
        if name != "api":
            require(not service.get("ports"), "Unexpected published port")
        if name != "prepare-e5":
            require(not service.get("command"), "Launcher override refused")
    api, tests, prep = (services[k] for k in ("api", "tests", "prepare-e5"))
    for name, target in (("api", "runtime"), ("tests", "tests")):
        build = services[name]["build"]
        require(Path(build["context"]).resolve() == Path(repo).resolve()
                and build.get("target") == target and build.get("dockerfile", "Dockerfile") == "Dockerfile"
                and not any(build.get(k) for k in ("additional_contexts", "secrets", "ssh", "args", "network")),
                "Foreign/overridden build recipe")
    ports = api["ports"]
    require(len(ports) == 1 and ports[0].get("host_ip") == "127.0.0.1"
            and ports[0]["target"] == 8000 and ports[0].get("protocol", "tcp") == "tcp", "Non-loopback publication")
    port = int(ports[0]["published"])
    require(1024 <= port <= 65535, "Invalid host port")
    env = api["environment"]
    require(env["BIONOESIS_OLLAMA_URL"] == local_url(url)
            and env["BIONOESIS_CACHE_DIR"] == "/data/cache"
            and env["HF_HOME"] == "/data/models"
            and env["SENTENCE_TRANSFORMERS_HOME"] == "/data/models/hub"
            and str(env["HF_HUB_OFFLINE"]) == str(env["TRANSFORMERS_OFFLINE"]) == "1", "Unsafe API environment")
    require(env.get("BIONOESIS_HOST") == "0.0.0.0"
            and set(env) == {"BIONOESIS_HOST", "BIONOESIS_OLLAMA_URL", "BIONOESIS_CACHE_DIR", "HF_HOME",
                             "SENTENCE_TRANSFORMERS_HOME", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"}, "Unexpected API administration")
    aliases = api.get("extra_hosts")
    require(aliases in ({"host.docker.internal": "host-gateway"}, ["host.docker.internal=host-gateway"],
                        ["host.docker.internal:host-gateway"]), "Ollama host-gateway mapping changed")
    require(not api.get("depends_on") and api.get("healthcheck", {}).get("test") == ["CMD", "python", "src/container_health.py"],
            "API lifecycle/healthcheck changed")
    mounts = lambda s: {(m["source"], m["target"], m.get("read_only", False)) for m in s.get("volumes", [])}
    require(mounts(api) == {("source-cache", "/data/cache", False), ("e5-models", "/data/models", True)},
            "API mount configuration changed")
    require(mounts(prep) == {("e5-models", "/data/models", False)}, "Preparation mounts changed")
    require(prep["command"] == ["python", "src/prepare_embeddings.py", "--cache-dir", "/data/models/hub", "--revision", revision or ""],
            "Preparation revision/command differs from authorization")
    require(prep.get("environment") == {"HF_HOME": "/data/models"}
            and not any(prep.get(key) for key in ("depends_on", "extra_hosts", "network_mode", "build"))
            and prep.get("networks") in (None, {"default": None}, {"default": {}})
            and prep.get("profiles") == ["prepare"]
            and prep.get("user") in (None, "10001:10001"), "Preparation environment/isolation changed")
    require(tests.get("network_mode") == "none" and not tests.get("volumes")
            and not tests.get("depends_on") and not tests.get("extra_hosts"), "Tests not isolated")
    test_env = tests["environment"]
    require(str(test_env.get("HF_HUB_OFFLINE")) == str(test_env.get("TRANSFORMERS_OFFLINE")) == "1"
            and str(test_env.get("BIONOESIS_CONTAINER_TESTS")) == "1"
            and test_env.get("BIONOESIS_OLLAMA_URL") == "http://127.0.0.1:9/api/generate", "Test environment changed")
    require(api.get("init") is True and api.get("stop_grace_period") in ("6m0s", "6m", "360s"), "API shutdown configuration changed")
    return port


class Docker:
    def __init__(self, workspace, evidence, url, revision, runner=None):
        self.workspace, self.evidence = workspace, evidence
        self.data = workspace.data
        self.repo, self.project = workspace.repo, self.data["project"]
        self.owner = self.data["owner"]
        self.tags = {key: "bionoesis-validation-" + self.owner[:16] + ":" + key for key in ("runtime", "tests")}
        self.env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
        self.env.update(COMPOSE_DISABLE_ENV_FILE="1", BIONOESIS_RUNTIME_IMAGE=self.tags["runtime"],
                        BIONOESIS_TEST_IMAGE=self.tags["tests"], BIONOESIS_VALIDATION_OWNER=self.owner,
                        BIONOESIS_OLLAMA_URL=local_url(url), BIONOESIS_E5_REVISION=revision or "")
        self.prefix = ["docker", "compose", "--project-name", self.project, "--file", str(self.repo / "compose.yaml"),
                       "--profile", "test", "--profile", "prepare"]
        self.runner = runner
        self.abort = lambda: None
        self.serial = 0
        self.serial_lock = threading.Lock()
        self.port = None
        self.stopped_at = None
        self.before_costly = lambda: None
        self.reviewed_compose_hash = None

    def run(self, args, timeout=30, check=True, data=None, safety=False):
        if not safety:
            self.abort()
        if args[:len(self.prefix)] == self.prefix and args[len(self.prefix):len(self.prefix) + 1] != ["config"]:
            require(self.reviewed_compose_hash is not None, "Compose operation requires validated configuration")
            require(digest(self.repo / "compose.yaml") == self.reviewed_compose_hash,
                    "Compose file changed after configuration review; mutation refused")
        costly = (args[:len(self.prefix)] == self.prefix and args[len(self.prefix):len(self.prefix) + 1] == ["build"]
                  or args[:2] == ["docker", "start"])
        if self.runner:
            if costly and not safety:
                self.before_costly()
            return self.runner(args, timeout=timeout, check=check, data=data, safety=safety)
        with self.serial_lock:
            self.serial += 1
            stem = "command-" + str(time.time_ns()) + "-" + str(self.serial)
        started = time.monotonic()
        self.evidence.write(stem + ".json", {"argv": args, "utc": now(), "timeout": timeout})
        with tempfile.TemporaryFile(dir=self.evidence.root) as stdin, tempfile.TemporaryFile(dir=self.evidence.root) as out, tempfile.TemporaryFile(dir=self.evidence.root) as err:
            if data is not None:
                stdin.write(json.dumps(data, allow_nan=False).encode())
                stdin.seek(0)
            if not safety:
                self.abort()
                if costly:
                    self.before_costly()
            proc = subprocess.Popen(args, cwd=self.repo, env=self.env, stdin=stdin, stdout=out, stderr=err)
            try:
                while proc.poll() is None:
                    if not safety:
                        self.abort()
                    if time.monotonic() - started >= timeout or os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > MAX_OUTPUT:
                        raise Incomplete("Command deadline/output limit; engine termination is not established")
                    try:
                        proc.wait(timeout=.2)
                    except subprocess.TimeoutExpired:
                        pass
            except BaseException:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
                raise
            out.seek(0)
            err.seek(0)
            if os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > MAX_OUTPUT:
                raise Incomplete("Command output exceeded the evidence budget")
            stdout, stderr = out.read(MAX_OUTPUT).decode(errors="replace"), err.read(MAX_OUTPUT).decode(errors="replace")
        self.evidence.write(stem + "-result.json", {"returncode": proc.returncode, "stdout": stdout,
                                                   "stderr": stderr, "seconds": time.monotonic() - started})
        if check and proc.returncode:
            raise RuntimeError(f"Command failed ({proc.returncode}): {stem}")
        return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)

    def inspect(self, kind, name, safety=False):
        args = ["docker", "inspect", name] if kind == "container" else ["docker", kind, "inspect", name]
        return decode(self.run(args, safety=safety).stdout)[0]

    def register(self):
        context = self.run(["docker", "context", "show"]).stdout.strip()
        detail = decode(self.run(["docker", "context", "inspect", context]).stdout)[0]
        endpoint = detail["Endpoints"]["docker"]["Host"]
        if endpoint != "unix:///var/run/docker.sock":
            raise Incomplete("Only the reviewed local Docker socket is supported")
        info = decode(self.run(["docker", "info", "--format", "{{json .}}"]).stdout)
        daemon = {"id": info["ID"], "endpoint": endpoint}
        self.run(["docker", "compose", "version"])
        if self.data["registered"]:
            require(self.data["daemon"] == daemon, "Docker daemon identity changed")
            self.verify()
            return
        for kind in ("container", "volume", "network"):
            self.require_empty_names(kind)
        for tag in self.tags.values():
            found = self.run(["docker", "image", "ls", "--quiet", "--filter", "reference=" + tag]).stdout.strip()
            require(not found, "Unowned validation image tag collision")
        self.data.update(registered=True, daemon=daemon)
        self.workspace.save()

    def require_empty_names(self, kind):
        if kind == "container":
            listed = self.run(["docker", "ps", "--all", "--filter", "name=" + self.project, "--format", "{{.ID}}"])
            require(not listed.stdout.strip(), "Unowned container name collision")
            listed = self.run(["docker", "ps", "--all", "--filter", "label=com.docker.compose.project=" + self.project,
                               "--format", "{{.ID}}"])
        else:
            listed = self.run(["docker", kind, "ls", "--filter", "name=" + self.project, "--format", "{{.Name}}"])
        require(not listed.stdout.strip(), "Unowned " + kind + " collision")

    def verify(self, creating=False):
        require(self.data["registered"], "Workspace not registered; mutation refused")
        for kind, plural in (("container", "containers"), ("volume", "volumes"), ("network", "networks")):
            if kind == "container":
                args = ["docker", "ps", "--all", "--filter", "name=" + self.project, "--format", "{{.ID}}"]
                names = set(self.run(args).stdout.split())
                labeled = set(self.run(["docker", "ps", "--all", "--filter", "label=com.docker.compose.project=" + self.project,
                                        "--format", "{{.ID}}"] ).stdout.split())
                require(names == labeled, "Foreign or renamed project container")
            else:
                names = set(self.run(["docker", kind, "ls", "--filter", "name=" + self.project, "--format", "{{.Name}}"] ).stdout.split())
            current = {}
            for name in names:
                item = self.inspect(kind, name)
                labels = item["Config"].get("Labels", {}) if kind == "container" else item.get("Labels", {})
                require(labels.get(OWNER_LABEL) == self.owner
                        and labels.get("com.docker.compose.project") == self.project, "Resource ownership not established")
                if kind == "container":
                    require(labels.get("com.docker.compose.service") in ("api", "tests", "prepare-e5")
                            and labels.get("com.docker.compose.project.working_dir") == str(self.repo), "Foreign container scope")
                    key = item["Id"]
                    identity = {k: item.get(k) for k in ("Id", "Name", "Created", "Image")}
                    require(item["Name"] in {"/" + self.project + "-" + service + "-1" for service in ("api", "tests", "prepare-e5")},
                            "Unexpected container name")
                else:
                    require(name in ({self.project + "_source-cache", self.project + "_e5-models"}
                                     if kind == "volume" else {self.project + "_default"}), "Unexpected project resource")
                    key = name
                    identity = {k: item.get(k) for k in (("Name", "CreatedAt", "Driver") if kind == "volume" else ("Name", "Id", "Created", "Driver"))}
                known = self.data[plural].get(key)
                require(known == identity or known is None and creating, "Unknown/replaced resource; adoption refused")
                current[key] = identity
            require(set(self.data[plural]) <= set(current), "Owned resource disappeared unexpectedly")
            if creating:
                self.data[plural].update(current)
        if creating:
            self.workspace.save()

    def config(self):
        before = digest(self.repo / "compose.yaml")
        config = decode(self.run(self.prefix + ["config", "--format", "json"]).stdout)
        require(digest(self.repo / "compose.yaml") == before, "Compose file changed while resolving configuration")
        self.port = validate_config(config, self.repo, self.project, self.owner, self.tags,
                                    self.env["BIONOESIS_OLLAMA_URL"], self.env["BIONOESIS_E5_REVISION"])
        self.reviewed_compose_hash = before
        return config

    def images(self, inputs, build, full, before_build):
        for role, service in (("runtime", "api"), ("tests", "tests")) if full else (("runtime", "api"),):
            known = self.data["images"].get(role)
            found = self.run(["docker", "image", "ls", "--quiet", "--filter", "reference=" + self.tags[role]]).stdout.strip()
            if known:
                require(bool(found) and self.inspect("image", self.tags[role])["Id"] == known["id"], "Owned image tag changed/disappeared")
            else:
                require(not found, "Image tag collision; no image adoption")
            if not known or known["inputs"] != inputs[role]:
                if not build:
                    raise Incomplete("Validation image missing/outdated; explicitly use --build")
                self.verify()
                before_build()
                self.run(self.prefix + ["build", service], timeout=1800)
                image = self.inspect("image", self.tags[role])
                require(image["Config"]["User"] == "10001:10001", "Image must run non-root")
                self.data["images"][role] = {"id": image["Id"], "inputs": inputs[role]}
                self.workspace.save()

    def create(self, service):
        self.verify()
        if service == "api":
            wait_port(self.port, self.stopped_at)
            self.stopped_at = None
        self.abort()
        self.run(self.prefix + ["create", "--no-build", "--pull", "never", service])
        self.verify(creating=True)
        container = self.service(service)
        expected = self.data["images"]["tests" if service == "tests" else "runtime"]["id"]
        require(container["Image"] == expected and container["Config"]["User"] == "10001:10001", "Unexpected container image/user")
        return container

    def service(self, service):
        matches = []
        for ident in self.data["containers"]:
            item = self.inspect("container", ident)
            require({k: item.get(k) for k in ("Id", "Name", "Created", "Image")} == self.data["containers"][ident],
                    "Container identity replaced")
            require(item["Config"].get("Labels", {}).get(OWNER_LABEL) == self.owner, "Container ownership changed")
            if item["Config"]["Labels"]["com.docker.compose.service"] == service:
                matches.append(item)
        require(len(matches) == 1, "Exactly one owned " + service + " container required")
        return matches[0]

    def start_job(self, service):
        item = self.create(service)
        self.run(["docker", "start", "--attach", item["Id"]], timeout=1800 if service == "prepare-e5" else 300)
        state = self.service(service)["State"]
        require(not state["Running"] and state["ExitCode"] == 0 and not state.get("OOMKilled"), "Container job failed")

    def start_api(self):
        item = self.create("api")
        self.run(["docker", "start", item["Id"]])
        self.api()

    def api(self):
        item = self.service("api")
        require(item["State"]["Running"], "API is not running")
        require(item["Image"] == self.data["images"]["runtime"]["id"], "Running API image identity changed")
        require(item["Config"]["Cmd"] == ["python", "src/server.py"], "Unexpected API launcher")
        require(item["HostConfig"].get("Privileged") is False
                and "ALL" in item["HostConfig"].get("CapDrop", [])
                and "no-new-privileges:true" in item["HostConfig"].get("SecurityOpt", [])
                and item["HostConfig"].get("NetworkMode") != "host"
                and not item["HostConfig"].get("Devices"), "Running API protections changed")
        require(item["HostConfig"]["PortBindings"] == {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(self.port)}]},
                "API publication changed")
        require({m.get("Name"): (m["Destination"], m["RW"]) for m in item["Mounts"]} == {
            self.project + "_source-cache": ("/data/cache", True), self.project + "_e5-models": ("/data/models", False)},
            "API mounts changed")
        require("BIONOESIS_OLLAMA_URL=" + self.env["BIONOESIS_OLLAMA_URL"] in item["Config"]["Env"], "Ollama URL changed")
        return item

    def probe(self, program, data=None, timeout=30):
        self.api()
        return decode(self.run(self.prefix + ["exec", "-T", "api", "python", "-c", program],
                               data=data, timeout=timeout).stdout)

    def logs(self):
        response = self.run(["docker", "logs", "--tail", "5000", "--timestamps", self.api()["Id"]])
        return response.stdout + response.stderr

    def stop(self):
        self.verify()
        reports = []
        for ident, identity in self.data["containers"].items():
            item = self.inspect("container", ident)
            require({k: item.get(k) for k in identity} == identity, "Stop identity mismatch")
            if not item["State"]["Running"]:
                continue
            self.run(["docker", "stop", "--time", "360", ident], timeout=375)
            state = self.inspect("container", ident)["State"]
            confirmed_at = time.monotonic()
            captured = self.run(["docker", "logs", "--tail", "100", ident])
            logs = captured.stdout + captured.stderr
            cooperative = (not state["Running"] and state["ExitCode"] in (0, 143)
                           and not state.get("OOMKilled") and "Application shutdown complete" in logs)
            require(cooperative, "Cooperative API stop not confirmed")
            self.stopped_at = confirmed_at
            reports.append({"id": ident, "state_confirmed": True, "forced": False, "cooperative": True})
        return reports

    def down(self):
        self.verify()
        require(all(not self.inspect("container", ident)["State"]["Running"] for ident in self.data["containers"]),
                "Refuse down before confirmed stop")
        self.run(self.prefix + ["down"])
        for kind in ("container", "network"):
            self.require_empty_names(kind)
        self.data["history"].append({"utc": now(), "containers": self.data["containers"], "networks": self.data["networks"]})
        self.data["containers"], self.data["networks"] = {}, {}
        self.workspace.save()
        self.verify()

    def protect(self):
        """No disk writes or volume/network dependency before targeted protection.

        Use a separate bounded subprocess channel: ordinary logging may be broken.
        Killing a Docker client is never reported as stopping the engine or Ollama.
        """
        reports = []
        deadline = time.monotonic() + 45
        def command(args, timeout):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Protection deadline")
            if self.runner:
                return self.runner(args, timeout=min(timeout, remaining), check=False, data=None, safety=True)
            return subprocess.run(args, cwd=self.repo, env=self.env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=min(timeout, remaining))
        for ident, identity in list(self.data["containers"].items()):
            report = {"id": ident, "attempted": False, "state_confirmed": False, "running": None,
                      "force_attempted": False, "force_command_succeeded": False, "forced": False,
                      "ollama_termination_proved": False}
            try:
                def inspect_owned():
                    require(self.data["registered"], "Unregistered emergency target")
                    item = decode(command(["docker", "inspect", ident], 3).stdout)[0]
                    labels = item["Config"].get("Labels", {})
                    require({k: item.get(k) for k in identity} == identity
                            and labels.get(OWNER_LABEL) == self.owner
                            and labels.get("com.docker.compose.project") == self.project
                            and labels.get("com.docker.compose.project.working_dir") == str(self.repo),
                            "Unowned emergency target")
                    return item

                item = inspect_owned()
                if item["State"]["Running"]:
                    report["attempted"] = True
                    try:
                        response = command(["docker", "stop", "--time", "5", ident], 8)
                        report["stop_returncode"] = response.returncode
                    except Exception as error:
                        report["stop_error"] = type(error).__name__
                    # A timed-out client says nothing about the daemon's stop.
                    # Always attempt reinspection within the same global budget.
                state = inspect_owned()["State"]
                report.update(state_confirmed=True, running=state["Running"], exit_code=state.get("ExitCode"),
                              forced=state.get("ExitCode") == 137 or state.get("OOMKilled", False))
                if state["Running"]:
                    report["force_attempted"] = True
                    try:
                        response = command(["docker", "kill", "--signal", "KILL", ident], 3)
                        report["force_command_succeeded"] = response.returncode == 0
                    except Exception as error:
                        report["force_error"] = type(error).__name__
                    state = inspect_owned()["State"]
                    report.update(running=state["Running"], exit_code=state.get("ExitCode"),
                                  forced=state.get("ExitCode") == 137 or state.get("OOMKilled", False)
                                  or report["force_command_succeeded"] and not state["Running"])
            except Exception as error:
                report.update(state_confirmed=False, running=None, error=type(error).__name__)
            reports.append(report)
        self.protection_reports = reports
        return reports
