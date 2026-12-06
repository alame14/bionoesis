"""Presentation tests with synthetic observations; no Docker, models or network."""

import io
import socket
import subprocess
import threading
import time

import pytest

from docker_validation_helpers import FakeDocker, args, cli, runner, runtime
import docker_validation_output as output


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("Unexpected live boundary")
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(cli.Validation, "observe", lambda self: None)
    monkeypatch.setattr(cli, "fingerprints", lambda repo: {"runtime": {"src/a.py": "same"}, "tests": {"test.py": "same"}})
    monkeypatch.setattr(FakeDocker, "prepared", True)
    monkeypatch.setattr(FakeDocker, "fail_query", None)


@pytest.fixture
def workspace(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    with runtime.Workspace(repo, repo / "experiments/validation") as workspace:
        yield workspace


def test_full_table_controls_metrics_and_final_inventory(workspace, capsys):
    validation = runner(workspace, args(unload_ollama=True))
    validation.evidence.append("memory.jsonl", {"available": 3 * runtime.GIB})
    validation.evidence.append("memory.jsonl", {"available": 2 * runtime.GIB})
    validation.evidence.append("resources.jsonl", {
        "python_rss": [{"rss_bytes": 456}], "cgroup": {"memory.current": "123"},
        "docker_stats": {"MemUsage": "1.5GiB / 4GiB"}, "phase": "hybrid:request", "phase_stable": True})
    assert validation.run() == 0
    report = validation.report
    assert len(report["steps"]) == 14
    assert all(v["status"] == "PASS" for v in report["steps"].values())
    assert report["controls"]["smoke/health"]["status"] == "PASS"
    assert report["controls"]["e5/prepare"]["status"] == "NOT_RUN"
    assert report["presentation"]["unload_status"] == "PASS"
    assert "5/5" in report["presentation"]["unload_detail"]
    assert report["resource_observations"]["host_available_min_sample_bytes"] == 2 * runtime.GIB
    assert report["resource_observations"]["docker_memory_max_sample_bytes"] == int(1.5 * runtime.GIB)
    summary = (validation.root / "summary.md").read_text()
    terminal = capsys.readouterr().out
    assert summary in terminal
    for label in ("synthetic-version", "Model identity: qwen3.5:2b", "Largest Python-process RSS sampled",
                  "SHA-256 inventory verification", "NOT_OBSERVED", "Stage durations", "Current invocation"):
        assert label in summary
    inventory = cli.checks.decode((validation.root / "SHA256.json").read_text())
    for name in ("summary.md", "report.json"):
        assert runtime.digest(validation.root / name) == inventory[name]
    assert report["presentation"]["inventory_generation"] == "PASS"
    assert report["presentation"]["inventory_verification"] == "NOT_OBSERVED"
    assert report["operator_intervention_required"] is False
    intervention = next(line for line in summary.splitlines() if "operator_intervention_required" in line)
    assert "false" in intervention


def test_smoke_missing_metrics_are_not_zero_or_unverified_e5(workspace):
    validation = runner(workspace, args("smoke"))
    assert validation.run() == 0
    text = (validation.root / "summary.md").read_text()
    for line in text.splitlines():
        if "sampled" in line and "|" in line:
            assert "Unavailable" in line and "NOT_OBSERVED" in line
    assert "not verified" in text
    assert "Verified:" not in text
    assert "Not requested" in text


def test_incomplete_control_and_future_not_run(workspace, monkeypatch):
    monkeypatch.setattr(FakeDocker, "prepared", False)
    validation = runner(workspace, args())
    assert validation.run() == 3
    assert validation.report["controls"]["e5/prepare"]["status"] == "INCOMPLETE"
    assert validation.report["controls"]["e5/integrity"]["status"] == "NOT_RUN"
    assert validation.report["step_results"]["e5"]["status"] == "INCOMPLETE"
    assert validation.report["step_results"]["hybrid"]["status"] == "NOT_RUN"
    assert "e5" not in validation.report["steps"]


def test_finalization_failure_never_reports_global_pass(workspace, monkeypatch):
    validation = runner(workspace, args("smoke"))
    def fail():
        raise OSError("Synthetic inventory write failure")
    monkeypatch.setattr(validation, "inventory", fail)
    assert validation.run() == 1
    assert validation.report["status"] == "FAIL"
    assert validation.report["presentation"]["inventory_generation"] == "FAIL"
    assert "Synthetic inventory write failure" in (validation.root / "summary.md").read_text()


def test_malformed_observation_keeps_truthful_final_report(workspace):
    validation = runner(workspace, args("smoke"))
    (validation.root / "resources.jsonl").write_text("not JSON\n")
    assert validation.run() == 1
    stored = cli.checks.decode((validation.root / "report.json").read_text())
    assert stored["status"] == "FAIL" and stored["exit_code"] == 1
    assert stored["presentation"]["inventory_generation"] == "FAIL"


@pytest.mark.parametrize("finalization", ["inventory", "observations"])
def test_interruption_survives_secondary_finalization_error(workspace, monkeypatch, capsys, finalization):
    validation = runner(workspace, args("smoke"))
    def interrupt():
        raise KeyboardInterrupt("Primary interruption")
    monkeypatch.setattr(validation, "ensure_api", interrupt)
    if finalization == "inventory":
        def fail():
            raise OSError("Secondary inventory failure")
        monkeypatch.setattr(validation, "inventory", fail)
    else:
        (validation.root / "resources.jsonl").write_text("invalid JSON\n")
    assert validation.run() == 130
    report = cli.checks.decode((validation.root / "report.json").read_text())
    assert report["status"] == "INTERRUPTED" and report["exit_code"] == 130
    assert "Primary interruption" in report["error"]
    assert report["finalization_error"]
    assert report["operator_intervention_required"] is True
    summary = (validation.root / "summary.md").read_text()
    assert "operator_intervention_required" in summary
    assert "true" in next(line for line in summary.splitlines() if "operator_intervention_required" in line)
    assert "Report finalization" in summary and report["finalization_error"] in summary
    assert "Primary interruption" in summary
    assert summary in capsys.readouterr().out


@pytest.mark.parametrize("timing", ["after-checkpoint", "between-stages"])
def test_interruption_does_not_downgrade_checkpoint(workspace, monkeypatch, timing):
    validation = runner(workspace, args("smoke"))
    checkpoint = validation.checkpoint
    pending = [False]
    def capture(step, value):
        checkpoint(step, value)
        if step == "images":
            if timing == "after-checkpoint":
                raise KeyboardInterrupt("After durable checkpoint")
            pending[0] = True
    check = validation.memory.check
    def between():
        if pending[0]:
            raise KeyboardInterrupt("Between stages")
        check()
    monkeypatch.setattr(validation, "checkpoint", capture)
    monkeypatch.setattr(validation.memory, "check", between)
    assert validation.run() == 130
    report = validation.report
    assert report["steps"]["images"]["status"] == "PASS"
    assert report["step_results"]["images"]["status"] == "PASS"
    assert report["controls"]["images/check"]["status"] == "PASS"
    assert "images/stage" not in report["controls"]
    assert report["step_results"]["smoke"]["status"] == "NOT_RUN"


def test_failed_assertion_is_a_failed_control_not_a_checkpoint(workspace, monkeypatch):
    validation = runner(workspace, args("smoke"))
    def fail():
        raise ValueError("Synthetic health assertion failure")
    monkeypatch.setattr(validation, "ensure_api", fail)
    assert validation.run() == 1
    assert validation.report["controls"]["smoke/startup"]["status"] == "FAIL"
    assert validation.report["controls"]["smoke/health"]["status"] == "NOT_RUN"
    assert "smoke" not in validation.report["steps"]


def test_progressive_not_observed_does_not_change_success(workspace, monkeypatch):
    validation = runner(workspace, args())
    original = validation.http_factory
    def factory(port):
        http = original(port)
        request = http.request
        def capture(*a, **k):
            value = request(*a, **k)
            for record in value.get("records", []):
                record["received_monotonic"] = 1
            return value
        http.request = capture
        return http
    validation.http_factory = factory
    assert validation.run() == 0
    assert validation.report["controls"]["hybrid-stream/progressive"]["status"] == "NOT_OBSERVED"


def test_corrupt_resume_has_no_verified_historical_controls(workspace, monkeypatch):
    monkeypatch.setattr(FakeDocker, "prepared", False)
    first = runner(workspace, args())
    assert first.run() == 3
    receipt = first.report["steps"]["smoke"]["evidence"]
    (first.root / receipt["path"]).write_text("{}")
    resumed = runner(workspace, args(resume=first.root))
    assert resumed.run() == 1
    assert resumed.report["controls"]["smoke/health"]["status"] == "NOT_OBSERVED"
    assert resumed.report["step_results"]["smoke"]["status"] != "PASS"


def test_resume_preserves_verified_durations_and_clears_stale_results(workspace, monkeypatch):
    validation = runner(workspace, args())
    original = validation.query
    def refuse(mode, streaming=False):
        if mode == "document":
            raise runtime.Incomplete("Synthetic refusal")
        return original(mode, streaming)
    monkeypatch.setattr(validation, "query", refuse)
    assert validation.run() == 3
    duration = validation.report["steps"]["hybrid"]["seconds"]
    resumed = runner(workspace, args(resume=validation.root))
    assert resumed.run() == 0
    assert resumed.report["step_results"]["hybrid"] == {"status": "PASS", "seconds": duration, "reused": True}
    assert resumed.report["controls"]["hybrid/response"]["reused"] is True
    assert resumed.report["controls"]["document/response"]["status"] == "PASS"
    assert "document/stage" not in resumed.report["controls"]
    assert "Reused checkpoint" in (resumed.root / "summary.md").read_text()


def test_periodic_output_uses_only_cached_real_progress(workspace, monkeypatch):
    validation = runner(workspace, args("smoke"))
    validation.memory.latest_sample = {"available": 2 * runtime.GIB}
    validation.phase = "hybrid:stream-request"
    validation.http = type("HTTP", (), {"partial": {"received_bytes": 42, "records": [
        {"event": {"type": "progress", "data": {"stage": "retrieval", "state": "started"}}}]}})()
    def forbidden(*a, **k):
        raise AssertionError("Presentation performed a probe")
    monkeypatch.setattr(validation.ops, "probe", forbidden)
    monkeypatch.setattr(validation.memory, "gate", forbidden)
    clock = [0]
    console = output.Console(validation.display_snapshot, clock=lambda: clock[0])
    console.begin("Hybrid NDJSON")
    clock[0] = 29
    console.tick()
    assert console.messages.empty()
    clock[0] = 30
    console.tick()
    text = console.messages.get_nowait()
    assert "elapsed 30s" in text and "2.000 GiB" in text
    assert "NDJSON records received: 1" in text and "retrieval started" in text
    assert "%" not in text
    validation.phase = "hybrid:cleanup"
    clock[0] = 60
    console.tick()
    assert "NDJSON records" not in console.messages.get_nowait()


def test_unavailable_heartbeat_does_not_invent_progress():
    clock = [0]
    console = output.Console(clock=lambda: clock[0])
    console.begin("E5 model preparation")
    clock[0] = 30
    console.tick()
    text = console.messages.get_nowait()
    assert "Unavailable" in text and "elapsed 30s" in text
    assert "progress" not in text and "%" not in text


def test_blocked_terminal_cannot_delay_memory_protection():
    entered, release, protected = threading.Event(), threading.Event(), threading.Event()
    class Blocked:
        def write(self, text):
            entered.set()
            release.wait(5)
        def flush(self):
            pass
    console = output.Console(stream=Blocked())
    console.start()
    console.emit("RUN", "Blocked output")
    try:
        assert entered.wait(1)
        started = time.monotonic()
        for _ in range(500):
            console.emit("RUN", "Queued output")
        console.put("Final table", final=True)
        memory = runtime.Memory(None, protected.set, measure=lambda: {"available": 1})
        memory.active = True
        memory.sample()
        memory.sample()
        assert protected.wait(1)
        console.close()
        assert time.monotonic() - started < 2
        assert console.dropped > 0
        assert "Final table" in list(console.messages.queue)
    finally:
        release.set()
        console.thread.join(timeout=2)


def test_broken_terminal_and_flush_behavior():
    class Broken:
        def write(self, text):
            raise BrokenPipeError("Synthetic")
    console = output.Console(stream=Broken())
    console.emit("PASS", "Control")
    console.start()
    console.close()
    assert console.broken
    class Flushed(io.StringIO):
        flushes = 0
        def flush(self):
            self.flushes += 1
    stream = Flushed()
    console = output.Console(stream=stream)
    console.emit("PASS", "Control")
    console.start()
    console.close()
    assert stream.flushes == 1 and "[PASS] Control" in stream.getvalue()


@pytest.mark.parametrize("value,expected", [("12MiB / 4GiB", 12 * 1024 ** 2), ("0B / 4GiB", 0),
                                           (None, None), ("unavailable", None)])
def test_docker_stats_observation_parser(value, expected):
    assert output.docker_memory(value) == expected


def test_inhibitor_delegation_and_confirmation(workspace, monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/synthetic/systemd-inhibit")
    class Delegated(Exception):
        pass
    calls = []
    def delegate(name, argv):
        calls.append((name, argv))
        raise Delegated
    monkeypatch.setattr(cli.os, "execvp", delegate)
    with pytest.raises(Delegated):
        cli.main(["smoke", "--inhibit-sleep"])
    name, argv = calls[0]
    assert name == "systemd-inhibit" and "--mode=block" in argv
    assert "--inhibit-sleep" not in argv and argv[-1] == "--inhibitor-child"
    validation = runner(workspace, args("smoke", inhibitor_child=True))
    assert validation.run() == 0
    assert validation.report["controls"]["preflight/inhibitor"]["status"] == "PASS"


def test_inhibitor_missing_and_dry_run(monkeypatch, capsys):
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    assert cli.main(["smoke", "--inhibit-sleep"]) == 3
    assert "unavailable" in capsys.readouterr().err
    assert cli.main(["smoke", "--inhibit-sleep", "--dry-run"]) == 0


def test_memory_wait_cache_reuses_existing_measurement():
    samples, messages = [], []
    clock = [0]
    def measure():
        samples.append(1)
        return {"available": 2 * runtime.GIB}
    memory = runtime.Memory(None, lambda: None, measure=measure, clock=lambda: clock[0],
                            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    memory.on_wait = messages.append
    with pytest.raises(runtime.Incomplete):
        memory.gate("direct", 5)
    assert len(samples) == 2 and len(messages) == 1
    assert memory.latest_sample["available"] == 2 * runtime.GIB
