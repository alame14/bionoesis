"""Transport-independent query options and shared CLI/API defaults."""

from dataclasses import dataclass, field, fields
import os

from cache import CacheConfig
from llm import DEFAULT_MODEL, OLLAMA_URL, validate_ollama_url

MODE_SOURCES = {"direct": (), "document": ("Europe PMC",), "graph": ("UniProt",),
                "hybrid": ("Europe PMC", "UniProt")}
MODES = tuple(MODE_SOURCES)
LANGUAGES = ("auto", "fr", "en")


@dataclass(frozen=True)
class QueryOptions:
    """Effective functional and execution settings for one experiment."""

    question: str
    protein: str
    mode: str = "direct"
    language: str = "auto"
    model: str = DEFAULT_MODEL
    timeout: float = 300
    max_tokens: int = 1024
    document_timeout: float = 60
    uniprot_timeout: float = 60
    limit: int = 10
    top_k: int = 5
    abstracts_only: bool = False
    stream: bool = False
    cache_config: CacheConfig = field(default_factory=CacheConfig)
    endpoint: str = OLLAMA_URL

    @classmethod
    def from_namespace(cls, namespace):
        """Adapt a CLI namespace once; never pass it to the application service."""
        values = {item.name: getattr(namespace, item.name)
                  for item in fields(cls) if hasattr(namespace, item.name)}
        values.setdefault("endpoint", os.environ.get("BIONOESIS_OLLAMA_URL", OLLAMA_URL))
        validate_ollama_url(values["endpoint"])
        return cls(**values)
