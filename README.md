# BioNoesis

**Exploring biological knowledge with small language models and hybrid retrieval**

BioNoesis is an exploratory research prototype for question answering about human
proteins. It combines scientific literature from Europe PMC, structured biological
knowledge from UniProt, semantic retrieval, and local language model inference.

The project investigates how retrieval strategies influence answer quality,
source grounding, and computational efficiency.

## Features

- Local language model inference with Ollama.
- Four modes, from model-only generation to hybrid retrieval.
- Semantic passage ranking using multilingual E5 embeddings.
- Source references, context inspection, streaming, and experiment exports.
- Persistent caching of source data and embeddings.
- A shared application engine accessible through a CLI and a REST API.
- Local Docker Compose deployment and reusable container validation procedures.

## Available modes

| Mode | Evidence used |
|---|---|
| `direct` (default) | Model knowledge only |
| `document` | Europe PMC passages ranked by semantic similarity |
| `graph` | Human protein annotations from UniProt |
| `hybrid` | Selected literature passages and structured annotations |

The current `graph` mode retrieves structured annotations through UniProt REST;
it does not yet build or query an RDF knowledge graph.

## Prerequisites

- [Ollama](https://ollama.com/download) with the `qwen3.5:2b` model.
- Python 3.12 and pip for native execution, or Docker Engine and Compose for deployment.
- Internet access for dependency/model installation and external knowledge retrieval.
- Sufficient RAM and disk space for the dependencies and models.

CPU-only execution is supported. Minimum hardware requirements have not been
established; memory-constrained hosts should run experiments sequentially and
check available RAM before loading models.

## Installation

Clone the repository:

```bash
git clone https://github.com/alame14/bionoesis.git
cd bionoesis
```

For native execution on Linux/macOS, create an isolated Python environment:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

For CPU-only Linux, install the CPU build of PyTorch first, then the application
dependencies:

```bash
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.txt
python -m pip check
```

On other platforms, select an appropriate build using the
[PyTorch installation guide](https://pytorch.org/get-started/locally/) before
installing the application dependencies. A Python 3.12 Conda environment is
also supported. For a container-only deployment, skip the native Python installation.

### Local models

Start Ollama using its application or service (or run `ollama serve` in a separate
terminal if it is not already running), then download the generation model:

```bash
ollama pull qwen3.5:2b
```

For native `document` and `hybrid` runs, prepare the embedding model before first
use, with the Python environment activated:

```bash
python -c 'from huggingface_hub import snapshot_download; snapshot_download("intfloat/multilingual-e5-small")'
```

The `direct` and `graph` modes do not require E5. Models are not downloaded during
an experiment. Docker uses a separate explicit preparation procedure described in
[Container deployment](docs/CONTAINERS.md#persistent-storage-and-explicit-e5-preparation).

## Usage

Run the commands from the repository root with the Python environment activated.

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

See the [CLI guide](docs/CLI.md) for all parameters, streaming, source inspection,
JSON export, cache management, logging and troubleshooting.

## Local REST API

Start the API in the native environment:

```bash
python src/server.py
```

Open [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) for the interactive
OpenAPI interface. For a lightweight health check:

```bash
curl http://127.0.0.1:8000/api/v1/health
```

The API supports structured results and streamed NDJSON responses. It is local,
unauthenticated, and allows one active experiment per server instance.
Do not expose it publicly. See the [REST API guide](docs/API.md).

## Docker Compose deployment

Ollama remains on the host. First configure and verify host connectivity as
described in the [container deployment guide](docs/CONTAINERS.md); on Linux,
a host-loopback-only Ollama listener is not reachable merely through host-gateway.

```bash
docker compose build api
docker compose up -d api
docker compose ps
```

The API is available at the same local address. Prepare E5 separately before
using document/hybrid modes. To stop the deployment while retaining its SQLite
and E5 volumes:

```bash
docker compose down
```

Do not use `down -v`: it removes the named volumes and their data. The optional
[container validation procedures](docs/CONTAINER_VALIDATION.md) provide a
lightweight smoke test and a more complete operational validation.

## Documentation

| Document | Purpose |
|---|---|
| [CLI guide](docs/CLI.md) | Command-line options, results and experiment management |
| [REST API](docs/API.md) | Endpoints, request/response contracts and configuration |
| [Architecture](docs/ARCHITECTURE.md) | Application components, algorithms and technical design |
| [Container deployment](docs/CONTAINERS.md) | Docker, host Ollama networking and persistent storage |
| [Container validation](docs/CONTAINER_VALIDATION.md) | Automated validation procedures, results and limits |
| [Exploratory experiments](docs/EXPERIMENTS.md) | Initial scientific observations and research perspectives |
| [Release notes](docs/RELEASE_NOTES.md) | Version history, qualification and compatibility |

## Limitations

BioNoesis is an early-stage research prototype. Scientific accuracy and citation
fidelity are not guaranteed. Live sources, model revisions and hardware may affect
results. Retrieval modes send the protein identifier and, for Europe PMC, the
question to external services; do not submit confidential inputs.

BioNoesis is intended for research and experimentation, not clinical decision-making.

## License

BioNoesis is released under the [MIT License](LICENSE). The Ollama interface and
retrieval components build on the author's WikiRAG prototype. External packages,
models and retrieved knowledge retain their own licenses and reuse terms.
No model weights or publication corpus are included; see the
[external resource terms](docs/CLI.md#external-resource-terms).
