import type { Mode, StreamEvent } from "../contracts";

export type Progress = Extract<StreamEvent, { type: "progress" }>;

const stages = [
  ["preflight"],
  ["protein_resolution", "structured_requests", "structured_parsing", "document_retrieval", "document_search_requests",
    "document_full_text_requests", "document_preparation", "document_deduplication"],
  ["chunking", "embedding_model_loading", "passage_embeddings", "query_embedding", "semantic_selection",
    "embedding_identity_resolution", "embedding_loaded_verification"],
  ["context_selection", "context_and_prompt_building"], ["generation_call"],
];
export const knownStage = (stage: string) => stages.some(group => group.includes(stage));
export const phaseStates = ["not_applicable", "not_observed", "in_progress", "open_at_end",
  "step_returned", "step_interrupted", "step_finished"] as const;

export function summarizePhases(progress: readonly Pick<Progress, "data">[], mode?: Mode, ended = false) {
  return stages.map((group, index): typeof phaseStates[number] => {
    if ((mode === "direct" && index === 1) || ((mode === "graph" || mode === "direct") && index === 2)) {
      return "not_applicable";
    }
    const open = new Map<string, number>();
    let last: Progress["data"] | undefined;
    for (const { data } of progress) {
      if (!group.includes(data.stage)) continue;
      last = data;
      const count = open.get(data.stage) ?? 0;
      open.set(data.stage, data.state === "started" ? count + 1 : Math.max(0, count - 1));
    }
    if (!last) return "not_observed";
    if ([...open.values()].some(count => count > 0)) return ended ? "open_at_end" : "in_progress";
    if (last.outcome === "returned") return "step_returned";
    return last.outcome === "error_or_interruption" ? "step_interrupted" : "step_finished";
  });
}
