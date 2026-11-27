# Architecture

BioNoesis is a modular Python command-line application designed to explore
different knowledge retrieval and generation strategies.
The architecture separates knowledge acquisition, evidence selection, prompt
construction, and local language model inference.
All processing is synchronous. The four retrieval modes share a common
Ollama client.

For setup and CLI options, see the [README](../README.md).

## Modules and data flow

```text
main.py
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
```

The application separates mode orchestration, external knowledge acquisition,
evidence selection, and language model inference.

Retrieval components can be reused independently of answer generation.
Retrieval failures propagate to the CLI rather than silently changing modes.

| File | Responsibility |
|---|---|
| `src/main.py` | Validate arguments; check Ollama/model availability; dispatch modes; display results and timings |
| `src/direct.py` | Build and execute a prompt without retrieved evidence |
| `src/europe_pmc.py` | Search Europe PMC; retrieve abstracts/available XML bodies; preserve publication metadata |
| `src/retrieval.py` | Split text into passages; rank normalized E5 embeddings using NumPy |
| `src/document.py` | Orchestrate document retrieval, embedding, selection, and document-only generation |
| `src/uniprot.py` | Resolve a human protein and parse selected annotations with their field paths/evidence |
| `src/graph.py` | Select complete annotations across categories and build a structured prompt |
| `src/hybrid.py` | Resolve identity first; combine both evidence types within a shared prompt budget |
| `src/llm.py` | Add language instruction; call Ollama; normalize generation metrics |
| `src/experiment.py` | Inspect retained context; serialize selected evidence and create exclusive JSON exports |
| `tests/test_*.py` | Offline tests using HTTP, embedding, and generation mocks |

The project runs as `python src/main.py`; it is not an installable Python package.
Tests add `src/` to the import path. Runtime dependencies are Requests, NumPy, and
Sentence Transformers (which brings its own model/runtime dependencies). Pytest
is a development dependency. No RDFLib or SPARQL stack is used.

## Main data structures and interfaces

| Dataclass | Contents |
|---|---|
| `Document` | Source identifier, title, authors, year, URL, text, content type, optional DOI |
| `Passage` | Passage text, originating `Document`, similarity score |
| `Knowledge` | Annotation category/value, original UniProt field path, evidence dictionaries |
| `Protein` | Resolved accession, name, gene, organism, reviewed status, annotations, omission count; derived entry URL |
| `HybridContext` | Selected `Protein` and passages, omitted passage count, full prompt character count |
| `GenerationResult` | Model name, answer, Ollama total duration, output token count, output evaluation duration, optional completion reason |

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
`retrieve_passages`, and `retrieve_protein`; prompt builders and selectors are
separate functions. These are internal Python interfaces, not a versioned public API.

## Processing modes

### Direct

Build a prompt containing the question and explicit protein identifier, stating
that no external evidence was retrieved. There is no identity resolution or source
validation. The model is asked to acknowledge uncertainty, without enforcement.

### Document

1. Search Europe PMC with the quoted protein term and question, requesting up to
   `--limit` records. If no records are returned, search the protein term alone.
2. Parse abstracts. Unless `--abstracts-only` is set, attempt full-text XML for
   records with a PMCID and extract the article body. Unavailable full text
   (HTTP 403/404) permits an abstract fallback; records without usable text are skipped.
3. Split text at word boundaries into passages of at most 500 characters. There
   is no overlap; a single word exceeding the size limit raises `ValueError`.
4. Load `intfloat/multilingual-e5-small` lazily through Sentence Transformers.
   Encode passages with `passage: ` and the protein/question query with `query: `.
5. Rank normalized embeddings by dot product (cosine similarity), retaining up to
   `--top-k` passages without a minimum score or per-publication quota.
6. Generate from numbered passages, or skip generation if none are available.

The prompt includes passage titles and text. Full publication metadata and scores
remain attached to each passage for CLI reference display. There is no global
prompt-size cap in this mode; text character limits do not prevent encoder token
truncation. Embeddings are recomputed on each invocation.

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
`http://localhost:11434/api/generate` with the requested model, `stream: false`,
`think: false`, and `options.num_predict`. The default model is `qwen3.5:2b`.
The endpoint is a source constant, not a CLI setting. Generation is synchronous;
there is no streaming output or automatic retry.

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

- Europe PMC logs each transport attempt and retries a timeout/connection error
  once after two seconds. HTTP errors are not retried. UniProt has no automatic
  retries. Source request timeouts are distinct from generation timeout.
- The CLI handles Requests exceptions and `ValueError` with a nonzero exit status.
  This is not exhaustive error handling: malformed XML, missing response fields,
  or embedding download/runtime failures may surface as uncaught exceptions.
  A no-evidence outcome skips generation and returns normally, rather than signaling
  a technical failure.

### Execution metrics

- Pipeline wall-clock time starts after the Ollama preflight and excludes final
  display. Ollama total duration is separate from output evaluation duration;
  displayed tokens/s is output token count divided by output evaluation duration.
  There are no detailed stage, memory, energy, or first-token metrics.

## Design choices and technical trade-offs

The initial architecture prioritizes simplicity, modularity, and
inspectability over performance optimization and functional completeness.

| Design choice | Benefit | Trade-off |
|---|---|---|
| Modular functions and dataclasses | Readability and maintainability | Limited abstraction |
| Live knowledge APIs | Access to evolving knowledge sources | Network dependency and variable results |
| In-memory semantic retrieval | No persistent index required | Repeated embedding computation |
| Character-based context budgets | Simple context management | No token-window guarantee |
| Local language model inference | Local execution and model experimentation | Hardware-dependent performance |
| Explicit source metadata | Evidence traceability | No automatic verification of generated claims |
| Synchronous processing | Simple execution flow | No concurrent retrieval or streaming |

The current implementation does not include a persistent index, retrieval
cache, or local knowledge graph.

Automatic entity and intent detection, graph enrichment, advanced retrieval,
and systematic experimental evaluation remain outside the
scope of this initial prototype.

## Experiment export (schema 1.0)

`--show-context` and `--export PATH` consume the same retained execution data.
Without either option, no export representation is built and normal output is
unchanged. Export happens after normal answer/metrics display, or before the
normal return for a no-evidence outcome. Technical pipeline failures do not export.
The pipeline duration still excludes final display and export.

| Key | Meaning |
|---|---|
| `schema_version` | `"1.0"`; independent of the application version |
| `timestamp` | Pipeline start, ISO 8601 UTC with timezone |
| `status` | `completed` or `no_evidence` |
| `question`, `mode` | Original question and selected mode |
| `protein` | `input` identifier; `resolved` UniProt identity or `null` |
| `configuration` | Generation settings; applicable documentary/structured settings; existing prompt budget and language-prefix accounting where applicable |
| `models` | Requested/reported generation names; configured embedding name and actual usage, or `null` if not applicable |
| `retrieval.structured` | Selected category/value/field/evidence and `reference_id` |
| `retrieval.documentary` | Selected text, exact similarity `score`, and `reference_id` |
| `retrieval.omissions` | Structured/documentary context-budget omissions; `null` where not available/applicable |
| `context` | Exact rendered external evidence used for generation; `null` in direct mode or without generation |
| `prompt` | Exact Ollama request prompt, including language prefix; `null` without generation |
| `answer` | Generated response or `null` |
| `references` | Per-citation source metadata, keyed by `id`; UniProt includes URL/field, Europe PMC includes identifier/title/authors/year/URL/content type/DOI |
| `metrics` | Pipeline seconds, generation metrics or `null`, hybrid prompt characters or `null` |

Generation metrics contain `total_duration_seconds`, `eval_count`,
`eval_duration_seconds`, `tokens_per_second` (null for nonpositive evaluation
duration), and `done_reason`. These reuse existing values, not new instrumentation.
Hybrid prompt characters retain their existing meaning even when generation is
skipped. References identify supplied evidence, not verified citations in the answer.

Reference IDs use the prompt's citation namespaces. Arrays preserve selection
order. Multiple passages from one publication keep distinct citation IDs. There
are no fabricated structured scores, full-document dumps, discarded annotations,
or inferred biological metadata. Empty source strings remain empty. Consumers
should tolerate new fields in future schema revisions.

The writer serializes and UTF-8 encodes the complete payload before opening the
destination. Nonfinite JSON numbers are rejected. Exclusive file creation prevents
overwrites; parent directories must already exist. If writing/flushing/closing
fails, the newly created file is removed. Errors are reported on stderr with exit
status 1. This is failure cleanup, not crash-safe transactional storage: abrupt
process termination or filesystem failure preventing deletion can leave a partial
file. No fsync/durability guarantee is provided.

`/experiments/` is ignored by Git; custom paths require separate care. Exports may
contain sensitive questions and copyrighted source passages. No model revision,
database snapshot, or deterministic-generation guarantee is implied.

See [Experiments](EXPERIMENTS.md) for experimental observations and
explanatory hypotheses.
