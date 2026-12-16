# BioNoesis

**Exploring biological knowledge with small language models and hybrid retrieval**

BioNoesis is a research prototype for question answering about human proteins.
It explores how scientific literature from Europe PMC and structured knowledge
from UniProt can support local language models, using semantic retrieval and
inspectable evidence.

The application provides a web demonstrator, a CLI and a REST API. It supports
streaming responses, context and source inspection, experiment exports and
persistent caching of source data and embeddings.

## Available modes

| Mode | Evidence used |
|---|---|
| `direct` | Model knowledge only |
| `document` | Europe PMC passages ranked by semantic similarity |
| `graph` | Human protein annotations from UniProt |
| `hybrid` | Selected literature passages and structured annotations |

The current `graph` mode uses UniProt REST annotations, not RDF/SPARQL.

## Installation

Clone the repository:

```bash
git clone https://github.com/alame14/bionoesis.git
cd bionoesis
```

Install [Ollama](https://ollama.com/download), start it locally and prepare the
reference generation model:

```bash
ollama pull qwen3.5:2b
```

BioNoesis supports CPU-only execution. Run experiments sequentially on
memory-constrained hosts; minimum hardware requirements are not established.
Internet access is needed for installation and live source retrieval.

### Native execution

Create a Python 3.12 environment (Linux/macOS example):

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

For CPU-only Linux, install PyTorch and the application dependencies:

```bash
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.txt
python -m pip check
```

For other platforms, choose the appropriate [PyTorch build](https://pytorch.org/get-started/locally/).
A Python 3.12 Conda environment is also supported.

### Local models

Before using `document` or `hybrid` natively, prepare the local embedding model:

```bash
python -c 'from huggingface_hub import snapshot_download; snapshot_download("intfloat/multilingual-e5-small")'
```

Docker uses a separate [model preparation procedure](docs/CONTAINERS.md#persistent-storage-and-explicit-e5-preparation).
Models are not downloaded during experiments.

### Docker deployment

For a container-only installation, skip the native Python environment and follow
[Container deployment](docs/CONTAINERS.md) to configure host Ollama connectivity,
build the image and prepare the embedding volume.

## Usage

- **Live web:** open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) after starting the
  compiled demonstrator (included in the Docker image). See the [web guide](docs/WEB.md)
  for native setup and usage.
- **Static Replay:** preview or host the [separate build under `/bionoesis/`](docs/WEB.md#static-replay-under-bionoesis).
  It plays eight ANXA2 recordings without a backend: four modes each for fibrinolysis
  and angiogenesis. Six recordings are unchanged; two omit licensed excerpts and
  keep the original measurements even though the displayed context differs. See
  the [source attributions](frontend/public/replay/ATTRIBUTIONS.md).
- **CLI:** run the following command from the prepared native environment:

  ```bash
  python src/main.py --mode graph --language en --protein ANXA2 \
    --question "What is the role of ANXA2 in fibrinolysis?"
  ```

- **REST API:** start `python src/server.py` or the Docker deployment, then open
  [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) for OpenAPI documentation.

Live and the API are local and unauthenticated. Share the static Replay site rather
than exposing Live or sharing private archives.

## Documentation

| Guide | Purpose |
|---|---|
| [Web demonstrator](docs/WEB.md) | Start and use the interactive experiment workspace |
| [CLI](docs/CLI.md) | Parameters, context inspection, exports and logging |
| [REST API](docs/API.md) | Endpoints, contracts and server configuration |
| [Container deployment](docs/CONTAINERS.md) | Docker, host Ollama and persistent storage |
| [Container validation](docs/CONTAINER_VALIDATION.md) | Reusable qualification procedures |
| [Architecture](docs/ARCHITECTURE.md) | Components, algorithms and technical design |
| [Exploratory experiments](docs/EXPERIMENTS.md) | Initial research observations |
| [Changelog](CHANGELOG.md) | Version history |

## Limitations

Scientific accuracy, citation fidelity and adherence to generation instructions
are not guaranteed. Live sources, model revisions and hardware may affect results.
Retrieval sends protein identifiers and, for Europe PMC, questions to external
services. Do not submit confidential inputs. BioNoesis is intended for research
and experimentation, not clinical decision-making.

## License

[MIT License](LICENSE). The Ollama interface and retrieval components build on the
author's WikiRAG prototype. External resources retain their own licenses and reuse
terms; see [external resource terms](docs/CLI.md#external-resource-terms).
No model weights or publication corpus are included.
