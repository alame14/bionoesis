"""Local language model interface for Ollama."""

from collections.abc import Callable
from dataclasses import dataclass
import json
import logging
import math
import time
from urllib.parse import urlsplit

import requests
from instrumentation import RunMetrics
from logging_config import LoggingFailure

logger = logging.getLogger("bionoesis.llm")

OLLAMA_URL = "http://localhost:11434/api/generate"
DEFAULT_MODEL = "qwen3.5:2b"


def validate_ollama_url(endpoint):
    """Validate the shared administrative generation URL without performing I/O."""
    url = urlsplit(endpoint)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or url.password is not None or url.query or url.fragment
            or not url.path.endswith("/api/generate")):
        raise ValueError("Ollama URL must end with /api/generate and contain no credentials or query")
    # Accessing port also validates malformed numeric URL ports, without I/O.
    url.port


class OllamaGenerationError(RuntimeError):
    """Ollama reported an error in the response body."""


class InvalidGenerationJSON(ValueError):
    """A generation event could not be decoded as UTF-8 JSON."""


class InvalidGenerationEvent(ValueError):
    """A generation event has missing or invalid required fields."""


class IncompleteGenerationStream(RuntimeError):
    """The stream ended without a final done=true event."""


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
    time_to_first_token_seconds: float | None = None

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
    *, stream: bool = False,
    on_chunk: Callable[[str], None] | None = None,
    endpoint: str | None = None,
) -> GenerationResult:
    """Return a complete answer; optionally deliver nonempty fragments synchronously.

    The callback is UI-independent, receives exact text, and is ignored unless
    stream is true. Callback errors propagate after the response is closed.
    """
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    metrics = metrics or RunMetrics()
    metrics.checkpoint()
    with metrics.stage("generation_call", sample_memory=True):
        return _generate(prompt, model, language, timeout, max_tokens, context, metrics, stream, on_chunk,
                         endpoint or OLLAMA_URL)


def _generate(prompt, model, language, timeout, max_tokens, context, metrics, stream, on_chunk, endpoint):
    """Retain the exact payload prompt and normalize optional Ollama metrics."""
    metrics.sample_memory("before_generation")
    prompt = f"{language_instruction(language)}\n\n{prompt}"
    request_start = None

    def send():
        nonlocal request_start
        metrics.checkpoint()
        request_start = time.perf_counter()
        return requests.post(
            endpoint,
            json={"model": model, "prompt": prompt, "stream": stream, "think": False,
                  "options": {"num_predict": max_tokens}},
            timeout=timeout, stream=stream,
        )

    def consume(response):
        response.raise_for_status()
        if stream:
            return _read_stream(response, request_start, metrics, on_chunk)
        data = response.json()
        if not isinstance(data, dict):
            raise InvalidGenerationEvent("Expected a generation object")
        if "error" in data:
            raise OllamaGenerationError("Ollama reported a generation error")
        _validate_final(data, data.get("response"))
        return data, data["response"], None

    try:
        data, answer, ttft = metrics.request(
            "Ollama", "generation", "POST", endpoint, send,
            parameters={"model": model, "stream": stream, "think": False, "num_predict": max_tokens},
            consume=consume,
        )
    except requests.Timeout:
        try:
            logger.error("Ollama generation timed out (timeout: %g seconds). Increase --timeout and try again.", timeout)
        except LoggingFailure:
            pass
        raise requests.Timeout(
            f"Ollama generation timed out (timeout: {timeout:g} seconds). "
            "Increase --timeout and try again."
        ) from None
    result = _generation_result(data, answer, prompt, context, ttft)
    if answer == "":
        logger.warning("event=generation_empty_response Ollama completed generation without response text.")
    logger.info("event=generation_finished stream=%s", stream)
    return result


def _read_stream(response, request_start, metrics, on_chunk):
    """Decode NDJSON incrementally; never normalize whitespace in response text."""
    fragments = []
    ttft = None
    # A one-byte read size avoids Requests' default 512-byte line buffering.
    # iter_lines still reconstructs complete lines before JSON/UTF-8 decoding.
    lines = iter(response.iter_lines(chunk_size=1))
    while True:
        metrics.checkpoint()
        try:
            line = next(lines)
        except StopIteration:
            break
        metrics.checkpoint()
        if not line:
            continue
        try:
            data = json.loads(line.decode("utf-8"))
        except (UnicodeError, ValueError):
            raise InvalidGenerationJSON("Invalid UTF-8 JSON in generation stream") from None
        if not isinstance(data, dict):
            raise InvalidGenerationEvent("Expected a generation object")
        if "error" in data:
            raise OllamaGenerationError("Ollama reported a generation error")
        done = data.get("done")
        fragment = data.get("response", "" if done is True else None)
        if (not isinstance(done, bool)
                or not isinstance(data.get("model"), str)
                or not isinstance(fragment, str)):
            raise InvalidGenerationEvent("Invalid generation event fields")
        if done:
            _validate_final(data, fragment)
        if fragment != "":
            if ttft is None:
                first_response = time.perf_counter()
                ttft = first_response - request_start
                if metrics.pipeline_start is not None:
                    metrics.time_to_first_response_seconds = first_response - metrics.pipeline_start
                logger.info("event=generation_first_response time_to_first_token_seconds=%.6f "
                            "time_to_first_response_seconds=%s", ttft, metrics.time_to_first_response_seconds)
            fragments.append(fragment)
            if on_chunk is not None:
                on_chunk(fragment)
        if done:
            return data, "".join(fragments), ttft
    metrics.checkpoint()
    raise IncompleteGenerationStream("Generation stream ended before done=true")


def _validate_final(data, answer):
    """Reject incomplete responses and invalid optional server metrics in either mode."""
    if (data.get("done") is not True or not isinstance(data.get("model"), str)
            or not isinstance(answer, str)
            or (data.get("done_reason") is not None and not isinstance(data["done_reason"], str))):
        raise InvalidGenerationEvent("Invalid final generation fields")
    for key in ("total_duration", "load_duration", "eval_duration", "prompt_eval_duration",
                "eval_count", "prompt_eval_count"):
        value = data.get(key)
        if value is None:
            continue
        valid = isinstance(value, int) if key.endswith("count") else isinstance(value, (int, float))
        try:
            valid = valid and not isinstance(value, bool) and value >= 0 and math.isfinite(value)
        except OverflowError:
            valid = False
        if not valid:
            raise InvalidGenerationEvent("Invalid final generation metric")


def _generation_result(data, answer, prompt, context, ttft):
    """Normalize the same optional final metrics for both response formats."""

    def seconds(key):
        value = data.get(key)
        return value / 1e9 if value is not None else None

    return GenerationResult(
        model=data["model"],
        answer=answer,
        total_duration=seconds("total_duration"),
        eval_count=data.get("eval_count"),
        eval_duration=seconds("eval_duration"),
        done_reason=data.get("done_reason"),
        prompt=prompt,
        context=context,
        load_duration=seconds("load_duration"),
        prompt_eval_count=data.get("prompt_eval_count"),
        prompt_eval_duration=seconds("prompt_eval_duration"),
        time_to_first_token_seconds=ttft,
    )
