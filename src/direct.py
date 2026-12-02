"""Prompt construction and execution for BioNoesis direct mode."""

from collections.abc import Callable

from llm import DEFAULT_MODEL, GenerationResult, generate_answer
from instrumentation import RunMetrics


def build_prompt(question: str, protein: str) -> str:
    """Build a protein-aware prompt without external knowledge."""
    return (
        "You are a biological knowledge assistant. "
        "Use your own knowledge only; no external knowledge or sources have "
        "been retrieved. Be clear about uncertainty and do not invent facts.\n\n"
        f"Protein: {protein}\n"
        f"Question: {question}\n\n"
        "Answer:"
    )


def answer_direct(
    question: str, protein: str, model: str = DEFAULT_MODEL, language: str = "auto",
    timeout: float = 300,
    max_tokens: int = 1024,
    metrics: RunMetrics | None = None,
    *, stream: bool = False,
    on_chunk: Callable[[str], None] | None = None,
    endpoint: str | None = None,
) -> GenerationResult:
    """Answer a question in direct mode, without retrieval."""
    metrics = metrics or RunMetrics()
    with metrics.stage("context_and_prompt_building"):
        prompt = build_prompt(question, protein)
    return generate_answer(
        prompt, model=model, language=language, timeout=timeout,
        max_tokens=max_tokens, metrics=metrics, stream=stream, on_chunk=on_chunk,
        **({"endpoint": endpoint} if endpoint is not None else {}),
    )
