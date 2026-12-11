"""Logical source acquisitions, independent of generation and evidence rendering."""

import hashlib
import json
import logging
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
from xml.etree.ElementTree import ParseError

import requests

from cache import cache_key, timestamp
from errors import ProteinResolutionError
from instrumentation import RunMetrics, safe_request_description
from logging_config import LoggingFailure
logger = logging.getLogger("bionoesis.source_client")
RETRY_STATUSES = (429, 500, 502, 503, 504)
MAX_ATTEMPTS = 3
RETRY_AFTER_CAP = 30


def retry_configuration():
    return {"policy": "bounded_transient_v1", "sources": {
        source: {"max_attempts": MAX_ATTEMPTS, "delays_seconds": [1, 2],
                 "retry_statuses": list(RETRY_STATUSES), "retry_after_cap_seconds": RETRY_AFTER_CAP}
        for source in ("UniProt", "Europe PMC")}}


def temporary_failure(error):
    """Share a conservative transport classification between retry and stale policy."""
    if isinstance(error, (requests.exceptions.SSLError, requests.exceptions.ProxyError,
                          requests.exceptions.InvalidURL, requests.exceptions.InvalidSchema,
                          requests.exceptions.MissingSchema, requests.exceptions.InvalidHeader,
                          requests.exceptions.URLRequired)):
        return False
    if isinstance(error, (requests.Timeout, requests.ConnectionError)):
        return True
    return (isinstance(error, requests.HTTPError)
            and getattr(getattr(error, "response", None), "status_code", None) in RETRY_STATUSES)


def retry_after(value):
    """Parse seconds or an HTTP date; never accept nonfinite or negative delays."""
    if not isinstance(value, str):
        return None
    try:
        if value.strip().isdigit():
            number = int(value.strip())
            # Preserve the stop decision even for an integer too large for float.
            seconds = float(number) if number < 10**100 else float(RETRY_AFTER_CAP + 1)
        else:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                return None
            seconds = max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
        return seconds if math.isfinite(seconds) and seconds >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def request_source(source, operation, endpoint, params, timeout, metrics, stage):
    """Run bounded transport retries only; parsing and cache policy live above it."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        metrics.checkpoint()
        response = None
        transport_error = None
        try:
            with metrics.stage(stage):
                response = metrics.request(source, operation, "GET", endpoint,
                    lambda: requests.get(endpoint, params=params, timeout=timeout) if params is not None
                    else requests.get(endpoint, timeout=timeout), parameters=params, attempt=attempt)
        except requests.RequestException as error:
            transport_error = error
        except BaseException:
            # A stage observer may cancel after receipt but before the caller owns it.
            if response is not None:
                try:
                    response.close()
                except BaseException:
                    pass
            raise
        trace = metrics.external_requests[-1]
        status = trace["status_code"]
        temporary = temporary_failure(transport_error) if transport_error is not None else status in RETRY_STATUSES
        trace["retryable"] = temporary
        header = response.headers.get("Retry-After") if response is not None and temporary else None
        trace["retry_after_seconds"] = retry_after(header)
        trace["retry_after_invalid"] = isinstance(header, str) and trace["retry_after_seconds"] is None
        if trace["retry_after_invalid"]:
            logger.warning("event=retry_after_invalid source=%s attempt=%s", source, attempt)
        trace["retry_wait_duration_seconds"] = 0.0
        if not temporary:
            permanent = transport_error is not None or (status is not None and status >= 400)
            trace["retry_decision"] = "stop_permanent" if permanent else "success"
            if transport_error is not None:
                raise transport_error
            return response
        delay = max(float(attempt), trace["retry_after_seconds"] or 0.0)
        decision = ("retry_after_exceeds_cap" if delay > RETRY_AFTER_CAP else
                    "exhausted" if attempt == MAX_ATTEMPTS else "retry")
        if response is not None:
            response.close()
        trace["retry_decision"] = decision
        logger.warning("event=source_retry source=%s attempt=%s decision=%s status_code=%s",
                       source, attempt, decision, status)
        if decision != "retry":
            if transport_error is not None:
                raise transport_error
            raise requests.HTTPError("Temporary source failure", response=response)
        start = time.perf_counter()
        try:
            if metrics.control is None:
                time.sleep(delay)
            else:
                metrics.control.wait(delay)
        finally:
            elapsed = time.perf_counter() - start
            trace["retry_wait_duration_seconds"] = elapsed
            metrics.retry_wait_duration = (metrics.retry_wait_duration or 0.0) + elapsed


def acquire(source, operation, endpoint, params, fetch, validate, *, cache=None, metrics=None, xml=False):
    """Cache only validated source payloads; retain an operation even on a cache hit."""
    metrics = metrics or RunMetrics()
    metrics.checkpoint()
    start = time.perf_counter()
    endpoint, params = safe_request_description(source, endpoint, params)
    descriptor = {"version": 1, "source": source, "method": "GET", "endpoint": endpoint,
                  "parameters": params, "format": "xml" if xml else "json"}
    namespace = ("uniprot_response" if source == "UniProt" else
                 "europe_pmc_full_text" if xml else "europe_pmc_search")
    record = {"operation_id": f"s{len(metrics.retrieval_operations) + 1}", "source": source,
              "operation": operation, "endpoint": endpoint, "parameters": params,
              "cache_key": cache_key(descriptor), "cache_lookup": "bypassed", "request_ids": [],
              "outcome": None, "data_origin": None, "fetched_at": None, "age_seconds": None,
              "stale": False, "content_sha256": None, "duration_seconds": None,
              "retry_wait_duration_seconds": None, "unavailable_reason": None}
    metrics.retrieval_operations.append(record)

    def decode(payload):
        value = payload if xml else json.loads(payload)
        if validate(value) is False:
            raise ValueError("Unusable cached resource")
        return value

    entry = None
    try:
        if cache is not None:
            entry, record["cache_lookup"] = cache.get(namespace, descriptor)
        if entry is not None and not entry.stale:
            try:
                value = decode(entry.payload)
            except (ValueError, TypeError, KeyError, AttributeError, IndexError, ParseError):
                record["cache_lookup"] = "invalid"
                cache.reject_read(namespace, descriptor)
            else:
                record.update(data_origin="cache_fresh", fetched_at=entry.created_at,
                              age_seconds=entry.age_seconds, content_sha256=hashlib.sha256(entry.payload).hexdigest(),
                              outcome="success")
                metrics.avoided["http_requests"] += 1
                return value, record
        before = len(metrics.external_requests)
        response = None
        try:
            try:
                response = fetch()
            except requests.RequestException as error:
                temporary = temporary_failure(error)
                if (temporary and cache is not None and cache.config.enabled and cache.config.allow_stale
                        and not cache.config.refresh and entry is not None and entry.stale):
                    try:
                        value = decode(entry.payload)
                    except (ValueError, TypeError, KeyError, AttributeError, IndexError, ParseError):
                        record["cache_lookup"] = "invalid"
                        cache.reject_read(namespace, descriptor)
                    else:
                        record.update(data_origin="cache_stale", fetched_at=entry.created_at,
                                      age_seconds=entry.age_seconds, stale=True, outcome="success",
                                      content_sha256=hashlib.sha256(entry.payload).hexdigest())
                        metrics.degrade("stale_cache", source, record["operation_id"], "temporary_source_failure",
                                        entry.created_at, entry.age_seconds)
                        logger.warning("event=stale_cache source=%s age_seconds=%.3f operation_id=%s",
                                       source, entry.age_seconds, record["operation_id"])
                        return value, record
                if (source == "Europe PMC" and operation == "full_text" and xml and temporary
                        and len(metrics.external_requests) > before
                        and metrics.external_requests[-1]["retry_decision"] == "exhausted"):
                    metrics.checkpoint()
                    record.update(outcome="unavailable", unavailable_reason="transient_retries_exhausted")
                # The documentary caller decides whether the available evidence is sufficient.
                raise
            metrics.checkpoint()
            if source == "UniProt" and operation == "protein_entry" and response.status_code == 404:
                raise ProteinResolutionError("No UniProt entry found for the supplied accession.")
            if xml and response.status_code in (403, 404):
                record["outcome"] = "unavailable"
                record["unavailable_reason"] = f"http_{response.status_code}"
                return None, record
            response.raise_for_status()
            value = response.content if xml else response.json()
            if validate(value) is False:
                record["outcome"] = "unavailable"
                record["unavailable_reason"] = "no_usable_body"
                return None, record
            payload = value if xml else json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
            fetched_at = timestamp()
            record.update(data_origin="network", fetched_at=fetched_at, age_seconds=0.0, outcome="success",
                          content_sha256=hashlib.sha256(payload).hexdigest())
            if cache is not None:
                cache.put(namespace, descriptor, payload, fetched_at)
            return value, record
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, ParseError) as error:
            if len(metrics.external_requests) > before and metrics.external_requests[-1]["status_code"] == 200:
                metrics.external_requests[-1]["validation_error_type"] = type(error).__name__
            raise
        finally:
            for trace in metrics.external_requests[before:]:
                trace["logical_operation_id"] = record["operation_id"]
                for field in ("retryable", "retry_decision", "retry_after_seconds", "retry_wait_duration_seconds", "validation_error_type"):
                    trace.setdefault(field, None)
                record["request_ids"].append(trace["request_id"])
            waits = [trace["retry_wait_duration_seconds"] for trace in metrics.external_requests[before:]
                     if trace.get("retry_wait_duration_seconds") is not None]
            record["retry_wait_duration_seconds"] = sum(waits) if waits else None
            if response is not None:
                pending_error = sys.exc_info()[0] is not None
                try:
                    response.close()
                except BaseException:
                    if not pending_error:
                        raise
    finally:
        if record["outcome"] is None:
            record["outcome"] = "error_or_interruption"
        record["duration_seconds"] = time.perf_counter() - start
        pending_error = sys.exc_info()[0] is not None
        try:
            logger.info("event=source_operation operation_id=%s source=%s cache_lookup=%s origin=%s outcome=%s duration_seconds=%.6f",
                        record["operation_id"], source, record["cache_lookup"], record["data_origin"],
                        record["outcome"], record["duration_seconds"])
        except LoggingFailure:
            if not pending_error:
                raise


def provenance(operation):
    return {key: operation[key] for key in ("operation_id", "source", "data_origin", "fetched_at",
                                           "age_seconds", "stale", "content_sha256")}
