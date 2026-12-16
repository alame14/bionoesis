"""Check build-context boundaries without Docker or external access."""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def stage(name):
    dockerfile = (ROOT / "Dockerfile").read_text()
    return re.search(rf"^FROM \S+ AS {name}\n.*?(?=^FROM |\Z)", dockerfile, re.M | re.S)[0]


def test_build_context_is_allowlisted():
    rules = (ROOT / ".dockerignore").read_text().splitlines()
    assert "**" in rules
    allowed = [rule[1:] for rule in rules if rule.startswith("!")]
    assert not any(name in allowed for name in (
        "AGENTS.md", "opencode.json", ".git/", "experiments/", "sources/", ".env"))
    assert "src/**/*.py" in allowed
    assert "tests/**/*.py" in allowed


def test_runtime_is_nonroot_and_contains_no_models():
    runtime = stage("runtime")
    assert "@sha256:" in runtime
    assert "torch==2.15.0+cpu" in runtime
    assert "USER 10001:10001" in runtime
    assert "COPY src/ ./src/" in runtime
    assert "COPY . " not in runtime
    assert "snapshot_download" not in runtime
    assert "conda" not in runtime.lower()


def test_initial_cpu_install_uses_the_complete_lock():
    runtime = stage("runtime")
    initial_install = next(line for line in runtime.splitlines() if line.startswith("RUN "))
    assert "torch==2.15.0+cpu -c requirements-docker.lock" in initial_install
    assert "--index-url https://download.pytorch.org/whl/cpu" in initial_install
    assert "torch.version.cuda is None" in runtime


def test_validation_tooling_only_in_test_image():
    runtime, tests = stage("runtime"), stage("tests")
    assert "COPY scripts/" not in runtime
    assert "COPY scripts/ ./scripts/" in tests
    allowed = (ROOT / ".dockerignore").read_text().splitlines()
    assert "!scripts/*.py" in allowed and "!scripts/*.sh" in allowed
    assert "!experiments/" not in allowed


def test_nominal_compose_defaults_preserved_with_validation_parameters():
    compose = (ROOT / "compose.yaml").read_text()
    assert compose.count('${BIONOESIS_RUNTIME_IMAGE:-bionoesis:0.1.5}') == 2
    assert '${BIONOESIS_TEST_IMAGE:-bionoesis-test:0.1.5}' in compose
    assert '"127.0.0.1:8000:8000"' in compose
    assert "io.bionoesis.validation.owner:" in compose


def test_web_inputs_and_build_products_are_isolated():
    web, runtime = stage("web"), stage("runtime")
    assert re.fullmatch(r"FROM node:26\.\d+\.\d+-bookworm-slim@sha256:[0-9a-f]{64} AS web", web.splitlines()[0])
    assert (web.index('test "$node_version" = "v26.13.1"')
            < web.index("npm install --global npm@12.2.2 ")
            < web.index('test "$npm_version" = "12.2.2"')
            < web.index("RUN npm ci "))
    assert "npm ci " in web and "RUN npm run build" in web
    assert "COPY --from=web /web/dist/ ./frontend/dist/" in runtime
    assert "node_modules" not in runtime and "npm" not in runtime
    rules = (ROOT / ".dockerignore").read_text().splitlines()
    assert "!frontend/package-lock.json" in rules
    assert {rule for rule in rules if rule.startswith("!frontend")} == {
        "!frontend/package.json", "!frontend/package-lock.json", "!frontend/index.html",
        "!frontend/tsconfig.json", "!frontend/vite.config.ts", "!frontend/src/**/*.ts",
        "!frontend/src/**/*.tsx", "!frontend/src/**/*.css", "!frontend/tests/fixtures/direct.json",
        "!frontend/tests/fixtures/contract-cases.json",
    }
