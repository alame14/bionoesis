# BioNoesis

**Exploring biological knowledge with small language models and hybrid retrieval**

BioNoesis is an exploratory research prototype for question answering about human proteins using small language models and hybrid retrieval.
It combines scientific literature from Europe PMC, structured biological knowledge from UniProt, semantic retrieval, and local language model inference.
The project aims to investigate how different retrieval strategies influence answer quality, source grounding, and computational efficiency.

Version v0.1.3 adds local Docker Compose deployment alongside native development.
The application reference `8a2cea8` completed real container qualification with
two minor observation reservations. The T05 tooling reference `bfbca55` is qualified:
real smoke passed, 14/14 operational stages passed (exit 0, no manual intervention),
956 containerized tests passed, and evidence was independently reviewed.
T06 presentation qualification remains in progress; final operational validation
is still pending.
Earlier validation reservations are retained. Publication remains a human decision.
See the [release notes](docs/RELEASE_NOTES.md) for the validation scope and limits.

## Available modes

| Mode | Evidence used |
|---|---|
| `direct` (default) | Model knowledge only; no external retrieval |
| `document` | Europe PMC passages ranked by semantic similarity |
| `graph` | Human protein annotations retrieved through UniProt REST JSON |
| `hybrid` | Selected Europe PMC passages and UniProt annotations in one prompt |

All modes use one local Ollama generation when an answer is generated. Retrieval
modes display source references separately from the answer. Application stage
durations, detailed Ollama timings/tokens, retrieval statistics, context/prompt
sizes, and sampled Python/system memory are reported.

Despite its name, `graph` does not build or traverse a knowledge graph. There is
no local RDF database or SPARQL service. GO and Reactome identifiers are
cross-references from UniProt, not independently queried sources.


## Prerequisites

- Python 3.12 with `pip` and virtual environment support.
- [Ollama](https://ollama.com/download) with the `qwen3.5:2b` model.
- Internet access for dependency/model installation and external knowledge
  retrieval.
- Sufficient disk space and memory for Python dependencies and local models.

BioNoesis supports CPU-only execution. The initial experiments were conducted
on Linux without a dedicated GPU. The generation model used approximately
2.7 GB of disk space.

Minimum hardware requirements have not yet been established.

Earlier local runs on an approximately 12 GB machine without swap encountered
OOM termination. Run sequentially, close unnecessary applications and check
available RAM before loading models. Around 6.3 GiB available preceded a successful
hybrid run, but is not a guaranteed safe minimum. Python/encoder and Ollama memory
can coexist during generation. Warm vector reuse avoids encoder loading when
complete; it does not eliminate generation memory pressure or guarantee safety.

## Installation

Clone the repository:

```bash
git clone https://github.com/alame14/bionoesis.git
cd bionoesis
```

Create and activate an isolated Python environment on Linux/macOS:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

For CPU-only Linux, install the CPU build of PyTorch first to avoid downloading
the much larger CUDA dependencies from the default package index:

```bash
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
```

For other hardware/platforms, select a build using the
[PyTorch installation guide](https://pytorch.org/get-started/locally/).
Then install BioNoesis dependencies:

```bash
python -m pip install -r requirements.txt
python -m pip check
```

Alternatively, use an isolated Conda environment with Python 3.12 and run the same
`python -m pip` commands. Do not mix packages from unrelated environments.

### Local models

Start Ollama using its application or service. If it is not already running,
run the following in a separate terminal:

```bash
ollama serve
```

Download and inspect the generation model:

```bash
ollama pull qwen3.5:2b
ollama list
```

BioNoesis connects to `http://localhost:11434` by default. The CLI and API accept
the administrative `BIONOESIS_OLLAMA_URL` generation URL override (ending in
`/api/generate`, without credentials, query or fragment). The CLI checks that Ollama is
reachable and that the exact requested model name is installed. It does not pull
generation models automatically. Generation is non-streaming by default, with
`think: false`. Use `--stream` for progressive output.

The `document` and `hybrid` modes require a complete local snapshot of
[`intfloat/multilingual-e5-small`](https://huggingface.co/intfloat/multilingual-e5-small)
before first use. Install it after installing `requirements.txt`, using the
installed `huggingface_hub` package:

```bash
python -c 'from huggingface_hub import snapshot_download; snapshot_download("intfloat/multilingual-e5-small")'
```

This command populates the Hugging Face Hub cache used by BioNoesis' local
snapshot resolver (or the cache selected by `SENTENCE_TRANSFORMERS_HOME`). The
application does not download the embedding model during a run. `direct` and
`graph` do not require this model. If the required snapshot is missing, incomplete,
or unsupported, document/hybrid retrieval stops with an error; it does not fall
back to a download or a different model. Embedding computation itself is local.

## Docker Compose deployment

Docker Engine and Compose are an alternative to native installation; Ollama stays
on the host. Review [container deployment](docs/CONTAINERS.md) before starting,
especially Linux host-Ollama networking, persistent volumes and E5 preparation.

```bash
docker compose config
docker compose config tests
docker compose build api tests
docker compose run --rm --no-deps tests
docker compose up -d
docker compose ps
docker compose logs --tail 100
docker compose down
```

The API is published only on `127.0.0.1:8000`, with one worker. Tests have no
volumes and no external network. SQLite and E5 use separate named volumes; `down`
preserves them. Never use `down -v`. Models are not included in images or acquired
on startup. E5 acquisition requires a separately approved explicit preparation;
host-gateway does not make a host-loopback-only Ollama listener reachable.
Two reusable procedures are available, without Conda or an application install:

```bash
scripts/docker-smoke-test.sh --help
scripts/docker-validation.sh --dry-run
```

Real execution requires separate authorization. They use a permanent, owned
validation workspace, preserve E5/SQLite, and leave nominal image tags untouched.
See [container validation](docs/CONTAINER_VALIDATION.md) for prerequisites, the
five-generation full procedure, opt-in Ollama unloading, resume and exit codes.

## Local REST API

With the dependencies installed, start the API from the repository root:

```bash
python src/server.py
```

It binds to **127.0.0.1:8000** by default, with one server worker and one admitted
experiment at a time. There is no authentication or waiting queue: concurrent
queries are rejected with HTTP 409. Do not expose it publicly.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/v1/health` | Process liveness and busy state; no service/model checks |
| GET | `/api/v1/capabilities` | Modes, allowed models, parameter schema and applicability |
| POST | `/api/v1/query` | Complete structured result |
| POST | `/api/v1/query/stream` | NDJSON progress, exact text fragments and final result |

OpenAPI is available at `http://127.0.0.1:8000/docs` and `/openapi.json`.
The API and CLI share orchestration and the existing engine. The API result
contract is versioned separately from experimental JSON exports, which retain
schema **1.3**, its structure and its semantics. Public responses omit local paths
and private transport/cache traces, while preserving selected evidence, provenance,
context, configuration, metrics and explicit degradation.

Client disconnects request cooperative cancellation, not forced thread termination.
Capacity stays occupied until the calculation and cleanup actually finish. Native
encoding/loading and blocking network operations can delay cancellation; closing
our HTTP connection does not guarantee that Ollama stops computation.
On graceful server shutdown, active HTTP tasks have five seconds to finish before
cancellation. The server then waits for actual worker cleanup; this is not a
five-second total shutdown guarantee.

See [REST API contracts, configuration and limitations](docs/API.md) for request
examples, NDJSON events, administration variables and scope of these guarantees.

## Usage

Run commands from the repository root with the environment activated:

```bash
python src/main.py --help
python src/main.py --mode direct --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?"
python src/main.py --mode document --abstracts-only --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?"
python src/main.py --mode graph --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?"
python src/main.py --mode hybrid --abstracts-only --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?"
```

For structured retrieval, an accession can identify the protein explicitly:

```bash
python src/main.py --mode graph --language en --protein P07355 \
  --question "What are the subcellular locations of ANXA2?"
```

`graph` and `hybrid` accept exact human gene symbols or UniProt accessions. Gene
searches prefer reviewed entries, falling back to unreviewed entries if needed;
ambiguous matches require an accession. Unknown or non-human entries stop these
modes without generation. `document` uses the supplied identifier as a search
term without UniProt resolution; `hybrid` searches with the resolved gene symbol
(or accession if no symbol is available).

The examples reproduce the procedure, not exact answers or source selections.
Live databases, model revisions, generation variability, and hardware affect
results. See [Exploratory experiments](docs/EXPERIMENTS.md) for the initial comparison.

### Parameters

| Option | Default | Purpose |
|---|---|---|
| `--question` | Required | Biological question |
| `--protein` | Required | Explicit protein identifier |
| `--mode` | `direct` | `direct`, `document`, `graph`, or `hybrid` |
| `--model` | `qwen3.5:2b` | Exact installed Ollama model name |
| `--language` | `auto` | Answer language: `auto`, `en`, or `fr` |
| `--timeout` | `300` | Ollama generation request timeout, seconds |
| `--max-tokens` | `1024` | Maximum output tokens (`options.num_predict`) |
| `--stream` | Disabled | Display response fragments as Ollama generates them |
| `--document-timeout` | `60` | Timeout per Europe PMC request, seconds |
| `--uniprot-timeout` | `60` | Timeout per UniProt request, seconds |
| `--limit` | `10` | Maximum Europe PMC search records |
| `--top-k` | `5` | Maximum semantically ranked passages |
| `--abstracts-only` | Disabled | Skip full-text retrieval |
| `--show-context` | Disabled | Inspect selected evidence, provenance, scores, and the exact context used |
| `--export PATH` | Disabled | Save a completed experiment as JSON; the file must not exist |
| `--log-level {DEBUG,INFO,WARNING,ERROR}` | `INFO` | Technical logging threshold; independent of metrics, inspection, and export |
| `--log-file PATH` | Disabled | Also write technical logs to a new UTF-8 file; the file must not exist |
| `--no-cache` | Disabled | Disable all application cache reads and writes |
| `--refresh-cache` | Disabled | Bypass existing entries and replace them only after success |
| `--clear-cache` | Disabled | Standalone maintenance: delete only application cache entries and exit |
| `--cache-dir PATH` | XDG cache directory, then `bionoesis` | Select application cache storage |
| `--cache-ttl-days` | `7` | Positive validity period for external source data |
| `--allow-stale-cache` | Disabled | Permit compatible expired source data only after temporary acquisition failure |

Numeric limits and timeouts must be finite and positive. Source-specific parameters apply
only to modes using that source. Alternative generation models can be selected,
but compatibility and answer quality have not been systematically evaluated.

### Source cache and resilience

Validated UniProt/Europe PMC responses and passage/query embeddings share a local
SQLite cache. Expired source entries are retained but not used by default; hits
preserve the original retrieval date. A fully warm embedding cache avoids loading
the encoder. `--no-cache`, `--refresh-cache` and standalone `--clear-cache` are
mutually exclusive. `--allow-stale-cache` cannot be combined with any of these
three flags. Storage failures are reported and ordinary retrieval continues
without persistence; clearing a foreign or incompatible database is refused.
For incompatible/corrupt storage, select a new `--cache-dir` or arrange a manual
backup/replacement; the application never deletes unrelated files to recover.

Both sources retry temporary connection/timeouts and HTTP 429/500/502/503/504 up
to three total attempts, waiting one then two seconds. Applicable `Retry-After`
values are respected. If the requested wait exceeds 30 seconds, retries stop
rather than run prematurely. Ollama generation is never automatically retried.
The configured timeouts apply per attempt, not to the entire acquisition.

With `--allow-stale-cache`, a compatible expired entry can supply data after
temporary failure; logs and schema 1.3 record its original date and age. Permanent
errors, invalid responses and interruptions never enable this fallback.
SSL/security and unqualified proxy/configuration failures are permanent for this
policy: they are neither retried nor recovered through expired data. A source
failure is not an empty search and does not change the requested retrieval mode.

Publication notices are deduplicated by normalized DOI/PMID/PMCID before fetching
full texts or computing embeddings. Conflicting identifier components are kept
separate. Provenance retains all notices of merged publications. Full-text HTTP
403/404 or an article without a usable body permits an abstract fallback; invalid
XML and exhausted technical failures stop retrieval unless authorized stale data
is available. `--abstracts-only` never requests or reads cached full texts.

Cache counts describe avoided work, not estimated speedups. In particular,
`passages_vectorized` now counts actual unique passage encode inputs (including
recomputations), while `passage_embeddings_reused` counts cached passage use.
Cold/warm durations from different runs are not controlled performance measures.

Prefer an English scientific question and explicit `--language en` for the
documented examples. Language selection affects generation only: questions and
retrieved evidence are not translated. Automatic language selection can be unreliable.

Without `--abstracts-only`, Europe PMC retrieval attempts available full-text XML
and otherwise uses abstracts where possible; it does not bypass paywalls. Live
full-text retrieval has been observed in previous validation. Fallback after an
actual failed acquisition still requires complementary real-world validation.
The examples use abstracts to keep their acquisition scope limited.

### Output and error handling

BioNoesis provides:

- Generated answers.
- Source references for retrieval-based modes.
- Execution times and generation metrics.
- Progress information, warnings, and error messages.

Answers, references, context inspection, and metric summaries go to stdout.
Technical logs go to stderr, and optionally to a file. Raising the log threshold
does not suppress functional output or disable metric collection.

Hybrid retrieval distinguishes documentary references (`[D1]`) from structured
knowledge references (`[G1]`).

Source references identify retrieved evidence but do not guarantee the accuracy
of generated citations.

Retrieval modes do not generate an answer when no evidence is available.
Hybrid retrieval can operate with a single non-empty source, provided no
source request has failed.

See the [architecture guide](docs/ARCHITECTURE.md) for detailed error handling
and retrieval behavior.

### Streaming generation

```bash
python src/main.py --mode direct --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?" --stream
```

`--stream` works in all four modes and can be combined with `--show-context`,
`--export`, and logging options. Only generation is streamed; evidence retrieval
still finishes first. Context inspection remains after generation. Response text
is displayed once, preserving fragment whitespace, and the complete reconstructed
answer remains available for export with the final Ollama metrics.

Client time to first token (TTFT) is an **approximation**: time from launching the
generation HTTP request to decoding the first nonempty response fragment. A fragment
may contain several tokens; spaces and newlines count as nonempty text. Pipeline
time to first response starts at the existing pipeline boundary, after Ollama
preflight. Both use `time.perf_counter()` and exclude the first fragment's callback
and logging overhead. They include transport, buffering, and JSON decoding, not
just model computation. Non-streaming, skipped generation, and completed streams
without response text have unavailable initial latencies. Empty completed answers
produce a warning. Streaming does not guarantee faster total generation.

Both generation modes require `done: true`, a string model/answer, and valid
optional metrics (finite nonnegative durations and nonnegative integer counts,
excluding booleans). Missing/null optional metrics remain unavailable.
Invalid JSON/events, in-stream Ollama errors (including after HTTP 200), and a
stream ending without `done: true` stop the run with an error. Ctrl+C closes the
response and exits 130. Previously displayed text can remain on the terminal, but
no partial result or experiment JSON is saved. Closing the client connection does
**not establish whether Ollama stops computation**. Ollama-side cancellation was
corroborated by server logs during the v0.1.2 API campaign, but is not guaranteed
for every interruption or server version. Technical logs stay on stderr and
may visually interleave with streamed stdout in a shared terminal.

Requests timeouts govern connection/read inactivity, not an overall generation
deadline. This distinction matters for a long stream that keeps producing data.

### Context inspection and experiment export

Both options work independently or together in all four modes:

```bash
mkdir -p experiments
python src/main.py --mode hybrid --abstracts-only --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?" \
  --show-context --export experiments/anxa2-hybrid-01.json
```

Choose a new filename for every run. BioNoesis refuses to overwrite files and
checks obvious destination problems before any external call. This preliminary
check does not reserve the path: exclusive creation still protects the final write.
BioNoesis does not create parent directories. Write/serialization errors produce an explicit
error and a nonzero exit status; an incomplete file created by the failed write is
removed. The answer remains visible if export fails after generation.

`--show-context` displays selected passages and annotations with their citation
labels, references, available similarity scores, and the exact evidence context.
Structured annotations have no similarity score. Direct mode explicitly reports
that no external knowledge is used.

JSON schema `1.3` records a UUID4 experiment identifier, the UTC start timestamp, question, input/resolved protein,
mode, applicable execution configuration, requested/reported generation models,
embedding model usage, selected evidence, references, exact context, final prompt
(including the language instruction), answer, detailed metrics, intermediate retrieval
statistics, and explicit HTTP attempts. Existing schema `1.0`/`1.1` fields are
retained, together with schema `1.2` streaming fields. Schema `1.3` adds source
operations, original retrieval dates/data age, cache events/counts/measured times,
retry decisions/waits, publication identifiers and explicit degradation.
`configuration.generation.stream` records the actual requested mode;
`metrics.generation.time_to_first_token_seconds` and
`metrics.time_to_first_response_seconds` are additive, with `null` for unavailable
measurements. Without generation, `metrics.generation` itself remains `null`.
Scores retain
their original precision. Labels match the prompt: `1`, `2`, etc. for document or
graph, and `D1`/`G1`, etc. for hybrid. References are retained per selected item,
even when several passages come from the same publication. Full documents and
discarded evidence are not exported.

Exports cover `completed` and `no_evidence` outcomes, not interrupted executions.
With no evidence, generation is skipped and prompt/context/answer are `null`.
Direct mode has a prompt and answer but a `null` external context. Empty lists
mean no selected evidence; non-applicable configuration/model sections are `null`.
Unavailable generation metrics are `null`; documentary omission counts are `null`
outside hybrid because no context-budget omission count exists there. Empty
bibliographic strings preserve the source values, rather than inventing metadata.
Embedding usage can be true even if hybrid subsequently omits every passage.

The conventional `experiments/` directory is ignored by Git. Arbitrary export
paths are **not** automatically ignored: use this directory or a location outside
the repository. Exports contain questions, answers, and retrieved evidence; treat
them as potentially sensitive and respect publication reuse terms. See the
[architecture guide](docs/ARCHITECTURE.md#experiment-export-schema-13) for the format.

### Instrumentation and technical logs

```bash
python src/main.py --mode hybrid --abstracts-only --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?" \
  --log-level DEBUG --log-file experiments/anxa2-hybrid-02.log \
  --export experiments/anxa2-hybrid-02.json
```

The parent directory must already exist. Log files are created exclusively before
network access: an existing file, missing parent, or denied access stops the run
with exit status 1. Logs and exports cannot use the same path. Logs, inspection,
and export work independently. The experiment ID appears in normal output, every
application log line, and JSON, regardless of artifact filenames.

INFO logs report stages, HTTP outcomes, and memory snapshots, not search queries.
DEBUG logs also contain the functional search parameters sent to UniProt/Europe
PMC. Those parameters are retained in JSON at every log level. Do not submit
confidential questions or include credentials in functional inputs. Application
logs exclude authentication fields, HTTP bodies, and arbitrary exception messages;
DEBUG error diagnostics list code locations without locals or exception text.
Third-party library output is not managed by this application logger.

Application durations are inclusive: **do not sum nested stages**. Pipeline time
still excludes the preliminary Ollama check, final display, and export. Ollama's
internal durations are distinct from the client-side generation call.
In streaming mode, synchronous display callbacks are included in pipeline and
generation-call time. The generation HTTP trace covers response consumption in
both modes, including decoding, callbacks when applicable, and response closure;
it is not limited to streaming response headers. Its errors retain any HTTP status
already received. No log event is emitted for each response fragment.

Memory is sampled with `psutil` at stage boundaries, not continuously. RSS refers
only to the current Python process; system memory/swap include other applications.
The observed maximum is **not a transient peak**, and Ollama processes, subprocesses,
and GPU memory are not profiled. See the [measurement boundaries](docs/ARCHITECTURE.md#instrumentation-and-logging).

Each log event is flushed. Previous events can survive an interrupted run, but
SIGKILL/OOM termination cannot guarantee a final event or a complete last line.
There is no fsync, rotation, or partial-experiment export. Ctrl+C exits with status
130; ordinary failures and log-write failures exit nonzero. Existing logs are never
removed as error cleanup. JSON export remains limited to completed/no-evidence runs.

`*.log` and `experiments/` are ignored by Git. Arbitrary log filenames with other
extensions require separate care, just like custom JSON destinations.

### Data privacy

Answer generation and embedding computation run locally.

Retrieval modes send requests to external knowledge sources:

- Europe PMC receives the protein search term and the question.
- UniProt receives the protein identifier.

Model downloads also contact their respective hosting services.

Avoid submitting confidential questions to external retrieval services.

## Tests

Install the development requirements into the same isolated environment:

```bash
python -m pip install -r requirements-dev.txt
python -m pip check
python -m pytest -q
```

The tests simulate HTTP, embeddings, and generation: running them requires neither
Ollama nor network access or model downloads. Dependency installation still needs
network access unless packages are available locally. They verify software behavior,
not scientific answer quality or live-service availability.

The offline suite covers components, CLI integration and API integration with
simulated HTTP/encoders/generation. Direct ASGI tests verify incremental output,
disconnects, back-pressure, exclusive admission and resource cleanup; an isolated
process test forbids model imports and network access during lightweight endpoint
checks. Local-process Uvicorn tests use loopback HTTP, synthetic work and simulated
blocked output to verify graceful shutdown and worker-owned SQLite cleanup.
The completed v0.1.2 validation reports 732 passing application tests and a
real-world campaign covering all four REST modes, streaming, exclusive admission,
cache behavior and CLI compatibility, with no application failure observed.
Eleven scenarios were validated and one validated with a minor reservation: the
concurrent-rejection window after an early disconnect was not observed.
These checks do not establish scientific answer quality or guarantees beyond
the observed conditions. Fresh installation of the E5 model remains a separate
check; tests never download it. See the [release notes](docs/RELEASE_NOTES.md).

## Current limitations

BioNoesis is an early-stage research prototype.

- Scientific accuracy and citation fidelity are not guaranteed.
- Structured knowledge retrieval currently relies on UniProt annotations.
- Retrieval and context selection strategies remain preliminary.
- Live full-text retrieval has been observed; fallback after an actual failed
  acquisition still requires complementary real-world validation.
- Experimental evaluation is limited to an initial exploratory comparison.
- External data sources and model revisions may affect reproducibility.
- The application cache has no size limit, automatic eviction, or secure-erasure
  guarantee. Expired entries persist until explicit clearing.
- Encoding contract v3 identifies a complete local E5 Hugging Face snapshot and
  loads that exact directory with `local_files_only=True` and
  `trust_remote_code=False`. It validates the supported Transformer/mean-pooling/
  Normalize recipe, tokenizer configuration and loaded component coherence.
  Missing `_commit_hash` is not itself a failure. A missing/incomplete or unsupported
  snapshot fails explicitly; missing loaded-path evidence disables vector reuse
  and persistence, while contradictions stop the run.
  The Hub cache and installed libraries are trusted and must not be modified
  during execution. These are identity/coherence checks, **not cryptographic
  integrity checks**: weights are not hashed, and arbitrary in-place tampering
  cannot be ruled out. Shared Hub blob symlinks are supported.
  Complete warm reuse performs only lightweight local checks, without loading
  the encoder or checking the remote branch. Old v1/v2 vectors remain stored but
  are not reused or migrated; HTTP entries and the SQLite format are unchanged.
  Schema 1.3 adds embedding provenance and separate identity-resolution and
  loaded-verification timings, including with `--no-cache`. Real-model cold/warm
  reuse has been validated; installation in a fresh E5 environment remains unverified.
- SQLite failures fall back to live acquisition, not guaranteed offline operation.
- Cold/warm timings are exploratory observations, not controlled speedup measures.
- API concurrency is process-local; additional server workers, independent CLI
  processes or other Ollama clients are not coordinated. Multiple workers are unsupported.
- API cancellation is cooperative, with no strict interruption or shutdown latency
  guarantee, no automatic partial-result export, and no guarantee of Ollama-side cancellation.
- Server libraries/native allocators may remain resident between requests. The
  bounded event channel does not cap source bodies or overall model memory.

See [Exploratory experiments](docs/EXPERIMENTS.md) for detailed observations
and experimental limitations.

BioNoesis is intended for research and experimentation, not clinical
decision-making.

## Documentation

- [Architecture and maintenance guide](docs/ARCHITECTURE.md)
- [REST API contracts and configuration](docs/API.md)
- [Release notes](docs/RELEASE_NOTES.md)
- [Container deployment and offline tests](docs/CONTAINERS.md)
- [Container validation status](docs/CONTAINER_VALIDATION.md)
- [Exploratory experiments and limitations](docs/EXPERIMENTS.md)

## License

BioNoesis is released under the [MIT License](LICENSE).

The Ollama interface and retrieval components build on the author's WikiRAG
prototype.

Third-party packages, models, and retrieved knowledge remain subject to their
respective licenses and terms of use.

Models and retrieved knowledge are **not** relicensed under MIT:

| External resource | Applicable terms |
|---|---|
| [Qwen3.5:2b](https://ollama.com/library/qwen3.5:2b) | Apache-2.0 as listed by the model distributor; check the installed artifact |
| [Multilingual E5 small](https://huggingface.co/intfloat/multilingual-e5-small) | MIT as listed in the model card |
| [UniProt](https://www.uniprot.org/help/license) | CC BY 4.0 for copyrightable database content; retain attribution and check additional rights |
| [Europe PMC](https://europepmc.org/Copyright) | Publication-specific copyright and reuse terms; API access is not blanket permission to redistribute text |

No model weights or retrieved publication corpus are included. Any redistribution
of external content must comply with its own terms and attribution requirements.
