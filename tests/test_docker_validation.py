"""Fixed-profile integration tests with synthetic Docker, HTTP and memory only."""

import copy
import socket
import subprocess

import pytest

from docker_validation_helpers import FakeDocker, REVISION, args, cli, runner, runtime


@pytest.fixture(autouse=True)
def forbid_live_operations(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("Real subprocess/network operation in synthetic validation test")
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(cli.Validation, "observe", lambda self: None)
    monkeypatch.setattr(FakeDocker, "fail_query", None)
    monkeypatch.setattr(FakeDocker, "model_digest", "b" * 64)
    monkeypatch.setattr(FakeDocker, "prepared", True)
    monkeypatch.setattr(FakeDocker, "image_ids", {"runtime": "runtime", "tests": "tests"})


@pytest.fixture
def workspace(tmp_path):
    # Fingerprints use the real public tree, but all mutable data is synthetic.
    repo = tmp_path / "repo"
    repo.mkdir()
    with runtime.Workspace(repo, repo / "experiments/validation") as workspace:
        yield workspace


@pytest.fixture(autouse=True)
def synthetic_inputs(monkeypatch):
    monkeypatch.setattr(cli, "fingerprints", lambda repo: {"runtime": {"src/a.py": "same"}, "tests": {"test.py": "same"}})


def test_full_five_generations_and_combined_stream_persistence(workspace):
    validation = runner(workspace, args())
    assert validation.run() == 0
    assert [c for c in validation.ops.calls if c.startswith("query-")] == [
        "query-hybrid", "query-direct", "query-document", "query-graph", "query-hybrid-stream"]
    assert "tests" in validation.ops.calls
    assert validation.previous("hybrid")["cache_initially_empty"] is True
    assert validation.report["cleanup_confirmed"] is True
    assert workspace.data["blocked"] is None
    assert workspace.data["volumes"]
    assert set(validation.report["steps"]) == set(cli.STEPS)


def test_smoke_no_generation_regression_preparation_or_unload(workspace):
    validation = runner(workspace, args("smoke"))
    assert validation.run() == 0
    assert set(validation.report["steps"]) == {"images", "smoke"}
    assert not any(c.startswith("query-") for c in validation.ops.calls)
    assert "prepare-e5" not in validation.ops.calls and "tests" not in validation.ops.calls
    assert "ollama-unload" not in validation.ops.calls


def test_new_execution_reuses_storage_and_does_not_claim_cold(workspace):
    first = runner(workspace, args())
    assert first.run() == 0
    volumes = copy.deepcopy(workspace.data["volumes"])
    second = runner(workspace, args())
    assert second.run() == 0
    assert second.previous("hybrid")["cache_initially_empty"] is False
    assert workspace.data["volumes"] == volumes
    assert "prepare-e5" not in second.ops.calls


def test_completed_resume_refused_without_changing_proofs(workspace):
    first = runner(workspace, args())
    assert first.run() == 0
    before = {p.name: p.read_bytes() for p in first.root.iterdir() if p.is_file()}
    with pytest.raises(runtime.Incomplete, match="incomplete campaign"):
        runner(workspace, args(resume=first.root))
    assert {p.name: p.read_bytes() for p in first.root.iterdir() if p.is_file()} == before


def partial_run(workspace, monkeypatch):
    validation = runner(workspace, args())
    original = validation.query
    def query(mode, streaming=False):
        if mode == "document":
            raise runtime.Incomplete("Synthetic pre-admission memory refusal")
        return original(mode, streaming)
    monkeypatch.setattr(validation, "query", query)
    assert validation.run() == 3
    assert validation.report["cleanup_confirmed"] and workspace.data["blocked"] is None
    return validation


def test_same_model_name_changed_digest_refuses_resume(workspace, monkeypatch):
    first = partial_run(workspace, monkeypatch)
    monkeypatch.setattr(FakeDocker, "model_digest", "c" * 64)
    resumed = runner(workspace, args(resume=first.root))
    assert resumed.run() == 1
    assert "digest changed" in resumed.report["error"]
    assert not any(c.startswith("query-") for c in resumed.ops.calls)


def test_uncertain_inference_never_replayed_or_unloaded(workspace, monkeypatch):
    monkeypatch.setattr(FakeDocker, "fail_query", "direct")
    validation = runner(workspace, args(unload_ollama=True))
    assert validation.run() == 1
    assert validation.ops.calls.count("query-direct") == 1
    assert validation.ops.calls.count("ollama-unload") == 1  # Only the preceding successful hybrid.
    assert "protect" in validation.ops.calls
    assert workspace.data["blocked"] is not None
    assert not validation.report["cleanup_confirmed"]


def test_unload_only_after_five_successfully_completed_queries(workspace):
    validation = runner(workspace, args(unload_ollama=True))
    assert validation.run() == 0
    assert validation.ops.calls.count("ollama-unload") == 5
    first_query = validation.ops.calls.index("query-hybrid")
    assert "ollama-unload" not in validation.ops.calls[:first_query]


def test_memory_refusal_before_admission_is_safely_resumable(workspace, monkeypatch):
    validation = runner(workspace, args())
    original = validation.query
    def query(mode, streaming=False):
        if mode == "document":
            raise runtime.Incomplete("Synthetic pre-admission memory refusal")
        return original(mode, streaming)
    monkeypatch.setattr(validation, "query", query)
    assert validation.run() == 3
    assert workspace.data["blocked"] is None
    resumed = runner(workspace, args(resume=validation.root))
    assert resumed.run() == 0
    assert [c for c in resumed.ops.calls if c.startswith("query-")] == [
        "query-document", "query-graph", "query-hybrid-stream"]
    assert "error" not in resumed.report
    assert resumed.evidence.verify(resumed.report["prior_reports"][-1])["status"] == "INCOMPLETE"


def test_corrupt_checkpoint_refuses_reuse(workspace, monkeypatch):
    first = partial_run(workspace, monkeypatch)
    receipt = first.report["steps"]["hybrid"]["evidence"]
    (first.root / receipt["path"]).write_text("{}")
    resumed = runner(workspace, args(resume=first.root))
    assert resumed.run() == 1
    assert not any(c.startswith("query-") for c in resumed.ops.calls)


def test_model_acquisition_is_opt_in_and_only_once(workspace, monkeypatch):
    monkeypatch.setattr(FakeDocker, "prepared", False)
    first = runner(workspace, args())
    assert first.run() == 3
    assert workspace.data["blocked"] is None
    second = runner(workspace, args(prepare_e5=True))
    assert second.run() == 0
    assert second.ops.calls.count("prepare-e5") == 1


def test_durable_marker_retained_until_checkpoint(workspace):
    validation = runner(workspace, args())
    with validation.work("direct", "synthetic normal inference"):
        pass
    assert workspace.data["blocked"] is not None
    validation.checkpoint("direct", {"synthetic": True})
    assert workspace.data["blocked"] is None


@pytest.mark.parametrize("profile", ["smoke", "full"])
def test_dry_run_inert(profile, tmp_path):
    path = tmp_path / "absent"
    assert cli.main([profile, "--workspace", str(path), "--dry-run"]) == 0
    assert not path.exists()


@pytest.mark.parametrize("arguments", [["smoke", "--prepare-e5"], ["smoke", "--unload-ollama"],
                                      ["full", "--e5-revision", "main"], ["full", "--max-tokens", "0"],
                                      ["full", "--memory-wait-seconds", "nan"], ["full", "--resume", "x", "--prepare-e5"]])
def test_invalid_arguments_rejected_before_operations(arguments):
    with pytest.raises(SystemExit) as error:
        cli.main(arguments)
    assert error.value.code == 2


def test_full_requires_separate_authorizations():
    assert cli.main(["full"]) == 3


def test_interruption_blocks_resume_and_unload(workspace, monkeypatch):
    validation = runner(workspace, args(unload_ollama=True))
    original = validation.query
    def interrupted(mode, streaming=False):
        if mode == "direct":
            with validation.work(mode, "interrupted inference"):
                raise KeyboardInterrupt("synthetic")
        return original(mode, streaming)
    monkeypatch.setattr(validation, "query", interrupted)
    assert validation.run() == 130
    assert workspace.data["blocked"]
    assert validation.ops.calls.count("ollama-unload") == 1
    assert validation.report["operator_intervention_required"]


def test_failed_recreation_preserves_volumes_and_blocks_following_query(workspace, monkeypatch):
    validation = runner(workspace, args())
    original = validation.start_api
    calls = []
    def start():
        calls.append(1)
        if len(calls) == 2:
            with validation.mutation("recreation"):
                raise TimeoutError("synthetic create timeout")
        return original()
    monkeypatch.setattr(validation, "start_api", start)
    assert validation.run() == 1
    assert workspace.data["blocked"] and workspace.data["volumes"]
    assert "query-hybrid-stream" not in validation.ops.calls


def test_readiness_only_retries_transient_transport_errors(workspace, monkeypatch):
    validation = runner(workspace, args())
    validation.ops.start_api()
    from docker_validation_helpers import FakeHTTP
    old = FakeHTTP(8000)
    def transport(*a, **k):
        raise ConnectionError("synthetic old connection")
    monkeypatch.setattr(old, "request", transport)
    validation.http = old
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)
    assert validation.idle()["busy"] is False
    assert validation.http is not old


def test_malformed_health_not_retried(workspace, monkeypatch):
    validation = runner(workspace, args())
    validation.ops.start_api()
    from docker_validation_helpers import FakeHTTP
    validation.http = FakeHTTP(8000)
    def invalid(*a, **k):
        return {"status": 200, "body": {"status": "ok", "busy": "not-a-boolean"}}
    monkeypatch.setattr(validation.http, "request", invalid)
    with pytest.raises(ValueError):
        validation.idle()


@pytest.mark.parametrize("error", [ConnectionResetError(104, "Synthetic connection reset"),
                                 OSError(9, "Synthetic bad descriptor")])
def test_health_probe_records_error_message_and_errno(workspace, monkeypatch, error):
    validation = runner(workspace, args())
    validation.ops.start_api()
    from docker_validation_helpers import FakeHTTP
    old = FakeHTTP(8000)
    def fail(*a, **k):
        raise error
    monkeypatch.setattr(old, "request", fail)
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)
    validation.http = old
    assert validation.idle()["busy"] is False
    row = cli.checks.decode((validation.root / "readiness.jsonl").read_text().splitlines()[0])
    assert row["error"] == type(error).__name__
    assert row["message"] == str(error) and row["errno"] == error.errno
    assert row["retry"] == "GET health only"


@pytest.mark.parametrize("body", [None, []])
def test_empty_or_nonobject_health_rejected_without_transport_retry(workspace, monkeypatch, body):
    validation = runner(workspace, args())
    validation.ops.start_api()
    from docker_validation_helpers import FakeHTTP
    validation.http = FakeHTTP(8000)
    calls = []
    def empty(*a, **k):
        calls.append(1)
        return {"status": 200, "body": body}
    monkeypatch.setattr(validation.http, "request", empty)
    with pytest.raises(ValueError, match="Invalid health contract"):
        validation.idle()
    assert calls == [1]


def test_resume_changed_code_refused_without_operations(workspace, monkeypatch):
    first = partial_run(workspace, monkeypatch)
    monkeypatch.setattr(cli, "fingerprints", lambda repo: {"runtime": "changed"})
    with pytest.raises(ValueError, match="identity changed"):
        runner(workspace, args(resume=first.root))


def test_unload_requires_exclusivity_even_if_cli_is_bypassed(workspace):
    validation = runner(workspace, args(unload_ollama=True, exclusive_ollama=False))
    assert validation.run() == 1
    assert "ollama-unload" not in validation.ops.calls
    assert workspace.data["blocked"]


def test_checkpoint_write_failure_keeps_durable_inflight_marker(workspace, monkeypatch):
    validation = runner(workspace, args())
    with validation.work("direct", "completed but uncheckpointed generation"):
        pass
    def broken(*a, **k):
        raise OSError("synthetic full evidence filesystem")
    monkeypatch.setattr(validation.evidence, "write", broken)
    with pytest.raises(OSError):
        validation.checkpoint("direct", {})
    assert workspace.data["blocked"]


def test_persistent_busy_health_exhausts_one_deadline(workspace, monkeypatch):
    validation = runner(workspace, args())
    validation.ops.start_api()
    from docker_validation_helpers import FakeHTTP
    validation.http = FakeHTTP(8000)
    clock = [100.]
    def busy(*a, **k):
        return {"status": 200, "body": {"status": "ok", "version": "synthetic", "busy": True}}
    monkeypatch.setattr(validation.http, "request", busy)
    monkeypatch.setattr(cli.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    with pytest.raises(runtime.Incomplete, match="deadline"):
        validation.idle(1.2)
    assert clock[0] == 101.2


@pytest.mark.parametrize("newer_complete", [True, False])
def test_superseded_incomplete_campaign_refused_and_preserved(workspace, monkeypatch, newer_complete):
    older = partial_run(workspace, monkeypatch)
    before = {p.name: p.read_bytes() for p in older.root.iterdir() if p.is_file()}
    newer = runner(workspace, args()) if newer_complete else partial_run(workspace, monkeypatch)
    if newer_complete:
        assert newer.run() == 0
    assert workspace.data["latest_run"] == str(newer.root)
    with pytest.raises(runtime.Incomplete, match="superseded"):
        runner(workspace, args(resume=older.root))
    assert {p.name: p.read_bytes() for p in older.root.iterdir() if p.is_file()} == before


@pytest.mark.parametrize("role", ["runtime", "tests"])
def test_resume_checks_effective_image_ids_before_reusing_proofs(workspace, monkeypatch, role):
    older = partial_run(workspace, monkeypatch)
    recorded = copy.deepcopy(workspace.data["images"])
    monkeypatch.setattr(FakeDocker, "image_ids", {**FakeDocker.image_ids, role: "unexpected-image"})
    resumed = runner(workspace, args(resume=older.root))
    assert resumed.run() == 1
    assert workspace.data["images"] == recorded == resumed.report["images"]
    assert "Effective image identity changed" in resumed.report["error"]
    assert "start" not in resumed.ops.calls
    assert not any(c.startswith("query-") for c in resumed.ops.calls)


@pytest.mark.parametrize("changed", ["sqlite", "e5", "volume"])
def test_resume_rejects_unexpected_persistent_state_without_inference(workspace, monkeypatch, changed):
    older = partial_run(workspace, monkeypatch)
    if changed == "sqlite":
        workspace.data["fake_rows"][0]["digest"] = "0" * 64
    elif changed == "volume":
        workspace.data["volumes"]["cache"]["CreatedAt"] = "unexpected replacement"
    else:
        original = FakeDocker.probe
        def altered(self, program, *a, **k):
            value = original(self, program, *a, **k)
            if program == cli.checks.E5_PROBE:
                value["manifest_sha256"] = "0" * 64
            return value
        monkeypatch.setattr(FakeDocker, "probe", altered)
    resumed = runner(workspace, args(resume=older.root))
    assert resumed.run() == 1
    assert "Persistent state changed" in resumed.report["error"]
    assert not any(c.startswith("query-") for c in resumed.ops.calls)


def test_initial_startup_enables_monitoring_and_rechecks_at_actual_start(workspace, monkeypatch):
    validation = runner(workspace, args("smoke"))
    original_gate = validation.memory.gate
    gates = []
    def gate(mode, budget):
        assert validation.memory.active is True
        gates.append((mode, budget))
        return original_gate(mode, budget)
    monkeypatch.setattr(validation.memory, "gate", gate)
    monkeypatch.setattr(validation.memory, "start", lambda: gates.append(("monitor-active", validation.memory.active)))
    assert validation.run() == 0
    assert gates[0] == ("monitor-active", True)
    # Admission, check after durable lifecycle marker, final pre-start callback.
    assert gates[1:4] == [("direct", 180), ("direct", 0), ("direct", 0)]


def test_resume_requires_valid_sqlite_not_only_a_matching_inventory(workspace, monkeypatch):
    older = partial_run(workspace, monkeypatch)
    workspace.data["fake_rows"][0]["payload_valid"] = False
    resumed = runner(workspace, args(resume=older.root))
    assert resumed.run() == 1
    assert "SQLite integrity/format invalid" in resumed.report["error"]
    assert not any(c.startswith("query-") for c in resumed.ops.calls)


@pytest.mark.parametrize("phase", ["stop", "drain"])
def test_cleanup_emergency_never_returns_pass(workspace, monkeypatch, phase):
    validation = runner(workspace, args("smoke"))
    target, name = (validation.ops, "stop") if phase == "stop" else (validation.memory, "close")
    original = getattr(target, name)
    def emergency(*a, **k):
        validation.memory.trip("Synthetic late cleanup emergency")
        return original(*a, **k)
    monkeypatch.setattr(target, name, emergency)
    assert validation.run() == 130
    assert validation.report["status"] == "INTERRUPTED"
    assert validation.report["cleanup_confirmed"] is False
    assert validation.report["operator_intervention_required"] is True
    assert workspace.data["blocked"]
