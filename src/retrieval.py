"""Document chunking and semantic retrieval adapted from WikiRAG."""

from dataclasses import dataclass
from importlib.metadata import version
import io
import logging
from pathlib import Path

import numpy as np

from europe_pmc import Document
from instrumentation import RunMetrics
from cache import cache_key

EMBEDDING_MODEL = "intfloat/multilingual-e5-small"
logger = logging.getLogger("bionoesis.retrieval")


def embedding_identity():
    """Resolve an immutable local snapshot without importing an encoder or networking."""
    from huggingface_hub import try_to_load_from_cache

    config = try_to_load_from_cache(EMBEDDING_MODEL, "config.json", revision="main")
    revision = Path(config).parent.name if isinstance(config, str) else None
    return {"name": EMBEDDING_MODEL, "revision": revision,
            "encoding": {"version": 1, "max_seq_length": 512, "normalize_embeddings": True,
                         "convert_to_numpy": True, "dtype": "float32", "prefixes": ["passage: ", "query: "],
                         "sentence_transformers": version("sentence-transformers"),
                         "transformers": version("transformers")}}


def load_encoder(identity, metrics):
    with metrics.stage("embedding_model_loading", sample_memory=True):
        from sentence_transformers import SentenceTransformer

        options = {"revision": identity["revision"]} if identity and identity["revision"] else {}
        encoder = SentenceTransformer(EMBEDDING_MODEL, **options)
        encoder.max_seq_length = 512
        metrics.embedding_loaded = True
        return encoder


def vector_payload(vector):
    stream = io.BytesIO()
    np.save(stream, vector, allow_pickle=False)
    return stream.getvalue()


def decode_vector(payload):
    vector = np.load(io.BytesIO(payload), allow_pickle=False)
    if vector.ndim != 1 or vector.size == 0 or vector.dtype != np.float32 or not np.isfinite(vector).all():
        raise ValueError("Invalid embedding vector")
    return vector


@dataclass
class Passage:
    """A text passage retaining its document provenance."""

    text: str
    document: Document
    score: float = 0.0


def chunk_text(text: str, chunk_size: int = 500) -> list[str]:
    """Split text at word boundaries, preserving short paragraphs."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    chunks, current = [], ""
    for paragraph in text.split("\n\n"):
        paragraph = " ".join(paragraph.split())
        if not paragraph:
            continue
        if len(paragraph) > chunk_size:
            if current:
                chunks.append(current)
                current = ""
            for word in paragraph.split():
                if len(word) > chunk_size:
                    raise ValueError("A word exceeds chunk_size")
                candidate = f"{current} {word}" if current else word
                if len(candidate) > chunk_size:
                    chunks.append(current)
                    current = word
                else:
                    current = candidate
            if current:
                chunks.append(current)
                current = ""
            continue
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if len(candidate) > chunk_size:
            chunks.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def semantic_search(question: str, passages: list[Passage], model, top_k: int = 5,
                    metrics: RunMetrics | None = None, *, cache=None) -> list[Passage]:
    """Rank passages by cosine similarity of normalized E5 embeddings."""
    if not passages or top_k <= 0:
        return []
    metrics = metrics or RunMetrics()
    identity = embedding_identity() if model is None and cache is not None and cache.config.enabled else None
    metrics.embedding_identity = identity
    texts = [f"passage: {p.text}" for p in passages]
    query_text = f"query: {question}"
    keys = list(dict.fromkeys(texts + [query_text]))
    vectors = {}

    def descriptor(text):
        return {"identity": identity, "text": text}

    def namespace(text):
        return "query_embedding" if text == query_text else "passage_embedding"

    if cache is not None and identity and identity["revision"]:
        for text in keys:
            entry, _ = cache.get(namespace(text), descriptor(text), expiring=False)
            if entry is not None:
                try:
                    vectors[text] = decode_vector(entry.payload)
                except (ValueError, TypeError, OSError, EOFError):
                    logger.warning("event=invalid_embedding key=%s", cache_key(descriptor(text)))
    reused = set(vectors)
    if len({vector.shape for vector in vectors.values()}) > 1:
        vectors.clear()
        reused.clear()
    missing = [text for text in keys if text not in vectors]
    if missing:
        model = model if model is not None else load_encoder(identity, metrics)
        # With a pinned revision the loader cannot silently switch model identity.
        # An initially unresolved snapshot is checked only after loading; no unknown
        # vectors were reused and only the now-resolved identity may be persisted.
        if cache is not None and identity and not identity["revision"]:
            identity = embedding_identity()
            metrics.embedding_identity = identity

        def compute(items):
            passages_missing = [text for text in items if text != query_text]
            if passages_missing:
                with metrics.stage("passage_embeddings", sample_memory=True):
                    encoded = np.asarray(model.encode(passages_missing, normalize_embeddings=True,
                                                       convert_to_numpy=True), dtype=np.float32)
                if encoded.ndim != 2 or len(encoded) != len(passages_missing):
                    raise ValueError("Invalid passage embedding batch")
                vectors.update(zip(passages_missing, encoded))
            if query_text in items:
                with metrics.stage("query_embedding", sample_memory=True):
                    vectors[query_text] = np.asarray(model.encode(query_text, normalize_embeddings=True,
                                                                 convert_to_numpy=True), dtype=np.float32)
            return len(passages_missing)

        calculated = compute(missing)
        if len({v.shape for v in vectors.values()}) != 1 and reused:
            # A partial cache must never mix incompatible dimensions.
            vectors.clear()
            reused.clear()
            calculated += compute(keys)
        for vector in vectors.values():
            if vector.ndim != 1 or vector.size == 0 or not np.isfinite(vector).all():
                raise ValueError("Invalid calculated embedding")
        if len({v.shape for v in vectors.values()}) != 1:
            raise ValueError("Incompatible embedding dimensions")
        if cache is not None and identity and identity["revision"]:
            for text in keys:
                if text not in reused:
                    cache.put(namespace(text), descriptor(text), vector_payload(vectors[text]))
        elif cache is not None:
            logger.warning("event=embedding_revision_unavailable; vectors not persisted")
    else:
        calculated = 0
        metrics.avoided["embedding_model_loads"] += int(model is None)
    metrics.avoided["passage_encodings"] += sum(text in reused for text in texts)
    metrics.avoided["query_encodings"] += int(query_text in reused)
    if metrics.statistics["documentary"] is not None:
        metrics.statistics["documentary"].update(passages_vectorized=calculated,
            passage_embeddings_reused=sum(text in reused for text in texts),
            query_embeddings_reused=int(query_text in reused))
    embeddings = np.stack([vectors[text] for text in texts])
    query = vectors[query_text]
    with metrics.stage("semantic_selection"):
        scores = embeddings @ query
        return [Passage(passages[i].text, passages[i].document, float(scores[i]))
                for i in np.argsort(scores)[::-1][:top_k]]
