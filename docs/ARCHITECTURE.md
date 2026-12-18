# Architecture

BioNoesis combines a modular Python engine and a React/TypeScript web frontend
to explore
different knowledge retrieval and generation strategies.
The architecture separates knowledge acquisition, evidence selection, prompt
construction, and local language model inference.
Engine processing is synchronous. The CLI and API share an
application service; HTTP work is isolated from the ASGI event loop in a single
calculation thread. The four retrieval modes share a common Ollama client.

For setup, see the [README](../README.md); for command-line options, see the [CLI guide](CLI.md).

## Modules and data flow

```text
main.py ----------------------+
                              |
api/app.py -> api/runner.py -> application.py
                              |
                              +-- direct.py
                              +-- document.py -> europe_pmc.py / retrieval.py
                              +-- graph.py -> uniprot.py
                              +-- hybrid.py -> uniprot.py / document.py

api/transport.py bridges worker callbacks to ASGI and owns disconnect handling.

Engine dependency details:

application.py
  |
  +-- direct.py
  |
  +-- document.py
  |     +-- europe_pmc.py
  |     +-- retrieval.py
  |
  +-- graph.py
  |     +-- uniprot.py
  |
  +-- hybrid.py
        +-- uniprot.py
        +-- document.py

All four modes use llm.py for local generation through Ollama.

Source retrieval uses source_client.py and optional cache.py; publications.py
normalizes and conservatively groups documentary identifiers before preparation.
```

The application separates mode orchestration, external knowledge acquisition,
evidence selection, and language model inference.

Retrieval components can be reused independently of answer generation.
Retrieval failures propagate to the application adapter rather than silently
changing modes. CLI failures become exit codes; API failures become safe HTTP
errors or terminal NDJSON error events after stream headers have been sent.

| File | Responsibility |
|---|---|
| `src/main.py` | Validate arguments; maintain the cache; display results; adapt errors to CLI exit codes |
| `src/application.py` | Shared preflight, mode dispatch, per-run resources, timings and retained outcome |
| `src/query_options.py` | Transport-independent effective options and shared mode/language definitions |
| `src/settings.py` | Explicit server administration settings; no dependency initialization |
| `src/api/app.py` | FastAPI factory, lifespan, routes and worker-side result serialization |
| `src/api/runner.py` | Immediate single-experiment admission and worker-owned resource lifetime |
| `src/api/transport.py` | Bounded NDJSON bridge, incremental ASGI output and HTTP disconnect ownership |
| `src/api/schemas.py` | Explicit nested public request/result/error/event contracts and privacy allowlists |
| `src/api/presenters.py` | Shared-builder projection and safe exception classification |
| `src/execution.py` | Cooperative cancellation signal, never forced thread termination |
| `src/direct.py` | Build and execute a prompt without retrieved evidence |
| `src/europe_pmc.py` | Search Europe PMC; retrieve abstracts/available XML bodies; preserve publication metadata |
| `src/retrieval.py` | Split text into passages; rank normalized E5 embeddings using NumPy |
| `src/embedding_model.py` | Identify trusted local E5 snapshots and verify controlled local encoder loads |
| `src/prepare_embeddings.py` | Explicitly prepare a pinned E5 snapshot and verify its SHA-256 manifest |
| `src/document.py` | Orchestrate document retrieval, embedding, selection, and document-only generation |
| `src/uniprot.py` | Resolve a human protein and parse selected annotations with their field paths/evidence |
| `src/graph.py` | Select complete annotations across categories and build a structured prompt |
| `src/hybrid.py` | Resolve identity first; combine both evidence types within a shared prompt budget |
| `src/llm.py` | Add language instruction; read Ollama JSON/NDJSON; deliver optional callbacks; normalize generation metrics |
| `src/experiment.py` | Inspect retained context; serialize selected evidence and create exclusive JSON exports |
| `src/instrumentation.py` | Collect inclusive durations, retrieval counters, explicit HTTP attempts, and sampled memory |
| `src/logging_config.py` | Configure application-only console/file handlers with UTC timestamps and experiment IDs |
| `src/cache.py` | Versioned SQLite storage, timestamps, integrity checks, safe logical maintenance |
| `src/source_client.py` | Cache-aware logical acquisitions and bounded UniProt/Europe PMC retries |
| `src/publications.py` | Identifier normalization, transitive deduplication, conflict/provenance preservation |
| `tests/test_*.py` | Offline tests using HTTP, embedding, and generation mocks |

The project runs as `python src/main.py`; it is not an installable Python package.
Tests add `src/` to the import path. Runtime dependencies include Requests, NumPy,
Sentence Transformers (which brings its own model/runtime dependencies), psutil,
FastAPI, Pydantic and Uvicorn. Pytest and HTTPX are development dependencies.
No RDFLib or SPARQL stack is used.

## Shared application service and server lifecycle

`main.py` converts its namespace to immutable `QueryOptions` before invoking
`application.run_query`. The service neither prints nor exits nor configures
handlers. `RunOutcome` retains the engine objects and measurements; its
`experiment()` method invokes the shared schema 1.3 builder only on demand.
The export's structure, null values, selection order and metric semantics are
unchanged. Existing internal duck-typed builder callers remain supported.

The preflight response is explicitly closed on every path. Its historical
duration still measures the tags HTTP request/status check, not JSON decoding or
cleanup. The pipeline timer still starts afterward, includes cache closure, and
ends before the final memory sample, presentation and export.

The API is constructed by `api.app.create_app`. Its lifespan owns application-only
handlers and an `ExperimentRunner`. `GET /api/v1/health` is process liveness, not
readiness: it does not contact services, open SQLite, resolve E5, or load models.
Only lightweight resources are created at startup; the calculation thread starts
on submission. `python src/server.py` selects one Uvicorn worker, disables reload
and defaults to **127.0.0.1:8000**. There is no authentication; explicitly changing
the bind address does not make the API safe for public exposure.

Each accepted experiment owns a fresh collector and cache object. Creation, use
and closure of a SQLite connection occur in the same worker thread, retaining
SQLite's default thread-safety check. No encoder singleton is introduced: complete
cached vectors still avoid loading E5. Imported libraries and native allocators
may remain resident even after local encoder references disappear.

Admission rejects immediately while another experiment is active, before submitting
another job. There is no waiting experimentation queue. Capacity is released by
the worker only after work and cleanup return, never merely because a caller stops
waiting for its future. The launcher gives active HTTP tasks a five-second graceful
drain; Uvicorn then cancels remaining HTTP tasks before lifespan shutdown. The
lifespan refuses new submissions, signals cancellation and waits for actual worker
termination before closing application logs. This HTTP grace is not a total
shutdown deadline. A cooperative signal cannot kill a Python thread or
interrupt a native encoder call; network inactivity timeouts are not total
deadlines. Ollama-side computation cancellation is not guaranteed by HTTP closure.
These guarantees apply to one server instance, not independent CLI processes,
additional Uvicorn workers/instances, or other Ollama clients.

Both POST routes share the same gate. They return an `ExperimentResponse` ASGI
adapter, which owns `receive()` for disconnect detection rather than racing a
framework streaming listener against another reader. The synchronous worker owns
all pipeline resources. Cancelling an HTTP sender never cancels its concurrent
future or releases capacity. Shutdown also waits for worker cleanup before removing
handlers when the lifespan task itself receives cancellation. Forced event-loop
or process termination cannot offer these graceful-cleanup guarantees.
When sender completion and ASGI disconnect notification coincide, the sender's
outcome takes precedence: normal completion is not a client-abort log event, and a
sender exception is not silently discarded.

For streaming, `EventChannel` has bounded capacity and a publication timeout.
The worker waits until the `started` record has been sent to ASGI before preflight.
Optional `RunMetrics` progress callbacks expose actual stage boundaries; the
default collector has no observer or cancellation controller. Engine functions
remain synchronous and transport-independent. Callback waits can extend parent
durations, but do not change the original TTFT origin or invent measurements.

Results use the shared schema 1.3 builder followed by Pydantic allowlists, not a
second evidence serializer. API serialization occurs in the worker, before its
capacity is released. The final streaming result is emitted only after the worker,
including final logging, finishes successfully. Selected source evidence remains
data; arbitrary biological evidence dictionaries are not treated as administrative
metadata. See [API contracts](API.md) for the public/private field mapping and
the distinct result `1.0` and event `1.0` contracts. The static Replay provider
uses these public result contracts in the browser without an API connection.
Optional documentary bibliographic fields accept the engine's explicit nulls as
well as strings; upstream absence, null and empty strings are not conflated by the
public projection. Non-string, non-null metadata remains an acquisition error.

Server handlers are installed once per lifespan. A context variable binds the
experiment ID explicitly in the worker and resets afterward. CLI handlers retain
their historical per-invocation lifecycle. Host/root/Uvicorn handlers are not
reconfigured; application-owned handlers are removed at shutdown.
An error response already classified by the worker has the same precedence over
final-log failure as an exception still propagating from work. Final-log failure
after successful work nevertheless prevents a successful API result.

Lightweight local revision lookup uses `huggingface_hub`, already installed by
Sentence Transformers, without initializing the encoder. The cache implementation
requires no additional dependency. Cache identities include installed encoding-library
versions; no automatic package installation or model download is needed by tests.

## Web frontend

The `frontend/` application uses React, TypeScript, Vite and CSS. Its Live provider
consumes health, capabilities and NDJSON streaming endpoints. The Replay provider
loads a same-origin manifest and recorded results, validates them and emits local
playback events without running inference. Both providers reuse the experiment
lifecycle (`useExperiment`) and result presentation (`ExperimentWorkspace`).
The Live form and Replay catalogue remain separate controls.

```text
Live browser                         Replay browser
    |                                    |
    +-- shared result workspace ---------+
    |                                    |
Live provider                       Replay provider
    | health / capabilities / stream     | same-origin static JSON
    v                                    v
FastAPI --> engine --> retrieval/Ollama  Recorded-result catalogue
```

The frontend validates streamed records and incrementally decodes UTF-8/NDJSON
across transport boundaries. Phase states follow observed progress occurrences;
transient sub-operation failures do not imply terminal failure. Exact text
fragments are retained, and success requires a valid terminal result and stream
completion. Browser cancellation aborts the HTTP request, not the worker directly.
The browser distinguishes client-observed interruptions from server errors.
Public results and incomplete-experiment diagnostics have separate contracts
(see [API](API.md#incomplete-web-experiments)). External and generated text is
untrusted content, not executable HTML. Provisional answer fragments are plain
text; final answers use safe Markdown rendering.

Replay validates UTF-8, schema and catalogue/result consistency. Playback is
simulated; original measurements are not recomputed. Two catalogue recordings
contain explicitly marked excerpt omissions for licensing reasons. Playback can
be stopped and restarted locally; it makes no API requests and has no server
diagnostic export.

Vite provides a development proxy; the compiled HTML, JavaScript and CSS are
served by FastAPI on the same origin for native and container deployment. The
Docker multi-stage build uses Node.js only for compilation. A separate Replay
build targets `/bionoesis/` for static hosting and includes the eight catalogue
results, manifest and attributions. The Live build excludes the catalogue. See
[web guide](WEB.md).

## Container deployment architecture

Docker Compose runs the API in a non-root Python runtime image with one Uvicorn
worker, without Conda. The engine is shared with native CLI/API execution.
Ollama remains on the host; on Linux a restricted host listener or relay must
make it reachable from the Docker network.

```text
Host machine
  HTTP client
      |
      v
  127.0.0.1:8000 (published on loopback)
      |
      v
  BioNoesis API container
      FastAPI / Uvicorn --> shared application service
                                    |
                           retrieval / generation -----> Host Ollama
                                    |                   (via host gateway/relay)
                           +--------+--------+
                           |                 |
                       SQLite volume     E5 volume
                       (read/write)      (read-only for API)
```

The E5 preparation service is opt-in and writes the model volume separately,
before normal document/hybrid use. Preparation pins an immutable revision and
publishes a manifest-verified local snapshot; normal runtime queries retain
lightweight identity checks rather than hashing the weights. Named volumes
survive container recreation. A separate offline test image has neither external
network access nor persistent volumes.

The API's exclusive admission is process-local. Ordinary Compose execution does
not enforce the host-memory admission thresholds or optional Ollama unloading
implemented by the dedicated validation runner. There is no adaptive memory
policy in the application, and Compose does not impose an extra memory limit.

See [deployment instructions](CONTAINERS.md) and
[container validation procedures](CONTAINER_VALIDATION.md).

## Main data structures and interfaces

| Dataclass | Contents |
|---|---|
| `Document` | Existing publication/text fields, plus normalized identifiers, source notices, acquisition provenance and content-selection reason |
| `Passage` | Passage text, originating `Document`, similarity score |
| `Knowledge` | Annotation category/value, original UniProt field path, evidence dictionaries |
| `Protein` | Resolved accession, name, gene, organism, reviewed status, annotations, omission count, acquisition provenance; derived entry URL |
| `HybridContext` | Selected `Protein` and passages, omitted passage count, full prompt character count |
| `GenerationResult` | Model name, complete answer, optional Ollama timings/tokens, completion reason, retained prompt/context, client TTFT approximation |
| `QueryOptions` | Immutable effective options; no CLI namespace or HTTP request object |
| `RunOutcome` | Engine values and one experiment's measurements, for on-demand presentation/export |

`GenerationResult` also retains the final HTTP prompt and optional external evidence
context. Evidence renderers build that context before generation; the same string
is embedded in the prompt and retained for inspection/export. The Ollama client
retains the prompt after adding the language instruction, directly from the value
used in the request payload. Neither value is reconstructed after generation.

`answer_direct` returns a `GenerationResult`. The retrieval modes return
`(result, evidence)`, where evidence is a passage list, `Protein`, or `HybridContext`.
The result is `None` when no evidence is available/retained. HTTP errors and invalid
protein resolution raise exceptions rather than returning a model-only answer.

Retrieval is reusable without generation through `retrieve_documents`,
`retrieve_passages`, `retrieve_protein`, and `retrieve_hybrid_context`; prompt builders and selectors are
separate functions. These are internal Python interfaces, not a versioned public API.

Orchestrators and acquisition/ranking/generation functions accept an optional
`metrics: RunMetrics` collector. The CLI passes one collector throughout a run;
standalone calls create a local collector if none is supplied. Return types and
evidence dataclasses retain their existing fields, with additive provenance metadata.
The collector has no knowledge of CLI arguments,
JSON export, or evidence contents. Export consumes measurements captured during
execution rather than reconstructing retrieval statistics from final selections.

## Processing modes

### Direct

Build a prompt containing the question and explicit protein identifier, stating
that no external evidence was retrieved. There is no identity resolution or source
validation. The model is asked to acknowledge uncertainty, without enforcement.

### Document

1. Search Europe PMC with the quoted protein term and question, requesting up to
   `--limit` records. If no records are returned, search the protein term alone.
2. Deduplicate notices conservatively by DOI/PMID/PMCID, then parse abstracts.
   Unless `--abstracts-only` is set, attempt full-text XML for
   records with a PMCID and extract the article body. Unavailable full text can
   permit an abstract fallback under the policy below; records without usable
   text are skipped unless the technical failure leaves no documentary content.
3. Split text at word boundaries into passages of at most 500 characters. There
   is no overlap; exceptionally, a word exceeding the size limit is split into
   bounded pieces without losing its characters. Ordinary chunk boundaries are unchanged.
4. Resolve cached passage/query vectors first; load `intfloat/multilingual-e5-small`
   lazily through Sentence Transformers only if compatible vectors are missing.
   Encode passages with `passage: ` and the protein/question query with `query: `.
5. Rank normalized embeddings by dot product (cosine similarity), retaining up to
   `--top-k` passages without a minimum score or per-publication quota.
6. Generate from numbered passages, or skip generation if none are available.

The prompt includes passage titles and text. Full publication metadata and scores
remain attached to each passage for CLI reference display. There is no global
prompt-size cap in this mode; text character limits do not prevent encoder token
truncation. Compatible cached embeddings are reused; ranking is recomputed.

Document and hybrid modes require a complete supported snapshot in the Hugging
Face Hub cache before retrieval. Resolution is local and honors
`SENTENCE_TRANSFORMERS_HOME`; loading uses the resolved snapshot with
`local_files_only=True`. A missing, incomplete, or unsupported snapshot is an
explicit pipeline error, not an automatic download or model fallback. Direct and
graph modes do not require the embedding model; see the [README](../README.md#local-models)
for installation instructions.

### Graph (structured annotations)

1. Normalize and validate an exact gene symbol or accession.
2. For an accession, fetch its entry directly and require human taxonomy ID 9606.
   For a gene symbol, search exact human matches, preferring reviewed entries;
   search unreviewed entries only if no reviewed match exists. More than one match
   is an error requiring an explicit accession.
3. Extract available `FUNCTION`, `SUBCELLULAR LOCATION`, `PATHWAY`, and `DISEASE`
   annotations and GO/Reactome cross-references. Preserve available evidence
   qualifiers and original JSON field paths. Do not query linked databases.
4. Visit annotations round-robin across categories, accepting complete annotations
   that fit the 6,000-character prompt budget in `graph.py`.
5. Generate from selected annotations, or skip generation if none fit.

Selection is category-oriented, not question-ranked. The budget includes the
structured prompt but **excludes** the language instruction added later by the
Ollama client. An oversized question can itself exceed that budget; the selector
does not enforce a final hard bound in that case. Missing context categories may
reflect absent or omitted annotations, not biological absence.

### Hybrid

1. Resolve the human protein through UniProt before any literature request.
2. Retrieve/rank Europe PMC passages using the resolved gene symbol, or accession
   if no symbol is available.
3. Build an initially empty `HybridContext`. Count instructions, language prefix,
   identity metadata, question, and omission messages against the 6,000-character
   budget in `hybrid.py`. Reject a fixed prompt that already exceeds the budget.
4. Split remaining space equally between ranked passages and category-ordered
   annotations. Retain complete items only, then reassign unused space, visiting
   pending document items before pending structured items. Restore retained item order.
5. Generate once from the combined prompt, preserving `[D#]` and `[G#]` namespaces.

An empty source permits single-source generation with a warning. If no evidence
fits, generation is skipped. Identity errors and technical source failures stop
the pipeline without partial generation. Hybrid uses the document retrieval helper,
not a separate document-generation call.

Both character budgets are heuristics: they do not tokenize the prompt, configure
Ollama's context window, or reserve a token-based output allowance. `--max-tokens`
controls output independently. Budget allocation can remove useful annotations;
combining evidence is not guaranteed to improve the answer.

## Local generation

`llm.generate_answer` prepends a language instruction and posts to
the configured generation endpoint (native default
`http://localhost:11434/api/generate`) with the requested model, `stream: false` by default,
`think: false`, and `options.num_predict`. The default model is `qwen3.5:2b`.
The CLI and API share URL validation and honor the administrative
`BIONOESIS_OLLAMA_URL` override. The API passes the configured endpoint
explicitly, without per-request mutation of module globals. In Compose the
default endpoint is `http://host.docker.internal:11434/api/generate`. Generation is synchronous; there is no automatic retry.

### Streaming contract

`generate_answer` and the four `answer_*` orchestrators accept keyword-only
`stream: bool = False` and `on_chunk: Callable[[str], None] | None = None` after
their existing parameters. Return types are unchanged. For example:

```python
result = generate_answer(prompt, stream=True, on_chunk=receive_text)
```

The callback is UI-independent and synchronous. It receives each nonempty
`response` string exactly once, including spaces/newlines, and is ignored when
`stream=False`. Streaming without a callback still reconstructs the full answer
and measures TTFT. A callback exception aborts generation and propagates after
response closure. The callback itself does not implement HTTP. `api/transport.py`
provides asynchronous adaptation, versioned events and web-disconnection handling
without embedding FastAPI dependencies in the engine.

Streaming sets both Ollama's payload `stream: true` and Requests' `stream=True`.
`iter_lines(chunk_size=1)` avoids the default 512-byte line buffering. Complete
lines are decoded strictly as UTF-8 JSON; transport chunks need not coincide with
characters or events. Empty transport lines are ignored, not response whitespace.
Events must be objects with a string model, boolean `done`, and string `response`
(which may be absent on the final metrics-only event). Unknown fields are ignored;
`thinking` is not response text. Any `error` field aborts the run, even after HTTP 200.

Fragments are accumulated and joined without separators or stripping. Text in the
final event is processed before completion. `done: true` is required: EOF alone is
not success. Final-event metrics use the same normalization as non-streaming JSON.
A final event with no generated text is a valid empty result with a warning, not
a no-evidence outcome. Optional missing server metrics remain unavailable.

The CLI callback writes to stdout with `flush=True`; the reconstructed answer is
not printed again. Inspection, summaries, and references remain available after
generation. Errors after partial display leave that text visible without returning
or exporting a partial result. Logs remain on stderr; terminal interleaving is
accepted without an additional rendering layer.

Both generation paths close the HTTP response on success, parsing/network errors,
callback failure, and Ctrl+C, including a failure in the final request log. Cleanup
does not replace an exception already propagating. Client closure is not a promise
of server cancellation. Requests' timeout is a connection/read-inactivity timeout,
not a total stream deadline; read timeouts during iteration can surface as a
Requests `ConnectionError`.

Both response modes validate final completion, string model/answer fields and
optional metrics before accepting a result. Durations must be finite nonnegative
numbers; token counts must be nonnegative integers, never booleans. Absent/null
metrics remain unavailable. Invalid metrics fail inside the HTTP consumption trace.

The client converts Ollama nanosecond durations to seconds. The CLI warns when
`done_reason` is `length`; it does not infer truncation from token counts when
the completion reason is absent. Language selection does not translate searches.

## Provenance, error handling, and metrics

### Source provenance

- Documents retain their source identifier, DOI when present, and source URL.
  Multiple passages can reference the same publication. Scores are retrieval
  similarities, not calibrated evidence quality or scientific confidence.
- Structured annotations retain entry URLs, JSON field paths, and available
  evidence dictionaries. Selected annotations and omissions are displayed; the CLI
  prints publication references, but not the corresponding passage text.
- Prompts request grounded claims, correct relationship direction, uncertainty,
  and citation labels. There is no citation checker or scientific fact validator.

### Error handling

- Both sources log each transport attempt and retry temporary transport errors
  and HTTP 429/500/502/503/504 up to three total attempts. Retry-After and authorized
  stale-cache policy are detailed below. Source timeouts apply per attempt and
  remain distinct from generation timeout. Ollama generation is not retried.
- The CLI reports ordinary pipeline exceptions with a nonzero exit status,
  including malformed XML, missing response fields, and embedding failures.
  It reports exception types, plus numeric HTTP status when available, not arbitrary
  exception messages/chains, which can contain URLs and credentials. DEBUG diagnostics
  retain module/function/line locations, not source lines, locals, or exception text.
  Source validation emits fixed, safe explanations where appropriate.
  A no-evidence outcome skips generation and returns normally, rather than signaling
  a technical failure.

### Execution metrics

- Pipeline wall-clock time starts after the Ollama preflight and excludes final
  display, final memory snapshot, and export. Its historical boundary is preserved.
  Detailed inclusive stage durations, Ollama metrics, retrieval statistics, and
  sampled memory complement it. Streaming adds client-side initial-response
  latencies; there are no energy metrics.

## Instrumentation and logging

### Time boundaries and inclusions

All application durations use `time.perf_counter()` and are expressed in seconds.
Repeated occurrences of a stage accumulate into one value. Unexecuted or
non-applicable stages are `null`, not zero. A failed stage records its elapsed
duration before propagating the exception; failures do not produce a JSON export.

| Stage | Boundary and inclusion relationships |
|---|---|
| `protein_resolution` | Entire UniProt resolution in graph/hybrid; includes cache I/O, retry waits, `structured_requests`, `structured_parsing`, validation, and response JSON decoding |
| `structured_requests` | Sum of explicit UniProt HTTP attempts, including HTTP response receipt but excluding annotation parsing |
| `structured_parsing` | Extraction of identity/annotations from the decoded UniProt entry |
| `document_retrieval` | Entire Europe PMC acquisition; includes cache I/O, search/full-text requests, deduplication, preparation, decoding, and retry sleeps |
| `document_search_requests` | Sum of search HTTP attempts, including fallback searches and transport retries; excludes retry sleeps |
| `document_full_text_requests` | Sum of explicit full-text HTTP attempts; null when none are attempted |
| `document_preparation` | Accumulated abstract/XML text parsing and document construction; excludes HTTP calls and search JSON decoding |
| `chunking` | Passage construction using the existing splitter |
| `embedding_identity_resolution` | Lightweight local snapshot resolution, configuration and file/link checks; no encoder import or weight reads |
| `embedding_model_loading` | Lazy Sentence Transformers import and exact local snapshot construction; local files only, no remote code |
| `embedding_loaded_verification` | Snapshot stability and loaded component/path/parameter coherence checks; null without a load |
| `passage_embeddings` | Actual missing unique passage encode calls, including any necessary full recomputation |
| `query_embedding` | Actual missing query encode calls |
| `document_deduplication` | Identifier normalization, connected components, conflict checks and merged notices |
| `semantic_selection` | Existing dot product, sorting, and top-k selection |
| `context_selection` | Existing graph/hybrid budget selection, including its trial prompt constructions |
| `context_and_prompt_building` | Final evidence rendering and mode prompt construction; direct builds only a prompt |
| `generation_call` | Entire instrumented generation call: pre-generation memory snapshot, language prefix, HTTP call, status/JSON processing, metric normalization |

Streaming `generation_call` includes full NDJSON consumption, synchronous callbacks,
and response closure. Pipeline time therefore includes progressive display, unlike
the final display that still takes place outside the pipeline timer. Existing
memory samples remain at the same boundaries; none are taken per fragment.

### Initial-response latencies

The client records `t_request` immediately before `requests.post()` and `t_first`
after decoding/validating the first event with `response != ""`, before logging
or invoking the callback. `GenerationResult.time_to_first_token_seconds` is
`t_first - t_request`. It is a client TTFT approximation, not an exact model-token
timestamp: it includes network transport, buffering, and JSON decoding. A fragment
may represent several tokens; a space/newline-only string counts. Empty response
strings and thinking fields do not trigger the measurement.

`RunMetrics.time_to_first_response_seconds` is `t_first - pipeline_start`, using
the same timestamp. It excludes Ollama preflight and is unavailable for standalone
calls without a pipeline origin. Both measurements use `time.perf_counter()` and
are unavailable in non-streaming mode or without response fragments. The first
fragment is logged once as `generation_first_response`, without its text;
`generation_finished` is logged only after a successful generation.

`metrics.preflight_duration_seconds` measures the preliminary Ollama tags HTTP
request/status check, outside pipeline time. Per-request durations describe calls
to Requests; they exclude our start/end log formatting. Source requests exclude
higher-level parsing. Generation requests additionally include body consumption
as described below.
They are already included in their application stages. Automatic HTTP redirects,
if any, remain internal to a single Requests call, not separate trace entries.

**Do not add parents to children, request durations to stages, or Ollama durations
to `generation_call`.** Ollama times are server-reported nanoseconds converted to
seconds, not application timers. `total_duration_seconds` includes internal work;
the load/prompt/output sub-durations are not additional pipeline time. Their sum
need not equal the server total. Client-side time includes overhead not covered by
server metrics. No residual-time subtraction is presented as measured retrieval.

The application stage totals do not partition pipeline time exactly: logging,
memory sampling, imports, and orchestration add overhead. Stage-finish memory
sampling is outside that stage's timer, but can be included in its parent timer.

### Retrieval and size statistics

`retrieval.statistics.documentary` records `documents_retrieved`,
`documents_skipped_no_text`, `abstract_documents`, `full_text_documents`,
`document_characters`, `passages_created`, `passages_vectorized`, and
`passages_semantically_selected`. Vectorized means the number of passages in the
completed passage encode call, not query vectors or internally truncated token counts.
This can exceed the number ultimately included in hybrid context. Since schema
1.3, vectorized means actual unique inputs submitted to passage encode calls,
including any recomputation; cached occurrences are counted separately in
`passage_embeddings_reused`. Documents are counted after identifier deduplication.
`query_embeddings_reused` counts cached query use. Deduplication counts and
conflicts are retained in `retrieval.deduplication`.

`retrieval.statistics.structured` records `annotations_retrieved` and
`annotations_by_category`, before context-budget selection. A non-applicable source
section is `null`. A completed acquisition with zero documents/annotations has
zero counts. Vectorization/semantic selection counts are zero when empty passages
cause these operations to be skipped; their duration fields are still `null`.

Final item counts are obtained from the selected evidence arrays; context-budget
omissions remain in `retrieval.omissions`. Search result counts are associated
with the corresponding request trace, not repeated in a separate list.

`metrics.context_characters` and `metrics.prompt_characters` are lengths of the
exact retained context and HTTP prompt, not estimates or token counts. They are
`null` without generation; direct context size is also `null`. The existing
`hybrid_prompt_characters` remains for compatibility: on a completed hybrid run it
matches `prompt_characters`, but it can exist even if no evidence fits and generation
is skipped. No additional copies of prompt/context text are introduced.

### Memory boundaries

`psutil.virtual_memory()` supplies system total/available bytes,
`psutil.swap_memory()` supplies total/used swap bytes, and
`psutil.Process().memory_info().rss` supplies the current Python process's RSS.
Probes run independently so failure of one leaves other measurements usable.
Known OS/psutil failures produce warnings and null values, not invented zeros.

Samples are taken at pipeline start/end, after major stages, while the loaded
encoder is still alive, after each encode call, and immediately before generation.
The memory block contains `scope`, `samples`, `python_rss_max_observed_bytes`,
`system_available_min_observed_bytes`, and `swap_used_max_observed_bytes`.
Each sample has `point`, `elapsed_seconds` relative to pipeline start, and
`system_total_bytes`, `system_available_bytes`, `swap_total_bytes`, `swap_used_bytes`,
`python_rss_bytes`. Extrema ignore null measurements; all unavailable means null.

RSS includes Python and resident native allocations visible for that process, not
a Python-heap-only measurement. It is not exclusive memory attribution. System
statistics describe the entire host; do not add them to process RSS. Ollama,
child processes, and GPU memory are not profiled. There is no polling thread,
transient-peak guarantee, OOM prevention, or resource optimization.

### Technical logs and HTTP traces

Each valid CLI invocation gets a UUID4 before Ollama preflight. Only `bionoesis.*`
loggers are configured. Console logs use stderr; optional UTF-8 logs use exclusive
creation before network access. Both use the same threshold (INFO by default).
Results/inspection/metrics remain on stdout at every threshold. Existing files,
including symlinks, are refused; parent directories are not created. Existing
host handlers are not removed, and application-owned handlers are closed and
removed at the end of every invocation. The host logger level/propagation are restored.

Example DEBUG-enabled log excerpt (illustrative):

```text
2026-11-28T10:00:00.000Z INFO bionoesis.main experiment_id=79dfb1c0-d3f3-44a8-98cd-06e959f78e4c event=run_started mode=hybrid
2026-11-28T10:00:00.031Z INFO bionoesis.uniprot experiment_id=79dfb1c0-d3f3-44a8-98cd-06e959f78e4c event=request_started request_id=r2 source=UniProt operation=protein_search attempt=1
2026-11-28T10:00:00.031Z DEBUG bionoesis.uniprot experiment_id=79dfb1c0-d3f3-44a8-98cd-06e959f78e4c event=request_parameters request_id=r2 endpoint=https://rest.uniprot.org/uniprotkb/search parameters={'query': 'gene_exact:ANXA2 AND organism_id:9606 AND reviewed:true', 'format': 'json', 'size': 2}
2026-11-28T10:00:00.231Z INFO bionoesis.uniprot experiment_id=79dfb1c0-d3f3-44a8-98cd-06e959f78e4c event=request_finished request_id=r2 status_code=200 error_type=None duration_seconds=0.200000
```

INFO covers lifecycle, stages, HTTP outcomes, and memory. WARNING covers transient
retries, full-text fallback, single-source hybrid generation, unavailable memory,
and token-limit completion. ERROR covers technical failures. DEBUG adds functional
request parameters and safe error code locations. Query text is not emitted at INFO.

`external_requests` records explicit BioNoesis HTTP calls to UniProt, Europe PMC,
and local Ollama (tags/generation). Each actual transport attempt is recorded,
including retries and functional fallback searches, with a start event before
calling Requests. Records contain `request_id`, `source`, `operation`, `method`,
`endpoint`, `parameters`, `attempt`, `started_at`, `duration_seconds`, `status_code`,
`error_type`, and `result_count`. Transport failure has a null HTTP status;
HTTP failures retain their numeric status. `error_type` normally describes a
transport/call exception, not HTTP status errors raised after receipt or later
parsing errors. Generation requests use the optional
`RunMetrics.request(..., consume=...)` hook: the received status is recorded before
body processing, the callback's result is returned, and the response is closed in
a `finally` before the request timer/log is finalized. In both generation modes,
the trace includes status checking, body decoding, and closure; streaming also
includes all NDJSON iteration and synchronous text callbacks. Thus generation
`error_type` also records HTTP, decoding/protocol, callback, and interruption errors
during consumption while preserving the actual HTTP status (including 200).
Source attempts keep transport timing separate from decoding, cache I/O and retry
waits; their policy is described below. This application
duration is not Ollama's internal generation time or a pure network-transfer time.
`result_count` is the number of decoded records returned by a search, not the remote
database's total hit count; it is null for non-search requests or unavailable parsing.

Authentication/query components are removed from endpoint URLs, and parameter
keys are allowlisted per source. Actual functional queries (after existing quote
normalization) are retained in JSON at every log level, and in DEBUG logs. No raw
headers, cookies, authentication fields, request/response bodies, embeddings, or
arbitrary exception text are logged. Ollama traces do not duplicate the prompt
already retained by export. Functional inputs themselves are not a safe place for
secrets: questions are intentionally retained. Internal Hugging Face/encoder
downloads and third-party diagnostics are outside this explicit tracing boundary.

Each handler flushes on emission. A log-write failure stops the run with status 1;
error reporting falls back directly to stderr without trying to recover the file.
An already propagating pipeline exception is not replaced by a final-log failure.
No log file is removed on error. Ctrl+C logs interruption when its threshold permits,
closes handlers, and exits 130, without exporting a partial experiment. SIGKILL,
OOM termination, or power loss may prevent a final event and leave an incomplete
last line. Flush is not fsync/durable storage. There is no rotation or background queue.

## Design choices and technical trade-offs

The initial architecture prioritizes simplicity, modularity, and
inspectability over performance optimization and functional completeness.

| Design choice | Benefit | Trade-off |
|---|---|---|
| Modular functions and dataclasses | Readability and maintainability | Limited abstraction |
| Live knowledge APIs | Access to evolving knowledge sources | Network dependency and variable results |
| In-memory semantic retrieval with cached vectors | No persistent search index required | Ranking still recomputed; cache compatibility must be checked |
| Character-based context budgets | Simple context management | No token-window guarantee |
| Local language model inference | Local execution and model experimentation | Hardware-dependent performance |
| Explicit source metadata | Evidence traceability | No automatic verification of generated claims |
| Synchronous processing with optional text callbacks | Simple execution flow and progressive output | No concurrent retrieval; slow callbacks extend client timings |

The current implementation includes a local retrieval/embedding cache, but no
persistent search index or local knowledge graph.

Automatic entity and intent detection, graph enrichment, advanced retrieval,
and systematic experimental evaluation remain outside the
scope of this initial prototype.

## Experiment export (schema 1.3)

`--show-context` and `--export PATH` consume the same retained execution data.
Without either option, no export representation is built; instrumentation and
functional metrics still run. Export happens after normal answer/metrics display, or before the
normal return for a no-evidence outcome. Technical pipeline failures do not export.
The pipeline duration still excludes final display and export.

| Key | Meaning |
|---|---|
| `schema_version` | `"1.3"`; independent of the application version |
| `experiment_id` | UUID4 shared with application logs and console summary |
| `timestamp` | Pipeline start, ISO 8601 UTC with timezone |
| `status` | `completed` or `no_evidence` |
| `question`, `mode` | Original question and selected mode |
| `protein` | `input` identifier; `resolved` UniProt identity or `null` |
| `configuration` | Generation settings including the requested `generation.stream` boolean; applicable documentary/structured settings; existing prompt budget and language-prefix accounting where applicable |
| `models` | Requested/reported generation names; configured embedding name and actual usage, or `null` if not applicable |
| `retrieval.structured` | Selected category/value/field/evidence and `reference_id` |
| `retrieval.documentary` | Selected text, exact similarity `score`, and `reference_id` |
| `retrieval.omissions` | Structured/documentary context-budget omissions; `null` where not available/applicable |
| `retrieval.statistics` | Pre-budget documentary/structured counts, or null per non-applicable source; see above |
| `context` | Exact rendered external evidence used for generation; `null` in direct mode or without generation |
| `prompt` | Exact Ollama request prompt, including language prefix; `null` without generation |
| `answer` | Generated response or `null` |
| `references` | Per-citation source metadata, keyed by `id`; UniProt includes URL/field, Europe PMC includes identifier/title/authors/year/URL/content type/DOI |
| `metrics` | `pipeline_duration_seconds`, `preflight_duration_seconds`, `time_to_first_response_seconds`, `stage_durations_seconds`, `generation`, `memory`, `context_characters`, `prompt_characters`, `hybrid_prompt_characters` |
| `external_requests` | Explicit transport attempts in execution order, including local Ollama preflight/generation |

Generation metrics contain `total_duration_seconds`, `load_duration_seconds`,
`prompt_eval_duration_seconds`, `prompt_eval_count`, `eval_count`,
`eval_duration_seconds`, `tokens_per_second`, `done_reason`, and
`time_to_first_token_seconds`. Durations are seconds;
counts are tokens reported by Ollama, including any server-side prompt processing.
Missing metrics are null. Speed is output count / output duration, null if either
is absent or duration is nonpositive. Missing metric fields do not invalidate an
otherwise valid answer; required model/answer fields and valid JSON remain required.
Hybrid prompt characters retain their existing meaning even when generation is
skipped. References identify supplied evidence, not verified citations in the answer.

Reference IDs use the prompt's citation namespaces. Arrays preserve selection
order. Multiple passages from one publication keep distinct citation IDs. There
are no fabricated structured scores, full-document dumps, discarded annotations,
or inferred biological metadata. Empty source strings remain empty. Consumers
should tolerate new fields in future schema revisions.

Schema 1.3 is additive to 1.2/1.1/1.0: the existing configuration, selected evidence,
omission semantics, prompt/context retention, references, and outcome rules remain.
The previously constant `configuration.generation.stream` now reflects the requested
mode, even when generation is skipped. Initial latencies are numbers or null;
`metrics.generation` itself remains null for `no_evidence`. An empty completed
stream exports `answer: ""` and null initial latencies. Full reconstructed answers,
not event lists or partial answers, are exported.
It does not introduce failed/interrupted exports or complete software/generation-model revision manifests,
database snapshots, or deterministic generation.

An earlier, non-destructive check rejects existing destinations (including dangling
symlinks) and missing/non-directory parents before Ollama preflight. It neither
creates nor reserves a file and cannot guarantee later permissions or disk space.

The writer serializes and UTF-8 encodes the complete payload before opening the
destination. Nonfinite JSON numbers are rejected. Exclusive file creation prevents
overwrites; parent directories must already exist. If writing/flushing/closing
fails, the newly created file is removed. Errors are reported on stderr with exit
status 1. This is failure cleanup, not crash-safe transactional storage: abrupt
process termination or filesystem failure preventing deletion can leave a partial
file. No fsync/durability guarantee is provided.

`/experiments/` is ignored by Git; custom paths require separate care. Exports may
contain sensitive questions and copyrighted source passages. Identifiable embedding
revisions are recorded, but no generation-model revision, database snapshot, or
deterministic-generation guarantee is implied.

See [Experiments](EXPERIMENTS.md) for experimental observations and
explanatory hypotheses.

## Local cache and additive export schema 1.3

`cache.py` provides a lazy, versioned SQLite store shared by source responses and
passage/query embeddings. The CLI enables it by default in
`${XDG_CACHE_HOME:-~/.cache}/bionoesis/cache.sqlite3`; standalone Python retrieval
does not persist data unless a `LocalCache` is explicitly supplied. A cache hit
never creates a synthetic HTTP trace. `source_client.py` records logical source
operations independently of actual transport attempts.

External responses are valid for seven days by default (`--cache-ttl-days`).
Expiration is evaluated from the original UTC retrieval date using the current
TTL; expired entries remain stored. Hits never renew the date. Only validated
successes, including successful empty searches, are stored. Prepared documents,
annotations, contexts, rankings and generated answers are not separately cached.

`--no-cache` performs no storage I/O. `--refresh-cache` bypasses existing data and
replaces each entry only after success; it is mutually exclusive with disabling
or clearing the cache. `--clear-cache --cache-dir PATH` is standalone maintenance,
requires no protein/question or Ollama, and deletes rows only in an identified
BioNoesis database. Foreign databases and symlink destinations are refused;
neighboring files and model caches are untouched. This is logical deletion, not
secure physical erasure. Ordinary storage errors disable the cache with an
explicit warning and degradation record; maintenance failures remain failures.

Embedding keys include the exact prefixed text, immutable locally identifiable
model revision, encoding contract and relevant library versions. Contract v3
resolves `config.json` through the local Hub cache (honoring the Sentence
Transformers cache-folder override), retains its snapshot directory before
dereferencing file symlinks, and validates the supported E5 component recipe.
Only a complete BERT/XLM-R-tokenizer, mean-pooling, Normalize snapshot is supported;
custom modules, adapters, redirected components and encoding-default overrides
are rejected. Normalize does not require a persisted directory/configuration.
Repository-local and Hub-wide shared blobs are supported; dangling links or
targets outside the trusted Hub cache are rejected.
The encoder is loaded only when vectors are missing, from the exact selected
snapshot with local files only, remote code disabled and safetensors weights.
Moving `main` after resolution does not change that load. Missing or unsupported
snapshots fail explicitly, without default-architecture substitution or downloads.
NumPy payloads are loaded without pickle and validated for shape/dtype/finiteness.
Their dimension must match the identified transformer. Invalid cached vectors
are rejected individually; compatible vectors can still be reused safely.
No remote revision check is performed on a warm run. Explicit caller-provided
encoders do not share the application embedding cache.

**Metric evolution:** `passages_vectorized` counts the actual unique passage
inputs submitted to encode calls, including recomputations, not all passages
whose vectors were used. `passage_embeddings_reused` and
`query_embeddings_reused` distinguish cached use. A completely warm retrieval
has null encoding/loading durations, not invented zero durations.

Schema 1.3 retains all 1.2 fields and adds `configuration.cache`,
`configuration.source_requests`, `models.embeddings.revision/encoding/loaded`,
`retrieval.operations`, `retrieval.deduplication`, reference provenance/identifiers,
`cache.operations`, `degradation`, `metrics.cache`, and measured retry waits.
Logical acquisitions retain cache lookup status, actual request IDs, origin,
original retrieval timestamp, data age at use, content hash and elapsed duration.
Cache events retain namespace/key/action/outcome and measured elapsed time, never
vectors or source bodies. Cache summaries aggregate event outcomes and durations,
plus counts of actually avoided HTTP/encoding/loading operations.
`estimated_saved_duration_seconds` is always null: no time saving is inferred.
Durations overlap enclosing stages and must not be added to parent timings.
Unknown/non-applicable measurements remain null, applicable empty collections
are empty arrays, and measured zero counts are zero. Source failures still do
not produce partial experiment exports.

### Schema 1.3 field contract

| Block | Fields and conventions |
|---|---|
| `configuration.cache` | `enabled`, absolute `directory`, `refresh`, `ttl_seconds`, `allow_stale`, `format_version`; requested configuration even in direct mode |
| `configuration.source_requests` | Policy name and effective source policies: total attempts, default delays, temporary HTTP statuses and Retry-After cap; null in direct mode |
| `models.embeddings` | Existing `name/used`, plus `revision`, `encoding`, `loaded`, and additive `provenance`; the entire block remains null outside documentary modes |
| `retrieval.operations[]` | `operation_id`, `source`, `operation`, sanitized `endpoint/parameters`, `cache_key`, `cache_lookup`, actual `request_ids`, `outcome`, `data_origin`, `fetched_at`, `age_seconds`, `stale`, `content_sha256`, `duration_seconds`, measured `retry_wait_duration_seconds`, optional `unavailable_reason` |
| `references[].provenance[]` | Operation ID, source, origin, original retrieval timestamp, age at use, stale flag and content hash; no source bodies |
| Documentary reference additions | `identifiers` (normalized DOI/PMID/PMCID, null when absent), `source_records` (original notice IDs/URLs), `content_selection` (requested/selected/reason) |
| `retrieval.deduplication` | Input/retained/removed counts, compatible merged groups and conflicting components with original record indices and identifier sets; null when not applicable |
| `cache` | `enabled_for_run`, `storage_failed`, and `operations[]` with `event_id`, `namespace`, hashed `key`, `action`, `outcome`, measured `duration_seconds`, original `created_at` and safe `error_type` |
| `degradation` | `active` and events with `kind`, `source`, `operation_id`, fixed `reason`, optional original `fetched_at/age_seconds` |
| `metrics.cache` | Counters per namespace keyed by action/outcome, measured lookup/write/clear totals, `stale_entries_used`, `avoided` counts, and always-null `estimated_saved_duration_seconds` |
| HTTP trace additions | `logical_operation_id`, `retryable`, `retry_decision`, parsed `retry_after_seconds`, `retry_after_invalid`, measured `retry_wait_duration_seconds`, `validation_error_type`; source-only retry fields are null for Ollama |

Lookup outcomes are `hit`, `miss`, `expired`, `invalid`, `bypassed`, or
`unavailable`. Data origins are `network`, `cache_fresh`, `cache_stale`, or null
when no usable data were acquired. A successful empty search sets `outcome: empty`.
Normal full-text unavailability is distinct from `error_or_interruption`.
Data age is not publication age or database update age. Newly validated network
data start at age zero; hits preserve the retrieval timestamp.

To keep instrumentation small, cache initialization is included in the first
lookup/write duration; decoded-content validation is included in the enclosing
acquisition or retrieval operation rather than a separate synthetic timer.
Detailed stage, cache, HTTP and retry durations overlap their parent timers.
`query_embeddings_calculated` counts actual query encode calls, including any
recomputation. No embedding or source body is duplicated in metric records.

After loading, snapshot file metadata/configurations are rechecked, together with
the actual module structure, transformer/tokenizer paths, dimensions, pooling,
normalization and encoding defaults. Both legacy pooling attributes and the
ST 6 `pooling_mode`/`embedding_dimension` representation are checked. Transformers
5.24 no longer retains `_commit_hash`; its absence is accepted when the controlled
local-load proof succeeds. A contradictory reported commit still stops the run.
Missing loaded-path evidence rejects all reused vectors and recomputes all inputs
without persistence; the resolved revision remains provenance, not a claim that
the loaded check succeeded. A contradiction raises before encoding/writing.
Provenance is independent of application storage, including `--no-cache`.
Contract v3 leaves v1/v2 entries untouched but never reuses or migrates them.
SQLite format and export schema remain unchanged. Rejected lookup
events become `invalid`, including dimensionally incompatible batches; avoided-work
counts describe only actual reuse. Unique encode inputs and reused passage
occurrences retain their separate counting conventions.

`models.embeddings.provenance` separates `method`, `snapshot_path`, `resolved`,
`loaded_verification` (`not_performed`, `passed`, `unavailable`), and
`vectors_reused_without_loading`. The integrity label is
`trusted_cache_no_weight_hash`. Absolute machine paths and transient verification
evidence are not part of cache keys. Identity-resolution time is measured even on
a warm retrieval; loaded verification remains null without an actual load.

**Trust boundary:** the Hub cache and installed libraries must be trusted and
not modified during execution. File/link metadata detects ordinary changes, not
arbitrary tampering. Neither blob names nor snapshot IDs are treated as a
cryptographic attestation of their current bytes. Weights and tokenizer payloads
are not read or hashed for identity, avoiding large warm-cache I/O. There is no
remote check or additional encoder loading solely for provenance.
Caller-provided encoders remain outside the shared E5 identity/cache contract.
The separate container preparation and verification commands explicitly hash
the snapshot files; these do not change the normal runtime identity contract.
See [E5 preparation](CONTAINERS.md#persistent-storage-and-explicit-e5-preparation).

Cached vectors must be finite normalized float32 one-dimensional arrays. Incompatible
cached shapes trigger recalculation of the rejected entries, including a fully
populated cache with incorrect dimensions. These checks do not replace real
validation against installed models.

### Bounded source requests and documentary decisions

UniProt and Europe PMC share three total attempts for transport timeout/connection
errors and HTTP 429, 500, 502, 503, 504. Default sleeps are 1 and 2 seconds, with
valid `Retry-After` seconds/HTTP dates taking precedence when larger. A wait above
30 seconds stops retries; the client never truncates the wait and retries early.
Actual sleep time is measured separately. Permanent errors, malformed responses
and voluntary interruption are not retried. Ollama uses its unchanged policy.

Fresh cache hits skip HTTP. After temporary failure only, `--allow-stale-cache`
permits a valid compatible expired entry; the original date/age and failed actual
attempts remain visible. Refresh and stale are incompatible. Successful empty
searches still allow the historical functional fallback query, but technical
failure never triggers that query or an automatic retrieval-mode switch.

`publications.py` groups complete transitive identifier components before any
full-text request. A component with conflicting values in an identifier namespace
is kept entirely split. Compatible groups preserve source records and identifiers,
select the most complete abstract, and retain first-input group ranking. Multiple
passages/citations from one retained publication remain possible.

Abstracts are normalized with a tolerant standard-library HTML parser, separately
from strict JSON structure/metadata validation. Entities and scientific inline
formulas retain their text; block tags separate paragraphs without inserting
spaces inside subscript/superscript content. Raw source payloads remain cached and
hashed unchanged. This tolerance does not apply to full-text XML.

SSL/security, URL/header/schema configuration and unqualified proxy errors are
excluded from both retries and stale recovery by one shared classifier.

JATS article bodies are extracted with namespace support. A 403/404 or valid
article without a usable body permits abstract fallback. If full-text transport
retries are exhausted, a valid, compatible stale cache entry still takes precedence
when explicitly allowed. Otherwise the same publication's usable abstract is used,
or the record is excluded. Both actions are traced against the full-text operation;
the abstract's origin is the search record. If the technical failure leaves no
usable documentary content, the dependency error propagates even in Hybrid.
Malformed XML, unexpected roots, early termination at the `Retry-After` cap,
non-retryable errors and cancellation do not enable this additional fallback.
Abstract-only mode does not read full-text cache entries. Failed XML acquisitions
are never cached as successful responses.

## Manual streaming validation (not an experimental result)

Run the [CLI examples](CLI.md#usage) for all four modes with and without `--stream`, using
new JSON/LOG filenames and abstracts only for documentary retrieval. Check
progressive text, exact exported whitespace, final metrics, context inspection,
one first-response log event, and token-limit warnings. Compare client initial
latencies, generation-call/pipeline durations, server timings, token counts, and
memory samples. Prefer three paired repetitions, alternating execution order and
recording cold/warm model residency; non-streaming TTFT is unavailable, not zero.
Live-source changes and variable answer lengths limit timing comparisons.

Run sequentially, close unnecessary applications, and record available RAM/swap
before each run. Earlier local experiments encountered OOM termination on a
roughly 12 GB machine without swap. About 6.3 GiB available before a successful
hybrid run is an observation, not a guaranteed safe threshold. Streaming retains
the complete answer and does not solve model/embedding memory pressure. Existing
memory extrema remain sampled observations, not continuous peak measurements.

Interrupt a long direct generation before the first fragment and after several
fragments, then repeat with a retrieval mode. Check exit status 130, persistent
logs, and no JSON export. Observe Ollama CPU/GPU activity and server logs before
and after client disconnection, with a non-interrupted control and timestamps.
`ollama ps` establishes model residency, not whether a specific generation is
still computing. Report cancellation, continued work, or an inconclusive outcome
only from those observations; no server-cancellation result is assumed here.


## Automated tests

Install the development requirements in the prepared native Python environment
and run the offline suite from the repository root:

```bash
python -m pip install -r requirements-dev.txt
python -m pip check
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -m pytest -q
```

The tests simulate HTTP, embeddings and generation. They verify software behavior,
not scientific answer quality or live-service availability. Direct ASGI tests cover
incremental output, disconnects, back-pressure, exclusive admission and resource
cleanup. Local-process Uvicorn tests use loopback HTTP, synthetic work and simulated
blocked output to verify graceful shutdown and worker-owned SQLite cleanup.
An isolated process test forbids model imports and network access during lightweight
endpoint checks. Dependency installation still requires network access unless
packages are available locally.

Frontend checks cover components, the Live provider, streaming, diagnostic
exports, Replay catalogue validation and simulated playback using Vitest and
simulated responses. TypeScript, lint and build checks
complement these tests; browser and Docker operational observations are separate.

For the separate offline Docker test target and real operational procedures, see
[container deployment](CONTAINERS.md#images-and-offline-tests) and
[container validation](CONTAINER_VALIDATION.md). Version-specific regression outcomes and real observations are recorded in
[container validation](CONTAINER_VALIDATION.md#status-and-scope). See the
[changelog](../CHANGELOG.md) for version history.
