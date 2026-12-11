"""Server defaults and administration validation require no external services."""

from dataclasses import replace

import pytest

from cache import CacheConfig
from settings import ServerSettings


def test_loopback_defaults_and_no_storage_side_effects(tmp_path, monkeypatch):
    monkeypatch.setenv("BIONOESIS_CACHE_DIR", str(tmp_path / "cache"))
    settings = ServerSettings.from_env()
    assert settings.host == "127.0.0.1" and settings.port == 8000
    assert settings.cache.path == tmp_path / "cache"
    assert not settings.cache.path.exists()


@pytest.mark.parametrize("changes", [
    {"port": 0}, {"port": True}, {"timeout": float("inf")}, {"timeout": float("nan")},
    {"timeout": -1}, {"stream_put_timeout": 0}, {"stream_buffer_size": 0},
    {"allowed_models": ()}, {"allowed_models": ("",)}, {"default_model": "not-allowed"},
    {"ollama_url": "http://user:secret@localhost/api/generate"},
    {"ollama_url": "http://localhost/api/generate?secret=1"},
    {"ollama_url": "file:///api/generate"}, {"ollama_url": "http://localhost/other"},
    {"log_level": "NOTSET"}, {"cache": CacheConfig(enabled=False, allow_stale=True)},
    {"cache": CacheConfig(refresh=True, allow_stale=True)},
    {"cache": CacheConfig(enabled=False, refresh=True)},
    {"cache": CacheConfig(ttl_seconds=float("inf"))},
])
def test_invalid_settings_are_rejected(changes):
    with pytest.raises(ValueError):
        replace(ServerSettings(), **changes)


def test_explicit_server_configuration(monkeypatch, tmp_path):
    values = {"PORT": "8123", "OLLAMA_URL": "http://ollama:11434/api/generate",
              "DEFAULT_MODEL": "other", "ALLOWED_MODELS": "qwen3.5:2b, other",
              "CACHE_ENABLED": "false", "TIMEOUT": "12.5", "STREAM_BUFFER_SIZE": "3",
              "LOG_FILE": str(tmp_path / "server.log")}
    for key, value in values.items():
        monkeypatch.setenv("BIONOESIS_" + key, value)
    settings = ServerSettings.from_env()
    assert settings.port == 8123 and settings.timeout == 12.5
    assert settings.allowed_models == ("qwen3.5:2b", "other")
    assert not settings.cache.enabled and settings.stream_buffer_size == 3
    assert settings.log_file == tmp_path / "server.log" and not settings.log_file.exists()


def test_environment_booleans_are_explicit(monkeypatch):
    monkeypatch.setenv("BIONOESIS_CACHE_ENABLED", "yes")
    with pytest.raises(ValueError):
        ServerSettings.from_env()


@pytest.mark.parametrize("name", ["cache.sqlite3", "cache.sqlite3-wal", "cache.sqlite3-shm", "cache.sqlite3-journal",
                                  "cache.sqlite3/nested/server.log"])
def test_log_destination_cannot_alias_cache_database(tmp_path, name):
    with pytest.raises(ValueError, match="cache database"):
        ServerSettings(cache=CacheConfig(tmp_path), log_file=tmp_path / name)
    assert not (tmp_path / "cache.sqlite3").exists()
