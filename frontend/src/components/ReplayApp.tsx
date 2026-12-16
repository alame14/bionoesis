import { useEffect, useState } from "react";
import { useExperiment } from "../experiment/useExperiment";
import { replayDurationSeconds, type ReplayEntry, type ReplaySource } from "../providers/replay";
import { ReplayFailure } from "../providers/types";
import { ExperimentWorkspace } from "./ExperimentWorkspace";

type Catalogue = { entries: ReplayEntry[] } | { error: string };

function RecordedConfiguration({ entry }: { entry: ReplayEntry }) {
  const { configuration: config } = entry;
  const language = { en: "English", fr: "French", auto: "Same as the question" }[config.language];
  return <dl className="effective-config" aria-label="Recorded configuration">
    <div><dt>Protein</dt><dd>{config.protein}</dd></div>
    <div><dt>Mode</dt><dd className="capitalize">{config.mode}</dd></div>
    <div><dt>Requested model</dt><dd>{config.model}</dd></div>
    <div><dt>Language instruction</dt><dd>{language}</dd></div>
    <div><dt>Max tokens</dt><dd>{config.max_tokens}</dd></div>
    <div><dt>Original delivery</dt><dd>{entry.stream ? "Streaming" : "Non-streaming"}</dd></div>
    {config.limit !== undefined && <>
      <div><dt>Publication limit</dt><dd>{config.limit}</dd></div>
      <div><dt>Top passages</dt><dd>{config.top_k}</dd></div>
      <div><dt>Document content</dt><dd>{config.abstracts_only ? "Abstracts only" : "Full text preferred"}</dd></div>
    </>}
    <div><dt>Recorded date</dt><dd><time dateTime={entry.timestamp}>{entry.timestamp}</time></dd></div>
    <div><dt>Original software version</dt><dd>{entry.software_version ?? "Unknown"}</dd></div>
    <div><dt>Provenance</dt><dd>{entry.provenance ?? "Unknown"}</dd></div>
  </dl>;
}

function ReplaySession({ source, catalogue, entry, select }: {
  source: ReplaySource; catalogue?: Catalogue; entry?: ReplayEntry; select: (id: string) => void;
}) {
  const { state, active, run, stop } = useExperiment(entry && source.forExperiment(entry));
  const failure = state.end?.reason === "replay_error" ? state.end.message
    : state.end && state.end.reason !== "cancelled_locally" ? "Playback was interrupted." : undefined;
  return <ExperimentWorkspace state={state} draft={entry?.configuration} replay active={active} ready={!!entry && !active}
    availability={entry ? "Catalogue available" : catalogue ? "Catalogue unavailable" : "Loading catalogue"}
    failure={failure} footer={<>BioNoesis · Precomputed experiments</>}
    banner={<>
      <p className="card">Precomputed answer. Playback is simulated (about {replayDurationSeconds} seconds after loading).
        Original measurements below do not describe playback.</p>
      {entry?.licensed_excerpts_omitted && <p className="card notice">
        Some excerpts were removed for source licensing reasons. The displayed evidence, context and prompt
        differ from the originals. All measurements, including prompt and context counts, are original.
      </p>}
    </>}
    controls={<section className="card config" aria-label="Replay catalogue">
      <h2>Recorded experiments</h2>
      <p>Replay does not run inference or retrieve scientific sources.</p>
      <a href={source.attributionsUrl} target="_blank" rel="noopener noreferrer">Source attributions and licences</a>
      {catalogue && "error" in catalogue && <p role="alert">{catalogue.error}</p>}
      {entry && catalogue && "entries" in catalogue && <>
        <label>Recorded experiment<select disabled={active} value={entry.experiment_id} onChange={event => select(event.target.value)}>
          {catalogue.entries.map(item => <option key={item.experiment_id} value={item.experiment_id}>
            {item.configuration.question} · {item.configuration.mode} · {item.timestamp}
            {item.licensed_excerpts_omitted ? " · Excerpts omitted" : ""}
          </option>)}
        </select></label>
        <RecordedConfiguration entry={entry} />
        {active ? <button type="button" onClick={stop}>Stop playback</button>
          : <button type="button" onClick={() => void run(entry.configuration)}>Play recording</button>}
      </>}
    </section>} />;
}

/** Separate entry component: it imports neither the Live client nor Live discovery or diagnostics. */
export function ReplayApp({ source }: { source: ReplaySource }) {
  const [catalogue, setCatalogue] = useState<Catalogue>();
  const [selectedId, select] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    void source.loadCatalogue(controller.signal).then(entries => {
      if (!controller.signal.aborted) setCatalogue({ entries });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setCatalogue({ error: error instanceof ReplayFailure ? error.message : "Replay catalogue is unavailable." });
    });
    return () => controller.abort();
  }, [source]);
  const entries = catalogue && "entries" in catalogue ? catalogue.entries : [];
  const entry = entries.find(item => item.experiment_id === selectedId) ?? entries[0];
  return <ReplaySession key={entry?.experiment_id} {...{ source, catalogue, entry, select }} />;
}
