import { useState } from "react";
import { ExperimentForm, initial } from "./components/ExperimentForm";
import { Header, Inspector, metricLabels, phases } from "./components/Workspace";

export default function App() {
  const [draft, change] = useState(initial);
  return <><Header status="API not connected" /><main>
    <ExperimentForm {...{ draft, change }} ready={false} active={false} stopping={false} run={() => {}} stop={() => {}} />
    <article><h2>Experiment overview <span className="pill">Idle</span></h2>
      <div className="card">Selected: {draft.protein} · <span className="capitalize">{draft.mode}</span> · No experiment executed yet</div>
      <section className="card"><h3>Pipeline</h3><div className="phases">{phases.map(name => <div key={name}>{name}</div>)}</div>
        <details><summary>Execution details</summary>No events received.</details></section>
      <section className="card"><h3>Generated answer</h3><p className="empty">Run an experiment to generate an answer.<br/>
        Generated content is not verified scientific evidence.</p></section>
      <dl className="card stats">{metricLabels.map(name => <div key={name}><dt>{name}</dt><dd>—</dd></div>)}</dl>
      <Inspector />
    </article></main><footer>BioNoesis · Local demonstrator</footer></>;
}
