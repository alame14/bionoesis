# BioNoesis

**Exploring biological knowledge with small language models and hybrid retrieval**

BioNoesis is an exploratory research prototype for question answering about human proteins using small language models and hybrid retrieval.
It combines scientific literature from Europe PMC, structured biological knowledge from UniProt, semantic retrieval, and local language model inference.
The project aims to investigate how different retrieval strategies influence answer quality, source grounding, and computational efficiency.

## Available modes

| Mode | Evidence used |
|---|---|
| `direct` (default) | Model knowledge only; no external retrieval |
| `document` | Europe PMC passages ranked by semantic similarity |
| `graph` | Human protein annotations retrieved through UniProt REST JSON |
| `hybrid` | Selected Europe PMC passages and UniProt annotations in one prompt |

All modes use one local Ollama generation when an answer is generated. Retrieval
modes display source references separately from the answer. Pipeline duration,
Ollama duration, generated token count, and generation speed are reported.

Despite its name, `graph` does not build or traverse a knowledge graph. There is
no local RDF database or SPARQL service. GO and Reactome identifiers are
cross-references from UniProt, not independently queried sources.


## Prerequisites

- Python 3.12 with `pip` and virtual environment support.
- [Ollama](https://ollama.com/download) with the `qwen3.5:2b` model.
- Internet access for dependency installation, model downloads, and external
  knowledge retrieval.
- Sufficient disk space and memory for Python dependencies and local models.

BioNoesis supports CPU-only execution. The initial experiments were conducted
on Linux without a dedicated GPU. The generation model used approximately
2.7 GB of disk space.

Minimum hardware requirements have not yet been established.

## Installation

Clone the repository:

```bash
git clone https://github.com/alame14/bionoesis.git
cd bionoesis
```

Create and activate an isolated Python environment on Linux/macOS:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

For CPU-only Linux, install the CPU build of PyTorch first to avoid downloading
the much larger CUDA dependencies from the default package index:

```bash
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
```

For other hardware/platforms, select a build using the
[PyTorch installation guide](https://pytorch.org/get-started/locally/).
Then install BioNoesis dependencies:

```bash
python -m pip install -r requirements.txt
python -m pip check
```

Alternatively, use an isolated Conda environment with Python 3.12 and run the same
`python -m pip` commands. Do not mix packages from unrelated environments.

### Local models

Start Ollama using its application or service. If it is not already running,
run the following in a separate terminal:

```bash
ollama serve
```

Download and inspect the generation model:

```bash
ollama pull qwen3.5:2b
ollama list
```

BioNoesis connects to `http://localhost:11434`. The CLI checks that Ollama is
reachable and that the exact requested model name is installed. It does not pull
generation models automatically. Generation is non-streaming, with `think: false`.

`document` and `hybrid` automatically download
[`intfloat/multilingual-e5-small`](https://huggingface.co/intfloat/multilingual-e5-small)
from Hugging Face on first use unless it is already cached. Embedding computation
is local. `direct` and `graph` do not load the embedding model. Model files are
stored in the tools' caches, not distributed with this repository.

## Usage

Run commands from the repository root with the environment activated:

```bash
python src/main.py --help
python src/main.py --mode direct --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?"
python src/main.py --mode document --abstracts-only --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?"
python src/main.py --mode graph --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?"
python src/main.py --mode hybrid --abstracts-only --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?"
```

For structured retrieval, an accession can identify the protein explicitly:

```bash
python src/main.py --mode graph --language en --protein P07355 \
  --question "What are the subcellular locations of ANXA2?"
```

`graph` and `hybrid` accept exact human gene symbols or UniProt accessions. Gene
searches prefer reviewed entries, falling back to unreviewed entries if needed;
ambiguous matches require an accession. Unknown or non-human entries stop these
modes without generation. `document` uses the supplied identifier as a search
term without UniProt resolution; `hybrid` searches with the resolved gene symbol
(or accession if no symbol is available).

The examples reproduce the procedure, not exact answers or source selections.
Live databases, model revisions, generation variability, and hardware affect
results. See [Exploratory experiments](docs/EXPERIMENTS.md) for the initial comparison.

### Parameters

| Option | Default | Purpose |
|---|---|---|
| `--question` | Required | Biological question |
| `--protein` | Required | Explicit protein identifier |
| `--mode` | `direct` | `direct`, `document`, `graph`, or `hybrid` |
| `--model` | `qwen3.5:2b` | Exact installed Ollama model name |
| `--language` | `auto` | Answer language: `auto`, `en`, or `fr` |
| `--timeout` | `300` | Ollama generation request timeout, seconds |
| `--max-tokens` | `1024` | Maximum output tokens (`options.num_predict`) |
| `--document-timeout` | `60` | Timeout per Europe PMC request, seconds |
| `--uniprot-timeout` | `60` | Timeout per UniProt request, seconds |
| `--limit` | `10` | Maximum Europe PMC search records |
| `--top-k` | `5` | Maximum semantically ranked passages |
| `--abstracts-only` | Disabled | Skip full-text retrieval |
| `--show-context` | Disabled | Inspect selected evidence, provenance, scores, and the exact context used |
| `--export PATH` | Disabled | Save a completed experiment as JSON; the file must not exist |

Numeric limits and timeouts must be positive. Source-specific parameters apply
only to modes using that source. Alternative generation models can be selected,
but compatibility and answer quality have not been systematically evaluated.

Prefer an English scientific question and explicit `--language en` for the
documented examples. Language selection affects generation only: questions and
retrieved evidence are not translated. Automatic language selection can be unreliable.

Without `--abstracts-only`, Europe PMC retrieval attempts available full-text XML
and otherwise uses abstracts where possible; it does not bypass paywalls. Full-text
retrieval is implemented and covered with mocked responses, but has not been
validated against live full-text responses. The examples therefore use abstracts.

### Output and error handling

BioNoesis provides:

- Generated answers.
- Source references for retrieval-based modes.
- Execution times and generation metrics.
- Progress information, warnings, and error messages.

Hybrid retrieval distinguishes documentary references (`[D1]`) from structured
knowledge references (`[G1]`).

Source references identify retrieved evidence but do not guarantee the accuracy
of generated citations.

Retrieval modes do not generate an answer when no evidence is available.
Hybrid retrieval can operate with a single non-empty source, provided no
source request has failed.

See the [architecture guide](docs/ARCHITECTURE.md) for detailed error handling
and retrieval behavior.

### Context inspection and experiment export

Both options work independently or together in all four modes:

```bash
mkdir -p experiments
python src/main.py --mode hybrid --abstracts-only --language en --protein ANXA2 \
  --question "What is the role of ANXA2 in fibrinolysis?" \
  --show-context --export experiments/anxa2-hybrid-01.json
```

Choose a new filename for every run. BioNoesis refuses to overwrite files and
does not create parent directories. Write/serialization errors produce an explicit
error and a nonzero exit status; an incomplete file created by the failed write is
removed. The answer remains visible if export fails after generation.

`--show-context` displays selected passages and annotations with their citation
labels, references, available similarity scores, and the exact evidence context.
Structured annotations have no similarity score. Direct mode explicitly reports
that no external knowledge is used.

JSON schema `1.0` records the UTC start timestamp, question, input/resolved protein,
mode, applicable execution configuration, requested/reported generation models,
embedding model usage, selected evidence, references, exact context, final prompt
(including the language instruction), answer, and existing metrics. Scores retain
their original precision. Labels match the prompt: `1`, `2`, etc. for document or
graph, and `D1`/`G1`, etc. for hybrid. References are retained per selected item,
even when several passages come from the same publication. Full documents and
discarded evidence are not exported.

Exports cover `completed` and `no_evidence` outcomes, not interrupted executions.
With no evidence, generation is skipped and prompt/context/answer are `null`.
Direct mode has a prompt and answer but a `null` external context. Empty lists
mean no selected evidence; non-applicable configuration/model sections are `null`.
Unavailable generation metrics are `null`; documentary omission counts are `null`
outside hybrid because no context-budget omission count exists there. Empty
bibliographic strings preserve the source values, rather than inventing metadata.
Embedding usage can be true even if hybrid subsequently omits every passage.

The conventional `experiments/` directory is ignored by Git. Arbitrary export
paths are **not** automatically ignored: use this directory or a location outside
the repository. Exports contain questions, answers, and retrieved evidence; treat
them as potentially sensitive and respect publication reuse terms. See the
[architecture guide](docs/ARCHITECTURE.md#experiment-export-schema-10) for the format.

### Data privacy

Answer generation and embedding computation run locally.

Retrieval modes send requests to external knowledge sources:

- Europe PMC receives the protein search term and the question.
- UniProt receives the protein identifier.

Model downloads also contact their respective hosting services.

Avoid submitting confidential questions to external retrieval services.

## Tests

Install the development requirements into the same isolated environment:

```bash
python -m pip install -r requirements-dev.txt
python -m pip check
python -m pytest -q
```

The tests simulate HTTP, embeddings, and generation: running them requires neither
Ollama nor network access or model downloads. Dependency installation still needs
network access unless packages are available locally. They verify software behavior,
not scientific answer quality or live-service availability.

## Current limitations

BioNoesis is an early-stage research prototype.

- Scientific accuracy and citation fidelity are not guaranteed.
- Structured knowledge retrieval currently relies on UniProt annotations.
- Retrieval and context selection strategies remain preliminary.
- Live full-text retrieval has not yet been validated.
- Experimental evaluation is limited to an initial exploratory comparison.
- External data sources and model revisions may affect reproducibility.

See [Exploratory experiments](docs/EXPERIMENTS.md) for detailed observations
and experimental limitations.

BioNoesis is intended for research and experimentation, not clinical
decision-making.

## Documentation

- [Architecture and maintenance guide](docs/ARCHITECTURE.md)
- [Exploratory experiments and limitations](docs/EXPERIMENTS.md)

## License

BioNoesis is released under the [MIT License](LICENSE).

The Ollama interface and retrieval components build on the author's WikiRAG
prototype.

Third-party packages, models, and retrieved knowledge remain subject to their
respective licenses and terms of use.

Models and retrieved knowledge are **not** relicensed under MIT:

| External resource | Applicable terms |
|---|---|
| [Qwen3.5:2b](https://ollama.com/library/qwen3.5:2b) | Apache-2.0 as listed by the model distributor; check the installed artifact |
| [Multilingual E5 small](https://huggingface.co/intfloat/multilingual-e5-small) | MIT as listed in the model card |
| [UniProt](https://www.uniprot.org/help/license) | CC BY 4.0 for copyrightable database content; retain attribution and check additional rights |
| [Europe PMC](https://europepmc.org/Copyright) | Publication-specific copyright and reuse terms; API access is not blanket permission to redistribute text |

No model weights or retrieved publication corpus are included. Any redistribution
of external content must comply with its own terms and attribution requirements.
