"""Keep the test suite offline and independent of host memory conditions."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import instrumentation
from embedding_helpers import snapshot_identity


@pytest.fixture(autouse=True)
def offline_measurements(monkeypatch, tmp_path):
    # Default-behavior tests must not inherit host/container administrative URLs.
    monkeypatch.delenv("BIONOESIS_OLLAMA_URL", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    def unexpected_model(*args, **kwargs):
        raise AssertionError("Unexpected real encoder loading in an offline test")
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=unexpected_model))
    import retrieval
    identity = snapshot_identity(tmp_path / "hub")
    monkeypatch.setattr(retrieval, "embedding_identity", lambda: identity)
    def unexpected_network(*args, **kwargs):
        raise AssertionError("Unexpected live network access in an offline test")

    monkeypatch.setattr(requests.sessions.Session, "request", unexpected_network)
    monkeypatch.setattr(instrumentation.psutil, "virtual_memory",
                        lambda: SimpleNamespace(total=12000, available=6000))
    monkeypatch.setattr(instrumentation.psutil, "swap_memory",
                        lambda: SimpleNamespace(total=0, used=0))
    monkeypatch.setattr(instrumentation.psutil, "Process",
                        lambda: SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=1000)))
