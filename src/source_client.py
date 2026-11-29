"""Logical source acquisitions, independent of generation and evidence rendering."""

import hashlib
import json
import logging
import sys
import time
from xml.etree.ElementTree import ParseError

from cache import cache_key, timestamp
from instrumentation import RunMetrics
logger = logging.getLogger("bionoesis.source_client")


def retry_configuration():
    return {"policy": "legacy", "sources": {
        "UniProt": {"max_attempts": 1, "delays_seconds": [], "retry_statuses": [], "retry_after_cap_seconds": None},
        "Europe PMC": {"max_attempts": 2, "delays_seconds": [2], "retry_statuses": [], "retry_after_cap_seconds": None}}}


def acquire(source, operation, endpoint, params, fetch, validate, *, cache=None, metrics=None, xml=False):
    """Cache only validated source payloads; retain an operation even on a cache hit."""
    metrics = metrics or RunMetrics()
    start = time.perf_counter()
    descriptor = {"version": 1, "source": source, "method": "GET", "endpoint": endpoint,
                  "parameters": params, "format": "xml" if xml else "json"}
    namespace = ("uniprot_response" if source == "UniProt" else
                 "europe_pmc_full_text" if xml else "europe_pmc_search")
    record = {"operation_id": f"s{len(metrics.retrieval_operations) + 1}", "source": source,
              "operation": operation, "endpoint": endpoint, "parameters": params,
              "cache_key": cache_key(descriptor), "cache_lookup": "bypassed", "request_ids": [],
              "outcome": None, "data_origin": None, "fetched_at": None, "age_seconds": None,
              "stale": False, "content_sha256": None, "duration_seconds": None,
              "retry_wait_duration_seconds": None}
    metrics.retrieval_operations.append(record)

    def decode(payload):
        value = payload if xml else json.loads(payload)
        validate(value)
        return value

    entry = None
    try:
        if cache is not None:
            entry, record["cache_lookup"] = cache.get(namespace, descriptor)
        if entry is not None and not entry.stale:
            try:
                value = decode(entry.payload)
            except (ValueError, TypeError, KeyError, ParseError):
                record["cache_lookup"] = "invalid"
            else:
                record.update(data_origin="cache_fresh", fetched_at=entry.created_at,
                              age_seconds=entry.age_seconds, content_sha256=hashlib.sha256(entry.payload).hexdigest(),
                              outcome="success")
                metrics.avoided["http_requests"] += 1
                return value, record
        before = len(metrics.external_requests)
        response = None
        try:
            response = fetch()
            if source == "UniProt" and operation == "protein_entry" and response.status_code == 404:
                raise ValueError("No UniProt entry found for the supplied accession.")
            if xml and response.status_code in (403, 404):
                record["outcome"] = "unavailable"
                return None, record
            response.raise_for_status()
            value = response.content if xml else response.json()
            validate(value)
            payload = value if xml else json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
            fetched_at = timestamp()
            record.update(data_origin="network", fetched_at=fetched_at, age_seconds=0.0, outcome="success",
                          content_sha256=hashlib.sha256(payload).hexdigest())
            if cache is not None:
                cache.put(namespace, descriptor, payload, fetched_at)
            return value, record
        finally:
            for trace in metrics.external_requests[before:]:
                trace.update(logical_operation_id=record["operation_id"], retryable=None,
                             retry_decision=None, retry_after_seconds=None,
                             retry_wait_duration_seconds=None, validation_error_type=None)
                record["request_ids"].append(trace["request_id"])
            if response is not None:
                pending_error = sys.exc_info()[0] is not None
                try:
                    response.close()
                except BaseException:
                    if not pending_error:
                        raise
    finally:
        record["duration_seconds"] = time.perf_counter() - start
        logger.info("event=source_operation operation_id=%s source=%s cache_lookup=%s origin=%s outcome=%s duration_seconds=%.6f",
                    record["operation_id"], source, record["cache_lookup"], record["data_origin"],
                    record["outcome"], record["duration_seconds"])


def provenance(operation):
    return {key: operation[key] for key in ("operation_id", "source", "data_origin", "fetched_at",
                                           "age_seconds", "stale", "content_sha256")}
