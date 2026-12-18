# Reusable local container validation

## Status and scope

The reusable smoke and full profiles qualify local Docker deployment. They do
not replace the offline test suites, browser interactions or scientific evaluation.
The historical v0.1.3 campaigns established fresh E5 preparation, persistence
and five sequential generations. Two disconnect-specific concurrency observation
reservations remain; these profiles do not repeat those timing-specific checks.
See the [changelog](../CHANGELOG.md) for version history.

### Observed results — v0.1.5, December 16–18, 2026

Technical reference: `88b2493` (Linux/CPU).

| Check | Observed result |
|---|---|
| Native Python regression | 1,023 passed, four image-only skips |
| Frontend regression | 112 passed; type checking, lint and Live/Replay builds passed |
| Smoke | PASS, 13 controls, exit code 0, 19.37 seconds |
| Cleanup | Confirmed; validation images and named volumes retained |
| Live browser | Graph experiment completed with progressive delivery, Markdown, evidence, metrics and JSON export |
| Replay browser | All four modes played successfully; catalogue, stop/restart, metrics, omission notices, attributions and JSON export checked |

The final smoke reused the previously built v0.1.5 image. It verified container
startup, API health and contracts, compiled web assets, host Ollama connectivity,
the identity of `qwen3.5:2b`, runtime dependency consistency and rejection of an
invalid request without admission. Earlier attempts were interrupted by
insufficient available memory or failed because host Ollama was unreachable;
the final run passed after the environment was restored.

The smoke did not run inference, verify E5 revision or SQLite persistence, or
verify the generated SHA-256 inventory. The containerized Python suite and full
operational profile were not rerun for v0.1.5; earlier results below remain
historical evidence. A Live Hybrid attempt encountered an unavailable local embedding model in the
regular deployment volume; the successful Live Graph check does not qualify
documentary or hybrid retrieval on that installation.

Browser checks also confirmed reloading the static Replay build under
`/bionoesis/` and no API requests during playback. These checks do not qualify
public hosting or scientific answer accuracy.

### Final observed results — v0.1.4, December 11–12, 2026

Technical reference: `680dd5a` (Linux/CPU, prepared persistent validation volumes).

| Check | Observed result |
|---|---|
| Native Python regression | 1,023 passed, four image-only skips |
| Containerized Python regression | 1,027 passed |
| Frontend regression | 63 passed; type checking, lint and build passed |
| Smoke | PASS, 24.76 seconds |
| Recurrent full validation | 15/15 stages passed, 717.77 seconds |
| Real Ollama operations | Five generations and five unloads succeeded |
| SQLite persistence | 42 entries preserved |
| E5 identity | Unchanged and verified |
| NDJSON | Progressive delivery and exact reconstruction validated |
| Cleanup | Confirmed for both profiles |
| SHA-256 inventory verification | 2,564/2,564 entries verified across both runs |

Both runs used the same qualified runtime image. The full run reused the prepared
E5 snapshot; it was not a fresh-host installation. Durations describe this host
and cache state, not universal guarantees. Browser checks were performed separately.

All four browser modes completed with JSON exports. A real full-text-to-abstract
fallback was observed, resolving the earlier v0.1.1 observation reservation.
The supplementary scripted browser/CLI recipe was not completed; manual browser
runs replaced its four-mode functional checks. Its specific keyboard/responsive
checks and additional real CLI-in-container run were not qualified by that recipe.
Scientific accuracy and instruction adherence are outside this qualification.

### Earlier qualification results

- **v0.1.3** (`68fa087`, December 7, 2026): 979 native tests passed (four image-only
  skips), 983 containerized tests passed; 14/14 operational stages passed, with
  51 controls PASS and one NOT_RUN (E5 acquisition unnecessary). Smoke: 19.26 s;
  full validation: 734.77 s. Five generations and unloads, 38 persistent SQLite
  entries, unchanged E5 identity, progressive NDJSON and confirmed cleanup.
  All 2,356 inventory entries were verified. Fresh container E5 preparation
  had previously been qualified on December 4, not fresh native installation.
- **v0.1.2**: 732 application tests passed; 11 real scenarios validated and one
  with a minor reservation (unobserved early-disconnect rejection window).
  All four REST modes, streaming, exclusive admission and CLI compatibility
  were exercised. Ollama-side cancellation was corroborated under the tested
  conditions; no universal cancellation guarantee is implied.

Earlier results are historical observations, not current-host guarantees.
The full historical release notes remain available in Git history.

## Live output and final summary

Both launchers print English individual controls as they complete, for example
`[PASS] API health` and `[RUN ] E5 model preparation`. During long operations,
approximately every 30 seconds a heartbeat reports the current operation, elapsed
time and **cached** host memory availability. NDJSON record/byte counts and the
last received progress event are shown only when already available. Builds and
acquisition do not gain an invented percentage or ETA. No additional Docker,
HTTP or model probe is performed for display.

A bounded, nonblocking queue isolates the console writer from validation
and memory supervision. A slow, blocked or broken terminal can lose queued
messages; it cannot delay memory protection. The final table is prioritized over
an older queued message, but terminal delivery is best effort. `summary.md` and
`report.json` remain the durable record. For real stdout, the daemon writes
directly to the OS descriptor without holding a Python buffered-writer lock;
a blocked pipe therefore cannot trigger a buffered-lock abort at interpreter
shutdown. No pipe/terminal flags are changed. The existing exec-based `systemd-inhibit`
delegation is preserved; acquisition is announced only in the child launched by
the inhibitor, not when merely requesting it. The hidden `--inhibitor-child`
marker is internal, not an operator option or independent lock verification.

The final terminal table and `summary.md` share the same renderer. They include
profile, discovered software version, individual results, global status/exit,
stage durations, sampled memory/RSS, model identity, configured versus verified
E5 revision, cache/persistence, optional unload outcomes, cleanup and evidence
inventory status. `controls`, `step_results` and `presentation` are additive
report metadata; the existing `steps` map remains PASS checkpoints only.

- **PASS**: the existing control completed successfully.
- **FAIL**: the control raised a validation/operation error.
- **INCOMPLETE**: a prerequisite, safety or interruption condition prevented completion.
- **NOT_RUN**: not executed, not requested, or unnecessary (for example acquisition
  when the E5 snapshot already exists); the detail explains which.
- **NOT_OBSERVED**: evidence is absent or inconclusive, not a successful check.
- **Unavailable**: a metric or identity was not collected, never an implicit zero.
  `OBSERVED` and `AVAILABLE` identify metadata, not passed validation assertions.

The global report retains its existing `INTERRUPTED` status/exit 130 for operator
or safety interruption; the affected presentation controls are INCOMPLETE.
Both reports explicitly show `operator_intervention_required`. An interruption
between stages does not downgrade a durable PASS checkpoint. A secondary
finalization error is reported separately and preserves INTERRUPTED/130.
Current-invocation total time runs through report preparation, excluding terminal
drain and inventory publication. Reused durations are historical and explicitly
labelled, not added to that total. Samples retained across resume cover the run's
invocations. Host minimum, cgroup/Docker sampled maxima and largest individual
Python-process RSS are different scopes, not additive or exhaustive peaks. Host
Ollama memory is outside the API cgroup.

SHA-256 inventory **generation** covers the final `report.json`, `summary.md` and
evidence files. It is not effective inventory **verification**: the procedure's
own verification control remains NOT_OBSERVED because neither procedure adds a
verification pass. Existing receipt
checks on reuse are preserved and do not verify the whole final inventory. If
finalization fails, the global result cannot remain PASS, and any prior inventory
is stale. The final campaign's 2,356/2,356 entries were verified independently
afterward; this does not add an automatic inventory-verification pass to either
procedure. Reports do not establish authenticity or scientific accuracy.

Regression tests cover missing metrics, failure states, resume, inhibitor delegation,
blocked or broken console output, interruptions at checkpoint boundaries and errors
during finalization. Local subprocess cases verify interpreter shutdown and durable
reports for exits 0, 3 and 130 with blocked stdout.

## Prerequisites and operator responsibilities

- Linux, Bash, Python 3.12+ (standard library only), Docker Engine and Compose.
  No Conda, application installation, private project files, curl or Ollama CLI is needed.
- The reviewed local daemon at `unix:///var/run/docker.sock`; Docker Desktop,
  remote daemons and other socket layouts are not supported by this procedure.
- Review `Dockerfile` and `compose.yaml` before authorizing real work. The runner
  resolves and checks the repository Compose configuration before construction.
- The API's configured loopback port must be free (currently `127.0.0.1:8000`).
  Do not stop a nominal deployment to make room automatically.
- Host Ollama must be reachable **from the API container**, with the exact requested
  model installed. The host/relay generation URL must be
  `http://host.docker.internal:PORT/api/generate`, with no credentials or query.
  No Ollama service, firewall, group membership or host listener is configured here.
- Full validation requires operator-exclusive Ollama use, real inference and
  UniProt/Europe PMC access. Use only the bundled, non-confidential ANXA2 question.

Real invocations perform Docker operations, and full validation can make
external source requests and run local inference. Review the project, endpoint,
resource ownership and requested operations before running them. All real runs
also require acceptance of targeted emergency container stop: Docker can force
termination after the stop grace. This cannot prove Ollama stopped.

## Commands

Help and dry runs perform no Docker, HTTP or model operation:

```bash
scripts/docker-smoke-test.sh --help
scripts/docker-validation.sh --dry-run
```

After reviewing the prerequisites and intended operations, run a first smoke:

```bash
scripts/docker-smoke-test.sh --build
```

First full execution, with a separately approved **one-time E5 acquisition**:

```bash
scripts/docker-validation.sh --build --prepare-e5 \
  --e5-revision 614241f622f53c4eeff9890bdc4f31cfecc418b3 \
  --allow-inference --allow-sources --exclusive-ollama --unload-ollama
```

The explicit acquisition flag is required for a new download. Preparation
uses the existing exact-file recipe and refuses nonempty/partial caches.
No migration of historical experimental volumes is performed.
Before any acquisition, the resolved preparation command must contain exactly the
authorized revision; its environment, dedicated model mount and network/dependency
isolation are checked. Smoke may retain an empty revision and never starts preparation.

Subsequent full executions reuse the dedicated E5 volume, with offline hash
verification, and do not require another acquisition:

```bash
scripts/docker-validation.sh --build \
  --allow-inference --allow-sources --exclusive-ollama --unload-ollama
```

`--build` permits construction **only when needed**, using Docker's normal cache;
it can download dependencies. Without it, missing/outdated images return exit 3,
never an implicit pull/build. Runtime and test images are built separately as
needed. Use `--ollama-url` on first initialization for a reviewed relay; the
workspace remembers the endpoint and E5 revision. `--model` must belong to the
existing server allowlist; it does not change server configuration.

`--unload-ollama` is optional but useful on memory-constrained hosts. Without it,
normal Ollama residency can keep available memory below the next admission gate;
the bounded wait then ends with an incomplete result, not a lowered threshold.
`--inhibit-sleep` optionally wraps the invocation in a temporary `systemd-inhibit`
sleep inhibitor; if explicitly requested but unavailable, the run refuses.

## Fixed profiles

### Smoke

Checks local prerequisites, daemon identity, resolved safe configuration, image
identity, non-root runtime, loopback publication, mounts/protections, Docker/HTTP
health, capabilities and OpenAPI. Container-side `/api/tags` verifies the exact
model name and immutable digest. `/api/ps` is residence metadata only.

Starting with the web demonstrator, both profiles also request `/` and the
JavaScript and CSS entry files named by that HTML page. The `smoke/web` control
requires relative paths under `./assets/`, HTTP 200, the expected media types,
and nonempty asset bodies. The smoke checkpoint records each path, media type
and byte count. This checks delivery from the running image; it does not
execute JavaScript or qualify browser interactions. Changes to web build inputs
(including the npm lockfile) invalidate the runtime and test image fingerprints.
Start a new run for the changed code, retaining the dedicated volumes.

A malformed query must produce structured HTTP 422 with no experiment/admission
or SQLite change. Health/capability/schema probes never generate, retrieve biology,
prepare E5 or unload a model. Only the API is started.

### Full: exactly five sequential generations

1. Verify/build dedicated images and run the complete container regression offline
   using the existing network-isolated test target.
2. Run the common smoke checks and verify E5 (or prepare it when explicitly allowed).
3. Execute hybrid REST first, then direct, document and graph REST.
4. Inventory nonempty SQLite rows, payload digests, database format, volume identities
   and verified E5 manifest; stop cooperatively and recreate the API without volumes
   being deleted; compare the inventories before any new query.
5. Execute hybrid **NDJSON after recreation**. This fifth generation verifies both
   stream reconstruction and actual warm source/vector reuse, including avoided
   HTTP/encodings/model loads and no encoder loading.
6. Confirm cleanup and report preserved resources.

The standard question, abstracts-only policy and retrieval limits are fixed;
`--max-tokens` defaults to 1024 (valid range 1–4096). Warning codes remain in the
captured results. A valid `no_evidence` result is not representative inference proof.
No scientific correctness or comparative performance claim is made.

An initial empty SQLite cache plus observed writes supports a cold claim. Later
executions preserve the populated cache and explicitly report a warm-only scope.
No cache clearing is used to manufacture a new cold run. E5 availability and
SQLite coldness are separate conditions. Expired source entries or changed source
content can prevent the strict warm/provenance comparison from passing.

Public Pydantic checks run in the verified API container using a **constant**
`python -c` program and JSON on stdin. The code imports installed public schemas,
including `TypeAdapter(StreamEvent)`, and rejects projection/coercion changes.
The host requires no Pydantic, and validation modules are copied only into the
test image, not the runtime. Independent checks also verify requests, UUIDs,
timestamps, citations, stream sequences, exact fragment reconstruction, normal
completion logs and cache/persistence evidence. A valid stream received in one
batch is distinguished from observed progressive delivery.

## Permanent workspace and resource ownership

Default: `experiments/docker-validation/`; `--workspace` may select another
directory under this repository's `experiments/`. Symlinks and path traversal
are refused. There is one exclusive workspace lock, a durable `workspace.json`
receipt and a new `runs/ID/` directory for every new execution.

The workspace has a unique owner token, Compose project, named SQLite/E5 volumes
and exactly two active validation image tags. Nominal image tags are not modified.
Inputs and immutable image IDs are checked before reuse. Rebuilding advances only
owned validation tags; old untagged layers can remain in Docker. No prune runs.

First registration refuses existing names/tags. Later runs verify the daemon,
owner/project labels and recorded container/volume/network identities before
mutation. Unknown, replaced or unexpectedly missing resources are never adopted.
A network identity is retired only after successful owned `down` and confirmed
absence; volume identities are never retired/replaced implicitly.

Normal cleanup stops the verified API, confirms cooperative shutdown, and removes
the owned containers/network. **Both volumes and validation images remain.** No
`down -v`, arbitrary host bind, Docker socket mount, privileged container, host
network, model pull, volume deletion or system repair is used. The output free-space
check requires at least 64 MiB; it is not proof of Docker's storage headroom.

## Checkpoints and resume

```bash
scripts/docker-validation.sh --resume experiments/docker-validation/runs/ID \
  --allow-inference --allow-sources --exclusive-ollama --unload-ollama
```

Only the **latest safely stopped incomplete campaign** is eligible for operational
resume. A completed campaign, a campaign superseded by a newer execution, or an
older workspace without a latest-campaign receipt is refused without modifying
that campaign's report or proofs. Start a new execution for a new validation.

Repeat the original model, token budget and unload policy. No ordinary prompts
occur: the fixed sequence resumes at the first missing verified checkpoint, without
replaying successful generations. Images, relevant public input hashes, configuration,
parameters, model **digest** (not just name), resident digest when present, E5 identity
and checkpoint hashes must agree. Actual Docker tags/immutable image IDs are
inspected again; agreement between stored metadata alone is insufficient.
Before reusing storage-dependent checkpoints, the current volume identities,
SQLite format/integrity and exact row inventory, and verified E5 manifest must
match the last persistent-state checkpoint. Unexpected state changes are refused,
not repaired or masked by replay. Completed step artifacts remain immutable.

A memory refusal before admission can be resumed normally after recovery.
Image setup without a completed checkpoint requires a new execution; resume does
not rebuild images. Missing E5 can be prepared in a new explicitly authorized
execution, not by retrying an interrupted acquisition.

Before costly operations and lifecycle mutations, a durable in-progress marker
is written. An uncertain inference, interruption, failed lifecycle operation,
forced/unconfirmed stop or evidence failure blocks the workspace. Closing HTTP,
`busy=false`, waiting or `/api/ps` alone does not clear it. There is intentionally
**no `--force` or automatic barrier-reset option**. An operator must independently
inspect containers, Python cleanup and Ollama activity and arrange a separately
reviewed recovery before this workspace can continue. Do not delete the receipt
or clear its barrier blindly. If a safe lifecycle checkpoint cannot be reconciled,
the runner refuses rather than improvising a recreation.

## Resource supervision and unloading

The validation runner uses fixed host-memory admission thresholds (not application
or Compose admission settings): direct/graph/build/tests **5 GiB**, document/E5
preparation **5.5 GiB**, hybrid **6 GiB**, using host `MemAvailable`. The default
recovery wait is 180 seconds per operation (`--memory-wait-seconds` 0–600). The
margin is checked again immediately before expensive launch, including the initial
API start after container creation/inspection. No adaptive admission
or threshold-lowering option exists.

Host memory supervision is active from initial startup through final cleanup and
evidence-writer draining. It is sampled every second independently of Docker observations and
evidence writing. Two consecutive samples below **0.75 GiB**, two missing samples
while active, or stalled/failed evidence recording latch safety. Protection uses a
separate bounded channel for verified container IDs, independent of volume/network
anomalies, disk logging and HTTP closure. It distinguishes attempted stops, known
states, forced attempts, observed forced stops and unknown states. A timeout of
the emergency `docker stop` client does not skip reinspection: within the original
45-second global budget the target identity is rechecked, and only a still-owned,
still-running container can receive the planned forced stop. Unknown possession
forbids intervention. A cleanup/drain safety latch cannot result in PASS.
A build may continue in the Docker daemon
after its client exits: operator takeover is required, not a false cleanup claim.

Auxiliary observations collect available Python RSS, cgroup current/max/events,
targeted Docker stats and Ollama residence approximately every five seconds.
Missing values and their causes are retained. Host, process, cgroup and Docker
numbers have different scopes and instants; do not add them or treat samples as
exhaustive peaks. Ollama runs outside the API cgroup; container memory can be
unlimited. Guards do not establish universal memory safety under cgroup constraints.

Opt-in unloading requires explicit operator exclusivity, an exact matching model
identity, a validated complete response, UUID-correlated normal generation/pipeline/
worker completion and an idle worker. It sends a fixed prompt-free unload
request (`model`, `keep_alive: 0`, `stream: false`) to that endpoint only, then
observes residence. It never unloads before this execution's first completed query,
on error/interruption, or to free a third-party model. Residency is not a task
termination proof; exclusivity cannot be enforced against unrelated clients.

## Deadlines, results and exit status

Defaults: readiness 90 s, health request at most 3 s, regression 300 s, generation
total 900 s, build/preparation 1800 s, cooperative idle drain 360 s and Docker stop
grace 360 s. Commands and response size are bounded. The runner retries only health GET
transport failures under one monotonic deadline, with fresh connections. JSON,
identity failures, inference POSTs and streams are never retried. The port availability check uses
`SO_REUSEADDR`, bind and listen; only a recently confirmed owned cooperative stop
permits up to 10 seconds of port retries, without extending the deadline or using
`SO_REUSEPORT`. These limits cannot guarantee kernel/daemon or Ollama termination.

Each run contains `report.json`, `summary.md`, SHA-256 inventory, immutable step
evidence, bounded command outputs, raw NDJSON/receive timestamps, SQLite/E5 metadata
and resource JSONL traces. No database or model weights are copied into reports.
The directory can be archived after the runner has finished; hashes are integrity
checks, not signatures. Reports, logs and volumes are private, ignored artifacts,
never inputs to the public repository or substitutes for human review.

| Exit | Meaning |
|---:|---|
| 0 | All required profile checkpoints pass and cleanup is confirmed |
| 1 | Assertion, identity/integrity or internal failure |
| 2 | Invalid command-line arguments |
| 3 | Missing prerequisite, unavailable resource, incomplete coverage or required intervention |
| 130 | Interruption or safety latch (an existing failure may retain exit 1/3 and a safety barrier) |

Observed: December 6 smoke **19.26 seconds** and December 7 recurrent full validation
**734.77 seconds**, with persistent caches. These are not timing guarantees or
estimates for fresh acquisition. Builds, downloads, hardware, source availability
and repeated bounded memory waits can substantially change total duration.

## Synthetic verification

Run the public suite with the normal development environment:

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -m pytest -q
bash -n scripts/docker-smoke-test.sh
bash -n scripts/docker-validation.sh
```

Orchestration tests use fake Docker/HTTP/memory and reject real subprocess/socket
boundaries. Shell delegation tests execute only a fake Python interpreter; schema
tests execute the exact fixed probe in-process against synthetic API responses.
No Docker, model acquisition, inference or biological source is used by these tests.
Any new real trial requires separate operator approval; the completed qualification
does not authorize further Docker operations, acquisition or inference.

The final qualified reference passed 979 native tests with four image-only tests
skipped and 983 containerized tests. Coverage includes workspace ownership,
latest-incomplete-only resume, effective image IDs and persistent-state changes,
emergency stop timeouts, uncertain ownership, memory protection and the exact
authorized E5 revision/environment. These synthetic checks do not replace the real
qualification summarized above.

## HTTP transport and historical operational limitation

The first operational smoke built the runtime image and reached a
healthy container, but returned INCOMPLETE (exit 3). The host HTTP reader touched
a descriptor already closed by `HTTPResponse.read1()` after a complete response.
Cooperative cleanup was confirmed, image/volumes were preserved, and no memory
emergency was reported. This historical result is not retroactively promoted to PASS.

The reader now checks the response lifecycle before touching the socket, closes
the response explicitly, and verifies complete Content-Length and chunked framing.
EOF before a declared body or chunked terminator is an incomplete response, even
when the received prefix is valid JSON. A normal empty HTTP body is represented
by null and cannot satisfy the health/result object contracts. For EOF-delimited
bodies without a declared length, EOF is the HTTP delimiter; JSON/NDJSON and public
contract checks still apply separately.

A request-local deadline watchdog interrupts blocking header/body/trailer reads;
its timer is cancelled and joined before releasing the response/connection.
Interrupted or truncated captures retain received bytes (hex for incomplete UTF-8),
parsed NDJSON records and an HTTP-framing completion flag. This flag is not an
inference-termination proof. Only health GET transport failures are retried, with
bounded error messages and errno when available. No inference replay was added.

Transport tests use genuine standard-library HTTP classes with local
`socket.socketpair` transports. They cover complete, empty and truncated
replies, Connection: close, chunked framing, incremental NDJSON/UTF-8,
cancellation, deadlines, partial captures and health diagnostics. The later
corrected initial qualification and final campaigns passed; the original incomplete
smoke remains a historical result. Changed code fingerprints require a new
campaign rather than resuming an old-code campaign.
