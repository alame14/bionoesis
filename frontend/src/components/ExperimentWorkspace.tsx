import type { ReactNode } from "react";
import type { QueryRequest } from "../contracts";
import type { State } from "../experiment/useExperiment";
import { GeneratedAnswer } from "./GeneratedAnswer";
import { Notices, Overview, ResultInspector, SummaryMetrics, type DiagnosticExport } from "./Results";
import { Header } from "./Workspace";

export function ExperimentWorkspace({ state, draft, availability, replay, active, ready, controls, banner,
  failure, progress, diagnostic, footer }: {
  state: State; draft?: QueryRequest; availability: string; replay?: boolean; active: boolean; ready: boolean;
  controls: ReactNode; banner?: ReactNode; failure?: string; progress?: ReactNode; diagnostic?: DiagnosticExport; footer: ReactNode;
}) {
  const tone = state.status === "Completed" ? "success" : state.status === "Failed" ? "error"
    : state.status === "Cancelled locally" ? "cancelled" : state.end ? "interrupted" : active ? "active" : "neutral";
  return <><Header status={availability} replay={replay} /><main>
    {controls}
    <article><h2>Experiment overview <span className={`pill pill-${tone}`} role="status">{state.status === "Idle" && ready ? "Ready" : state.status}</span></h2>
      {banner}
      <Overview draft={draft} request={state.request} result={state.result} replay={replay} />
      {progress}
      <Notices result={state.result} failure={failure} interrupted={!!state.end} hasPartialText={state.text.length > 0} replay={replay} />
      <section className="card"><h3>Generated answer</h3>{state.request
        ? <GeneratedAnswer finalAnswer={state.result?.answer} provisionalText={state.text} />
        : <p className="empty">{replay ? "Play a recording to see its answer." : "Run an experiment to generate an answer."}
          <br/>Generated content is not verified scientific evidence.</p>}</section>
      {replay && <h3>Original experiment metrics</h3>}
      <SummaryMetrics result={state.result} clientElapsed={replay ? undefined : state.end?.elapsed_seconds} />
      <ResultInspector result={state.result} diagnostic={diagnostic} />
    </article></main><footer>{footer}</footer></>;
}
