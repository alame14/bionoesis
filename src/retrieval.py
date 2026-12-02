"""Document chunking and semantic retrieval adapted from WikiRAG."""

from dataclasses import dataclass
import io
import logging

import numpy as np

from europe_pmc import Document
from instrumentation import RunMetrics
from cache import cache_key
from errors import EmbeddingUnavailable
from embedding_model import EMBEDDING_MODEL, embedding_identity, cache_identity, verify_loaded_encoder

logger = logging.getLogger("bionoesis.retrieval")


def load_encoder(identity, metrics):
    if not identity or not identity.get("_snapshot"):
        raise EmbeddingUnavailable("A complete, identifiable local E5 snapshot is required")
    with metrics.stage("embedding_model_loading", sample_memory=True):
        from sentence_transformers import SentenceTransformer

        encoder = SentenceTransformer(identity["_snapshot"], local_files_only=True, trust_remote_code=False,
                                      backend="torch", model_kwargs={"use_safetensors": True})
        encoder.max_seq_length = 512
        metrics.embedding_loaded = True
        return encoder


def vector_payload(vector):
    stream = io.BytesIO()
    np.save(stream, vector, allow_pickle=False)
    return stream.getvalue()


def validate_vector(vector):
    if (vector.ndim != 1 or vector.size == 0 or vector.dtype != np.float32 or not np.isfinite(vector).all()
            or not np.isclose(np.linalg.norm(vector), 1.0, atol=0.005)):
        raise ValueError("Invalid embedding vector")
    return vector


def decode_vector(payload):
    vector = np.load(io.BytesIO(payload), allow_pickle=False)
    if not isinstance(vector, np.ndarray):
        vector.close()
        raise ValueError("Expected an uncompressed numeric vector")
    return validate_vector(vector)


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
                    if current:
                        chunks.append(current)
                        current = ""
                    split_at = ((len(word) - 1) // chunk_size) * chunk_size
                    chunks.extend(word[offset:offset + chunk_size] for offset in range(0, split_at, chunk_size))
                    word = word[split_at:]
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
    identity = None
    if model is None:
        with metrics.stage("embedding_identity_resolution"):
            try:
                identity = embedding_identity()
            except (ValueError, OSError) as error:
                raise EmbeddingUnavailable("Cannot identify a supported local E5 snapshot") from error
    metrics.embedding_identity = cache_identity(identity) if identity else None
    metrics.embedding_provenance = {"method": "local_hf_snapshot" if identity else "caller_supplied",
        "snapshot_path": identity.get("_snapshot") if identity else None,
        "resolved": bool(identity and identity.get("_snapshot")), "loaded_verification": "not_performed",
        "vectors_reused_without_loading": False, "integrity": "trusted_cache_no_weight_hash"}
    texts = [f"passage: {p.text}" for p in passages]
    query_text = f"query: {question}"
    keys = list(dict.fromkeys(texts + [query_text]))
    vectors = {}

    def descriptor(text):
        return {"identity": cache_identity(identity), "text": text}

    def namespace(text):
        return "query_embedding" if text == query_text else "passage_embedding"

    if cache is not None and cache.config.enabled and identity and identity["revision"]:
        for text in keys:
            metrics.checkpoint()
            entry, _ = cache.get(namespace(text), descriptor(text), expiring=False)
            if entry is not None:
                try:
                    vector = decode_vector(entry.payload)
                    if vector.size != identity["_dimension"]:
                        raise ValueError("Cached embedding dimension contradicts the local snapshot")
                    vectors[text] = vector
                except (ValueError, TypeError, OSError, EOFError):
                    cache.reject_read(namespace(text), descriptor(text))
                    logger.warning("event=invalid_embedding key=%s", cache_key(descriptor(text)))
    reused = set(vectors)

    def reject_reused():
        # Reject with the original read identity before changing provenance/keys.
        for text in reused:
            cache.reject_read(namespace(text), descriptor(text))
        vectors.clear()
        reused.clear()

    if len({vector.shape for vector in vectors.values()}) > 1:
        reject_reused()
    missing = [text for text in keys if text not in vectors]
    calculated_queries = 0
    if missing:
        model = model if model is not None else load_encoder(identity, metrics)
        verified = False
        if identity:
            with metrics.stage("embedding_loaded_verification"):
                verified = verify_loaded_encoder(model, identity)
            metrics.embedding_provenance["loaded_verification"] = "passed" if verified else "unavailable"
            if not verified:
                reject_reused()
                missing = keys
                logger.warning("event=embedding_identity_unverified; cache reuse and persistence disabled")

        def compute(items):
            nonlocal calculated_queries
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
                calculated_queries += 1
            return len(passages_missing)

        calculated = compute(missing)
        if len({v.shape for v in vectors.values()}) != 1 and reused:
            # A partial cache must never mix incompatible dimensions.
            reject_reused()
            calculated += compute(keys)
        for vector in vectors.values():
            validate_vector(vector)
            if identity and vector.size != identity["_dimension"]:
                raise ValueError("Encoded vector dimension contradicts the local snapshot")
        if len({v.shape for v in vectors.values()}) != 1:
            raise ValueError("Incompatible embedding dimensions")
        if cache is not None and identity and verified:
            for text in keys:
                metrics.checkpoint()
                if text not in reused:
                    cache.put(namespace(text), descriptor(text), vector_payload(vectors[text]))
        elif cache is not None:
            logger.warning("event=embedding_identity_unverified; vectors not persisted")
    else:
        calculated = 0
        metrics.avoided["embedding_model_loads"] += int(model is None)
        metrics.embedding_provenance["vectors_reused_without_loading"] = model is None
    metrics.avoided["passage_encodings"] += sum(text in reused for text in texts)
    metrics.avoided["query_encodings"] += int(query_text in reused)
    if metrics.statistics["documentary"] is not None:
        metrics.statistics["documentary"].update(passages_vectorized=calculated,
            passage_embeddings_reused=sum(text in reused for text in texts),
            query_embeddings_calculated=calculated_queries,
            query_embeddings_reused=int(query_text in reused))
    embeddings = np.stack([vectors[text] for text in texts])
    query = vectors[query_text]
    with metrics.stage("semantic_selection"):
        scores = embeddings @ query
        return [Passage(passages[i].text, passages[i].document, float(scores[i]))
                for i in np.argsort(scores)[::-1][:top_k]]
