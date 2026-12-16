# Web demonstrator

The web demonstrator provides a local Live workspace and a separate static
Replay build. The interface is in English, independently of the requested answer
language.

## Start the demonstrator

### Docker

Follow [Container deployment](CONTAINERS.md) to configure host Ollama connectivity
and prepare the image and, for documentary retrieval, the E5 volume.

```bash
docker compose up -d --no-build api
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/). The image includes the
compiled frontend; Node.js is not required on the host. Stop the deployment with
`docker compose down`, which preserves the named volumes.

### Native

Complete the [native installation](../README.md#installation) and start Ollama.
With Node.js 26.13.1 and npm 12.2.2 (the reference build versions), build the frontend
from the repository root:

```bash
cd frontend
npm ci
npm run build
cd ..
python src/server.py
```

Open the same local address. FastAPI serves the compiled frontend and the API
from one origin. The CLI and REST API can be used without a frontend build.
Stop the foreground server with Ctrl+C.

For frontend development, start the native API and run `npm run dev` from
`frontend/` in a separate terminal. Open `http://127.0.0.1:5173/`; the Vite
development server proxies API requests to the native server. This is a
development setup, not an additional production server.

### Static Replay under `/bionoesis/`

With the project's frontend dependencies installed, build Replay from the
repository root:

```bash
npm --prefix frontend run build:replay
```

The output is `frontend/build/replay/`. It does not replace the Live output in
`frontend/dist/`. With no backend running, use the existing Vite preview
command from `frontend/`:

```bash
./node_modules/.bin/vite preview --mode replay
```

Open `http://127.0.0.1:4173/bionoesis/`. Play a recording, reload the page at that
URL and check in the browser's network panel that assets and `replay/` files load
under `/bionoesis/`, with no requests to `/api/`. Stop preview with Ctrl+C.
Preview is a local check, not a production server.

To publish manually, first check available space against the host's 100 MB quota
and keep a backup of the current `/bionoesis/` directory, including its assets and
catalogue. Upload only the **contents** of `frontend/build/replay/` into a staging
directory for `/bionoesis/`: `index.html`, `assets/` and `replay/` (eight
recordings, `manifest.json` and `ATTRIBUTIONS.md`). Use the host's directory
switch mechanism if available, without changing any other site content. Verify
the public `/bionoesis/` URL, reload, playback, catalogue and attributions. To
roll back, restore the previous directory as a unit (HTML, assets and catalogue)
and verify the URL again. Do not copy the repository, the Live distribution or
private experiment files to the host.

## Run an experiment

1. Select a question preset or enter a custom question and protein identifier.
2. Select Direct, Document, Graph or Hybrid and the generation options.
3. For Document or Hybrid, review the documentary options. The `Abstracts only`
   option avoids full-text requests. A prepared E5 snapshot is needed.
4. Select **Run experiment** and observe the actual execution phases and streamed
   answer. The first response can take time, particularly with a large context.
5. Inspect the result, evidence, context and metrics. Use **Download JSON** to
   retain the public result.

For a first experiment, use the ANXA2 — Fibrinolysis preset and Direct mode.
Graph and Hybrid resolve the human protein through UniProt; Document searches
Europe PMC using the supplied identifier. See the [API parameter reference](API.md#query-parameters)
for supported options and constraints. Cache administration and service URLs are
server settings, not browser controls.

## Inspect results

| Area | Contents |
|---|---|
| Answer | Streamed text, final outcome, warnings and selected experiment details |
| Structured knowledge | UniProt annotations, evidence qualifiers and source links |
| Documents | Selected passages, similarity scores and publication references |
| Context & prompt | Exact retained context and generation prompt |
| Metrics | Recorded durations, token counts, retrieval and cache measurements |

The evidence displayed is the evidence retained for generation, not an exhaustive
listing of everything retrieved. Similarity scores are not confidence scores.
References do not certify the correctness of the generated claims. Missing
measurements are distinct from zero. The result belongs to the submitted
experiment, even if the form is edited afterward.

The Download JSON action saves public result schema 1.0, including provenance,
configuration, prompt, answer and metrics. It is distinct from CLI export 1.3.

## Interruptions and diagnostics

**Stop** requests cancellation of the current browser experiment. Cancellation
is cooperative: the server can remain busy while work and resource cleanup finish.
It does not guarantee immediate termination of Ollama computation. Do not start
another experiment while the API is still busy.

An incomplete experiment can provide **Download diagnostic JSON** with the
observed client outcome, received events and partial answer, if any. This is not
a completed result. See the [diagnostic contract](API.md#incomplete-web-experiments)
for its scope. For native troubleshooting, `python src/server.py --log-file=auto`
retains an application log; for Docker, capture [container logs](CONTAINERS.md#api-lifecycle-and-host-ollama)
before removing the container. Keep exports and logs private.

The availability indicator reports API process liveness and busy state. It does
not establish that Ollama, models or external knowledge services are ready.

## Limitations

- Local, unauthenticated service; do not expose it publicly.
- One active experiment per API process; no coordination with independent CLI
  processes or other Ollama clients.
- Monitor available memory on constrained hosts. The application does not enforce
  the validation runner's memory thresholds.
- The selected answer language is a generation instruction, not a guarantee.
  A French request can produce English output even with a correctly constructed prompt.
- Scientific accuracy and citation fidelity are not guaranteed. Graph mode uses
  structured UniProt annotations, not an RDF graph.
