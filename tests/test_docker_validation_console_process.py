"""Real interpreter shutdown with unread stdout; no Docker or network."""

import json
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("expected", [0, 3, 130])
def test_unread_stdout_preserves_exit_and_durable_reports(tmp_path, expected):
    root = Path(__file__).resolve().parents[1]
    program = r'''
import socket
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "tests"))
from docker_validation_helpers import FakeDocker, args, cli, runner, runtime

def forbidden(*a, **k):
    raise AssertionError("Live Docker/network boundary")
subprocess.Popen = forbidden
socket.socket = forbidden
cli.fingerprints = lambda repo: {"runtime": {"synthetic": "same"}, "tests": {}}
cli.Validation.observe = lambda self: None
expected = int(sys.argv[2])
FakeDocker.prepared = False
repo = Path(sys.argv[1])
with runtime.Workspace(repo, repo / "experiments/workspace") as workspace:
    validation = runner(workspace, args("full" if expected == 3 else "smoke"))
    if expected == 130:
        def interrupt():
            raise KeyboardInterrupt("Synthetic interruption")
        validation.ensure_api = interrupt
    # Larger than pipe capacity: the genuine Console daemon must remain in a
    # blocked OS write, while the parent deliberately never reads this pipe.
    validation.console.put("x" * (2 * 1024 * 1024))
    code = validation.run()
    assert validation.console.thread.is_alive(), "Output did not block as intended"
    assert code == expected
    assert (validation.root / "summary.md").is_file()
raise SystemExit(code)
'''
    child = subprocess.Popen([sys.executable, "-c", program, str(tmp_path), str(expected)],
                             cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        # Do not use communicate(): draining stdout would mask the shutdown bug.
        code = child.wait(timeout=15)
        errors = child.stderr.read()
        assert code == expected, errors.decode(errors="replace")
        assert errors == b""
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        child.stdout.close()
        child.stderr.close()
    reports = list((tmp_path / "experiments/workspace/runs").glob("*/report.json"))
    assert len(reports) == 1
    report = json.loads(reports[0].read_text())
    assert report["exit_code"] == expected
    assert report["status"] == {0: "PASS", 3: "INCOMPLETE", 130: "INTERRUPTED"}[expected]
