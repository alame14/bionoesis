"""Run only the shell delegation boundary, with a fake Python executable."""

import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("script,profile", [("docker-smoke-test.sh", "smoke"), ("docker-validation.sh", "full")])
def test_shell_preserves_arguments_and_exit_status(tmp_path, script, profile):
    interpreter = tmp_path / "python3"
    interpreter.write_text("#!/bin/bash\nprintf '%s\\n' \"$@\"\nexit 42\n")
    interpreter.chmod(0o700)
    env = {**os.environ, "PATH": str(tmp_path) + ":/usr/bin:/bin"}
    result = subprocess.run(["bash", str(ROOT / "scripts" / script), "--model", "exact model; not shell code"],
                            capture_output=True, text=True, env=env, cwd=tmp_path, timeout=5)
    assert result.returncode == 42
    assert result.stdout.splitlines() == [str(ROOT / "scripts/docker_validation.py"), profile, "--model", "exact model; not shell code"]
