import { useState } from "react";
import { ExperimentForm, initial } from "./components/ExperimentForm";
import { Header, Inspector, metricLabels } from "./components/Workspace";
import { Pipeline } from "./components/Pipeline";
import { useExperiment } from "./experiment/useExperiment";

export default function App() {
  const [draft, change] = useState(initial);
  const { state, availability, active, caps, capsError, ready, run, stop } = useExperiment();
  const interrupted = state.status === "Failed" || state.status === "Cancelled locally";
  return <><Header status={availability} /><main>
    <ExperimentForm {...{ draft, change, ready, active, run, stop }} capabilities={caps} stopping={state.status === "Cancellation requested"} />
    <article><h2>Experiment overview <span className="pill" role="status">{state.status === "Idle" && ready ? "Ready" : state.status}</span></h2>
      {capsError && <p role="status">Compatible streaming capabilities are unavailable.</p>}
      <div className="card">{state.request ? <>Executed question: {state.request.question} · Mode: {state.request.mode}</>
        : <>Selected: {draft.protein} · <span className="capitalize">{draft.mode}</span> · No experiment executed yet</>}</div>
      <Pipeline progress={state.progress} mode={state.request?.mode} ended={!!state.request && !active} interrupted={interrupted} />
      {state.failure && <div role="alert" className="card">{state.failure}</div>}
      {interrupted && <p className="card">Any received text is provisional. Check API availability before starting again.</p>}
      <section className="card"><h3>Generated answer</h3>{state.request
        ? <p className="verbatim">{state.result?.answer ?? state.text}</p>
        : <p className="empty">Run an experiment to generate an answer.<br/>Generated content is not verified scientific evidence.</p>}</section>
      <dl className="card stats">{metricLabels.map(name => <div key={name}><dt>{name}</dt><dd>—</dd></div>)}</dl>
      <Inspector />
    </article></main><footer>BioNoesis {caps?.software_version} · Local demonstrator</footer></>;
}
