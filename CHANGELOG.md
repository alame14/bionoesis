# Changelog

All notable changes to BioNoesis are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.1.5] - 2026-12-18

### Added

- A separate static Replay build for `/bionoesis/`, with eight recorded ANXA2
  experiments spanning all four modes. Replay works without the Live API.
- Source attributions and notices for the two recordings with licensed excerpts
  omitted. Replay preserves original measurements and distinguishes them from
  simulated delivery timing.
- Shared Live and Replay result workspace, with local playback interruption
  and restart for recorded experiments.
- Manual procedures for static publication, verification and rollback.

### Changed

- Final web answers use safe Markdown rendering; provisional text remains plain
  and result schemas are unchanged.
- The web workspace highlights measured generation throughput and makes the
  effective configuration and experiment warnings easier to inspect.
- API software version, frontend package version and default Compose tags are
  aligned at 0.1.5. JSON and NDJSON contracts remain at 1.0; CLI exports remain at 1.3.

## [0.1.4] - 2026-12-13

### Added

- Local React and TypeScript web demonstrator for all four experiment modes.
- Streamed answers, execution status, evidence inspection, metrics and JSON result downloads.
- Diagnostic JSON exports for incomplete web experiments and optional persistent application logs.
- Web user guide.

### Changed

- FastAPI serves the compiled web interface alongside the existing API.
- Multi-stage Docker build includes the compiled frontend.

### Fixed

- Recovery from exhausted transient full-text acquisition failures using a usable abstract when available, with explicit provenance and degradation.
- Handling of interrupted web streams and recoverable retrieval failures in the interface.

## [0.1.3] - 2026-12-07

### Added

- Docker and Docker Compose deployment with a non-root Python runtime, CPU-only PyTorch and host Ollama connectivity.
- Persistent SQLite and read-only E5 model storage for the API, with explicit model preparation and integrity verification.
- Separate offline test image and reusable container smoke and full validation procedures.

### Changed

- Digest-pinned base image and locked container dependency versions.
- Shared CLI/API generation URL validation and configurable Ollama endpoint in Compose.

## [0.1.2] - 2026-12-03

### Added

- Local FastAPI REST API with health, capabilities and OpenAPI documentation.
- Four-mode query endpoint and progressive NDJSON streaming.
- Versioned public result and event contracts (1.0), including evidence, provenance, metrics and warnings.
- Exclusive API admission, cooperative cancellation and graceful shutdown handling.

### Changed

- Shared application service for the CLI and REST API, preserving CLI export schema 1.3.

## [0.1.1] - 2026-12-02

### Added

- Context and prompt inspection, versioned JSON experiment exports and configurable logging.
- Optional streamed generation, token counts, latency and memory measurements.
- Local SQLite cache for source responses and embeddings, with cache controls and provenance.
- Bounded retries for transient source failures and optional stale-cache recovery.
- Publication deduplication using DOI, PMID and PMCID.

### Changed

- CLI experiment export schema extended to 1.3 with retrieval, cache and degradation metadata.
- Conditional embedding model loading to avoid unnecessary work when cached vectors are available.

## [0.1.0] - 2026-11-26

### Added

- Initial CLI prototype for protein-related biological question answering.
- Four experiment modes: direct, document, graph and hybrid.
- Local language model generation through Ollama.
- UniProt structured annotations and Europe PMC literature retrieval.
- Semantic passage selection using multilingual E5 embeddings and hybrid context construction.
- Source references, execution metrics and exploratory comparison of the four modes.

[Unreleased]: https://github.com/alame14/bionoesis/compare/v0.1.5...HEAD
[0.1.5]: https://github.com/alame14/bionoesis/releases/tag/v0.1.5
[0.1.4]: https://github.com/alame14/bionoesis/releases/tag/v0.1.4
[0.1.3]: https://github.com/alame14/bionoesis/releases/tag/v0.1.3
[0.1.2]: https://github.com/alame14/bionoesis/releases/tag/v0.1.2
[0.1.1]: https://github.com/alame14/bionoesis/releases/tag/v0.1.1
[0.1.0]: https://github.com/alame14/bionoesis/releases/tag/v0.1.0
