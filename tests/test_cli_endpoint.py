"""CLI administrative endpoint configuration with simulated Ollama transport."""

import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import application
import llm
import main
from query_options import QueryOptions
from settings import ServerSettings


@pytest.mark.parametrize("endpoint", [None, "http://host.docker.internal:11434/api/generate",
                                     "https://relay.example:1234/ollama/api/generate"])
@pytest.mark.parametrize("stream", [False, True])
def test_cli_endpoint_controls_preflight_generation_and_export(monkeypatch, tmp_path, capsys, endpoint, stream):
    if endpoint is not None:
        monkeypatch.setenv("BIONOESIS_OLLAMA_URL", endpoint)
    expected = endpoint or llm.OLLAMA_URL
    tags = Mock()
    tags.json.return_value = {"models": [{"name": llm.DEFAULT_MODEL}]}
    get = Mock(return_value=tags)
    response = Mock()
    event = {"model": llm.DEFAULT_MODEL, "response": "Answer", "done": True}
    response.json.return_value = event
    response.iter_lines.return_value = [json.dumps(event).encode()]
    post = Mock(return_value=response)
    monkeypatch.setattr(application.requests, "get", get)
    monkeypatch.setattr(llm.requests, "post", post)
    destination = tmp_path / "experiment.json"
    args = ["main.py", "--question", "Role?", "--protein", "ANXA2", "--export", str(destination)]
    if stream:
        args.append("--stream")
    monkeypatch.setattr(sys, "argv", args)
    main.main()
    get.assert_called_once_with(expected.rsplit("/", 1)[0] + "/tags", timeout=5)
    assert post.call_args.args == (expected,)
    assert post.call_args.kwargs["json"]["stream"] is stream
    exported = json.loads(destination.read_text())
    assert exported["configuration"]["generation"]["endpoint"] == expected
    assert exported["schema_version"] == "1.3"
    assert "Answer" in capsys.readouterr().out
    tags.close.assert_called_once_with()
    response.close.assert_called_once_with()


@pytest.mark.parametrize("endpoint", [
    "", "file:///api/generate", "http://localhost/other",
    "http://user:secret@localhost/api/generate", "http://localhost/api/generate?secret=1",
    "http://localhost/api/generate#fragment", "http://localhost:invalid/api/generate",
    "http://localhost:70000/api/generate",
])
def test_cli_and_api_share_url_validation(monkeypatch, endpoint):
    monkeypatch.setenv("BIONOESIS_OLLAMA_URL", endpoint)
    with pytest.raises(ValueError):
        QueryOptions.from_namespace(SimpleNamespace(question="Role?", protein="ANXA2"))
    with pytest.raises(ValueError):
        ServerSettings.from_env()


def test_cli_invalid_environment_fails_before_network_without_leaking_url(monkeypatch, capsys):
    monkeypatch.setenv("BIONOESIS_OLLAMA_URL", "http://user:secret@localhost/api/generate")
    monkeypatch.setattr(sys, "argv", ["main.py", "--question", "Role?", "--protein", "ANXA2"])
    get, post = Mock(), Mock()
    monkeypatch.setattr(application.requests, "get", get)
    monkeypatch.setattr(llm.requests, "post", post)
    with pytest.raises(SystemExit) as failure:
        main.main()
    assert failure.value.code == 1
    get.assert_not_called()
    post.assert_not_called()
    captured = capsys.readouterr()
    assert "secret" not in captured.err + captured.out


def test_programmatic_options_do_not_read_cli_environment(monkeypatch):
    monkeypatch.setenv("BIONOESIS_OLLAMA_URL", "http://relay:11434/api/generate")
    assert QueryOptions("Role?", "ANXA2").endpoint == llm.OLLAMA_URL
