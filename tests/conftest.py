"""Keep the test suite offline and independent of host memory conditions."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import instrumentation


@pytest.fixture(autouse=True)
def offline_measurements(monkeypatch):
    def unexpected_network(*args, **kwargs):
        raise AssertionError("Unexpected live network access in an offline test")

    monkeypatch.setattr(requests.sessions.Session, "request", unexpected_network)
    monkeypatch.setattr(instrumentation.psutil, "virtual_memory",
                        lambda: SimpleNamespace(total=12000, available=6000))
    monkeypatch.setattr(instrumentation.psutil, "swap_memory",
                        lambda: SimpleNamespace(total=0, used=0))
    monkeypatch.setattr(instrumentation.psutil, "Process",
                        lambda: SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=1000)))
