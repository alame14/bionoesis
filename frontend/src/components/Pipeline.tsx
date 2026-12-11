import type { Mode } from "../contracts";
import { knownStage, summarizePhases, type Progress } from "../experiment/phases";
import { phases } from "./Workspace";

export function Pipeline({ progress, mode, ended }: {
  progress: Progress[]; mode?: Mode; ended: boolean;
}) {
  const states = summarizePhases(progress, mode, ended);
  const labels = {
    not_applicable: "Not applicable", not_observed: ended ? "Not observed" : "—", in_progress: "In progress",
    open_at_end: "Open when observation ended", step_returned: "Last step returned",
    step_interrupted: "Last step reported an error or interruption", step_finished: "Last step finished",
  };
  return <section className="card"><h3>Pipeline</h3><div className="phases">{phases.map((name, i) =>
    <div key={name}>{name}<small>{labels[states[i]]}</small></div>)}</div>
    <details><summary>Execution details · {progress.length} events</summary>
      {progress.length ? <ol>{progress.map(({ sequence, data }) =>
        <li key={sequence}><code>{knownStage(data.stage) ? data.stage : "Unrecognized step"}</code> · {data.state} {data.outcome}
          {data.duration_seconds != null && ` · ${data.duration_seconds} s (inclusive)`}</li>)}</ol> : "No events received."}
    </details></section>;
}
