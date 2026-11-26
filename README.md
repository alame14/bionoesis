# BioNoesis

**Exploring Biological Knowledge with Small Language Models and Hybrid Retrieval**

## Overview

BioNoesis is an experimental question-answering system designed to explore
biological knowledge by combining structured knowledge, scientific literature,
semantic search, and locally executed Small Language Models (SLMs).

The project investigates hybrid Retrieval-Augmented Generation (RAG)
architectures, with an initial focus on human proteins.

## Objectives

- Combine structured knowledge and scientific literature.
- Explore hybrid RAG and GraphRAG approaches.
- Generate grounded answers using local language models.
- Preserve knowledge provenance and source traceability.
- Evaluate retrieval strategies and computational performance.

## Retrieval Modes

Four modes are available:

- `direct`: generation without external knowledge.
- `document`: document retrieval and semantic search.
- `graph`: structured knowledge retrieval.
- `hybrid`: combination of document and structured knowledge retrieval.

## Knowledge Sources

Initial knowledge sources:

- UniProt
- Europe PMC

## Technologies

- Python
- Ollama
- Sentence Transformers
- RDFLib
- RDF / SPARQL
- REST APIs

## Project Status

### Running the prototype

With the Python dependencies installed, start Ollama and make sure
`qwen3.5:2b` is available. From the repository root:

```bash
python src/main.py --protein ANXA2 --question "Quel est le rôle d'ANXA2 ?"
python src/main.py --mode document --abstracts-only --protein ANXA2 --question "Quel est le rôle d'ANXA2 ?"
python src/main.py --mode document --language en --abstracts-only --protein ANXA2 --question "What is the role of ANXA2?"
python src/main.py --mode graph --language en --protein ANXA2 --question "What is the role of ANXA2?"
python src/main.py --mode hybrid --language en --abstracts-only --protein ANXA2 --question "What is the role of ANXA2 in fibrinolysis?"
```

Answers default to the language of the question. Use `--language fr` or
`--language en` to override this behavior (`auto` is the default). This setting
affects answer generation only; it does not translate document searches or
retrieved knowledge.

Use `--timeout 600` to change the Ollama generation timeout in seconds
(default: 300, must be positive). This applies to all modes, not to external
retrieval requests. A generation timeout reports an explicit error and exits
with a nonzero status. Ollama thinking remains disabled (`think: false`).

Use `--max-tokens 1024` to set the maximum generated tokens (default: 1024,
must be positive). All modes send this limit as Ollama's `options.num_predict`.
If Ollama returns `done_reason: length`, the CLI warns that the answer may be
incomplete. When the completion reason is absent, truncation is not inferred
from token counts alone. Timeout and token limits are independent settings.

`--document-timeout 60` controls each Europe PMC request (default: 60 seconds),
independently of Ollama's `--timeout`. Document requests retry once after a
2-second delay on a timeout or connection error. Each attempt logs its response
time or failure; a definitive network failure reports an explicit error and
exits with a nonzero status. HTTP errors are not retried. The same document
timeout applies to search and full-text retrieval.

Document mode searches Europe PMC for up to 10 records (`--limit`) and selects
up to 5 passages (`--top-k`). Without `--abstracts-only`, it attempts to retrieve
available full-text XML, falling back to abstracts where needed. It does not
download paywalled articles. If the protein-and-question search has no results,
it retries with the protein alone before semantic ranking. English scientific
questions generally work better for the initial literature search.

The document mode has been validated end to end with abstracts. Full-text
retrieval is implemented but has not yet been validated against live full-text
responses. Automatic answer-language selection can be unreliable; explicit
`--language fr` and `--language en` choices work. Generated answers are not
guaranteed to be scientifically faithful to their sources and may contain
incorrect or reversed biological relationships. Retrieved-publication
diversity is currently limited, and Europe PMC response times can vary
substantially. Review references and generated claims before use.

The embedding model `intfloat/multilingual-e5-small` is downloaded on first use
unless already cached. Europe PMC receives the protein and question; embeddings
and answer generation run locally. Retrieved references are displayed separately
from the generated answer; citations and factual accuracy still require review.

Offline tests (requires pytest in addition to the application dependencies):

```bash
python -m pytest -q
```

All four modes report wall-clock pipeline duration (excluding the preliminary
Ollama availability check), separately from Ollama's generation metrics.
Detailed stage timings are not collected yet.

Early development.

Current milestone: **v0.1.0 — Hybrid RAG Prototype**

### Structured knowledge mode

`graph` retrieves human protein annotations through the UniProt REST JSON API;
it does not require a local RDF graph or SPARQL server. `--protein` accepts an
exact gene symbol (such as `ANXA2`) or a UniProt accession (such as `P07355`).
Gene searches prefer reviewed entries and fall back to unreviewed entries only
when none are reviewed. Ambiguous matches require an explicit accession;
non-human accessions and unresolved identifiers are rejected without generation.

The context includes available function, subcellular location, pathway and
disease annotations, plus GO and Reactome cross-references. These external
databases are not queried. Annotation numbers, original UniProt field paths,
entry URLs and available evidence qualifiers are displayed separately from the
answer. Missing annotations do not imply that a biological relationship is absent.
The prompt is limited to 6,000 characters, retaining complete annotations and
covering categories before adding more. Omitted annotations are counted explicitly;
displayed annotation numbers correspond to the evidence actually sent to the model.
This character budget is a heuristic, not a guaranteed token-window fit for every
model or question. No question-dependent ranking is performed.
The model is instructed to acknowledge insufficient evidence, but scientific
faithfulness and citation accuracy still require manual review.

`--uniprot-timeout 60` controls each UniProt request independently of generation.
HTTP and transport failures are reported without automatic retries or fallback
to direct mode. UniProt receives the protein identifier, not the question;
generation runs locally and no embedding model is loaded in graph mode.
Existing language, generation timeout, token limit and generation metrics also
apply to this mode, along with wall-clock pipeline duration.

### Hybrid mode

`hybrid` resolves the human protein through UniProt first, then uses its gene
symbol (or accession when no symbol is available) for the existing Europe PMC
search and semantic selection. It combines literature passages and UniProt
annotations in one prompt and performs exactly one local generation.
Literature references use `[D1]`, `[D2]`, etc.; structured annotations use
`[G1]`, `[G2]`, etc. Displayed evidence corresponds to the selected context.

`MAX_CONTEXT_CHARACTERS` in `src/hybrid.py` sets the initial 6,000-character
budget, including instructions, answer-language instruction, question,
metadata, references and evidence. The remaining space is initially split
equally between sources; unused space is reassigned. Complete passages and
annotations are retained, with explicit omission counts. This is a character
heuristic, not a guarantee of fitting Ollama's token window; output tokens are
controlled independently by `--max-tokens`.

An empty source permits generation from the other source, with an explicit
single-source warning. If no evidence fits, generation is skipped. Identity
resolution errors and source HTTP/network errors stop the pipeline without
partial generation or fallback to `direct`. Existing source timeouts and Europe
PMC retry behavior are unchanged. Embeddings and generation remain local.
Scientific faithfulness, citation correctness and recognition of insufficient
evidence still require manual review. Technical end-to-end validation succeeded
for ANXA2 (fibrinolysis) and P07355 (subcellular locations, resolved to ANXA2),
combining both sources in prompts of 5,841 and 5,935 characters. Each retained
4 of 5 ranked passages and 6 of 69 annotations. An unknown identifier stopped
the pipeline before document retrieval or generation. This validation used
abstracts, not full text, and does not establish scientific answer quality.

Observed limitations include unjustified abstention, annotation and reference
misinterpretation, unsupported claims of disagreement between sources, repetition,
and insufficiently targeted literature selection (including species relevance).
The shared budget substantially reduces structured evidence; alternative budget
allocations have not been evaluated. Passage contents are not printed by the CLI,
limiting precise manual verification of their use in generated answers.

## Disclaimer

BioNoesis is an experimental research prototype, not a clinical
decision-support system.
