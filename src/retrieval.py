"""Document chunking and semantic retrieval adapted from WikiRAG."""

from dataclasses import dataclass

import numpy as np

from europe_pmc import Document

EMBEDDING_MODEL = "intfloat/multilingual-e5-small"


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


def semantic_search(question: str, passages: list[Passage], model, top_k: int = 5) -> list[Passage]:
    """Rank passages by cosine similarity of normalized E5 embeddings."""
    if not passages or top_k <= 0:
        return []
    embeddings = model.encode(
        [f"passage: {p.text}" for p in passages],
        normalize_embeddings=True, convert_to_numpy=True,
    )
    query = model.encode(f"query: {question}", normalize_embeddings=True, convert_to_numpy=True)
    scores = embeddings @ query
    return [Passage(passages[i].text, passages[i].document, float(scores[i]))
            for i in np.argsort(scores)[::-1][:top_k]]
