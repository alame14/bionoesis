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


def test_validation_tooling_only_in_test_image():
    dockerfile = (ROOT / "Dockerfile").read_text()
    runtime, tests = dockerfile.split("FROM runtime AS tests")
    assert "COPY scripts/" not in runtime
    assert "COPY scripts/ ./scripts/" in tests
    allowed = (ROOT / ".dockerignore").read_text().splitlines()
    assert "!scripts/*.py" in allowed and "!scripts/*.sh" in allowed
    assert "!experiments/" not in allowed


def test_nominal_compose_defaults_preserved_with_validation_parameters():
    compose = (ROOT / "compose.yaml").read_text()
    assert compose.count('${BIONOESIS_RUNTIME_IMAGE:-bionoesis:0.1.3}') == 2
    assert '${BIONOESIS_TEST_IMAGE:-bionoesis-test:0.1.3}' in compose
    assert '"127.0.0.1:8000:8000"' in compose
    assert "io.bionoesis.validation.owner:" in compose
