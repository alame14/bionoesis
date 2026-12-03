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
