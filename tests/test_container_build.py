"""Check build-context boundaries without Docker or external access."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_build_context_is_allowlisted():
    rules = (ROOT / ".dockerignore").read_text().splitlines()
    assert "**" in rules
    allowed = [rule[1:] for rule in rules if rule.startswith("!")]
    assert not any(name in allowed for name in (
        "AGENTS.md", "opencode.json", ".git/", "experiments/", "sources/", ".env"))
    assert "src/**/*.py" in allowed
    assert "tests/**/*.py" in allowed


def test_runtime_is_nonroot_and_contains_no_models():
    runtime = (ROOT / "Dockerfile").read_text().split("FROM runtime AS tests")[0]
    assert "@sha256:" in runtime
    assert "torch==2.15.0+cpu" in runtime
    assert "USER 10001:10001" in runtime
    assert "COPY src/ ./src/" in runtime
    assert "COPY . " not in runtime
    assert "snapshot_download" not in runtime
    assert "conda" not in runtime.lower()


def test_initial_cpu_install_uses_the_complete_lock():
    runtime = (ROOT / "Dockerfile").read_text().split("FROM runtime AS tests")[0]
    initial_install = next(line for line in runtime.splitlines() if line.startswith("RUN "))
    assert "torch==2.15.0+cpu -c requirements-docker.lock" in initial_install
    assert "--index-url https://download.pytorch.org/whl/cpu" in initial_install
    assert "torch.version.cuda is None" in runtime
