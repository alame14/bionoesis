# Release notes

## v0.1.3 — Local container deployment (unreleased)

- Python 3.12.16 slim Bookworm image pinned by digest, CPU-only PyTorch and a
  non-root runtime; no Conda or model weights in the image.
- Docker Compose API with loopback publication, one worker, lightweight liveness,
  init process and an explicit graceful-stop period.
- Separate persistent SQLite and E5 volumes; API model mount is read-only.
  Opt-in fresh-cache preparation requires an immutable E5 revision and records a
  SHA-256 manifest for explicit offline verification.
- Separate test image, without volumes, personal caches, Ollama or external
  network; real dependency import and container-isolation smoke tests.
- Public result **1.0**, NDJSON **1.0**, CLI export **1.3**, engine behavior and
  conservative memory guards are preserved. Application version becomes 0.1.3.

Independent-review corrections add shared CLI/API generation-URL validation,
an exhaustive container version inventory (including the initial CPU install),
recipe-only E5 acquisition and manifest-before-reference atomic publication.
Compose permits a generation URL override; deployment documentation covers the
reference E5 SHA, optional Linux socket relay, CLI export recovery and the absence
of CLI/API admission coordination. Dependency artifact hashes remain unpinned.

The application reference `8a2cea8` completed a real Linux/CPU container campaign:
12 scenarios passed, with two partially unobserved disconnect-specific concurrency
windows accepted as minor reservations. Host-Ollama access, fresh E5 preparation,
four modes and populated-cache persistence were demonstrated. Historical native
regression reported 773 passing tests (four image-only skips), and the isolated
container regression 777 passing tests. This is not a new-host installation or
scientific-accuracy claim.

Reusable `scripts/docker-smoke-test.sh` and `scripts/docker-validation.sh` add a
dedicated persistent workspace, stable isolated image tags, a five-generation
sequential full path, verified checkpoints/resume and optional operator-exclusive
Ollama unloading. The host runner uses only Python's standard library. Their
synthetic tests are distinct from real trials. T05 reference `bfbca55` is qualified:
the real smoke test passed, 14/14 operational stages completed with exit 0 and no
manual intervention, 956 containerized tests passed, and the evidence was
independently reviewed. Historical reservations are retained. The separate T06
qualification is still in progress. Presentation-only improvements add English per-control outcomes,
30-second cached-observation heartbeats, child-side sleep-inhibitor confirmation,
and matching final terminal/Markdown tables with sampled metrics and explicit
unavailable states. Inventory generation is distinct from inventory verification.
This latest presentation revision has not been operationally validated. No new
release, tag or publication is declared.
Earlier reservations are retained. See [deployment](CONTAINERS.md) and
[validation status](CONTAINER_VALIDATION.md).

## v0.1.2 — Local REST API

Technical and experimental validation is complete, with one minor observation
reservation and the earlier validation reservations retained below. This document
does not declare publication: release approval, tags and publication remain human
actions.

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

## Validation results and scope

The completed validation reports:

- **732 passing application tests**.
- **11 scenarios validated and one validated with a minor reservation**.
- All four REST modes validated with real services, together with streaming,
  exclusive admission, cache behavior and CLI compatibility.
- Effective Ollama-side cancellation corroborated by server logs during the
  cancellation scenario.
- No application failure observed.

The minor reservation concerns only the concurrent-rejection window after an
early client disconnect: this window was not observed. It does not represent an
observed application failure, but that timing-specific live observation remains
inconclusive. Exclusive admission is otherwise validated; the reservation is not
silently treated as full coverage of that chronology.

Automated tests use synthetic HTTP transports and encoders. The real-world
campaign complements them without establishing scientific correctness, universal
browser/TCP buffering behavior, memory safety on all hardware or guaranteed
Ollama-side cancellation. The cancellation observation applies to the tested
conditions, not every server version or interruption. Raw experimental outputs,
private validation artifacts and logs are not included in this public summary.

## Remaining limitations and earlier reservations

Cancellation is cooperative and has no hard latency/shutdown deadline. Admission
is process-local and does not coordinate other CLI/server/Ollama clients. There is
no authentication, request queue, partial-result persistence or automatic recovery
from an uninterruptible native call. The event-buffer bound is not an overall
memory cap. No controlled performance gain or scientific answer-quality improvement
is claimed.

The reservations retained from v0.1.1 remain open:

- Abstract fallback after an unsuccessful full-text acquisition is covered by
  simulated tests but has not been observed in real conditions. Successful live
  full-text retrieval does not close this reservation.
- E5 installation in a fresh environment is documented but has not been
  experimentally verified. Validated cold/warm reuse does not establish a fresh
  installation check.

See [API reference](API.md), [architecture](ARCHITECTURE.md) and the
[README](../README.md) for launch instructions and detailed guarantees.
