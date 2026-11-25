"""Prompt construction and execution for BioNoesis direct mode."""

from llm import DEFAULT_MODEL, GenerationResult, generate_answer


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
) -> GenerationResult:
    """Answer a question in direct mode, without retrieval."""
    return generate_answer(
        build_prompt(question, protein), model=model, language=language, timeout=timeout,
        max_tokens=max_tokens,
    )
