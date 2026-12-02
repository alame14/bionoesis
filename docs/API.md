# REST API

BioNoesis exposes a local, unauthenticated FastAPI service. Run it from the
repository root in the prepared environment:

```bash
python src/server.py
```

The default address is **http://127.0.0.1:8000**. Interactive OpenAPI documentation
is at `/docs`, with the machine-readable specification at `/openapi.json`.
Do not expose this service publicly without a separate security design.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/health` | Process liveness and busy state, without dependency checks |
| GET | `/api/v1/capabilities` | Configured modes, models, request schema and parameter applicability |
| POST | `/api/v1/query` | Complete experiment result |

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

Clients cannot choose endpoints, timeouts, file paths, cache administration,
logging destinations or export destinations. Those settings belong to the server.
There is no cache-maintenance HTTP endpoint and no automatic result persistence.

## Result contract and experimental export mapping

Versions are independent: application `0.1.2`, HTTP API `1`, public result `1.0`,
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

`completed` may contain an empty string answer, accompanied by `empty_answer`.
`no_evidence` has null answer/context/prompt and null generation metrics; it is not
a technical error. Authorized degraded operation remains a functional result with
`degradation.active` and warning codes. A technical failure never becomes an empty
search or silently changes retrieval mode.

Future Replay consumers can use the same public result schema with a different
delivery provider. Recorded execution metrics must remain distinct from future
simulated playback timings. No Replay implementation or export converter is
provided in this version.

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

The supported launcher uses one Uvicorn worker and one calculation thread. Admission
is immediate and exclusive; lightweight endpoints remain available while busy.
Capacity belongs to the calculation, not the HTTP waiter, and is released only
after actual work and resource cleanup finish. The limit applies to this server
instance only, not a separate CLI, additional server instances, or other Ollama
clients. More workers bypass that process-local guarantee and are unsupported.

Memory metrics describe sampled RSS of the whole Python server process, including
resident libraries/allocators. They are neither transient peaks nor exclusive
per-experiment allocations, and do not profile Ollama or GPU memory.
