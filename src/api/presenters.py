"""Public result projection and safe exception classification, without log parsing."""

from xml.etree.ElementTree import ParseError

import requests

from api.schemas import APIError, ErrorResponse, QueryResponse, QueryResult
from errors import ContextBudgetError, EmbeddingUnavailable, ModelUnavailable, ProteinResolutionError
from execution import ExecutionCancelled, OutputBlocked
from llm import (IncompleteGenerationStream, InvalidGenerationEvent,
                 InvalidGenerationJSON, OllamaGenerationError)
from logging_config import LoggingFailure
from source_client import temporary_failure


def present_result(outcome):
    """Share the export builder, then allowlist the public fields without mutating it."""
    data = outcome.experiment()
    memory = data["metrics"]["memory"]
    warnings = [{"code": event["kind"], "source": event["source"]}
                for event in data["degradation"]["events"]]
    if outcome.result is not None:
        if outcome.result.done_reason == "length":
            warnings.append({"code": "token_limit", "source": "Ollama"})
        if outcome.result.answer == "":
            warnings.append({"code": "empty_answer", "source": "Ollama"})
    if any(value is None for sample in outcome.metrics.memory_samples for key, value in sample.items()
           if key == "python_rss_bytes"):
        warnings.append({"code": "memory_measurement_unavailable", "source": None})
    deduplication = data["retrieval"]["deduplication"]
    if deduplication is not None and deduplication["conflicts"]:
        warnings.append({"code": "publication_identifier_conflict", "source": "Europe PMC"})
    warnings = list({(item["code"], item["source"]): item for item in warnings}.values())
    public = {
        **data, "schema_version": "1.0", "warnings": warnings,
        "metrics": {**data["metrics"], "memory": {
            "scope": "current_python_process_rss_snapshots",
            "python_rss_max_observed_bytes": memory["python_rss_max_observed_bytes"]}},
    }
    result = QueryResult.model_validate(public)
    return QueryResponse(delivery={"provider": "live"}, result=result)


def error_response(code, message, *, experiment_id=None, source=None, retryable=False, details=None):
    return ErrorResponse(experiment_id=experiment_id, error=APIError(
        code=code, message=message, source=source, retryable=retryable, details=details or []))


def present_error(error, metrics, experiment_id):
    """Never return exception text, URLs, payloads, tracebacks, or library validation errors."""
    trace = metrics.external_requests[-1] if metrics.external_requests else {}
    source = trace.get("source")
    if isinstance(error, ProteinResolutionError):
        status, code, message = 422, "invalid_protein", "Provide an unambiguous human protein identifier."
        source = "UniProt"
    elif isinstance(error, ContextBudgetError):
        status, code, message = 422, "context_budget_exceeded", "The question exceeds the fixed context budget."
        source = None
    elif isinstance(error, EmbeddingUnavailable):
        status, code, message = 503, "embedding_unavailable", "A supported local embedding model is required."
        source = None
    elif isinstance(error, ModelUnavailable):
        status, code, message = 503, "model_unavailable", "The selected generation model is not installed."
        source = "Ollama"
    elif isinstance(error, OutputBlocked):
        status, code, message = 503, "output_blocked", "The output consumer is not accepting events."
        source = None
    elif isinstance(error, ExecutionCancelled):
        status, code, message = 503, "execution_cancelled", "Experiment execution was cancelled."
        source = None
    elif isinstance(error, (InvalidGenerationJSON, InvalidGenerationEvent,
                            IncompleteGenerationStream, OllamaGenerationError)):
        status, code, message = 502, "invalid_generation", "The generation service returned an invalid response."
        source = "Ollama"
    elif isinstance(error, requests.Timeout):
        return 504, error_response("dependency_timeout", "A required service timed out.",
                                  source=source, experiment_id=experiment_id, retryable=True)
    elif isinstance(error, requests.exceptions.JSONDecodeError):
        status, code, message = 502, "invalid_source_response", "A required service returned invalid data."
    elif isinstance(error, requests.RequestException):
        retryable = temporary_failure(error)
        status = 503 if retryable else 502
        return status, error_response("dependency_unavailable", "A required service request failed.",
                                      source=source, experiment_id=experiment_id, retryable=retryable)
    elif isinstance(error, ParseError) or (
            isinstance(error, (ValueError, TypeError, KeyError, AttributeError, IndexError))
            and (trace.get("validation_error_type") is not None
                 or (metrics.pipeline_start is None and source == "Ollama"))):
        status, code, message = 502, "invalid_source_response", "A required service returned invalid data."
    elif isinstance(error, LoggingFailure):
        status, code, message = 500, "logging_failure", "Application logging failed."
        source = None
    else:
        status, code, message = 500, "internal_error", "The experiment could not be completed."
        source = None
    return status, error_response(code, message, source=source, experiment_id=experiment_id)
