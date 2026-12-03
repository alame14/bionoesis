# Container validation status

Implementation checks on 2026-12-03 are separate from the pending real-world
container campaign. Independent code review of the initial implementation was
favorable subject to the corrections below; their follow-up review and the
private tooling review remain pending. This is not a release approval or
milestone closure.

## Independent-review corrections

- CLI: the validated `BIONOESIS_OLLAMA_URL` now controls both `/api/tags` preflight
  and generation, including streaming and export provenance. Native defaults,
  API contracts and CLI export 1.3 remain unchanged.
- Dependencies: the complete built-image runtime inventory and test additions are
  pinned, including the dependencies installed by the first CPU-index step.
  Initial CPU version/import checks and exact installed-inventory tests detect
  omissions and drift. Artifact hashes remain unpinned; Linux/amd64 is the tested
  platform.
- E5: acquisition selects only the existing required/optional recipe files.
  Manifest writing, flushing and verification precede atomic, no-overwrite
  publication of `refs/main`. Synthetic failures/interruption tests preserve
  incomplete data without publishing a new reference.
- Compose: the generation URL is environment-overridable with its existing
  default. Default resolved configuration and interpolation variables are
  inspected; executing the environment-prefixed override check was denied by
  permissions and was not attempted via another mechanism.
- Documentation: the six-minute stop allowance, reference E5 SHA, optional Linux
  socket relay, CLI exports and lack of CLI/API admission coordination are explicit.

Correction verification on 2026-12-03:

- Targeted CLI/E5/settings/orchestration/build checks: **78 passed**.
- Complete native regression: **773 passed, 4 skipped** (image-only checks).
- Complete isolated container regression: **777 passed**, including the exact
  inventory of **55 runtime distributions plus 5 test-only additions**.
- Both images rebuilt successfully; the initial constrained CPU installation and
  its Torch version/CPU assertion passed. The early Torch import warns that NumPy
  is not installed yet; subsequent application installation supplies the pinned
  NumPy and the final full dependency-import test passes.
- Native, build-time and running-API `pip check` succeed. The rebuilt API's
  installed runtime inventory matches the recorded 55 versions.
- API runs as UID/GID 10001, healthy, published on `127.0.0.1:8000` only; health,
  capabilities and OpenAPI return HTTP 200 without inference.
- Inspected image IDs: runtime `a16dd7d533b1` (2,062,001,317 bytes), tests
  `71fa8ac4e2c4` (2,071,452,222 bytes), uncompressed sizes. These identify the
  inspected local builds, not a byte-for-byte rebuild guarantee.
- Default API/tests/preparation Compose configurations and declared interpolation
  defaults are valid. The separately attempted override execution remains
  permission-blocked as described above; no workaround was used.
- No real E5 acquisition, inference, system reconfiguration or campaign was run.
  No private validation tooling or management documents were modified.

## Environment and completed technical checks

- Initial native regression: **749 passed, 3 skipped** (the three image-specific
  tests require the Compose tests service). Initial container regression:
  **752 passed**, including CPU dependency imports and network/mount isolation.
- Private evidence-inventory self-tests are separate from application regression
  and do not run the real campaign.
- Existing Linux x86-64 Docker Engine 29.9.3, Compose 5.7.1, cgroup v2.
- Python 3.12.16 slim Bookworm base digest:
  `sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64`.
- Images constructed from the allowlisted context with PyTorch 2.15.0+cpu;
  runtime image approximately 2.06 GB uncompressed (not download size).
- Buildx is absent; Compose successfully used the classic builder. No system
  package or host configuration was changed. A first build hit the command time
  limit; the subsequent longer build succeeded.
- Native regression uses the existing Conda environment. Pytest now searches only
  `tests/`, avoiding collection collisions in archived private experimental output.
- Runtime UID/GID 10001 verified; `pip check` succeeds in native and image builds
  and in the running API container.
- Resolved API/tests/preparation configurations reviewed. Tests run with
  `network_mode: none`, no volumes, no host aliases or Ollama dependencies.
- API starts successfully; health, capabilities and OpenAPI return HTTP 200 on
  host loopback without inference. Compose reports healthy and publishes only
  `127.0.0.1:8000`. Only the configured single-worker launcher is used.
- Idle Compose stop records complete application shutdown logs and exit 143
  (SIGTERM), not 137 (SIGKILL); restart returns health 200 with version 0.1.3.
  This does not validate shutdown during real generation or native encoding.
- Named volumes are created without personal host bind mounts. API recreation
  with these mounts succeeds. This alone is not populated-cache persistence proof.
- Synthetic preparation tests cover revision validation, refusal of nonempty
  caches, manifest verification, modified weights/reference, added files and
  escaping symlinks. No real E5 snapshot was downloaded or loaded.

At an idle sample before mounting volumes, cgroup memory was 46,014,464 bytes,
`memory.max` was `max`, and OOM counters were zero. Docker stats reported about
43.43 MiB; host available memory was about 8 GiB with no swap. These are separate
instantaneous measurements, not inference requirements or peak bounds. The
application guards were not lowered. See the [measurement limits](CONTAINERS.md#resource-observations-and-limits).

## Outstanding validations and restrictions

The container-side read-only Ollama metadata probe was permission-denied and was
not bypassed. Host-gateway reachability and host listener/firewall suitability
remain unverified. Any necessary host changes require operator intervention.

The following require completed follow-up/tooling reviews and separately approved real validation:

1. Prepare actual E5 in a fresh isolated volume, record the immutable revision and
   verify all recorded hashes, supported recipe and non-root access.
2. Verify four real REST modes and progressive NDJSON, admission 409, early and
   generation disconnects, cooperative cleanup, stop/restart and Ollama errors.
3. Demonstrate populated SQLite and real E5 cold/warm reuse after recreation,
   without touching personal caches; verify hashes again.
4. Verify real CLI export 1.3 and resource chronology including host Ollama.

The host Docker installation already existed: this is not a fresh Docker Engine
installation test. Fresh Miniconda installation is also not established.
Historical full-text failure/fallback and early-disconnect collision-window
reservations remain open; automated simulations do not resolve them. Real-model
results from the previous native API campaign are not container validation.

Private evidence inventory and a manual campaign protocol are prepared outside
the repository. They do not automatically execute acquisition, inference or
system operations; their own independent review remains pending. Publication,
tags, release and management-document updates remain human responsibilities.
