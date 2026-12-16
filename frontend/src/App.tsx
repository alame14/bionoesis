import { useState } from "react";
import { ExperimentForm, initial } from "./components/ExperimentForm";
import { Header } from "./components/Workspace";
import { GeneratedAnswer } from "./components/GeneratedAnswer";
import { Notices, Overview, ResultInspector, SummaryMetrics } from "./components/Results";
import { Pipeline } from "./components/Pipeline";
import { useExperiment } from "./experiment/useExperiment";
import { describeEnd } from "./experiment/diagnostic";

export default function App() {
  const [draft, change] = useState(initial);
  const { state, availability, active, caps, capsError, ready, run, stop } = useExperiment();
  const tone = state.status === "Completed" ? "success" : state.status === "Failed" ? "error"
    : state.status === "Cancelled locally" ? "cancelled" : state.end ? "interrupted" : active ? "active" : "neutral";
  return <><Header status={availability} /><main>
    <ExperimentForm {...{ draft, change, ready, active, run, stop }} capabilities={caps} stopping={state.status === "Cancellation requested"} />
    <article><h2>Experiment overview <span className={`pill pill-${tone}`} role="status">{state.status === "Idle" && ready ? "Ready" : state.status}</span></h2>
      {capsError && <p role="status">Compatible streaming capabilities are unavailable.</p>}
      <Overview draft={draft} request={state.request} result={state.result} />
      <Pipeline progress={state.progress} mode={state.request?.mode} ended={!!state.request && !active} />
      <Notices result={state.result} failure={describeEnd(state.end)} interrupted={!!state.end} hasPartialText={state.text.length > 0} />
      <section className="card"><h3>Generated answer</h3>{state.request
        ? <GeneratedAnswer finalAnswer={state.result?.answer} provisionalText={state.text} />
        : <p className="empty">Run an experiment to generate an answer.<br/>Generated content is not verified scientific evidence.</p>}</section>
      <SummaryMetrics result={state.result} clientElapsed={state.end?.elapsed_seconds} />
      <ResultInspector result={state.result} state={state} />
    </article></main><footer>BioNoesis {caps?.software_version} · Local demonstrator</footer></>;
}
