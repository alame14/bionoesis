# Web demonstrator

The web demonstrator provides a local Live workspace and a separate static
Replay build. Both builds share the result workspace, but Live uses an editable
configuration form and server progress, while Replay uses a read-only catalogue and
simulated delivery. The interface is in English, independently of the requested
answer language.

## Start Live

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

Replay plays eight recorded ANXA2 experiments: Direct, Document, Graph and
Hybrid for each of the fibrinolysis and angiogenesis questions. It needs no API,
models or live source retrieval. Six distributed catalogue JSON files are
byte-identical to the original recorded exports. The angiogenesis Document and Hybrid copies omit some
excerpts for licensing reasons. The interface marks those recordings; the
displayed evidence, context and prompt differ from the originals sent to the
model. All metrics, including prompt and context counts, are from the original
experiments. Playback speed is simulated and is not an inference measurement.
See **Source attributions and licences** in Replay (opens in a new tab) or
[the catalogue attributions](../frontend/public/replay/ATTRIBUTIONS.md).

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

To publish manually, first check available space against the hosting provider's
storage quota and keep a backup of the current `/bionoesis/` directory, including its assets and
catalogue. Upload only the **contents** of `frontend/build/replay/` into a staging
directory for `/bionoesis/`: `index.html`, `assets/` and `replay/` (eight
recordings, `manifest.json` and `ATTRIBUTIONS.md`). Use the host's directory
switch mechanism if available, without changing any other site content. Verify
the public `/bionoesis/` URL, reload, playback, catalogue and attributions. To
roll back, restore the previous directory as a unit (HTML, assets and catalogue)
and verify the URL again. Do not copy the repository, the Live distribution or
private experiment files to the host. Share the verified Replay URL, not the
local Live endpoint or unapproved exports.

## Manual release checklist

- **Live:** on loopback, run one representative experiment (for example
  ANXA2 — Fibrinolysis, Direct). Check streaming, the final answer, metrics and
  the JSON download.
- **Replay:** with the backend stopped, play a recording in each of the four
  modes. Stop one playback and start it again from the beginning. Check that the
  browser makes no `/api/` requests.
- **Replay error and measurements:** in a local preview, temporarily block a
  recording request in browser developer tools. Check that playback reports an
  error and can be retried after unblocking. Verify that recorded measurements
  are distinct from playback timing and that an excerpt-omission notice explains
  the original counts on a marked recording.
- **After publication:** open the public `/bionoesis/` URL in a fresh browser
  session, reload, and confirm assets, catalogue, playback and attributions load
  without an API. Restore the backup if any check fails.

## Run a Live experiment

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
| Context & prompt | Retained context and generation prompt; excerpts are omitted in two marked Replay recordings |
| Metrics | Recorded durations, token counts, retrieval and cache measurements |

The evidence displayed represents the evidence retained for generation, not an
exhaustive listing of everything retrieved. In the two marked Replay recordings,
omitted passages are replaced by explicit licensing notices. Similarity scores
are not confidence scores.
References do not certify the correctness of the generated claims. Missing
measurements are distinct from zero. The result belongs to the submitted
experiment, even if the form is edited afterward.

The Download JSON action saves public result schema 1.0, including provenance,
configuration, prompt, answer and metrics. It is distinct from CLI export 1.3.
In Replay, the downloaded JSON represents the displayed catalogue result,
including any excerpt omissions. The browser serializes the result again, so
its bytes need not match the distributed catalogue file.

## Interruptions and diagnostics

In Live, **Stop** requests cancellation of the current browser experiment. Cancellation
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

Replay stop and retry are local to the browser. Replay has no server diagnostics.

## Limitations

- Live is a local, unauthenticated service; do not expose it publicly.
- One active experiment per API process; no coordination with independent CLI
  processes or other Ollama clients.
- Monitor available memory on constrained hosts. The application does not enforce
  the validation runner's memory thresholds.
- The selected answer language is a generation instruction, not a guarantee.
  A French request can produce English output even with a correctly constructed prompt.
- Scientific accuracy and citation fidelity are not guaranteed. Graph mode uses
  structured UniProt annotations, not an RDF graph. The Replay catalogue is a
  demonstration, not a scientific corpus or a controlled comparison of modes.
