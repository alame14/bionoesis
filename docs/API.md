# REST API

BioNoesis exposes a local, unauthenticated FastAPI service. Run it from the
repository root in the prepared environment:

```bash
python src/server.py
```

The default address is **http://127.0.0.1:8000**. Interactive OpenAPI documentation
is at `/docs`, with the machine-readable specification at `/openapi.json`.
Do not expose this service publicly without a separate security design.
If the frontend has been built, the same server also serves the [web demonstrator](WEB.md)
at `/` and its compiled assets under `/assets/`.

For example, from a separate terminal (these commands perform real experiments):

```bash
curl http://127.0.0.1:8000/api/v1/health
curl --header 'Content-Type: application/json' \
  --data '{"question":"What is the role of ANXA2 in fibrinolysis?","protein":"ANXA2","mode":"graph","language":"en"}' \
  http://127.0.0.1:8000/api/v1/query
curl -N --header 'Content-Type: application/json' \
  --data '{"question":"What is the role of ANXA2 in fibrinolysis?","protein":"ANXA2","mode":"hybrid","language":"en","abstracts_only":true}' \
  http://127.0.0.1:8000/api/v1/query/stream
```

`curl -N` disables curl's own output buffering; clients/proxies may have additional
buffers. The default launcher is the supported configuration. If invoking Uvicorn
directly, retain the factory, **one worker**, loopback binding and no reload:

```bash
uvicorn --app-dir src api.app:create_app --factory --host 127.0.0.1 --port 8000 --workers 1 --timeout-graceful-shutdown 5
```

## Server administration

Settings are read from documented environment variables at startup, not from
request bodies or automatically loaded dotenv files. Positive timeouts/TTL must
be finite. Boolean values are exactly `true` or `false`.

| Variable | Default | Purpose |
|---|---|---|
| `BIONOESIS_HOST` | `127.0.0.1` | Bind address; changing it is an explicit exposure decision |
| `BIONOESIS_PORT` | `8000` | TCP port, 1–65,535 |
| `BIONOESIS_OLLAMA_URL` | `http://localhost:11434/api/generate` | Complete generation URL, without credentials, query or fragment |
| `BIONOESIS_DEFAULT_MODEL` | `qwen3.5:2b` | Default generation model |
| `BIONOESIS_ALLOWED_MODELS` | `qwen3.5:2b` | Comma-separated allowlist; must include the default model |
| `BIONOESIS_TIMEOUT` | `300` | Generation connection/read-inactivity timeout, seconds |
| `BIONOESIS_DOCUMENT_TIMEOUT` | `60` | Per-attempt Europe PMC timeout, seconds |
| `BIONOESIS_UNIPROT_TIMEOUT` | `60` | Per-attempt UniProt timeout, seconds |
| `BIONOESIS_CACHE_DIR` | Existing XDG/home application cache | Persistent SQLite directory |
| `BIONOESIS_CACHE_ENABLED` | `true` | Enable application storage |
| `BIONOESIS_CACHE_REFRESH` | `false` | Bypass reads and replace entries after validated success |
| `BIONOESIS_CACHE_TTL_DAYS` | `7` | External-data validity, days |
| `BIONOESIS_ALLOW_STALE_CACHE` | `false` | Allow compatible expired data after temporary failure only |
| `BIONOESIS_LOG_LEVEL` | `INFO` | Application log threshold |
| `BIONOESIS_LOG_FILE` | Unset | Nonempty file path for a **new** UTF-8 application log; overridden by the launcher option |
| `BIONOESIS_STREAM_BUFFER_SIZE` | `64` | Positive maximum pending event count |
| `BIONOESIS_STREAM_PUT_TIMEOUT` | `5` | Positive publication/startup waiting timeout, seconds |

Stale recovery requires enabled, non-refreshing storage; refresh also requires
enabled storage. Existing cache format/keys remain compatible. No generated answer
cache, startup model loading, dependency installation or model download is added.
The E5 Hub-cache override `SENTENCE_TRANSFORMERS_HOME` retains its existing meaning.

### Native server logs

```bash
python src/server.py
python src/server.py --log-file=auto
python src/server.py --log-file="experiments/my-session.log"
python src/server.py --help
```

The order is `--log-file`, then `BIONOESIS_LOG_FILE`, then console only.
Only the launcher option interprets the exact value `auto`: it chooses a unique
UTC-timestamped file under `experiments/logs/`. The environment variable accepts a
literal path (`auto` there is a filename); leave it unset for console only. Relative
paths use the server process's working directory. Start from the repository root
for the examples above. The server creates missing parents and prints the absolute
destination on stderr at startup. Files use exclusive creation with private
permissions on POSIX. The cache database and its sidecars cannot be log destinations.
An existing file, including a symlink, is never overwritten; a file or directory
creation failure prevents startup. Choose a new path on restart.

One file covers one server session and can include multiple experiments. Application
records go to stderr and to the optional file with UTC timestamps and
`experiment_id` where available. Stop the foreground server with Ctrl+C; it closes
the application log after the worker finishes cleanup. Access logs from Uvicorn,
third-party warnings and Vite output are separate. Search the private application
log by the ID shown in the diagnostic export. Use INFO for routine collection;
DEBUG can record functional source parameters. `experiments/` and `*.log` are
Git-ignored. Keep captured logs private regardless of location.

To investigate traffic or library warnings, an operator can capture the entire
server terminal separately (Bash example; a fresh private file is created each time):

```bash
(
  umask 077
  set -o pipefail
  mkdir -p experiments/logs || exit 1
  log=$(mktemp experiments/logs/server-console.XXXXXX) || exit 1
  echo "Capturing server console in $log"
  python src/server.py 2>&1 | tee "$log"
)
```

This includes Uvicorn access records and warnings, which can contain local paths
or request URLs. Vite runs in a different process and requires its own capture.
The application file is preferable for routine correlation.

Example configuration, without installing or downloading anything:

```bash
BIONOESIS_PORT=8001 BIONOESIS_LOG_LEVEL=WARNING python src/server.py
```

The settings separate persistent directories and service URL from client inputs.
For the optional local Docker Compose deployment, including loopback publication,
host Ollama networking and persistent volumes, see [containers](CONTAINERS.md).
`BIONOESIS_OLLAMA_URL` is also honored by the CLI; this does not extend API
admission to independent CLI processes. Run them exclusively, not concurrently
with an API experiment.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/health` | Process liveness and busy state, without dependency checks |
| GET | `/api/v1/capabilities` | Configured modes, models, request schema and parameter applicability |
| POST | `/api/v1/query` | Complete experiment result |
| POST | `/api/v1/query/stream` | Progress and generation as NDJSON events |

Health and capabilities never contact Ollama or knowledge sources, open the
application cache, resolve E5, or initialize an encoder. Configured model names
are an allowlist, **not** a claim that those models are installed.

## Query parameters

Example request body:

```json
{
  "question": "What is the role of ANXA2 in fibrinolysis?",
  "protein": "ANXA2",
  "mode": "hybrid",
  "language": "en",
  "max_tokens": 1024,
  "limit": 10,
  "top_k": 5,
  "abstracts_only": true
}
```

| Field | Default | API constraint |
|---|---|---|
| `question` | Required | Nonblank UTF-8 text, 1–4,000 characters |
| `protein` | Required | Nonblank UTF-8 text, 1–128 characters |
| `mode` | `direct` | `direct`, `document`, `graph`, `hybrid` |
| `language` | `auto` | `auto`, `fr`, `en` |
| `model` | Server default when omitted/null | Must belong to the server allowlist |
| `max_tokens` | 1,024 | Integer 1–4,096 |
| `limit` | 10 | Integer 1–50 |
| `top_k` | 5 | Integer 1–20 |
| `abstracts_only` | `false` | Boolean |

Unknown fields and coercions such as `"10"` or `true` for integer parameters are
rejected. Input whitespace is retained; entirely blank strings are refused.
Documentary parameters apply only in document/hybrid modes. These API limits do
not restrict the CLI and are not guarantees against excessive memory use.
The existing hybrid fixed-prompt budget can still reject an otherwise valid body.
Language selection adds a generation instruction; it does not guarantee model adherence.

Clients cannot choose endpoints, timeouts, file paths, cache administration,
logging destinations or export destinations. Those settings belong to the server.
There is no cache-maintenance HTTP endpoint and no automatic result persistence.

## Result contract and experimental export mapping

Versions are independent: application `0.1.5`, HTTP API `1`, public result `1.0`,
experimental export `1.3`.

The response envelope contains `api_version`, `delivery.provider: "live"`, and
`result`. The public result uses the existing export builder followed by an
explicit, recursively typed projection. It is not a renamed export.

| Export 1.3 data | Public result 1.0 |
|---|---|
| Experiment ID, UTC timestamp, question, mode, protein | Preserved |
| `completed` / `no_evidence` | Same functional distinction |
| Selected evidence, citation IDs, references and provenance | Preserved in selection order |
| Exact context, prompt and answer | Preserved, including whitespace |
| Retrieval statistics, omissions and deduplication | Preserved |
| Configuration and model identity | Public effective fields; no machine paths or Ollama endpoint |
| Retrieval operations | Public origin/date/hash/outcome fields, without endpoints, keys or transport traces |
| Pipeline/stage/generation/cache measurements | Original values and units, not recalculated |
| Memory snapshots | Python-process observed RSS maximum only; explicit narrower scope |
| Degradation | Explicit state/events; structured warnings added separately |
| Raw HTTP/cache traces, system-memory snapshots | Private; not returned |

The CLI export remains structurally and semantically schema **1.3**. API fields
do not get added to that export. Unknown public fields may be introduced in later
compatible result revisions; consumers should ignore unknown response fields.

Reference IDs identify supplied evidence, not automatically verified claims in
the answer. Documentary scores are semantic similarities, not confidence scores.
`graph` still uses UniProt annotations, not RDF/SPARQL.

Optional documentary title, authors, year and DOI fields preserve the engine's
values, including explicit `null` and empty strings. Missing upstream fields keep
the existing engine defaults (`Untitled` for title, empty strings for the others).
The public schema accepts these distinctions without altering export 1.3 or
inventing bibliographic metadata. Invalid non-string, non-null values still fail
during acquisition, before generation.

`completed` may contain an empty string answer, accompanied by `empty_answer`.
`no_evidence` has null answer/context/prompt and null generation metrics; it is not
a technical error. Authorized degraded operation remains a functional result with
`degradation.active` and warning codes. A technical failure never becomes an empty
search or silently changes retrieval mode.

The static Replay demonstrator uses the same public result schema with
`delivery.provider: "replay"` in the browser completion event. It reads a same-origin
recorded-result catalogue without calling the API. Recorded execution metrics
remain distinct from simulated playback timings. Two catalogue results omit
licensed excerpts from evidence, context and prompt while preserving original
measurements. This is not a server-side Replay endpoint or a CLI export
converter. See the [web guide](WEB.md#static-replay-under-bionoesis).

### Incomplete web experiments

The Live web demonstrator exports completed results (including `no_evidence`) as
public result JSON 1.0. Replay exports its displayed catalogue result in the
same schema and does not produce server diagnostics. In Live,
**Download diagnostic JSON** is available for an incomplete submission or stream. It is built in the browser in the separate
`bionoesis.web-diagnostic` format, `format_version: "1.0"`:

- `submitted_request`: the submitted question, mode, protein and options, not
  the confirmed effective server configuration.
- `client`: observed outcome, status origin, reason, UTC submission/end times
  and elapsed seconds measured by the browser. The reasons are `server_error`,
  `cancelled_locally`, `transport_interrupted`, `missing_terminal`,
  `invalid_stream` and `http_rejected`. A local outcome does not establish how
  the worker ended.
- `server`: observed ID, HTTP status, validated error terminal and its status,
  and filtered structured public error, when available. An HTTP rejection
  before streaming is distinct from an error event inside an HTTP 200 response.
- `events`: the validated event prefix in sequence order, with server UTC
  timestamps; progress durations retain their inclusive meaning. An unknown
  stage is represented by `null`. Each chunk entry contains the exact `text`
  received in that fragment. `partial_answer.text` equals their concatenation
  in sequence order, with spaces, line breaks and Unicode preserved;
  `partial_answer` is `null` without text.
- `phases`: the last observed states for preparation, knowledge retrieval,
  semantic processing, context construction and generation, in that order.

The diagnostic is not a Replay result or a substitute for CLI JSON 1.3. It does
not reconstruct untransmitted references, configuration, final metrics, retry
details or warnings. Public error diagnostics exclude raw exception and HTTP
body content. Use the private journal for retry details if an ID was received.

## Errors and concurrency

Errors contain `api_version`, nullable `experiment_id`, and an `error` object with
`code`, a fixed safe `message`, optional source, `retryable`, and validation
`details`. They never echo arbitrary exception messages, input values, credentials,
tracebacks, local paths or dependency response bodies.

| HTTP | Meaning |
|---|---|
| 200 | Completed experiment or valid absence of evidence |
| 409 | Another experiment is still running; no waiting queue |
| 422 | Invalid parameters, disallowed model, unresolved protein or fixed-prompt budget |
| 500 | Internal or logging failure |
| 502 | Invalid dependency data/protocol or permanent dependency request failure |
| 503 | Required service/model unavailable, cancellation or server shutdown |
| 504 | Dependency timeout |

Validation and admission failures have no experiment ID. An accepted experiment
gets a UUID shared with its logs. Status codes from external APIs are not blindly
copied as BioNoesis HTTP status codes. Generation is never automatically retried.
HTTP method errors retain the protocol's `Allow` header while using the safe error
body. If final application logging fails, an already classified pipeline error
retains its status, code, source and retryability. A logging failure after otherwise
successful work still prevents a successful result; logging failure itself may
prevent persistence of any secondary diagnostic.

The supported launcher uses one Uvicorn worker and one calculation thread. Admission
is immediate and exclusive; lightweight endpoints remain available while busy.
Capacity belongs to the calculation, not the HTTP waiter, and is released only
after actual work and resource cleanup finish. The limit applies to this server
instance only, not a separate CLI, additional server instances, or other Ollama
clients. More workers bypass that process-local guarantee and are unsupported.

Memory metrics describe sampled RSS of the whole Python server process, including
resident libraries/allocators. They are neither transient peaks nor exclusive
per-experiment allocations, and do not profile Ollama or GPU memory.

## Streaming protocol

`POST /api/v1/query/stream` accepts exactly the same request schema as `/query`.
It returns UTF-8 `application/x-ndjson`: **one complete JSON object per line**.
The OpenAPI response schema describes an individual record, not a single JSON
document wrapping the whole stream. The stream is not SSE and has no automatic
reconnect, replay, resumable event history or percentage completion.

Every event has `event_schema_version: "1.0"`, `type`, `experiment_id`, strictly
increasing `sequence` starting at 1, UTC `timestamp`, and typed `data`:

| Event | `data` |
|---|---|
| `started` | Mode and API/result contract versions |
| `progress` | Stage, `started`/`finished`, optional measured occurrence duration and outcome |
| `chunk` | Exact nonempty response `text`, including whitespace |
| `completed` | The same complete response envelope/schema as `/query` |
| `error` | Error response envelope plus the corresponding `http_status` |

`started` is sent before the worker starts preflight. Progress follows real
instrumented boundaries, including preflight, protein resolution, acquisition,
chunking, conditional embedding work, context construction and generation.
Stages may nest and repeat; cached work may skip stages. A finished event reports
that occurrence's inclusive duration, whereas final stage metrics accumulate
occurrences. Do not sum parent and child timings. There are no invented progress
percentages or events pretending an unused encoder was loaded.

The order is `started`, progress/chunks, then exactly one terminal event for a
normally delivered stream: `completed` **or** `error`. Generation starts after
retrieval; no chunks precede generation. There can be zero chunks for no evidence
or a valid empty generated answer. Concatenating chunks without separators yields
the final answer. A final Ollama event can itself contain a last text fragment.

`completed.data` uses the same builder, projection and validation as `/query`.
Independent real generations need not have identical text or timings. In streaming
mode `configuration.generation.stream` is true; TTFT remains the original
Ollama-client approximation, not the browser's first-byte or first-token latency.
Preflight stays outside pipeline time. Progress callbacks, buffering and output
back-pressure can extend application durations; these are not pure model times.

Invalid requests, disallowed models, busy admission and server shutdown return a
normal JSON error with HTTP 422/409/503 **before** the stream opens. After HTTP 200
has been sent, a dependency or pipeline failure is an `error` event; the HTTP
status cannot be replaced. EOF without a terminal event is not success. Chunks
preceding an error are provisional text, never an accepted completed result.

The bridge is bounded in event count (`BIONOESIS_STREAM_BUFFER_SIZE`, default 64).
If the worker cannot publish an event within `BIONOESIS_STREAM_PUT_TIMEOUT`
(default 5 seconds), output is cancelled with `output_blocked`. The same deadline
bounds waiting to send `started` before beginning work. No fragments are silently
dropped to pretend success. If transport cannot accept output, the error event
itself may be undeliverable; consult server logs. The bound does not limit the
engine's own source bodies, model memory, or full reconstructed answer size.

Clients must decode incrementally across arbitrary transport/UTF-8 boundaries and
retain incomplete lines between reads. ASGI sends, TCP packets and browser read
chunks are not guaranteed to match NDJSON record boundaries. There are no heartbeat
records; a silent retrieval/encoding interval is not a completed or failed stream.

## Disconnects, cancellation and shutdown

Three different events must not be conflated:

1. **HTTP disconnect:** the response adapter detects ASGI `http.disconnect` or its
   own task cancellation and requests cancellation of its experiment.
2. **BioNoesis stops:** the owning calculation thread notices a cooperative
   checkpoint, unwinds, closes its resources and finishes. Until then, capacity
   remains occupied and both POST endpoints reject further experiments.
3. **Ollama stops:** closing our HTTP response may cancel server computation, but
   this is not guaranteed by this application or by offline tests.

The completed v0.1.2 real-world campaign corroborated Ollama-side cancellation
with server logs under the tested conditions; this is not a general guarantee.
The concurrent-rejection window after an early disconnect was not observed and
remains a minor validation reservation, not an observed application failure.
The v0.1.3 container campaign separately validated general concurrent rejection,
cooperative cancellation, and recovery. Two disconnect-specific rejection windows
were not observed; later reusable smoke/full profiles do not repeat those timing-specific
checks.
See [container validation](CONTAINER_VALIDATION.md#status-and-scope) for
operational qualification results.

Checkpoints exist before stages/attempts, between document acquisitions, around
encoding, during stream event processing and on publication. Retry waits are
interruptible; cancellation never enables a retry or stale-cache fallback. Source
and generation HTTP responses and SQLite connections are closed in their owning
worker, not forcibly closed from the ASGI thread.

An in-progress native encode/load or blocking Requests call is not immediately
interruptible. Requests timeouts govern connection/read inactivity, not total
duration: a trickling response can outlive that timeout. Cancellation therefore
has **no strict latency guarantee**. In non-streaming generation, Requests may
already be consuming the body before returning control. Health and capabilities
do not wait for the calculation, but their response time is not a real-time SLA.

On disconnect, there is no promise of a deliverable terminal event, saved partial
result or automatic export. Logs correlate the disconnect and eventual outcome by
experiment ID. Shutdown stops admissions, signals cancellation and waits for real
worker cleanup in the following phases with the supported launcher:

1. On the first graceful shutdown signal, Uvicorn stops accepting new connections
   and gives active HTTP tasks up to **5 seconds** to finish normally.
2. At expiry, Uvicorn cancels remaining HTTP tasks, including blocked output.
   Their response adapters request cooperative cancellation, not worker termination.
3. Uvicorn enters lifespan shutdown. The runner refuses new submissions, requests
   cancellation of any remaining work and waits for actual worker cleanup before
   application log handlers are closed.

The five-second setting bounds HTTP draining, **not total shutdown or cancellation
latency**. Scheduling, cleanup, blocking Requests calls and native work can extend
the wait. Cancelled HTTP tasks may end without a JSON error or terminal NDJSON
event; EOF alone is never success. Normal HTTP completion is not logged as a
client abort even if ASGI subsequently reports `http.disconnect`.

The installed Uvicorn 0.55.0 lifecycle is covered by local-process tests using
synthetic work, SQLite and simulated blocked output, without Ollama or source calls.
Uvicorn's default unlimited HTTP drain does not provide the launcher's policy;
retain `--timeout-graceful-shutdown 5` when launching it directly. Forced repeated
signals, event-loop/process termination and persistent native/network stalls can
still require operator intervention. Shutdown does not alter swap, kill a stuck
thread or terminate Ollama; no fixed total deadline or Ollama termination is claimed.
