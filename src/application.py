"""Synchronous application service shared by command-line and HTTP adapters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import sys
import time
from typing import TYPE_CHECKING

import requests

from cache import LocalCache
from direct import answer_direct
from errors import ModelUnavailable
from instrumentation import RunMetrics
from llm import GenerationResult, OLLAMA_URL
from logging_config import LoggingFailure
from query_options import MODES, QueryOptions

if TYPE_CHECKING:
    from hybrid import HybridContext
    from retrieval import Passage
    from uniprot import Protein

logger = logging.getLogger("bionoesis.application")


@dataclass
class RunOutcome:
    """Retained engine values, without rebuilding evidence or serializing it."""

    options: QueryOptions
    result: GenerationResult | None
    passages: list[Passage]
    structured: Protein | None
    hybrid_context: HybridContext | None
    duration: float
    timestamp: str
    metrics: RunMetrics
    experiment_id: str

    def experiment(self):
        """Build the unchanged experimental export only when requested."""
        from experiment import build_experiment

        return build_experiment(self.options, self.result, self.passages, self.structured,
                                self.hybrid_context, self.duration, self.timestamp,
                                metrics=self.metrics, experiment_id=self.experiment_id)


def preflight(options, metrics):
    """Check Ollama/model availability, preserving the historical timing boundary."""
    logger.info("Checking Ollama availability...")
    start = time.perf_counter()
    endpoint = options.endpoint.rsplit("/", 1)[0] + "/tags"
    response = None
    try:
        try:
            response = metrics.request("Ollama", "model_check", "GET", endpoint,
                                       lambda: requests.get(endpoint, timeout=5))
            response.raise_for_status()
        except requests.RequestException:
            try:
                logger.error("Ollama is unavailable. Start Ollama and try again.")
            except LoggingFailure:
                pass
            raise
        finally:
            # JSON decoding and response cleanup were never part of this metric.
            metrics.preflight_duration = time.perf_counter() - start
        data = response.json()
        if (not isinstance(data, dict) or not isinstance(data.get("models", []), list)
                or any(not isinstance(item, dict) or not isinstance(item.get("name"), str)
                       for item in data.get("models", []))):
            raise ValueError("Invalid Ollama model list")
        available = {item["name"] for item in data.get("models", [])}
    finally:
        if response is not None:
            pending_error = sys.exc_info()[0] is not None
            try:
                response.close()
            except BaseException:
                if not pending_error:
                    raise
    logger.info("Ollama is available.")
    if options.model not in available:
        logger.error("Requested model is not available. Install the selected model with ollama pull.")
        raise ModelUnavailable("Requested generation model is not installed")


def run_query(options: QueryOptions, metrics: RunMetrics, experiment_id: str, *, on_chunk=None):
    """Own preflight, dispatch and per-run resources; never display or exit."""
    if options.mode not in MODES:
        raise ValueError("Unsupported query mode")
    metrics.checkpoint()
    metrics.progress("preflight", "started")
    try:
        preflight(options, metrics)
    finally:
        pending_error = sys.exc_info()[0] is not None
        try:
            metrics.progress("preflight", "finished", duration_seconds=metrics.preflight_duration,
                             outcome="error_or_interruption" if pending_error else "returned")
        except Exception:
            if not pending_error:
                raise
    metrics.checkpoint()
    logger.info("Starting pipeline.")
    passages, structured, hybrid_context = [], None, None
    pipeline_start = time.perf_counter()
    timestamp = datetime.now(timezone.utc).isoformat()
    metrics.pipeline_start = pipeline_start
    generation_options = {"stream": options.stream, "on_chunk": on_chunk if options.stream else None}
    if options.endpoint != OLLAMA_URL:
        generation_options["endpoint"] = options.endpoint
    cache = LocalCache(options.cache_config, metrics) if options.mode != "direct" else None
    if cache is not None:
        generation_options["cache"] = cache
    try:
        metrics.sample_memory("pipeline_start")
        common = dict(model=options.model, language=options.language, timeout=options.timeout,
                      max_tokens=options.max_tokens, metrics=metrics, **generation_options)
        if options.mode == "hybrid":
            from hybrid import answer_hybrid

            result, hybrid_context = answer_hybrid(
                options.question, options.protein, limit=options.limit,
                abstracts_only=options.abstracts_only, top_k=options.top_k,
                document_timeout=options.document_timeout, uniprot_timeout=options.uniprot_timeout,
                **common)
            passages, structured = hybrid_context.passages, hybrid_context.protein
        elif options.mode == "document":
            from document import answer_document

            result, passages = answer_document(
                options.question, options.protein, limit=options.limit,
                abstracts_only=options.abstracts_only, top_k=options.top_k,
                document_timeout=options.document_timeout, **common)
        elif options.mode == "graph":
            from graph import answer_graph

            result, structured = answer_graph(options.question, options.protein,
                                              uniprot_timeout=options.uniprot_timeout, **common)
        else:
            result = answer_direct(options.question, options.protein, **common)
    finally:
        pending_error = sys.exc_info()[0] is not None
        try:
            if cache is not None:
                cache.close()
        except BaseException:
            if not pending_error:
                raise
        finally:
            duration = time.perf_counter() - pipeline_start
            pending_error = sys.exc_info()[0] is not None
            try:
                metrics.sample_memory("pipeline_end")
                logger.info("event=pipeline_finished duration_seconds=%.6f outcome=%s", duration,
                            "error_or_interruption" if pending_error else "returned")
            except LoggingFailure:
                if not pending_error:
                    raise
    metrics.checkpoint()
    return RunOutcome(options, result, passages, structured, hybrid_context,
                      duration, timestamp, metrics, experiment_id)
