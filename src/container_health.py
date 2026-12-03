"""Lightweight process liveness check; never contact Ollama or load models."""

import json
from urllib.request import ProxyHandler, build_opener


def check_health():
    # Ignore ambient proxies for this fixed, container-local endpoint.
    with build_opener(ProxyHandler({})).open(
        "http://127.0.0.1:8000/api/v1/health", timeout=3
    ) as response:
        payload = json.load(response)
    if payload.get("status") != "ok":
        raise ValueError("API process is not healthy")


if __name__ == "__main__":
    check_health()
