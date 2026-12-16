"""Possession, command boundaries, memory safety and port lifecycle doubles."""

import copy
import errno
import json
import socket
import subprocess
import threading
from unittest.mock import MagicMock

import pytest

from docker_validation_helpers import args, checks, cli, runner, runtime


@pytest.fixture(autouse=True)
def no_live_boundary(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("Unexpected live boundary")
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)


@pytest.fixture
def workspace(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    with runtime.Workspace(repo, repo / "experiments/validation") as workspace:
        yield workspace


def completed(args, value="", code=0):
    return subprocess.CompletedProcess(args, code, value, "")


def test_workspace_lock_and_persistent_identity(workspace):
    owner = workspace.data["owner"]
    with pytest.raises(runtime.Incomplete, match="lock"):
        with runtime.Workspace(workspace.repo, workspace.root):
            pass
    workspace.__exit__()
    with runtime.Workspace(workspace.repo, workspace.root) as loaded:
        assert loaded.data["owner"] == owner


def test_workspace_rejects_unregistered_nonempty_directory(tmp_path):
    root = tmp_path / "experiments/validation"
    root.mkdir(parents=True)
    (root / "foreign.txt").write_text("user data")
    with pytest.raises(ValueError, match="Nonempty"):
        with runtime.Workspace(tmp_path, root):
            pass
    assert (root / "foreign.txt").read_text() == "user data"


@pytest.mark.parametrize("name", ["../escape", "/absolute"])
def test_evidence_escape_refused(tmp_path, name):
    with pytest.raises(ValueError):
        runtime.safe_path(tmp_path, name)


def test_evidence_symlink_refused(tmp_path):
    (tmp_path / "link").symlink_to(tmp_path / "target")
    with pytest.raises(ValueError, match="Symbolic"):
        runtime.safe_path(tmp_path, "link")


@pytest.mark.parametrize("mode,threshold", [("direct", 5), ("graph", 5), ("document", 5.5), ("hybrid", 6)])
def test_fixed_memory_gates_and_exact_boundary(tmp_path, mode, threshold):
    memory = runtime.Memory(runtime.Evidence(tmp_path), lambda: None,
                            measure=lambda: {"available": int(threshold * runtime.GIB)})
    memory.gate(mode, 0)
    memory.measure = lambda: {"available": int(threshold * runtime.GIB) - 1}
    with pytest.raises(runtime.Incomplete):
        memory.gate(mode, 0)


@pytest.mark.parametrize("available", [None, -1, True])
def test_unknown_memory_not_admitted(tmp_path, available):
    memory = runtime.Memory(runtime.Evidence(tmp_path), lambda: None, measure=lambda: {"available": available})
    with pytest.raises(runtime.Incomplete):
        memory.gate("direct", 0)


def test_bounded_memory_wait_does_not_reset_deadline(tmp_path):
    clock = [0.]
    memory = runtime.Memory(runtime.Evidence(tmp_path), lambda: None, measure=lambda: {"available": runtime.GIB},
                            clock=lambda: clock[0], sleep=lambda duration: clock.__setitem__(0, clock[0] + duration))
    with pytest.raises(runtime.Incomplete):
        memory.gate("hybrid", 12)
    assert clock[0] == 12


@pytest.mark.parametrize("available", [None, 0])
def test_two_bad_samples_latch_protection_without_evidence_writer(tmp_path, available):
    called = threading.Event()
    memory = runtime.Memory(runtime.Evidence(tmp_path), called.set, measure=lambda: {"available": available})
    memory.active = True
    memory.sample()
    assert not called.is_set()
    memory.sample()
    assert called.wait(1)
    with pytest.raises(runtime.SafetyStop):
        memory.gate("direct", 0)
    memory.close()


def test_stalled_evidence_does_not_block_host_sampling_or_protection(tmp_path):
    called = threading.Event()
    memory = runtime.Memory(runtime.Evidence(tmp_path), called.set, measure=lambda: {"available": 10 * runtime.GIB})
    for _ in range(11):
        memory.sample()
    assert called.wait(1)
    assert memory.reason == "Memory evidence writer stalled"
    memory.close()


def test_launch_time_recheck_refuses_without_leaving_inflight_marker(workspace, monkeypatch):
    monkeypatch.setattr(cli, "fingerprints", lambda repo: {})
    validation = runner(workspace, args())
    samples = iter([{"available": 8 * runtime.GIB}, {"available": runtime.GIB}])
    validation.memory.measure = lambda: next(samples)
    with pytest.raises(runtime.Incomplete):
        with validation.work("hybrid", "must not launch"):
            pytest.fail("Work admitted after margin disappeared")
    assert workspace.data["blocked"] is None


def test_port_reuseaddr_bind_and_listen(monkeypatch):
    probe = MagicMock()
    monkeypatch.setattr(socket, "socket", lambda *a: probe)
    runtime.port_probe(8000)
    actual = probe.__enter__.return_value
    actual.setsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    actual.bind.assert_called_once_with(("127.0.0.1", 8000))
    actual.listen.assert_called_once_with(1)


def test_port_retry_only_after_confirmed_owned_stop():
    clock, calls = [100.], []
    def probe(port):
        calls.append(port)
        raise OSError(errno.EADDRINUSE, "synthetic")
    with pytest.raises(runtime.Incomplete):
        runtime.wait_port(8000, probe=probe, clock=lambda: clock[0])
    assert len(calls) == 1
    with pytest.raises(runtime.Incomplete):
        runtime.wait_port(8000, stopped_at=100, probe=probe, clock=lambda: clock[0],
                          sleep=lambda duration: clock.__setitem__(0, clock[0] + duration))
    assert clock[0] == 110


def test_other_port_errno_never_retried():
    calls = []
    def probe(port):
        calls.append(port)
        raise OSError(errno.EACCES, "synthetic")
    with pytest.raises(runtime.Incomplete):
        runtime.wait_port(8000, stopped_at=0, probe=probe, clock=lambda: 0)
    assert calls == [8000]


class Engine:
    def __init__(self, workspace):
        self.workspace = workspace
        self.containers, self.volumes, self.networks = {}, {}, {}
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        if args[:2] == ["docker", "ps"]:
            return completed(args, "\n".join(self.containers))
        if args[:3] in (["docker", "volume", "ls"], ["docker", "network", "ls"]):
            mapping = self.volumes if args[1] == "volume" else self.networks
            return completed(args, "\n".join(mapping))
        if args[:2] == ["docker", "inspect"]:
            return completed(args, json.dumps([self.containers[args[-1]]]))
        if args[:3] in (["docker", "volume", "inspect"], ["docker", "network", "inspect"]):
            mapping = self.volumes if args[1] == "volume" else self.networks
            return completed(args, json.dumps([mapping[args[-1]]]))
        if args[:2] in (["docker", "stop"], ["docker", "kill"]):
            self.containers[args[-1]]["State"] = {"Running": False, "ExitCode": 143}
            return completed(args)
        if args[-1] == "down":
            self.containers.clear()
            self.networks.clear()
            return completed(args)
        if args[:2] == ["docker", "logs"]:
            return completed(args, "Application shutdown complete")
        raise AssertionError(args)

    def seed(self):
        data = self.workspace.data
        labels = {runtime.OWNER_LABEL: data["owner"], "com.docker.compose.project": data["project"],
                  "com.docker.compose.service": "api", "com.docker.compose.project.working_dir": str(self.workspace.repo)}
        self.containers["a" * 64] = {"Id": "a" * 64, "Name": "/" + data["project"] + "-api-1", "Created": "original",
                                     "Image": "image", "Config": {"Labels": labels}, "State": {"Running": True}}
        self.volumes[data["project"] + "_source-cache"] = {"Name": data["project"] + "_source-cache", "CreatedAt": "original", "Driver": "local", "Labels": labels}
        self.networks[data["project"] + "_default"] = {"Name": data["project"] + "_default", "Id": "network-1", "Created": "original", "Driver": "bridge", "Labels": labels}


@pytest.fixture
def owned(workspace):
    workspace.data["registered"] = True
    engine = Engine(workspace)
    engine.seed()
    ops = runtime.Docker(workspace, runtime.Evidence(workspace.root), cli.DEFAULT_URL, "a" * 40, runner=engine)
    (workspace.repo / "compose.yaml").write_text("# synthetic reviewed recipe\n")
    ops.reviewed_compose_hash = runtime.digest(workspace.repo / "compose.yaml")
    ops.verify(creating=True)
    return ops, engine


@pytest.mark.parametrize("kind", ["containers", "volumes", "networks"])
def test_replaced_resources_refused_before_mutation(owned, kind):
    ops, engine = owned
    item = next(iter(getattr(engine, kind).values()))
    item["CreatedAt" if kind == "volumes" else "Created"] = "foreign replacement"
    with pytest.raises(ValueError, match="replaced"):
        ops.stop()
    assert not any(command[:2] == ["docker", "stop"] for command in engine.calls)


def test_unknown_resources_never_adopted_for_cleanup(owned):
    ops, engine = owned
    ops.data["containers"] = {}
    with pytest.raises(ValueError, match="adoption"):
        ops.stop()
    assert not any(command[:2] == ["docker", "stop"] for command in engine.calls)


def test_down_preserves_volumes_and_retires_confirmed_network(owned):
    ops, engine = owned
    before = copy.deepcopy(ops.data["volumes"])
    ops.stop()
    ops.down()
    assert ops.data["volumes"] == before
    assert not ops.data["networks"] and not ops.data["containers"]
    assert ops.data["history"][-1]["networks"]
    engine.seed()
    next(iter(engine.networks.values()))["Id"] = "network-2"
    ops.verify(creating=True)
    assert next(iter(ops.data["networks"].values()))["Id"] == "network-2"
    assert all("-v" not in call and "prune" not in call for call in engine.calls)


def test_emergency_ignores_volume_anomaly_but_never_stops_foreign_container(owned):
    ops, engine = owned
    next(iter(engine.volumes.values()))["CreatedAt"] = "changed"
    reports = ops.protect()
    assert reports[0]["attempted"] and reports[0]["state_confirmed"]
    assert reports[0]["ollama_termination_proved"] is False
    engine.calls.clear()
    next(iter(engine.containers.values()))["Config"]["Labels"][runtime.OWNER_LABEL] = "foreign"
    reports = ops.protect()
    assert reports[0]["state_confirmed"] is False
    assert not any(call[:2] == ["docker", "stop"] for call in engine.calls)


def reviewed_config(workspace, ops):
    protections = {"labels": {runtime.OWNER_LABEL: workspace.data["owner"]}, "cap_drop": ["ALL"],
                   "security_opt": ["no-new-privileges:true"]}
    api = {**copy.deepcopy(protections), "image": ops.tags["runtime"], "build": {"context": str(workspace.repo), "target": "runtime"},
           "ports": [{"host_ip": "127.0.0.1", "published": "8000", "target": 8000}], "init": True, "stop_grace_period": "6m0s",
           "environment": {"BIONOESIS_HOST": "0.0.0.0", "BIONOESIS_OLLAMA_URL": cli.DEFAULT_URL, "BIONOESIS_CACHE_DIR": "/data/cache", "HF_HOME": "/data/models",
                           "SENTENCE_TRANSFORMERS_HOME": "/data/models/hub", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"},
           "extra_hosts": {"host.docker.internal": "host-gateway"},
           "healthcheck": {"test": ["CMD", "python", "src/container_health.py"]},
           "volumes": [{"type": "volume", "source": "source-cache", "target": "/data/cache"},
                       {"type": "volume", "source": "e5-models", "target": "/data/models", "read_only": True}]}
    tests = {**copy.deepcopy(protections), "image": ops.tags["tests"], "build": {"context": str(workspace.repo), "target": "tests"},
             "network_mode": "none", "environment": {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                 "BIONOESIS_CONTAINER_TESTS": "1", "BIONOESIS_OLLAMA_URL": "http://127.0.0.1:9/api/generate"}}
    prep = {**copy.deepcopy(protections), "image": ops.tags["runtime"], "command": ["python", "src/prepare_embeddings.py", "--cache-dir", "/data/models/hub", "--revision", "a" * 40],
            "environment": {"HF_HOME": "/data/models"}, "profiles": ["prepare"], "networks": {"default": None},
            "volumes": [{"type": "volume", "source": "e5-models", "target": "/data/models"}]}
    return {"services": {"api": api, "tests": tests, "prepare-e5": prep},
            "volumes": {name: {"name": workspace.data["project"] + "_" + name, "labels": protections["labels"]}
                        for name in ("source-cache", "e5-models")},
            "networks": {"default": {"name": workspace.data["project"] + "_default", "labels": protections["labels"]}}}


@pytest.mark.parametrize("mutation", ["none", "host-port", "bind", "socket", "privileged", "host-network", "root-entrypoint",
                                      "online", "test-network", "foreign-image", "foreign-context", "external-volume",
                                      "network-driver", "mount-writable", "owner", "worker-command", "extra-service", "no-cap-drop"])
def test_resolved_configuration_fails_closed(workspace, mutation):
    ops = runtime.Docker(workspace, runtime.Evidence(workspace.root), cli.DEFAULT_URL, "a" * 40)
    config = reviewed_config(workspace, ops)
    api = config["services"]["api"]
    if mutation == "host-port":
        api["ports"][0]["host_ip"] = "0.0.0.0"
    elif mutation in ("bind", "socket"):
        api["volumes"][0].update(type="bind", source="/var/run/docker.sock" if mutation == "socket" else "/home/user")
    elif mutation == "privileged":
        api["privileged"] = True
    elif mutation == "host-network":
        api["network_mode"] = "host"
    elif mutation == "root-entrypoint":
        api["entrypoint"] = ["sh"]
    elif mutation == "online":
        api["environment"]["HF_HUB_OFFLINE"] = "0"
    elif mutation == "test-network":
        config["services"]["tests"]["network_mode"] = "default"
    elif mutation == "foreign-image":
        api["image"] = "nominal-image"
    elif mutation == "foreign-context":
        api["build"]["context"] = "/foreign"
    elif mutation == "external-volume":
        config["volumes"]["e5-models"]["external"] = True
    elif mutation == "network-driver":
        config["networks"]["default"]["driver"] = "host"
    elif mutation == "mount-writable":
        api["volumes"][1]["read_only"] = False
    elif mutation == "owner":
        api["labels"][runtime.OWNER_LABEL] = "foreign"
    elif mutation == "worker-command":
        api["command"] = ["uvicorn", "--workers", "2"]
    elif mutation == "extra-service":
        config["services"]["foreign"] = {}
    elif mutation == "no-cap-drop":
        api["cap_drop"] = []
    call = lambda: runtime.validate_config(config, workspace.repo, workspace.data["project"], workspace.data["owner"], ops.tags, cli.DEFAULT_URL, "a" * 40)
    if mutation == "none":
        assert call() == 8000
    else:
        with pytest.raises(ValueError):
            call()


def test_stable_image_tags_reused_and_nominal_images_untouched(workspace, monkeypatch):
    inputs = {"runtime": {"source": "same"}, "tests": {"source": "same"}}
    workspace.data["images"] = {role: {"id": role + "-id", "inputs": inputs[role]} for role in inputs}
    calls = []
    def commands(args, **kwargs):
        calls.append(args)
        return completed(args, "present")
    ops = runtime.Docker(workspace, runtime.Evidence(workspace.root), cli.DEFAULT_URL, None, runner=commands)
    monkeypatch.setattr(ops, "inspect", lambda kind, tag: {"Id": tag.rsplit(":", 1)[1] + "-id"})
    ops.images(inputs, False, True, lambda: pytest.fail("No construction required"))
    owner = workspace.data["owner"][:16]
    assert calls == [
        ["docker", "image", "ls", "--quiet", "--filter", f"reference=bionoesis-validation-{owner}:{role}"]
        for role in ("runtime", "tests")
    ]
    with pytest.raises(runtime.Incomplete, match="outdated"):
        ops.images({"runtime": {"source": "changed"}}, False, False, lambda: None)


def test_web_inputs_invalidate_both_images_but_local_output_does_not(tmp_path):
    repo = tmp_path
    names = ("Dockerfile", ".dockerignore", "requirements.txt", "requirements-docker.lock",
             "requirements-dev.txt", "requirements-docker-dev.lock", "pyproject.toml", "compose.yaml",
             "frontend/index.html", "frontend/package.json", "frontend/package-lock.json", "frontend/tsconfig.json",
             "frontend/vite.config.ts", "frontend/src/styles.css", "frontend/tests/fixtures/direct.json",
             "frontend/tests/fixtures/contract-cases.json", "frontend/dist/index.html")
    for name in names:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("before")
    previous = runtime.fingerprints(repo)
    (repo / "frontend/dist/index.html").write_text("ignored")
    assert runtime.fingerprints(repo) == previous
    for name in ("frontend/package-lock.json", "frontend/src/styles.css"):
        (repo / name).write_text("after")
        current = runtime.fingerprints(repo)
        for role in ("runtime", "tests"):
            assert current[role][name] != previous[role][name]
        previous = current


def test_foreign_image_tag_not_adopted(workspace):
    ops = runtime.Docker(workspace, runtime.Evidence(workspace.root), cli.DEFAULT_URL, None,
                         runner=lambda args, **k: completed(args, "existing-unowned-id"))
    with pytest.raises(ValueError, match="collision"):
        ops.images({"runtime": {}}, True, False, lambda: pytest.fail("Must not build"))


def test_emergency_unknown_state_not_reported_as_stopped(owned):
    ops, engine = owned
    def broken(args, **kwargs):
        if args[:2] == ["docker", "inspect"]:
            raise TimeoutError("synthetic daemon unresponsive")
        return engine(args, **kwargs)
    ops.runner = broken
    report = ops.protect()[0]
    assert report["running"] is None and not report["state_confirmed"]


@pytest.mark.parametrize("command", ["build", "start-api", "start-job"])
def test_costly_command_final_gate_precedes_child_launch(workspace, command):
    calls = []
    def commands(args, **kwargs):
        calls.append(args)
        return completed(args)
    ops = runtime.Docker(workspace, runtime.Evidence(workspace.root), cli.DEFAULT_URL, None, runner=commands)
    (workspace.repo / "compose.yaml").write_text("# synthetic reviewed recipe\n")
    ops.reviewed_compose_hash = runtime.digest(workspace.repo / "compose.yaml")
    def refuse():
        raise runtime.NotLaunched("Synthetic late memory loss")
    ops.before_costly = refuse
    argv = {"build": ops.prefix + ["build", "api"], "start-api": ["docker", "start", "a" * 64],
            "start-job": ["docker", "start", "--attach", "a" * 64]}[command]
    with pytest.raises(runtime.NotLaunched):
        ops.run(argv)
    assert calls == []


def test_missing_recorded_volume_never_recreated_implicitly(owned):
    ops, engine = owned
    engine.volumes.clear()
    with pytest.raises(ValueError, match="disappeared"):
        ops.verify(creating=True)


def test_rejected_or_changed_compose_never_used_for_cleanup(owned):
    ops, engine = owned
    next(iter(engine.containers.values()))["State"] = {"Running": False, "ExitCode": 143}
    (ops.repo / "compose.yaml").write_text("# changed after review\n")
    with pytest.raises(ValueError, match="changed"):
        ops.down()
    assert not any(command[-1] == "down" for command in engine.calls)
    ops.reviewed_compose_hash = None
    with pytest.raises(ValueError, match="validated configuration"):
        ops.run(ops.prefix + ["down"])


@pytest.mark.parametrize("still_running", [True, False])
def test_stop_timeout_still_inspects_and_conditionally_forces(owned, still_running):
    ops, engine = owned
    ident = next(iter(engine.containers))
    def commands(args, **kwargs):
        if args[:2] == ["docker", "stop"]:
            engine.calls.append(args)
            if not still_running:
                engine.containers[ident]["State"] = {"Running": False, "ExitCode": 143}
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        if args[:2] == ["docker", "kill"]:
            engine.calls.append(args)
            engine.containers[ident]["State"] = {"Running": False, "ExitCode": 137}
            return completed(args)
        return engine(args, **kwargs)
    ops.runner = commands
    engine.calls.clear()
    report = ops.protect()[0]
    assert report["attempted"] and report["stop_error"] == "TimeoutExpired"
    assert report["state_confirmed"] and report["running"] is False
    assert report["force_attempted"] is still_running
    assert report["forced"] is still_running
    sequence = [command[1] for command in engine.calls]
    assert sequence == (["inspect", "stop", "inspect", "kill", "inspect"] if still_running else ["inspect", "stop", "inspect"])


@pytest.mark.parametrize("failure", ["ownership", "inspection", "kill"])
def test_timeout_never_forces_an_uncertain_target_or_claims_unknown_stop(owned, failure):
    ops, engine = owned
    ident = next(iter(engine.containers))
    timed_out = False
    def commands(args, **kwargs):
        nonlocal timed_out
        if args[:2] == ["docker", "stop"]:
            engine.calls.append(args)
            timed_out = True
            if failure == "ownership":
                engine.containers[ident]["Config"]["Labels"][runtime.OWNER_LABEL] = "unknown"
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        if args[:2] == ["docker", "inspect"] and timed_out and failure == "inspection":
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        if args[:2] == ["docker", "kill"]:
            engine.calls.append(args)
            engine.containers[ident]["State"] = {"Running": True, "ExitCode": 0}
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        return engine(args, **kwargs)
    ops.runner = commands
    engine.calls.clear()
    report = ops.protect()[0]
    assert report["attempted"]
    if failure == "kill":
        assert report["force_attempted"] and not report["force_command_succeeded"]
        assert report["state_confirmed"] and report["running"] is True
    else:
        assert not report["state_confirmed"] and report["running"] is None
        assert not any(call[:2] == ["docker", "kill"] for call in engine.calls)
    assert not report["forced"]


def test_stop_timeout_cannot_reset_global_protection_budget(owned, monkeypatch):
    ops, engine = owned
    clock = [100.]
    monkeypatch.setattr(runtime.time, "monotonic", lambda: clock[0])
    def commands(args, **kwargs):
        if args[:2] == ["docker", "stop"]:
            engine.calls.append(args)
            clock[0] += 45
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        return engine(args, **kwargs)
    ops.runner = commands
    engine.calls.clear()
    report = ops.protect()[0]
    assert report["attempted"] and not report["state_confirmed"]
    assert not report["force_attempted"] and report["running"] is None
    assert not any(call[:2] == ["docker", "kill"] for call in engine.calls)


def test_drain_started_protection_is_joined_before_close_returns(tmp_path):
    memory = runtime.Memory(runtime.Evidence(tmp_path), lambda: None)
    joined = []
    class Protection:
        def join(self, timeout):
            joined.append("protection")
        def is_alive(self):
            return False
    class Writer:
        def join(self, timeout):
            memory.tripped.set()
            memory.protection = Protection()
        def is_alive(self):
            return False
    memory.writer = Writer()
    memory.close()
    assert joined == ["protection"] and memory.tripped.is_set()


@pytest.mark.parametrize("role", ["runtime", "tests"])
def test_effective_image_replacement_refused_even_when_receipts_match(workspace, monkeypatch, role):
    inputs = {"runtime": {"source": "same"}, "tests": {"source": "same"}}
    workspace.data["images"] = {key: {"id": key + "-id", "inputs": inputs[key]} for key in inputs}
    original = copy.deepcopy(workspace.data["images"])
    calls = []
    def commands(args, **kwargs):
        calls.append(args)
        return completed(args, "present")
    ops = runtime.Docker(workspace, runtime.Evidence(workspace.root), cli.DEFAULT_URL, None, runner=commands)
    def inspect(kind, tag):
        key = tag.rsplit(":", 1)[1]
        return {"Id": "replaced" if key == role else key + "-id"}
    monkeypatch.setattr(ops, "inspect", inspect)
    with pytest.raises(ValueError, match="image tag changed"):
        ops.images(inputs, False, True, lambda: pytest.fail("No automatic rebuild"))
    assert workspace.data["images"] == original
    assert not any("build" in call for call in calls)


@pytest.mark.parametrize("mutation", ["revision", "environment", "proxy", "dependency", "network", "hosts", "root", "profile"])
def test_preparation_divergence_refused_before_any_acquisition(workspace, mutation):
    ops = runtime.Docker(workspace, runtime.Evidence(workspace.root), cli.DEFAULT_URL, "a" * 40)
    (workspace.repo / "compose.yaml").write_text("# reviewed synthetic config\n")
    config = reviewed_config(workspace, ops)
    prep = config["services"]["prepare-e5"]
    if mutation == "revision":
        prep["command"][-1] = "b" * 40
    elif mutation == "environment":
        prep["environment"]["HF_HOME"] = "/foreign"
    elif mutation == "proxy":
        prep["environment"]["HTTPS_PROXY"] = "http://unreviewed.invalid"
    elif mutation == "dependency":
        prep["depends_on"] = {"api": {"condition": "service_started"}}
    elif mutation == "network":
        prep["networks"] = {"foreign": None}
    elif mutation == "hosts":
        prep["extra_hosts"] = {"huggingface.co": "127.0.0.1"}
    elif mutation == "root":
        prep["user"] = "0"
    else:
        prep["profiles"] = []
    calls = []
    def commands(args, **kwargs):
        calls.append(args)
        return completed(args, json.dumps(config))
    ops.runner = commands
    with pytest.raises(ValueError):
        ops.config()
    assert ops.reviewed_compose_hash is None
    assert len(calls) == 1 and calls[0][-3:] == ["config", "--format", "json"]


def test_smoke_configuration_accepts_only_the_authorized_empty_revision(workspace):
    ops = runtime.Docker(workspace, runtime.Evidence(workspace.root), cli.DEFAULT_URL, None)
    config = reviewed_config(workspace, ops)
    config["services"]["prepare-e5"]["command"][-1] = ""
    assert runtime.validate_config(config, workspace.repo, workspace.data["project"], workspace.data["owner"],
                                   ops.tags, cli.DEFAULT_URL, None) == 8000
    config["services"]["prepare-e5"]["command"][-1] = "a" * 40
    with pytest.raises(ValueError, match="revision/command"):
        runtime.validate_config(config, workspace.repo, workspace.data["project"], workspace.data["owner"],
                                ops.tags, cli.DEFAULT_URL, None)
