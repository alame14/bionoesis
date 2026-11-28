"""Local language model interface for Ollama."""

from dataclasses import dataclass
import logging

import requests
from instrumentation import RunMetrics
from logging_config import LoggingFailure

logger = logging.getLogger("bionoesis.llm")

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
    total_duration: float | None
    eval_count: int | None
    eval_duration: float | None
    done_reason: str | None = None
    prompt: str | None = None
    context: str | None = None
    load_duration: float | None = None
    prompt_eval_count: int | None = None
    prompt_eval_duration: float | None = None

    @property
    def tokens_per_second(self):
        """Use Ollama's output evaluation time, not client or total duration."""
        if self.eval_count is not None and self.eval_duration is not None and self.eval_duration > 0:
            return self.eval_count / self.eval_duration
        return None


def generate_answer(
    prompt: str, model: str = DEFAULT_MODEL, language: str = "auto", timeout: float = 300,
    max_tokens: int = 1024,
    context: str | None = None,
    metrics: RunMetrics | None = None,
) -> GenerationResult:
    """Generate an answer with a local Ollama model."""
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    metrics = metrics or RunMetrics()
    with metrics.stage("generation_call", sample_memory=True):
        return _generate(prompt, model, language, timeout, max_tokens, context, metrics)


def _generate(prompt, model, language, timeout, max_tokens, context, metrics):
    """Retain the exact payload prompt and normalize optional Ollama metrics."""
    metrics.sample_memory("before_generation")
    prompt = f"{language_instruction(language)}\n\n{prompt}"
    try:
        response = metrics.request("Ollama", "generation", "POST", OLLAMA_URL, lambda: requests.post(
            OLLAMA_URL,
            json={"model": model, "prompt": prompt, "stream": False, "think": False,
                  "options": {"num_predict": max_tokens}},
            timeout=timeout,
        ), parameters={"model": model, "stream": False, "think": False, "num_predict": max_tokens})
    except requests.Timeout:
        try:
            logger.error("Ollama generation timed out (timeout: %g seconds). Increase --timeout and try again.", timeout)
        except LoggingFailure:
            pass
        raise requests.Timeout(
            f"Ollama generation timed out (timeout: {timeout:g} seconds). "
            "Increase --timeout and try again."
        ) from None
    response.raise_for_status()
    data = response.json()

    def seconds(key):
        value = data.get(key)
        return value / 1e9 if value is not None else None

    return GenerationResult(
        model=data["model"],
        answer=data["response"],
        total_duration=seconds("total_duration"),
        eval_count=data.get("eval_count"),
        eval_duration=seconds("eval_duration"),
        done_reason=data.get("done_reason"),
        prompt=prompt,
        context=context,
        load_duration=seconds("load_duration"),
        prompt_eval_count=data.get("prompt_eval_count"),
        prompt_eval_duration=seconds("prompt_eval_duration"),
    )
