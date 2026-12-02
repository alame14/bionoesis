"""Small synchronous execution collector; durations can include sub-durations."""

from contextlib import contextmanager
from datetime import datetime, timezone
import logging
import sys
import time
from urllib.parse import urlsplit, urlunsplit

import psutil
from logging_config import LoggingFailure

logger = logging.getLogger("bionoesis.instrumentation")

STAGES = (
    "protein_resolution", "structured_requests", "structured_parsing",
    "document_retrieval", "document_search_requests", "document_full_text_requests",
    "document_preparation", "chunking", "embedding_model_loading",
    "passage_embeddings", "query_embedding", "semantic_selection",
    "context_selection", "context_and_prompt_building", "generation_call", "document_deduplication",
    "embedding_identity_resolution", "embedding_loaded_verification",
)


def utc_timestamp():
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


def safe_request_description(source, endpoint, parameters):
    """Share the same endpoint/parameter privacy boundary across HTTP and cache traces."""
    parts = urlsplit(endpoint)
    endpoint = urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path, "", ""))
    allowed = {"Europe PMC": {"query", "format", "resultType", "pageSize"},
               "UniProt": {"query", "format", "size"},
               "Ollama": {"model", "stream", "think", "num_predict"}}[source]
    parameters = ({key: value for key, value in parameters.items() if key in allowed}
                  if parameters is not None else None)
    return endpoint, parameters


class RunMetrics:
    """Retain measurements, not evidence or request/response payloads."""

    def __init__(self, *, control=None, on_progress=None):
        self.control = control
        self.on_progress = on_progress
        self.stage_durations = dict.fromkeys(STAGES)
        self.statistics = {"documentary": None, "structured": None}
        self.external_requests = []
        self.memory_samples = []
        self.pipeline_start = None
        self.preflight_duration = None
        self.time_to_first_response_seconds = None
        self.cache_operations = []
        self.retrieval_operations = []
        self.degradations = []
        self.deduplication = None
        self.embedding_identity = None
        self.embedding_provenance = None
        self.embedding_loaded = False
        self.avoided = {"http_requests": 0, "passage_encodings": 0,
                        "query_encodings": 0, "embedding_model_loads": 0}
        self.retry_wait_duration = None

    def checkpoint(self):
        """Optional execution control; standalone/CLI metric semantics stay unchanged."""
        if self.control is not None:
            self.control.checkpoint()

    def progress(self, stage, state, *, duration_seconds=None, outcome=None):
        if self.on_progress is not None:
            self.on_progress({"stage": stage, "state": state,
                              "duration_seconds": duration_seconds, "outcome": outcome})

    def degrade(self, kind, source=None, operation_id=None, reason=None, fetched_at=None, age_seconds=None):
        self.degradations.append({"kind": kind, "source": source, "operation_id": operation_id,
                                  "reason": reason, "fetched_at": fetched_at, "age_seconds": age_seconds})
        logger.warning("event=degraded kind=%s source=%s operation_id=%s reason=%s age_seconds=%s",
                       kind, source, operation_id, reason, age_seconds)

    def cache_summary(self):
        counters = {}
        durations = {"lookup": None, "write": None, "clear": None}
        for event in self.cache_operations:
            namespace = event["namespace"] or "maintenance"
            counts = counters.setdefault(namespace, {})
            label = event["action"] + "_" + event["outcome"]
            counts[label] = counts.get(label, 0) + 1
            action = event["action"]
            durations[action] = (durations[action] or 0.0) + event["duration_seconds"]
        return {"counters": counters, "durations_seconds": durations,
                "stale_entries_used": sum(operation["stale"] for operation in self.retrieval_operations),
                "avoided": dict(self.avoided), "estimated_saved_duration_seconds": None}

    @contextmanager
    def stage(self, name, sample_memory=False):
        """Accumulate inclusive elapsed time, including failed attempts."""
        self.checkpoint()
        self.progress(name, "started")
        start = time.perf_counter()
        logger.info("event=stage_started stage=%s", name)
        try:
            yield
        finally:
            elapsed = time.perf_counter() - start
            self.stage_durations[name] = (self.stage_durations[name] or 0.0) + elapsed
            pending_error = sys.exc_info()[0] is not None
            try:
                logger.info("event=stage_finished stage=%s duration_seconds=%.6f outcome=%s", name, elapsed,
                            "error_or_interruption" if pending_error else "returned")
                if sample_memory:
                    self.sample_memory(name + "_end")
                self.progress(name, "finished", duration_seconds=elapsed,
                              outcome="error_or_interruption" if pending_error else "returned")
                if not pending_error:
                    self.checkpoint()
            except Exception:
                if not pending_error:
                    raise

    def sample_memory(self, point):
        """Observe current-process RSS and machine-wide memory; never infer peaks."""
        values = dict.fromkeys(("system_total_bytes", "system_available_bytes",
                              "swap_total_bytes", "swap_used_bytes", "python_rss_bytes"))
        # Independent probes preserve available measurements if one probe fails.
        for probe, fields in (
            (psutil.virtual_memory, {"system_total_bytes": "total", "system_available_bytes": "available"}),
            (psutil.swap_memory, {"swap_total_bytes": "total", "swap_used_bytes": "used"}),
            (lambda: psutil.Process().memory_info(), {"python_rss_bytes": "rss"}),
        ):
            try:
                observed = probe()
                values.update({key: getattr(observed, attr) for key, attr in fields.items()})
            except (psutil.Error, OSError):
                logger.warning("event=memory_measurement_unavailable point=%s fields=%s", point, ",".join(fields))
        sample = {"point": point,
                  "elapsed_seconds": (time.perf_counter() - self.pipeline_start
                                      if self.pipeline_start is not None else None), **values}
        self.memory_samples.append(sample)
        logger.info("event=memory_sample point=%s elapsed_seconds=%s python_rss_bytes=%s system_total_bytes=%s "
                    "system_available_bytes=%s swap_total_bytes=%s swap_used_bytes=%s",
                    point, sample["elapsed_seconds"], values["python_rss_bytes"], values["system_total_bytes"],
                    values["system_available_bytes"], values["swap_total_bytes"], values["swap_used_bytes"])

    def request(self, source, operation, method, endpoint, call, parameters=None, attempt=1,
                *, consume=None):
        """Observe an explicit HTTP attempt without changing transport policy.

        Callers supply only allowlisted functional parameters, never headers,
        credentials, raw payloads, response bodies, or exception messages.
        Optional consume(response) runs inside the timer and owns body processing;
        its result is returned and the response is closed even on interruption.
        Consumption failures retain the received HTTP status and their error type.
        """
        endpoint, parameters = safe_request_description(source, endpoint, parameters)
        request_id = f"r{len(self.external_requests) + 1}"
        record = {"request_id": request_id, "source": source, "operation": operation,
                  "method": method, "endpoint": endpoint, "parameters": parameters,
                  "attempt": attempt, "started_at": utc_timestamp(), "duration_seconds": None,
                   "status_code": None, "error_type": None, "result_count": None}
        record.update(logical_operation_id=None, retryable=None, retry_decision=None,
                      retry_after_seconds=None, retry_after_invalid=None,
                      retry_wait_duration_seconds=None, validation_error_type=None)
        self.external_requests.append(record)
        request_logger = logging.getLogger("bionoesis." + {"Europe PMC": "europe_pmc", "UniProt": "uniprot", "Ollama": "llm"}[source])
        request_logger.info("event=request_started request_id=%s source=%s operation=%s attempt=%s",
                            request_id, source, operation, attempt)
        request_logger.debug("event=request_parameters request_id=%s endpoint=%s parameters=%s",
                              request_id, endpoint, parameters)
        start = time.perf_counter()
        response = None
        try:
            response = call()
            record["status_code"] = response.status_code if isinstance(response.status_code, int) else None
            if consume is None:
                return response
            try:
                self.checkpoint()
                return consume(response)
            finally:
                pending_error = sys.exc_info()[0] is not None
                try:
                    response.close()
                except BaseException:
                    if not pending_error:
                        raise
        except BaseException as error:
            record["error_type"] = type(error).__name__
            if consume is None and response is not None:
                try:
                    response.close()
                except BaseException:
                    pass
            raise
        finally:
            record["duration_seconds"] = time.perf_counter() - start
            pending_error = sys.exc_info()[0] is not None
            try:
                request_logger.info("event=request_finished request_id=%s status_code=%s error_type=%s duration_seconds=%.6f",
                                    request_id, record["status_code"], record["error_type"], record["duration_seconds"])
            except LoggingFailure:
                # Without consume(), the caller owns the response only after this
                # function actually returns. A final-log failure prevents transfer.
                if consume is None and response is not None and not pending_error:
                    try:
                        response.close()
                    except BaseException:
                        pass
                if not pending_error:
                    raise

    def memory_summary(self):
        """Summarize valid snapshots only; no continuous sampling is performed."""
        def extremum(key, function):
            values = [sample[key] for sample in self.memory_samples if sample[key] is not None]
            return function(values) if values else None

        return {"scope": "current_python_process_rss_and_system_snapshots",
                "python_rss_max_observed_bytes": extremum("python_rss_bytes", max),
                "system_available_min_observed_bytes": extremum("system_available_bytes", min),
                "swap_used_max_observed_bytes": extremum("swap_used_bytes", max),
                "samples": self.memory_samples}
