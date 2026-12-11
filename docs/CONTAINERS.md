# Local container deployment

## Qualified release scope

Final reference `68fa087` completed Linux/CPU operational qualification on December
7, 2026: 979 native tests passed (four skipped), 983 containerized tests passed,
14/14 operational stages and final cleanup passed, and 51 controls passed with one NOT_RUN (E5
acquisition unnecessary). Five generations and five Ollama unloads succeeded;
38 SQLite entries persisted after recreation, E5 identity was verified unchanged,
and NDJSON streaming/exact reconstruction passed. No manual intervention or
emergency protection trigger occurred. All 2,356 SHA-256 inventory entries were
independently verified; this is not an authenticity guarantee.

Use **smoke** for deployment/readiness checks without generation, biological
retrieval or E5 preparation; use **full** for regression, five real generations,
persistence and streaming checks. Observed durations were 19.26 seconds for the December 6 smoke
and 734.77 seconds for recurrent full validation, not universal guarantees.
Automated tests simulate services and are distinct from these real observations.
The two minor disconnect-window observation reservations from initial reference
`8a2cea8` remain. See [procedures and limits](CONTAINER_VALIDATION.md).

## Images and offline tests

The web build stage uses the digest-pinned Node.js 26.13.1 Bookworm slim image.
That image ships npm 11.20.0. The Dockerfile prints the bundled versions,
installs npm 12.2.2 inside that stage, verifies the exact Node.js and npm
versions, then runs `npm ci` against `frontend/package-lock.json`.
Only the compiled assets are copied into the Python runtime; this installation
does not change npm on the host.

The Dockerfile uses Python 3.12.16 on Debian Bookworm, pinned by digest, and
PyTorch 2.15.0+cpu. Conda is not required inside the image. Shared application
requirements are unchanged. `requirements-docker.lock` records the complete
runtime distribution inventory from the built Linux/amd64 image, including
transitive dependencies, pip/setuptools and the initial PyTorch CPU dependency
closure. `requirements-docker-dev.lock` includes that lock plus the test-only
distributions. The first CPU-index installation also uses the runtime constraints
and verifies the installed CPU version before application installation. Subsequent
installation explicitly installs the complete inventory; an image test compares
all installed distribution names/versions against both locks (no extras allowed).
The base image digest is pinned. Distribution versions are exhaustive, but
wheel/sdist hashes are not: this is not a hash-verified or bit-reproducible build.
The captured lock is validated on Linux/amd64, not other architectures.
No model weights are included. The allowlisted build context excludes local
configuration, agent files, Git history, caches, experiments and private sources.
The runtime user is UID/GID 10001. Tests have a separate image target.

Review the Dockerfile and resolved configuration before building:

```bash
docker compose config
docker compose config tests
docker compose build api tests
docker compose run --rm --no-deps tests
```

The tests service has no volumes, dependencies, host aliases or published ports.
`network_mode: none` permits its own loopback subprocess tests but provides no
route to Ollama, the host or external services. Temporary caches are disposable
and do not use personal caches. Tests simulate retrieval, encoders and inference.
Image construction requires network downloads; test execution does not.

Native development remains in the `bionoesis` Conda environment. Pytest discovery
is restricted to `tests/` so archived private experimental tooling is not collected.

## API lifecycle and host Ollama

```bash
docker compose up -d
docker compose ps
docker compose logs --tail 100
docker compose down
```

Only `127.0.0.1:8000` is published. Inside the container the API listens on
`0.0.0.0:8000`. The existing launcher fixes Uvicorn to one worker, without reload;
do not override it with multiple workers. The healthcheck only checks process
liveness (including while busy), not Ollama, model readiness or external sources.
Capabilities and OpenAPI also work without inference or an installed E5 model.

Compose forwards termination through its init process and allows six minutes
before Docker's forced termination. The earlier planned 120 seconds was shorter
than the default 300-second generation read timeout: a still-blocking request
could outlast Docker's stop window before cooperative cleanup. The 360-second
window leaves the five-second HTTP drain and about 55 seconds of operational
margin beyond that default timeout. This is a conservative allowance, not a
measured shutdown bound; configured longer timeouts, an active stream (read
timeout is inactivity, not total time), retries or native encoding can exceed it.
It does not guarantee completion before Docker's forced termination.
The application's five-second HTTP drain is not a total shutdown deadline.
Inspect logs after shutdown; never assume that Ollama stopped computation.

The `api` service emits BioNoesis application logs and Uvicorn output to the
container console. For a private host copy, stop the service gracefully and
capture the logs **before** removing the container (choose a fresh filename):

```bash
mkdir -p experiments/logs
docker compose stop api
(umask 077; set -o noclobber; docker compose logs --timestamps api > experiments/logs/container-api.log 2>&1)
```

Use `docker compose logs --timestamps --follow api` to follow output in the
terminal. Host captures are ignored by Git and can include access records and
third-party warnings; keep them private. `BIONOESIS_LOG_FILE`, if explicitly
passed into the container, is a literal path inside that container. The standard
Compose service does not set it or mount a log volume. Prefer capturing on the
host to retain logs across `docker compose down`.

The default generation URL is
`http://host.docker.internal:11434/api/generate`; Linux uses `host-gateway`.
Compose accepts `BIONOESIS_OLLAMA_URL` from the operator's environment and passes
it to the API container (empty/unset selects the above default). For example,
after configuring and reviewing a host relay, set
`BIONOESIS_OLLAMA_URL=http://host.docker.internal:11435/api/generate` in the shell
used for `docker compose config` and `docker compose up -d`. Both API and CLI
validate the URL: HTTP(S), generation path, no credentials, query or fragment.
**This does not make an Ollama listener bound to host 127.0.0.1 reachable.**
Before inference, the operator must verify the actual host listener, bridge
gateway and firewall. If necessary, manually bind Ollama to a dedicated,
container-reachable host interface and restrict access to the intended Docker
subnet. Do not bind it publicly to `0.0.0.0`, expose port 11434 on the LAN, or use
host networking. Service/firewall changes require human intervention. If using a
different host interface, adjust the Compose generation URL after reviewing it.
No host service settings are changed by this repository.

An optional Linux alternative is a **systemd socket plus
`systemd-socket-proxyd`** relay: keep Ollama bound to `127.0.0.1:11434`, bind a
separate socket only to an explicitly selected Docker-reachable host address and
port (for example 11435), and forward accepted connections to the loopback
listener. The socket unit owns the listening socket; its paired service uses
`systemd-socket-proxyd 127.0.0.1:11434` to forward connections. Restrict the relay
to the intended Docker subnet/interface with host firewall policy; never listen
on a wildcard/public interface. The correct host address, unit ordering relative
to Docker and firewall rules depend on the machine. This is possible, not
mandatory or installed/configured by BioNoesis. A human must create/review any
units and firewall changes, verify the relay from the API container, and select
its generation URL. It adds no authentication and must not expose Ollama publicly.

A read-only `/api/tags` check from the API container should precede real runs;
it must succeed and list the requested exact model name. Host-local success alone
does not prove container reachability. Reachability was qualified in the real campaign on `8a2cea8`.
Each new validation checks it again.

## Persistent storage and explicit E5 preparation

Compose creates two project-scoped named volumes, not host bind mounts:

| Volume | API mount | Purpose |
|---|---|---|
| `source-cache` | `/data/cache` (read/write) | `cache.sqlite3`, source data and vectors |
| `e5-models` | `/data/models` (read-only) | Hub snapshots, blob symlinks, revision and integrity manifest |

Image mountpoints are owned by UID/GID 10001, propagated by Docker into newly
created empty named volumes. Existing volumes are not chowned or repaired at
startup. If ownership is wrong, stop and arrange a human-reviewed repair or a
new isolated volume; never run the application as root to hide the problem.
`docker compose down` preserves named volumes. **Never use `down -v` or prune.**
Changing the Compose project name selects different volumes, not migration.
Back up SQLite only while idle/stopped using a SQLite-consistent backup, and
back up the entire E5 volume, including shared blobs, refs and manifest.

E5 preparation is a separate opt-in service, not part of startup or image build.
The operator must approve model acquisition first. Select and record an immutable
40-character lowercase upstream commit SHA; no moving branch is accepted.
The reference E5 revision for this deployment is
`614241f622f53c4eeff9890bdc4f31cfecc418b3`. This revision was acquired and verified
in the historical real campaign. Recording it is not authorization to download
it again or proof that a new volume is ready. Ensure the API is idle or stopped
before preparing its model volume; the runtime image must be built first:

```bash
docker compose build api
export BIONOESIS_E5_REVISION=614241f622f53c4eeff9890bdc4f31cfecc418b3
docker compose config prepare-e5
docker compose run --rm --no-deps prepare-e5
docker compose up -d api
docker compose exec -T api python src/prepare_embeddings.py --cache-dir /data/models/hub --verify
```

The download requires an empty `/data/models/hub`. Acquisition is restricted to
the exact `REQUIRED_FILES` and `OPTIONAL_FILES` lists in `src/embedding_model.py`:
Transformer/tokenizer/mean-pooling/Normalize configuration and `model.safetensors`.
It excludes ONNX, OpenVINO and alternate PyTorch weights, rather than downloading
the entire model repository. It checks the supported recipe, hashes the downloaded
snapshot files with SHA-256, exclusively writes and flushes the revision/hash
manifest `bionoesis-e5-manifest.json`, then rereads and verifies it. Only then is
a complete staged `refs/.main.pending` atomically hard-linked to `refs/main`,
without replacing an existing reference, and the staging name removed. The local
resolver cannot select the new snapshot through `main` before this publication
point. This requires same-filesystem hard-link support (standard Docker local
volumes); an unsupported operation fails without overwriting existing data.
The API remains offline for Hub access and loads the
resolved local snapshot only. Reverification is explicit and potentially costly;
normal requests retain their existing lightweight checks and do not hash weights.
The manifest detects later byte changes but is not upstream authenticity proof
and cannot protect against coordinated model/manifest tampering.

On interruption or failure before publication, partial model/manifest or staging
data is retained, no new `refs/main` is published, and another preparation is
refused. An interruption after the atomic publication point can leave the staging
name beside a complete, verified manifest/reference: inspect and run `--verify`,
not preparation again. This is a consistency protocol, not a transactional
power-loss recovery or authenticity guarantee. Do not clear data automatically:
inspect/archive it and explicitly select a fresh isolated project/volume for a
retry. Do not modify a snapshot while
the API is using it. Missing E5 does not prevent health/direct/graph operation,
but document/hybrid requires a complete prepared snapshot.

The historical `8a2cea8` campaign demonstrated fresh E5 acquisition and populated
SQLite/E5 reuse after recreation. The reusable validation reference `bfbca55` also qualified E5
preparation in a fresh environment on December 4, 2026. Final `68fa087` validation
was recurrent, reusing persistent SQLite/E5 caches without another acquisition;
this is not a fresh-host installation check. A new workspace still needs its own explicit
preparation and verification. Record hashes, run cold/warm queries, recreate with
`down`/`up -d`, verify hashes again and confirm cache reuse from metrics. Merely
recreating empty volumes is not proof of SQLite or real-model reuse.

## Containerized CLI and exports

The CLI honors `BIONOESIS_OLLAMA_URL` as well as native default
`http://localhost:11434/api/generate` when that variable is absent. A CLI executed
inside the Compose API service inherits the configured host/relay generation URL;
its `/api/tags` preflight and generation use the same validated endpoint. Other
API-only settings are not automatically CLI options: select persistent CLI
storage explicitly with `--cache-dir /data/cache`.

**CLI processes do not participate in API admission.** The one-experiment gate
is process-local: it does not coordinate a separately executed CLI, another
container or another Ollama client. Do not run real CLI work while the API is
handling a query; arrange exclusive human-controlled use. In particular,
`docker compose exec` does not acquire the API's lock.

After separately approving real inference and ensuring the API is idle, an
example using the running API container is:

```bash
docker compose exec -T api python src/main.py --help
docker compose exec -T api python src/main.py --mode direct --language en --protein ANXA2 --question "What is the role of ANXA2 in fibrinolysis?" --cache-dir /data/cache --export /tmp/anxa2-direct-01.json
docker compose cp api:/tmp/anxa2-direct-01.json experiments/anxa2-direct-01.json
```

The final two commands perform real generation and copy its private export;
run them only when intentionally performing a real experiment. Choose fresh container and host filenames and create the host
`experiments/` directory beforehand. CLI exclusive creation protects the container
file, but `compose cp` may overwrite an existing host file: check its absence
manually before copying. `/tmp` exports disappear on container recreation; copy
them before `down`, or deliberately export to a fresh path under `/data/cache`
for persistence and copy it out later. Keep exports private and out of Git.
CLI schema remains 1.3. Add `--stream`, `--show-context` or a fresh `--log-file`
as needed; retrieve log files in the same way. These commands do not make a
missing E5 snapshot or inaccessible Ollama ready automatically.

## Resource observations and limits

```bash
free -h
docker stats --no-stream
docker compose exec -T api cat /sys/fs/cgroup/memory.current /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory.events
```

The application instruments memory; its API admission is exclusive per server
process, not a memory-based admission policy. The host-memory admission thresholds
and emergency supervision belong to the separate validation runner, not ordinary
Compose or CLI execution. Compose imposes no extra memory limit: cgroup
`memory.max` may be `max`. Setting a limit does not calibrate the runner's guards. Container `psutil.virtual_memory()` generally reflects host
memory, not cgroup headroom; `memory.current` includes container processes and
charged cache, unlike Python RSS. Docker stats may subtract inactive file cache.
Compare timestamped host availability, Python RSS, cgroup usage/limit/events and
host Ollama usage separately. None is a continuous peak measurement or a combined
Python-plus-Ollama budget. Host Ollama is outside this container's cgroup. Missing
cgroup files on other platforms must be reported, not interpreted as unlimited
safe memory. The application does not unload models
automatically. The separate [validation procedures](CONTAINER_VALIDATION.md)
offer explicit, operator-exclusive unloading only after confirmed normal completion.

## Dedicated validation resources

`BIONOESIS_RUNTIME_IMAGE`, `BIONOESIS_TEST_IMAGE` and
`BIONOESIS_VALIDATION_OWNER` are Compose-only administration inputs used by the
reusable scripts. Their defaults preserve the ordinary image names and deployment.
The scripts set dedicated stable tags and owner labels, disable ambient dotenv
loading, verify the resolved configuration and never rebuild nominal image tags.
No application API, engine behavior, worker count or storage format changes.
The permanent validation workspace reuses its own E5 and SQLite volumes; never
point these procedures at an ordinary deployment or historical campaign.
