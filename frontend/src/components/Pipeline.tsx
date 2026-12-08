import type { Mode } from "../contracts";
import type { Progress } from "../experiment/useExperiment";
import { phases } from "./Workspace";

const stages = [
  ["preflight"],
  ["protein_resolution", "structured_requests", "structured_parsing", "document_retrieval", "document_search_requests",
    "document_full_text_requests", "document_preparation", "document_deduplication"],
  ["chunking", "embedding_model_loading", "passage_embeddings", "query_embedding", "semantic_selection",
    "embedding_identity_resolution", "embedding_loaded_verification"],
  ["context_selection", "context_and_prompt_building"], ["generation_call"],
];
export function Pipeline({ progress, mode, ended, interrupted }: {
  progress: Progress[]; mode?: Mode; ended: boolean; interrupted: boolean;
}) {
  function status(index: number) {
    if (mode === "direct" && index === 1 || (mode === "graph" || mode === "direct") && index === 2) return "Not applicable";
    const records = progress.filter(event => stages[index].includes(event.data.stage));
    if (!records.length) return ended ? "Not observed" : "—";
    if (records.some(event => event.data.outcome === "error_or_interruption")) return "Error or interruption";
    const open = records.reduce((n, event) => n + (event.data.state === "started" ? 1 : -1), 0);
    if (open > 0) return interrupted ? "Interrupted" : "In progress";
    return "Returned";
  }
  return <section className="card"><h3>Pipeline</h3><div className="phases">{phases.map((name, i) =>
    <div key={name}>{name}<small>{status(i)}</small></div>)}</div>
    <details><summary>Execution details · {progress.length} events</summary>
      {progress.length ? <ol>{progress.map(({ sequence, data }) =>
        <li key={sequence}><code>{data.stage}</code> · {data.state} {data.outcome}
          {data.duration_seconds != null && ` · ${data.duration_seconds} s (inclusive)`}</li>)}</ol> : "No events received."}
    </details></section>;
}
