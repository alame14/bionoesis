"""Explicit server administration settings; no network, cache or model initialization."""

from dataclasses import dataclass, field
import math
import os
from pathlib import Path
from urllib.parse import urlsplit

from cache import CacheConfig
from llm import DEFAULT_MODEL, OLLAMA_URL

VERSION = "0.1.3"


@dataclass(frozen=True)
class ServerSettings:
    host: str = "127.0.0.1"
    port: int = 8000
    ollama_url: str = OLLAMA_URL
    default_model: str = DEFAULT_MODEL
    allowed_models: tuple[str, ...] = (DEFAULT_MODEL,)
    timeout: float = 300
    document_timeout: float = 60
    uniprot_timeout: float = 60
    cache: CacheConfig = field(default_factory=CacheConfig)
    log_level: str = "INFO"
    log_file: Path | None = None
    stream_buffer_size: int = 64
    stream_put_timeout: float = 5

    def __post_init__(self):
        if not self.host or type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("Invalid server address or port")
        url = urlsplit(self.ollama_url)
        if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment
                or not url.path.endswith("/api/generate")):
            raise ValueError("Ollama URL must end with /api/generate and contain no credentials or query")
        # Accessing port also validates malformed numeric URL ports, without I/O.
        url.port
        if (not self.allowed_models or any(not isinstance(model, str) or not model.strip()
                                           for model in self.allowed_models)
                or self.default_model not in self.allowed_models):
            raise ValueError("Default model must belong to the nonempty model allowlist")
        for value in (self.timeout, self.document_timeout, self.uniprot_timeout,
                      self.cache.ttl_seconds, self.stream_put_timeout):
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise ValueError("Timeouts and cache TTL must be finite and positive")
        if self.cache.allow_stale and (not self.cache.enabled or self.cache.refresh):
            raise ValueError("Stale recovery requires enabled, non-refreshing cache")
        if self.cache.refresh and not self.cache.enabled:
            raise ValueError("Cache refresh requires enabled storage")
        if (self.log_file is not None
                and Path(self.log_file).resolve() == (self.cache.path / "cache.sqlite3").resolve()):
            raise ValueError("Log destination must not target the cache database")
        if type(self.stream_buffer_size) is not int or self.stream_buffer_size <= 0:
            raise ValueError("Stream buffer size must be a positive integer")
        if self.log_level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            raise ValueError("Invalid application log level")

    @classmethod
    def from_env(cls):
        """Read only documented application variables; never load dotenv files."""
        def value(name, default):
            return os.environ.get("BIONOESIS_" + name, default)

        def boolean(name, default):
            raw = value(name, str(default).lower())
            if raw not in ("true", "false"):
                raise ValueError("Boolean server variables must be true or false")
            return raw == "true"

        directory, log_file = value("CACHE_DIR", None), value("LOG_FILE", None)
        return cls(
            host=value("HOST", cls.host), port=int(value("PORT", cls.port)),
            ollama_url=value("OLLAMA_URL", cls.ollama_url),
            default_model=value("DEFAULT_MODEL", cls.default_model),
            allowed_models=tuple(item.strip() for item in value("ALLOWED_MODELS", DEFAULT_MODEL).split(",")),
            timeout=float(value("TIMEOUT", cls.timeout)),
            document_timeout=float(value("DOCUMENT_TIMEOUT", cls.document_timeout)),
            uniprot_timeout=float(value("UNIPROT_TIMEOUT", cls.uniprot_timeout)),
            cache=CacheConfig(Path(directory) if directory is not None else None,
                              boolean("CACHE_ENABLED", True), boolean("CACHE_REFRESH", False),
                              float(value("CACHE_TTL_DAYS", 7)) * 86400,
                              boolean("ALLOW_STALE_CACHE", False)),
            log_level=value("LOG_LEVEL", cls.log_level),
            log_file=Path(log_file) if log_file is not None else None,
            stream_buffer_size=int(value("STREAM_BUFFER_SIZE", cls.stream_buffer_size)),
            stream_put_timeout=float(value("STREAM_PUT_TIMEOUT", cls.stream_put_timeout)),
        )
