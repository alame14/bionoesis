# Local container deployment

## Images and offline tests

The Dockerfile uses Python 3.12.16 on Debian Bookworm, pinned by digest, and
PyTorch 2.15.0+cpu. Conda is not required inside the image. Shared application
requirements are unchanged; container constraints pin the main model/API stack.
These constraints are not a complete hash-locked dependency closure.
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
before Docker's forced termination. This is an operational grace period, not a
guarantee: cooperative cancellation can wait on blocking I/O or native encoding.
The application's five-second HTTP drain is not a total shutdown deadline.
Inspect logs after shutdown; never assume that Ollama stopped computation.

The configured generation URL is
`http://host.docker.internal:11434/api/generate`; Linux uses `host-gateway`.
**This does not make an Ollama listener bound to host 127.0.0.1 reachable.**
Before inference, the operator must verify the actual host listener, bridge
gateway and firewall. If necessary, manually bind Ollama to a dedicated,
container-reachable host interface and restrict access to the intended Docker
subnet. Do not bind it publicly to `0.0.0.0`, expose port 11434 on the LAN, or use
host networking. Service/firewall changes require human intervention. If using a
different host interface, adjust the Compose generation URL after reviewing it.
No host service settings are changed by this repository.

A read-only `/api/tags` check from the API container should precede real runs;
it must succeed and list the requested exact model name. Host-local success alone
does not prove container reachability. During implementation this container-side
probe was permission-denied and was not bypassed; reachability remains unverified.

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
40-character lowercase upstream commit SHA; no moving branch is accepted:

```bash
export BIONOESIS_E5_REVISION=REPLACE_WITH_REVIEWED_40_CHARACTER_COMMIT_SHA
docker compose config prepare-e5
docker compose run --rm --no-deps prepare-e5
docker compose exec -T api python src/prepare_embeddings.py --cache-dir /data/models/hub --verify
```

The download requires an empty `/data/models/hub`. It checks the supported E5
recipe, hashes all snapshot files with SHA-256, records the revision and hashes
in `bionoesis-e5-manifest.json`, then sets the local `refs/main` to that SHA for
the existing resolver. The API remains offline for Hub access and loads the
resolved local snapshot only. Reverification is explicit and potentially costly;
normal requests retain their existing lightweight checks and do not hash weights.
The manifest detects later byte changes but is not upstream authenticity proof
and cannot protect against coordinated model/manifest tampering.

On interruption or failure, incomplete data is retained and another preparation
is refused. Do not clear it automatically: inspect/archive it and explicitly
select a fresh isolated project/volume for a retry. Do not modify a snapshot while
the API is using it. Missing E5 does not prevent health/direct/graph operation,
but document/hybrid requires a complete prepared snapshot.

Preparation and hash checks are tested with synthetic snapshots only. No real E5
acquisition, model load, or cold/warm persistence campaign has been run here.
After real preparation, record hashes, run cold/warm queries, recreate with
`down`/`up -d`, verify hashes again and confirm cache reuse from metrics. Merely
recreating empty volumes is not proof of SQLite or real-model reuse.

## Resource observations and limits

```bash
free -h
docker stats --no-stream
docker compose exec -T api cat /sys/fs/cgroup/memory.current /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory.events
```

The existing application guards are unchanged. Compose imposes no extra memory
limit: cgroup `memory.max` may be `max`. Setting a limit does not calibrate the
application's guards. Container `psutil.virtual_memory()` generally reflects host
memory, not cgroup headroom; `memory.current` includes container processes and
charged cache, unlike Python RSS. Docker stats may subtract inactive file cache.
Compare timestamped host availability, Python RSS, cgroup usage/limit/events and
host Ollama usage separately. None is a continuous peak measurement or a combined
Python-plus-Ollama budget. Host Ollama is outside this container's cgroup. Missing
cgroup files on other platforms must be reported, not interpreted as unlimited
safe memory. Do not lower guards or unload models automatically.
