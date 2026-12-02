# v0.1.2 — REST API candidate

This is a locally prepared candidate, not a declaration of publication or completed
real-world validation. Release approval, tags and publication remain human actions.

## Added

- Shared synchronous application service for the CLI and API.
- FastAPI/Pydantic contracts and a Uvicorn launcher bound to loopback by default.
- Health and capabilities endpoints without model, cache or network initialization.
- Four-mode structured query endpoint and NDJSON streaming endpoint.
- Versioned public results and events, selected evidence/provenance, exact contexts,
  metrics, explicit degradation and warning codes.
- Immediate exclusive admission, bounded event buffering, cooperative cancellation,
  per-experiment metrics/log contexts and same-thread SQLite ownership.
- Offline ASGI integration tests for incremental delivery, disconnects, concurrency,
  repeated requests, public projection, OpenAPI and resource cleanup.

## Compatibility

Independent review corrections preserve normal-completion logging, nullable
documentary metadata, HTTP `Allow` headers and already classified errors when
final logging also fails. The supported launcher now sets a five-second HTTP
shutdown grace before task cancellation and worker draining. Local-process tests
cover the installed Uvicorn lifecycle, including simulated blocked output; this
does not establish real-service cancellation or a total shutdown deadline.

- Existing CLI options, prompts, mode algorithms and functional behavior remain.
- Experimental JSON retains schema **1.3**, its structure and metric semantics.
- Public API result schema **1.0** is a deliberate projection, not an export rename.
- Public streaming event schema **1.0** uses NDJSON, not SSE.
- SQLite format, existing source/vector keys, provenance rules, bounded retries and
  conditional E5 loading are preserved.
- No Replay provider, Docker deployment, web interface, RDF/SPARQL or remote LLM
  implementation is included.

## Validation scope and remaining review

Automated tests use synthetic HTTP transports and encoders. They validate software
behavior, not live-source availability, scientific correctness, actual browser/TCP
buffering, memory safety of real models or Ollama-side cancellation. The current
phase includes no real experiment, model download or private campaign tooling.

Independent review should concentrate on ASGI/thread cancellation races, worker
ownership of admission and connections, recursive public-field projection, metric
boundaries and CLI/export compatibility. A later authorized real-world campaign
must examine the four modes, progressive output, actual disconnect chronology,
Ollama logs, repeated-process memory behavior and operational configuration.
Those activities require a separately designed protocol; no campaign is supplied.

Cancellation is cooperative and has no hard latency/shutdown deadline. Admission
is process-local and does not coordinate other CLI/server/Ollama clients. There is
no authentication, request queue, partial-result persistence or automatic recovery
from an uninterruptible native call. The event-buffer bound is not an overall
memory cap. Existing reservations concerning real full-text fallback and fresh E5
installation remain separate, not silently closed by these tests.

See [API reference](API.md), [architecture](ARCHITECTURE.md) and the
[README](../README.md) for launch instructions and detailed guarantees.
