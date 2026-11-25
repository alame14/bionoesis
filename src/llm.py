"""Local language model interface for Ollama."""

from dataclasses import dataclass

import requests

OLLAMA_URL = "http://localhost:11434/api/generate"
DEFAULT_MODEL = "qwen3.5:2b"


@dataclass
class GenerationResult:
    """Generated text and performance metrics returned by Ollama."""

    model: str
    answer: str
    total_duration: float
    eval_count: int
    eval_duration: float


def generate_answer(prompt: str, model: str = DEFAULT_MODEL) -> GenerationResult:
    """Generate an answer with a local Ollama model."""
    response = requests.post(
        OLLAMA_URL,
        json={"model": model, "prompt": prompt, "stream": False, "think": False},
        timeout=120,
    )
    response.raise_for_status()
    data = response.json()

    return GenerationResult(
        model=data["model"],
        answer=data["response"],
        total_duration=data["total_duration"] / 1e9,
        eval_count=data["eval_count"],
        eval_duration=data["eval_duration"] / 1e9,
    )
