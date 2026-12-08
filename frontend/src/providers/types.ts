import type { QueryRequest, StreamEvent } from "../contracts";

export interface ExperimentProvider {
  execute(request: QueryRequest, signal: AbortSignal): AsyncIterable<StreamEvent>;
}
