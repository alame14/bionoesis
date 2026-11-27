"""Local language model interface for Ollama."""

from dataclasses import dataclass

import requests

OLLAMA_URL = "http://localhost:11434/api/generate"
DEFAULT_MODEL = "qwen3.5:2b"


def language_instruction(language: str) -> str:
    """Return the exact instruction prepended to every generation prompt."""
    instructions = {
        "auto": "Answer in the same language as the user's question.",
        "fr": "Answer in French.",
        "en": "Answer in English.",
    }
    if language not in instructions:
        raise ValueError("language must be one of: auto, fr, en")
    return instructions[language]


@dataclass
class GenerationResult:
    """Generated text and performance metrics returned by Ollama."""

    model: str
    answer: str
    total_duration: float
    eval_count: int
    eval_duration: float
    done_reason: str | None = None
    prompt: str | None = None
    context: str | None = None


def generate_answer(
    prompt: str, model: str = DEFAULT_MODEL, language: str = "auto", timeout: float = 300,
    max_tokens: int = 1024,
    context: str | None = None,
) -> GenerationResult:
    """Generate an answer with a local Ollama model."""
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    prompt = f"{language_instruction(language)}\n\n{prompt}"
    try:
        response = requests.post(
            OLLAMA_URL,
            json={"model": model, "prompt": prompt, "stream": False, "think": False,
                  "options": {"num_predict": max_tokens}},
            timeout=timeout,
        )
    except requests.Timeout as error:
        raise requests.Timeout(
            f"Ollama generation timed out (timeout: {timeout:g} seconds). "
            "Increase --timeout and try again."
        ) from error
    response.raise_for_status()
    data = response.json()

    return GenerationResult(
        model=data["model"],
        answer=data["response"],
        total_duration=data["total_duration"] / 1e9,
        eval_count=data["eval_count"],
        eval_duration=data["eval_duration"] / 1e9,
        done_reason=data.get("done_reason"),
        prompt=prompt,
        context=context,
    )
