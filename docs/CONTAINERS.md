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
