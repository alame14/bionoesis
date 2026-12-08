"""Real image checks, only inside the isolated container test service."""

import os
from importlib.metadata import distributions
from pathlib import Path
import socket
import shutil
import subprocess
import sys

import pytest
from packaging.utils import canonicalize_name

pytestmark = pytest.mark.skipif(os.environ.get("BIONOESIS_CONTAINER_TESTS") != "1",
                                reason="Requires the isolated Compose tests service")


def test_nonroot_network_and_mount_isolation():
    assert os.getuid() == 10001
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    mounts = Path("/proc/self/mountinfo").read_text().splitlines()
    assert not any(line.split()[4] in ("/data/cache", "/data/models", "/app") for line in mounts)
    assert os.environ["HF_HOME"].startswith("/tmp/")
    assert os.environ["HOME"].startswith("/tmp/")
    assert not Path("/var/run/docker.sock").exists()


def test_no_private_build_artifacts_or_models():
    root = Path("/app")
    assert not any((root / name).exists() for name in (
        ".git", ".env", "AGENTS.md", "opencode.json", "experiments", "sources", "_kenva"))
    assert not list(Path("/data/models").rglob("model.safetensors"))
    assert not list(Path("/data/cache").iterdir())
    assert shutil.which("node") is None and shutil.which("npm") is None
    assert not (root / "frontend/node_modules").exists()
    assert (root / "frontend/dist/index.html").is_file()
    assert list((root / "frontend/dist/assets").glob("*.js"))
    assert list((root / "frontend/dist/assets").glob("*.css"))


def test_cpu_dependency_imports_without_model_acquisition():
    result = subprocess.run(
        [sys.executable, "-c", "import torch; from sentence_transformers import SentenceTransformer; "
         "assert torch.version.cuda is None; assert torch.__version__ == '2.15.0+cpu'"],
        capture_output=True, text=True, timeout=90,
    )
    assert result.returncode == 0, result.stderr


def test_installed_inventory_exactly_matches_complete_locks():
    expected = {}
    for filename in ("requirements-docker.lock", "requirements-docker-dev.lock"):
        for line in (Path("/app") / filename).read_text().splitlines():
            if line and not line.startswith(("#", "-r")):
                name, version = line.split("==")
                expected[canonicalize_name(name)] = version
    actual = {canonicalize_name(item.metadata["Name"]): item.version for item in distributions()}
    assert actual == expected
